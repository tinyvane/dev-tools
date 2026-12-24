"""Cross-platform zero-sense background sync daemon (`codesync daemon`).

Design goals:
- Zero third-party Python dependencies (pure stdlib + `codesync.proc.run`).
- Hybrid trigger:
  1. Fast local worktree mtime/count scanner (`poll_seconds = 15`) with per-repo
     idle debounce (`debounce_seconds = 180`), skipping `.git/index.lock` and
     in-progress rebase/merge/cherry-pick/bisect states.
  2. Periodic remote inventory poll (`remote_interval_seconds = 600`) via
     `gh repo list --json name,pushedAt,isArchived` plus a 1-hour full-sync
     safety backstop.
  3. Wall-clock jump detector to trigger an immediate remote check upon waking
     from sleep / opening laptop lid.
  4. `codesync daemon flush` for instant pre-lock / walk-away upload of dirty
     worktrees, orphan directories, and root loose files.
- Quiet by default: desktop notifications fire ONLY on conflicts, `>95 MiB`
  skipped files, or deferred deletions requiring user attention.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import stat
import sys
import threading
import time
from typing import Iterator
from xml.sax.saxutils import escape as xml_escape

from codesync import (
    auth,
    config as cfg_mod,
    flush_request,
    followups,
    git_ops,
    git_transport,
    ignore_rules,
    output,
    paths,
    proc,
    publish,
    reserved_names,
    root_files,
    shadow_wip,
    sync as sync_mod,
)


MAX_LOG_BYTES = 5 * 1024 * 1024
NOTIFICATION_COOLDOWN_SEC = 4 * 3600
FULL_SYNC_BACKSTOP_SEC = 3600
WAKE_JUMP_THRESHOLD_SEC = 45.0
DAEMON_YIELDED_RC = 75
_YIELD_STALE_SEC = 360.0

_ABORTABLE_BG_SYNC = False

WINDOWS_TASK_NAME = "CodesyncDaemon"
WINDOWS_LOCK_TASK_NAME = "CodesyncLockFlush"
WINDOWS_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
WINDOWS_RUN_VALUE_NAME = "CodesyncDaemon"
MACOS_LABEL = "com.tinyvane.codesync"
LINUX_UNIT_NAME = "codesync.service"

_SCAN_SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "target",
    "dist",
    "build",
    ".next",
    ".nuxt",
})

_NOTIFY_KINDS: frozenset[str] = frozenset({
    "wip-conflict",
    "oversize-file",
    "oversized-wip",
    "root-file-oversize",
    "diverged",
    "clone-conflict",
    "reserved-name",
    "root-file-conflict",
    "daemon-deferred-delete",
})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log_daemon(message: str) -> None:
    """Append a timestamped line to `daemon.log` with 5 MiB rotation."""
    log_path = paths.daemon_log_file()
    try:
        paths.ensure_config_dir()
        try:
            if log_path.exists() and log_path.stat().st_size >= MAX_LOG_BYTES:
                rotated = log_path.with_name(log_path.name + ".1")
                os.replace(log_path, rotated)
        except OSError:
            pass
        line = f"[{_local_stamp()}] {message}\n"
        with log_path.open("a", encoding="utf-8", errors="replace") as handle:
            handle.write(line)
    except OSError:
        pass


def load_daemon_state() -> dict:
    state_path = paths.daemon_state_file()
    if not state_path.exists():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_daemon_state(state_data: dict) -> None:
    state_path = paths.daemon_state_file()
    try:
        paths.ensure_config_dir()
        tmp = state_path.with_name(f".{state_path.name}.{os.getpid()}.{time.time_ns()}.tmp")
        payload = json.dumps(state_data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, state_path)
    except OSError:
        pass


def _try_lock_file_nonblocking(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    else:
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False


def _unlock_file(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    else:
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


class DaemonSingleInstanceLock:
    """OS-level non-blocking exclusive lock preventing duplicate daemons."""

    def __init__(self, lock_path: Path | None = None) -> None:
        self.lock_path = lock_path or paths.daemon_lock_file()
        self._handle = None

    def acquire(self) -> bool:
        paths.ensure_config_dir()
        handle = self.lock_path.open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0\n")
                handle.flush()
            if not _try_lock_file_nonblocking(handle.fileno()):
                handle.close()
                return False
            self._handle = handle
            return True
        except OSError:
            handle.close()
            return False

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            _unlock_file(self._handle.fileno())
        finally:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def is_daemon_running(lock_path: Path | None = None) -> tuple[bool, int | None]:
    """Probe whether a live process currently holds `daemon.lock`."""
    target = lock_path or paths.daemon_lock_file()
    state_data = load_daemon_state()
    pid = state_data.get("pid") if isinstance(state_data.get("pid"), int) else None
    if not target.exists():
        return False, None
    probe = DaemonSingleInstanceLock(target)
    if probe.acquire():
        probe.release()
        return False, None
    return True, pid


@contextmanager
def daemon_sync_mutex(timeout_sec: float = 120.0) -> Iterator[bool]:
    """Coordinate `daemon run` and `daemon flush` so sync cycles never collide."""
    paths.ensure_config_dir()
    mutex_path = paths.config_dir() / "daemon-sync.lock"
    handle = mutex_path.open("a+b")
    acquired = False
    deadline = time.monotonic() + max(0.0, timeout_sec)
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0\n")
            handle.flush()
        while True:
            if _try_lock_file_nonblocking(handle.fileno()):
                acquired = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.2)
        yield acquired
    finally:
        if acquired:
            _unlock_file(handle.fileno())
        try:
            handle.close()
        except OSError:
            pass


class BackgroundGate:
    """One OS lock, shared only by worker threads inside this daemon.

    All foreground processes still take the exclusive daemon-sync lock.
    The private checkpoint worker uses the same per-worktree lock as full
    reconciliation, so unrelated repositories need not wait for a full pass.
    """
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._users = 0
        self._lease = None

    @contextmanager
    def enter(self, timeout: float = 120.0) -> Iterator[bool]:
        with self._guard:
            if not self._users:
                lease = daemon_sync_mutex(timeout_sec=timeout)
                acquired = lease.__enter__()
                if acquired:
                    self._lease = lease
                else:
                    lease.__exit__(None, None, None)
            else:
                acquired = True
            if acquired:
                self._users += 1
        try:
            yield acquired
        finally:
            if acquired:
                with self._guard:
                    self._users -= 1
                    if not self._users:
                        self._lease.__exit__(None, None, None)
                        self._lease = None


_background = BackgroundGate()


def is_sync_mutex_locked() -> bool:
    """Non-blocking probe returning True when `daemon-sync.lock` is currently held."""
    mutex_path = paths.config_dir() / "daemon-sync.lock"
    if not mutex_path.exists():
        return False
    try:
        handle = mutex_path.open("a+b")
    except OSError:
        return False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            return False
        if _try_lock_file_nonblocking(handle.fileno()):
            _unlock_file(handle.fileno())
            return False
        return True
    except OSError:
        return False
    finally:
        try:
            handle.close()
        except OSError:
            pass


def _daemon_yield_file() -> Path:
    return paths.config_dir() / "daemon.yield"


def _foreground_done_file() -> Path:
    return paths.config_dir() / "foreground-sync.json"


def request_daemon_yield() -> None:
    """Signal a running background daemon sync cycle to yield `daemon-sync.lock`."""
    try:
        paths.ensure_config_dir()
        payload = json.dumps({"pid": os.getpid(), "created_at": time.time()}) + "\n"
        _daemon_yield_file().write_text(payload, encoding="utf-8")
    except OSError:
        pass


def clear_daemon_yield() -> None:
    try:
        _daemon_yield_file().unlink()
    except OSError:
        pass


def _has_fresh_yield_request() -> bool:
    yf = _daemon_yield_file()
    if not yf.exists():
        return False
    try:
        raw = json.loads(yf.read_text(encoding="utf-8", errors="replace"))
        created_at = float(raw.get("created_at", 0.0))
        if created_at > 0 and (time.time() - created_at) > _YIELD_STALE_SEC:
            clear_daemon_yield()
            return False
        return True
    except (OSError, ValueError, TypeError):
        try:
            if (time.time() - yf.stat().st_mtime) > _YIELD_STALE_SEC:
                clear_daemon_yield()
                return False
        except OSError:
            return False
        return True


@contextmanager
def _abortable_background_sync() -> Iterator[None]:
    global _ABORTABLE_BG_SYNC
    prev = _ABORTABLE_BG_SYNC
    _ABORTABLE_BG_SYNC = True
    try:
        yield
    finally:
        _ABORTABLE_BG_SYNC = prev


def should_abort_background_sync() -> bool:
    """True at inter-repo boundaries when background sync should yield to user/stop."""
    if not _ABORTABLE_BG_SYNC:
        return False
    return _daemon_stop_file().exists() or _has_fresh_yield_request()


def notify_foreground_sync_completed() -> None:
    """Record foreground full-sync completion so the daemon refreshes baselines without re-syncing."""
    if not paths.config_dir().exists():
        return
    try:
        payload = json.dumps({"completed_at": _utc_now_iso(), "wall": time.time()}) + "\n"
        _foreground_done_file().write_text(payload, encoding="utf-8")
    except OSError:
        pass


def _read_foreground_sync_wall() -> float:
    target = _foreground_done_file()
    if not target.exists():
        return 0.0
    try:
        data = json.loads(target.read_text(encoding="utf-8", errors="replace"))
        return float(data.get("wall", 0.0))
    except (OSError, ValueError, TypeError):
        return 0.0


@contextmanager
def acquire_foreground_sync_lock(timeout_sec: float = 300.0) -> Iterator[bool]:
    """Acquire `daemon-sync.lock` for an interactive CLI command with visible preemption."""
    paths.ensure_config_dir()
    mutex_path = paths.config_dir() / "daemon-sync.lock"
    handle = mutex_path.open("a+b")
    acquired = False
    notified_wait = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0\n")
            handle.flush()

        if _try_lock_file_nonblocking(handle.fileno()):
            acquired = True
            yield True
            return

        state_data = load_daemon_state()
        _, running_pid = is_daemon_running()
        pid = running_pid or (state_data.get("pid") if isinstance(state_data.get("pid"), int) else None)
        pid_note = f" (PID {pid})" if pid else ""
        active_desc = str(
            state_data.get("active_sync")
            or state_data.get("last_detail")
            or "后台同步"
        )
        output.info(
            output.hilite(
                f"  ⏳ 后台守护进程{pid_note} 正在执行「{active_desc}」，正在通知后台让出同步锁并接管（Ctrl+C 可取消）...",
                "yellow",
            )
        )
        notified_wait = True
        request_daemon_yield()
        started = time.monotonic()
        deadline = started + max(0.5, timeout_sec)
        next_report = started + 10.0

        while True:
            if _try_lock_file_nonblocking(handle.fileno()):
                acquired = True
                clear_daemon_yield()
                output.good("  ✓ 已接管同步锁，开始执行前台操作。")
                break
            now = time.monotonic()
            if now >= deadline:
                clear_daemon_yield()
                output.err(
                    f"等待后台守护进程释放同步锁超时（>{int(timeout_sec)}s），为避免并发冲突已中止。"
                )
                output.detail(f"  可查看后台日志定位当前仓库操作: {paths.daemon_log_file()}")
                break
            if now >= next_report:
                elapsed = int(now - started)
                output.detail(
                    f"    仍在等待后台当前单仓 Git 操作安全收尾（已等待 {elapsed}s；日志: {paths.daemon_log_file()}）..."
                )
                next_report = now + 10.0
            time.sleep(0.2)

        yield acquired
    except KeyboardInterrupt:
        if notified_wait:
            clear_daemon_yield()
        raise
    finally:
        if notified_wait and not acquired:
            clear_daemon_yield()
        if acquired:
            _unlock_file(handle.fileno())
        try:
            handle.close()
        except OSError:
            pass


# ---------- Fast local filesystem signature scanners ----------

def _stat_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def scan_repo_signature(
    repo: Path, *, skip_rel_dirs: set[str] | None = None,
) -> tuple[int, int, int, int, int]:
    """Return `(max_mtime_ns, file_count, dir_count, head_mtime_ns, index_mtime_ns)`.

    Pure filesystem scan — zero `git` subprocesses. Skips heavy dependency/build
    folders and never follows symlinks or NTFS junctions.
    """
    skip_rel = skip_rel_dirs or set()
    max_mtime = 0
    file_count = 0
    dir_count = 0
    pending: list[tuple[Path, str]] = [(repo, "")]
    while pending:
        current, prefix = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name in _SCAN_SKIP_DIRS:
                        continue
                    rel = f"{prefix}/{entry.name}" if prefix else entry.name
                    if rel in skip_rel:
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if reserved_names._is_link_or_reparse(st):
                        file_count += 1
                        if st.st_mtime_ns > max_mtime:
                            max_mtime = st.st_mtime_ns
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        dir_count += 1
                        if st.st_mtime_ns > max_mtime:
                            max_mtime = st.st_mtime_ns
                        pending.append((current / entry.name, rel))
                    elif stat.S_ISREG(st.st_mode):
                        file_count += 1
                        if st.st_mtime_ns > max_mtime:
                            max_mtime = st.st_mtime_ns
        except OSError:
            continue

    git_dir = shadow_wip._resolve_git_dir(repo) or (repo / ".git")
    head_mtime = _stat_mtime_ns(git_dir / "HEAD")
    index_mtime = _stat_mtime_ns(git_dir / "index")
    return (max_mtime, file_count, dir_count, head_mtime, index_mtime)


def _verify_repo_markers(roots: list[Path]) -> None:
    """Reject an unreadable checkout before discovery can mistake it for an orphan.

    On some Python versions Path.exists() reports False on access denial.
    stat distinguishes a genuinely absent marker from an inconclusive probe.
    """
    for root in roots:
        with os.scandir(root) as entries:
            for entry in entries:
                if entry.name == ".codesync-trash" or not entry.is_dir(follow_symlinks=False):
                    continue
                try:
                    (Path(entry.path) / ".git").stat(follow_symlinks=False)
                except (FileNotFoundError, NotADirectoryError):
                    continue


def scan_root_signature(code_roots: list[Path], skip_publish: set[str]) -> tuple:
    """Capture top-level loose files and non-repo/orphan directories in `code_roots`."""
    skip_folded = {s.casefold() for s in skip_publish}
    items: list[tuple[str, str, bool, int, int]] = []
    for root in code_roots:
        if not root.exists() or not root.is_dir():
            continue
        root_ignore = ignore_rules.read_root_ignore(root)
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    name = entry.name
                    if name == ".codesync-trash":
                        continue
                    if name != ignore_rules.CODESYNC_IGNORE_FILENAME and name.startswith("."):
                        continue
                    if name != ignore_rules.CODESYNC_IGNORE_FILENAME and (
                        name.casefold() in skip_folded or root_ignore.matches(name)
                    ):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if reserved_names._is_link_or_reparse(st):
                        continue
                    is_dir = stat.S_ISDIR(st.st_mode)
                    if is_dir:
                        if name in publish.NEVER_PUBLISH_NAMES:
                            continue
                        has_git = (Path(entry.path) / ".git").exists()
                        items.append((str(root), name, True, 1 if has_git else 0, st.st_mtime_ns if not has_git else 0))
                    elif stat.S_ISREG(st.st_mode):
                        items.append((str(root), name, False, st.st_size, st.st_mtime_ns))
        except OSError:
            continue
    return tuple(sorted(items))


def _repo_has_active_lock(repo: Path) -> bool:
    git_dir = shadow_wip._resolve_git_dir(repo) or (repo / ".git")
    if (git_dir / "index.lock").exists():
        return True
    return git_ops.in_progress_operation(repo) is not None


# ---------- Desktop notifications ----------

_WIN_TOAST_PS = (
    "$ErrorActionPreference = 'Stop'; "
    "$title = $env:CODESYNC_NOTIFY_TITLE; "
    "$body = $env:CODESYNC_NOTIFY_BODY; "
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
    "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; "
    "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
    "$xml.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text></text><text></text></binding></visual></toast>'); "
    "$nodes = $xml.GetElementsByTagName('text'); "
    "$nodes.Item(0).AppendChild($xml.CreateTextNode($title)) > $null; "
    "$nodes.Item(1).AppendChild($xml.CreateTextNode($body)) > $null; "
    "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
    "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'"
    ").Show($toast)"
)


def _find_windows_powershell() -> str:
    if os.name == "nt":
        found = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
        if found:
            return found
    return "powershell.exe"


def send_desktop_notification(title: str, message: str) -> bool:
    """Best-effort native desktop notification via `proc.run` (never raises)."""
    clean_title = (title or "codesync").strip()[:100]
    clean_body = (message or "").strip()[:240]
    try:
        if sys.platform == "win32":
            ps = _find_windows_powershell()
            env = {
                **os.environ,
                "CODESYNC_NOTIFY_TITLE": clean_title,
                "CODESYNC_NOTIFY_BODY": clean_body,
            }
            res = proc.run(
                [ps, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _WIN_TOAST_PS],
                timeout=proc.T_QUICK,
                env=env,
            )
            return res.returncode == 0
        if sys.platform == "darwin":
            res = proc.run(
                [
                    "osascript",
                    "-e", "on run argv",
                    "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                    "-e", "end run",
                    "--", clean_title, clean_body,
                ],
                timeout=proc.T_QUICK,
            )
            return res.returncode == 0
        if sys.platform.startswith("linux"):
            notify_bin = shutil.which("notify-send")
            if not notify_bin:
                return False
            res = proc.run(
                [notify_bin, "--app-name=codesync", "--", clean_title, clean_body],
                timeout=proc.T_QUICK,
            )
            return res.returncode == 0
    except Exception:
        return False
    return False


# ---------- Screen lock / unlock detection ----------

ROOT_PROBE_TIMEOUT_SEC = 20.0


def _start_root_access_probe(roots) -> threading.Event:
    """List each code root in a worker thread; the event is set once all return.

    `opendir` on a root can block indefinitely instead of failing: macOS holds
    it while a TCC consent dialog ("Python wants to access a removable volume")
    waits for a click, and a dead network mount behaves the same. Probing off
    the main loop keeps the daemon responsive and lets it report the reason.
    """
    done = threading.Event()

    def _work() -> None:
        for root in roots:
            try:
                with os.scandir(root) as it:
                    next(it, None)
            except OSError:
                pass
        done.set()

    threading.Thread(target=_work, name="codesync-root-probe", daemon=True).start()
    return done


def _root_blocked_reason(roots) -> str:
    shown = ", ".join(str(r) for r in roots) or "-"
    if sys.platform == "darwin":
        return (
            f"代码目录无响应 ({shown})：macOS 可能正在等待隐私授权。请在这台 Mac 上点击"
            "“允许 Python 访问可移除宗卷上的文件”弹窗，或在 系统设置→隐私与安全性→完全磁盘访问权限 "
            "中加入 Python；授权后守护进程会自动继续"
        )
    return f"代码目录无响应 ({shown})：挂载点或网络盘可能已失联，恢复后守护进程会自动继续"


def _probe_screen_locked() -> bool | None:
    """Best-effort screen-lock state probe on macOS and Linux (`None` if unknown)."""
    try:
        if sys.platform == "darwin":
            ioreg_bin = "/usr/sbin/ioreg" if Path("/usr/sbin/ioreg").exists() else shutil.which("ioreg")
            if not ioreg_bin:
                return None
            res = proc.run([ioreg_bin, "-n", "Root", "-d1", "-a"], timeout=proc.T_QUICK)
            if res.returncode != 0 or not res.stdout:
                return None
            marker = "<key>CGSSessionScreenIsLocked</key>"
            idx = res.stdout.find(marker)
            if idx == -1:
                return False
            tail = res.stdout[idx + len(marker):idx + len(marker) + 120]
            return "<true/>" in tail
        if sys.platform.startswith("linux"):
            loginctl = shutil.which("loginctl")
            if not loginctl:
                return None
            sess = os.environ.get("XDG_SESSION_ID", "").strip() or "auto"
            res = proc.run(
                [loginctl, "show-session", sess, "-p", "LockedHint", "--value"],
                timeout=proc.T_QUICK,
            )
            if res.returncode != 0:
                return None
            val = (res.stdout or "").strip().lower()
            if val in {"yes", "true", "1"}:
                return True
            if val in {"no", "false", "0"}:
                return False
    except Exception:
        return None
    return None


class _WindowsSessionWatcher:
    """Zero-CPU Win32 `WM_WTSSESSION_CHANGE` listener for instant `Win+L` lock/unlock."""

    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    WM_WTSSESSION_CHANGE = 0x02B1
    WTS_SESSION_LOCK = 0x7
    WTS_SESSION_UNLOCK = 0x8

    def __init__(self) -> None:
        self.locked_event = threading.Event()
        self.unlocked_event = threading.Event()
        self.wakeup_event = threading.Event()
        self._ready = threading.Event()
        self._hwnd = None
        self._thread: threading.Thread | None = None
        self._user32 = None
        self.on_power = None
        self.active = False
        self.power_active = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(
            target=self._run_message_loop, name="codesync-win-session", daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self.active

    def stop(self) -> None:
        hwnd = self._hwnd
        user32 = self._user32
        if hwnd and user32 is not None:
            try:
                user32.PostMessageW(hwnd, self.WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def power(self, sleeping: bool) -> None:
        if self.on_power:
            self.on_power(sleeping)
        (self.locked_event if sleeping else self.unlocked_event).set()
        self.wakeup_event.set()

    def _run_message_loop(self) -> None:
        try:
            import ctypes
            import ctypes.wintypes as wt

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
            self._user32 = user32
            kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wt.HMODULE
            user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            user32.DestroyWindow.argtypes = [wt.HWND]

            wndproc_t = ctypes.WINFUNCTYPE(
                ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
            )

            class WNDCLASSEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wt.UINT),
                    ("style", wt.UINT),
                    ("lpfnWndProc", wndproc_t),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wt.HINSTANCE),
                    ("hIcon", wt.HICON),
                    ("hCursor", wt.HANDLE),
                    ("hbrBackground", wt.HBRUSH),
                    ("lpszMenuName", wt.LPCWSTR),
                    ("lpszClassName", wt.LPCWSTR),
                    ("hIconSm", wt.HICON),
                ]

            user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            user32.DefWindowProcW.restype = ctypes.c_ssize_t
            user32.CreateWindowExW.argtypes = [
                wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
            ]
            user32.CreateWindowExW.restype = wt.HWND
            wtsapi32.WTSRegisterSessionNotification.argtypes = [wt.HWND, wt.DWORD]
            wtsapi32.WTSRegisterSessionNotification.restype = wt.BOOL
            wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wt.HWND]
            wtsapi32.WTSUnRegisterSessionNotification.restype = wt.BOOL

            @wndproc_t
            def _wnd_proc(hwnd, msg, wparam, lparam):
                if msg == 0x0218:  # WM_POWERBROADCAST
                    if wparam in (4, 7, 18):
                        self.power(int(wparam) == 4)
                    return 1
                if msg == self.WM_WTSSESSION_CHANGE:
                    code = int(wparam)
                    if code == self.WTS_SESSION_LOCK:
                        self.power(True)
                    elif code == self.WTS_SESSION_UNLOCK:
                        self.power(False)
                    return 0
                if msg == self.WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == self.WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            hinst = kernel32.GetModuleHandleW(None)
            cls_name = f"CodesyncSessionWatcher_{os.getpid()}_{time.time_ns()}"
            cls = WNDCLASSEXW()
            cls.cbSize = ctypes.sizeof(WNDCLASSEXW)
            cls.lpfnWndProc = _wnd_proc
            cls.hInstance = hinst
            cls.lpszClassName = cls_name
            user32.RegisterClassExW(ctypes.byref(cls))

            hwnd_message = wt.HWND(-3 & ((1 << (ctypes.sizeof(wt.HWND) * 8)) - 1))
            hwnd = user32.CreateWindowExW(
                0, cls.lpszClassName, "codesync-session", 0,
                0, 0, 0, 0, hwnd_message, None, hinst, None,
            )
            if not hwnd:
                self._ready.set()
                return
            self._hwnd = hwnd
            self.active = bool(wtsapi32.WTSRegisterSessionNotification(hwnd, 0))
            subscribe = getattr(user32, "RegisterSuspendResumeNotification", None)
            registration = None
            if subscribe:
                subscribe.argtypes = [wt.HANDLE, wt.DWORD]
                subscribe.restype = wt.HANDLE
                registration = subscribe(hwnd, 0)  # DEVICE_NOTIFY_WINDOW_HANDLE
            self.power_active = bool(registration)
            self._ready.set()
            if not self.active and not self.power_active:
                user32.DestroyWindow(hwnd)
                return
            msg = wt.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if registration:
                user32.UnregisterSuspendResumeNotification.argtypes = [wt.HANDLE]
                user32.UnregisterSuspendResumeNotification(registration)
            if self.active:
                wtsapi32.WTSUnRegisterSessionNotification(hwnd)
        except Exception:
            self._ready.set()
        finally:
            self.active = self.power_active = False
            self._hwnd = None


# ---------- Remote delta probe ----------

def probe_remote_inventory(owner: str) -> dict[str, tuple[str, bool]] | None:
    """Fetch lightweight `{name: (pushedAt, isArchived)}` map from GitHub."""
    if not owner or not auth.gh_available():
        return None
    res = proc.run(
        [
            "gh", "repo", "list", owner,
            "--limit", "1000",
            "--json", "name,pushedAt,isArchived",
        ],
        timeout=proc.T_NET,
    )
    if res.returncode != 0:
        return None
    try:
        rows = json.loads(res.stdout or "[]")
    except json.JSONDecodeError:
        return None
    if not isinstance(rows, list):
        return None
    inventory: dict[str, tuple[str, bool]] = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("name"), str):
            inventory[row["name"]] = (
                str(row.get("pushedAt") or ""),
                bool(row.get("isArchived", False)),
            )
    return inventory


# ---------- Daemon engine ----------

class DaemonEngine:
    """Stateful hybrid local-debounce + remote-poll coordinator."""

    def __init__(self) -> None:
        self.initialized = False
        self.initial_sync_completed = False
        self.needs_rebaseline_after_yield = False
        self.seen_fg_wall: float = _read_foreground_sync_wall()
        self.active_sync: str | None = None
        self.active_since: str | None = None
        self.repo_baselines: dict[str, tuple[int, int, int, int, int]] = {}
        self.repo_paths: dict[str, Path] = {}
        self.repo_last_change: dict[str, float] = {}
        self.root_baseline: tuple | None = None
        self.root_last_change: float | None = None
        self.remote_cache: dict[str, tuple[str, bool]] | None = None
        self.last_remote_check_mono: float = 0.0
        self.last_incoming_check: float = 0.0
        self.last_full_sync_mono: float = 0.0
        self.last_step_end_wall: float | None = None
        self.prev_screen_locked: bool | None = None
        self.roots_unavailable_reason: str | None = None
        self.root_probe_done: threading.Event | None = None
        self.synced_count: int = 0
        self.started_at: str = _utc_now_iso()
        self.last_local_scan_at: str | None = None
        self.last_full_sync_at: str | None = None
        self.last_result: str = "idle"
        self.last_detail: str = "等待变更"
        self.notified_at: dict[tuple[str, str], float] = {}
        self.manual_flush: flush_request.Inbox | None = None

    def _discover_repos(self, cfg: cfg_mod.Config) -> tuple[list[Path], dict[Path, set[str]]]:
        roots = cfg.code_roots_expanded
        from codesync import workarea
        top_repos = git_ops.find_repos(roots)
        recurse = (cfg.submodules is None) or cfg.submodules.recurse
        sub_skip = tuple(cfg.submodules.skip) if cfg.submodules else ()
        exclude_map: dict[Path, set[str]] = {}
        all_repos = list(top_repos) + workarea.discover(cfg)
        if recurse and top_repos:
            owners = git_ops.my_owners(cfg, top_repos)
            nested = git_ops.find_nested_repos(top_repos, owners, skip=sub_skip)
            embedded = [n for n in nested if not n.is_submodule]
            for e in embedded:
                exclude_map.setdefault(e.outer, set()).add(e.rel)
            all_repos.extend(e.path for e in embedded if e.pushable)
        return all_repos, exclude_map

    def _refresh_baselines(self, cfg: cfg_mod.Config) -> None:
        all_repos, exclude_map = self._discover_repos(cfg)
        pub_skip = set(cfg.publish.skip) if cfg.publish else set()
        new_baselines: dict[str, tuple[int, int, int, int, int]] = {}
        new_paths: dict[str, Path] = {}
        for repo in all_repos:
            if _daemon_stop_file().exists() or _has_fresh_yield_request():
                return
            key = shadow_wip.normalize_repo_key(repo)
            new_baselines[key] = scan_repo_signature(repo, skip_rel_dirs=exclude_map.get(repo))
            new_paths[key] = repo
        self.repo_baselines = new_baselines
        self.repo_paths = new_paths
        self.root_baseline = scan_root_signature(cfg.code_roots_expanded, pub_skip)

    def _notify_followups(self, items: list[followups.Followup], *, enabled: bool) -> None:
        if not enabled or not items:
            return
        now = time.monotonic()
        for item in items:
            if item.kind not in _NOTIFY_KINDS:
                continue
            key = (item.kind, item.title)
            prev = self.notified_at.get(key)
            if prev is not None and (now - prev) < NOTIFICATION_COOLDOWN_SEC:
                continue
            self.notified_at[key] = now
            first_line = (item.detail.splitlines() or ["请运行 codesync sync 查看详情"])[0]
            send_desktop_notification(f"codesync: {item.title}", first_line)

    def _persist_state(self) -> None:
        pending = sorted(
            self.repo_paths[k].name if k in self.repo_paths else Path(k).name
            for k in self.repo_last_change
        )
        save_daemon_state({
            "pid": os.getpid(),
            "started_at": self.started_at,
            "last_heartbeat_at": _utc_now_iso(),
            "last_local_scan_at": self.last_local_scan_at,
            "last_full_sync_at": self.last_full_sync_at,
            "last_result": self.last_result,
            "last_detail": self.last_detail,
            "active_sync": self.active_sync,
            "active_since": self.active_since,
            "synced_count": self.synced_count,
            "pending_repos": pending,
            "manual_flush": self.manual_flush.snapshot() if self.manual_flush else None,
        })

    def _run_full_cycle(
        self, cfg: cfg_mod.Config, reason: str, now_mono: float, *, abortable: bool = True,
    ) -> int:
        log_daemon(f"触发全量静默同步 ({reason})")
        self.active_sync = reason
        self.active_since = _utc_now_iso()
        self._persist_state()
        try:
            with _background.enter() as locked:
                if not locked:
                    log_daemon("已有同步任务在运行，跳过本轮全量同步")
                    return 0
                from codesync import continuity
                service = continuity.current(cfg)
                owner = cfg.auto_clone.owner if cfg.auto_clone else ""
                # Capture the cursor BEFORE the full sweep. A push made after
                # its checkout was visited must still trigger a targeted read.
                cursor = probe_remote_inventory(owner) if service and owner else None
                if abortable:
                    with _abortable_background_sync():
                        rc = sync_mod.run_sync(daemon_mode=True, interactive=False)
                        aborted = (rc == DAEMON_YIELDED_RC) or should_abort_background_sync()
                else:
                    rc = sync_mod.run_sync(daemon_mode=True, interactive=False)
                    aborted = False

                if aborted:
                    followups.clear()
                    self.needs_rebaseline_after_yield = True
                    self.last_result = "ok"
                    self.last_detail = "已让出同步锁给前台命令"
                    log_daemon("检测到前台同步或停止请求，已安全让出同步锁")
                    return DAEMON_YIELDED_RC

                self.initial_sync_completed = True
                drained = followups.last_printed()
                daemon_cfg = cfg.daemon or cfg_mod.DaemonConfig()
                self._notify_followups(drained, enabled=daemon_cfg.notifications)
                self.last_full_sync_mono = now_mono
                self.last_remote_check_mono = now_mono
                self.last_full_sync_at = _utc_now_iso()
                self.repo_last_change.clear()
                self.root_last_change = None
                self._refresh_baselines(cfg)
                if owner:
                    probed = cursor if service else probe_remote_inventory(owner)
                    if probed is not None:
                        self.remote_cache = probed
                self.synced_count += 1
                if rc == 0:
                    self.last_result = "warning" if drained else "ok"
                    self.last_detail = f"全量同步完成 ({reason})"
                    log_daemon(self.last_detail)
                else:
                    self.last_result = "error"
                    self.last_detail = f"全量同步返回码 {rc} ({reason})"
                    log_daemon(self.last_detail)
                return rc
        finally:
            self.active_sync = None
            self.active_since = None

    def _receive(self, cfg: cfg_mod.Config, repos: list[Path]) -> int:
        """A remote hint may only trigger receipt in already known workspaces."""
        from codesync import continuity, updater
        self.active_sync = f"核对 {len(repos)} 个工作区的远端草稿"
        self.active_since = _utc_now_iso()
        self._persist_state()
        try:
            with _background.enter() as held, _abortable_background_sync():
                if not held or should_abort_background_sync():
                    return DAEMON_YIELDED_RC
                if (continuity.current(cfg) is None or cfg_mod.load() != cfg or cfg_mod.code_root_problems(cfg)
                        or not updater.enforce_up_to_date(cfg.update)):
                    self.last_result = "waiting"
                    self.last_detail = "等待核实同步目录、配置及客户端版本"
                    return 1
                outcomes = shadow_wip.parallel_shadow_sync(
                    repos, set(repos), max_workers=min(4, (cfg.sync or cfg_mod.SyncConfig()).net_workers or 4),
                    exclude_map={p: continuity.exclusions(p, cfg) for p in repos},
                    link_config=cfg if cfg.daemon.linked_worktrees else None, do_push=False, receive_only=True,
                )
                if should_abort_background_sync() or any(o.yielded for o in outcomes):
                    return DAEMON_YIELDED_RC
                failed = sum(not r.ok or r.conflict for r in outcomes)
                self.last_result = "warning" if failed else "ok"
                self.last_detail = self.active_sync + (f"，{failed} 个待核对" if failed else "，已完成")
                self.synced_count += 1
                log_daemon(self.last_detail)
                return 1 if failed else 0
        finally:
            self.active_sync = None
            self.active_since = None

    def _run_settled_repos_cycle(
        self, cfg: cfg_mod.Config, settled_keys: list[str], now_mono: float,
    ) -> int:
        repos = [self.repo_paths[k] for k in settled_keys if k in self.repo_paths]
        if not repos:
            for k in settled_keys:
                self.repo_last_change.pop(k, None)
            return 0

        names = ", ".join(r.name for r in repos[:5])
        if len(repos) > 5:
            names += f" 等 {len(repos)} 个"
        log_daemon(f"本地防抖到期，同步仓库: {names}")
        self.active_sync = f"同步变更仓库 ({names})"
        self.active_since = _utc_now_iso()
        self._persist_state()

        try:
            with _background.enter() as locked:
                if not locked:
                    return 0
                from codesync.updater import enforce_up_to_date
                if not enforce_up_to_date(cfg.update):
                    self.last_result = "error"
                    self.last_detail = "codesync 版本过旧，后台同步暂停（请运行 codesync -U）"
                    log_daemon(self.last_detail)
                    return 1

                followups.clear()
                sync_cfg = cfg.sync or cfg_mod.SyncConfig()
                stall_enabled = sync_cfg.stall_bytes_per_sec > 0 and sync_cfg.stall_seconds > 0
                git_transport.configure_http_stall_detection(
                    bytes_per_sec=sync_cfg.stall_bytes_per_sec,
                    seconds=sync_cfg.stall_seconds,
                )
                transport = git_transport.configure_ssh_command(
                    multiplex_enabled=sync_cfg.ssh_multiplex,
                    known_hosts_enabled=sync_cfg.github_known_hosts,
                    stall_seconds=sync_cfg.stall_seconds if stall_enabled else 0,
                )
                net_workers = sync_cfg.net_workers or git_ops.default_net_workers(
                    multiplexed=transport.mux.enabled,
                )
                _, exclude_map = self._discover_repos(cfg)
                commit_cfg = cfg.commit or cfg_mod.CommitConfig()
                pull_cfg = cfg.pull or cfg_mod.PullConfig()
                skip_commit = set(commit_cfg.skip)

                aborted = False
                failed = False
                with _abortable_background_sync():
                    try:
                        if commit_cfg.enabled and commit_cfg.mode == "shadow":
                            outcomes = shadow_wip.parallel_shadow_sync(
                                repos,
                                set(repos),
                                max_workers=net_workers,
                                skip_names=commit_cfg.shadow_skip,
                                do_pull=True,
                                do_push=True,
                                rebase=pull_cfg.rebase,
                                exclude_map=exclude_map,
                            )
                            failed = any(not o.ok for o in outcomes)
                            aborted = any(o.yielded for o in outcomes) or should_abort_background_sync()
                        else:
                            if commit_cfg.enabled and not should_abort_background_sync():
                                git_ops.auto_commit_dirty(
                                    repos, skip_commit, max_workers=net_workers, exclude_map=exclude_map,
                                )
                            if not should_abort_background_sync():
                                git_ops.parallel_op(repos, "push", max_workers=net_workers)
                            aborted = should_abort_background_sync()
                    finally:
                        git_transport.close_github_master(transport.mux)

                if aborted:
                    followups.clear()
                    self.needs_rebaseline_after_yield = True
                    self.last_result = "ok"
                    self.last_detail = "已让出同步锁给前台命令"
                    log_daemon("检测到前台同步或停止请求，已安全让出同步锁")
                    return DAEMON_YIELDED_RC

                drained = followups.drain()
                daemon_cfg = cfg.daemon or cfg_mod.DaemonConfig()
                self._notify_followups(drained, enabled=daemon_cfg.notifications)
                if failed:
                    self.last_result = "error"
                    self.last_detail = "草稿同步未完成，保留本地改动，稍后重试"
                    log_daemon(self.last_detail)
                    for k in settled_keys:
                        self.repo_last_change[k] = now_mono
                    return 1
                for k in settled_keys:
                    self.repo_last_change.pop(k, None)
                self._refresh_baselines(cfg)
                self.synced_count += 1
                self.last_result = "warning" if drained else "ok"
                self.last_detail = f"已静默同步 {names}"
                log_daemon(self.last_detail)
                return 0
        finally:
            self.active_sync = None
            self.active_since = None

    def step(
        self,
        *,
        now_mono: float | None = None,
        now_wall: float | None = None,
        force_full: bool = False,
        session_locked: bool = False,
        session_unlocked: bool = False,
    ) -> int:
        """Execute one daemon tick; safe to call directly in tests."""
        mono = time.monotonic() if now_mono is None else now_mono
        wall = time.time() if now_wall is None else now_wall

        try:
            cfg = cfg_mod.load()
        except Exception as exc:
            self.last_result = "error"
            self.last_detail = f"读取配置失败: {exc}"
            log_daemon(self.last_detail)
            self._persist_state()
            return 2

        if self.root_probe_done is None or self.root_probe_done.is_set():
            self.root_probe_done = _start_root_access_probe(cfg.code_roots_expanded)
        if not self.root_probe_done.wait(ROOT_PROBE_TIMEOUT_SEC):
            reason = _root_blocked_reason(cfg.code_roots_expanded)
            if self.roots_unavailable_reason != reason:
                log_daemon(reason)
                send_desktop_notification("codesync: 代码目录无响应", reason)
                self.roots_unavailable_reason = reason
            self.last_result = "waiting"
            self.last_detail = reason
            self._persist_state()
            return 0

        root_problems = cfg_mod.code_root_problems(cfg)
        if root_problems:
            first = root_problems[0]
            loc = f"{first.expanded}: {first.reason}" if first.expanded else first.reason
            reason = f"等待代码目录就绪 ({loc})"
            if self.roots_unavailable_reason != reason:
                log_daemon(reason)
                self.roots_unavailable_reason = reason
            self.last_result = "waiting"
            self.last_detail = reason
            self._persist_state()
            return 0

        if self.roots_unavailable_reason is not None:
            log_daemon("检测到代码目录已挂载就绪，立即执行全量同步对齐")
            self.roots_unavailable_reason = None
            force_full = True

        daemon_cfg = cfg.daemon or cfg_mod.DaemonConfig()
        poll_sec = max(1, daemon_cfg.poll_seconds)
        debounce_sec = max(0, daemon_cfg.debounce_seconds)
        remote_sec = max(30, daemon_cfg.remote_interval_seconds)

        if not session_locked and not session_unlocked and sys.platform != "win32":
            probed_lock = _probe_screen_locked()
            if probed_lock is not None:
                if self.prev_screen_locked is False and probed_lock is True:
                    session_locked = True
                    from codesync import continuity
                    continuity.screen_locked()
                elif self.prev_screen_locked is True and probed_lock is False:
                    session_unlocked = True
                self.prev_screen_locked = probed_lock

        wake_detected = bool(session_unlocked)
        if session_unlocked:
            log_daemon("检测到屏幕解锁，立即检查 GitHub 远端更新")
        elif self.last_step_end_wall is not None:
            wall_delta = wall - self.last_step_end_wall
            if wall_delta > (poll_sec + WAKE_JUMP_THRESHOLD_SEC):
                wake_detected = True
                log_daemon(f"检测到系统休眠唤醒（时钟跳跃 {wall_delta:.0f}s），准备检查远端更新")
        self.last_local_scan_at = _utc_now_iso()

        try:
            _verify_repo_markers(cfg.code_roots_expanded)
            if session_locked:
                self.initialized = True
                log_daemon("检测到屏幕锁定，跳过防抖立即快推本地草稿")
                rc = flush_daemon(quiet=True)
                self.repo_last_change.clear()
                self.root_last_change = None
                self._refresh_baselines(cfg)
                self.synced_count += 1
                self.last_result = "ok" if rc == 0 else "error"
                self.last_detail = "锁屏自动快推完成" if rc == 0 else f"锁屏快推返回码 {rc}"
                self._persist_state()
                return rc

            return self._step_inner(
                cfg=cfg,
                mono=mono,
                debounce_sec=debounce_sec,
                remote_sec=remote_sec,
                wake_detected=wake_detected,
                force_full=force_full,
            )
        except OSError as exc:
            # Abort this pass. Do not prune baselines, infer a deletion, or
            # acknowledge pending drafts from an incomplete directory scan.
            # Recovery goes through the ordinary mutex and full alignment.
            self.initialized = self.initial_sync_completed = False
            self.needs_rebaseline_after_yield = False
            detail = f"文件系统访问未完成，稍后重试 ({type(exc).__name__})"
            if self.last_detail != detail:
                log_daemon(detail)
            self.last_result = "error"
            self.last_detail = detail
            self._persist_state()
            return 2
        finally:
            self.last_step_end_wall = time.time() if now_wall is None else wall

    def _step_inner(
        self,
        *,
        cfg: cfg_mod.Config,
        mono: float,
        debounce_sec: int,
        remote_sec: int,
        wake_detected: bool,
        force_full: bool,
    ) -> int:
        if not force_full and (
            _daemon_stop_file().exists()
            or _has_fresh_yield_request()
            or is_sync_mutex_locked()
        ):
            self._persist_state()
            return 0

        from codesync import continuity
        service = continuity.current(cfg)
        fg_wall = _read_foreground_sync_wall()
        if not force_full and fg_wall > self.seen_fg_wall:
            self.seen_fg_wall = fg_wall
            self.initialized = True
            self.initial_sync_completed = True
            self.needs_rebaseline_after_yield = False
            self.repo_last_change.clear()
            self.root_last_change = None
            self._refresh_baselines(cfg)
            # A separate foreground process cannot refresh the daemon's
            # per-project receipts. Preserve its regular verification cadence.
            if not service:
                self.last_full_sync_mono = mono
                self.last_remote_check_mono = mono
                self.last_full_sync_at = _utc_now_iso()
            self.last_result = "ok"
            self.last_detail = "前台同步已完成，已对齐本地基线"
            log_daemon(self.last_detail)
            self._persist_state()
            return 0

        if self.needs_rebaseline_after_yield:
            self.needs_rebaseline_after_yield = False
            if not self.initial_sync_completed:
                self.initialized = False
            else:
                self._refresh_baselines(cfg)

        if force_full or not self.initialized:
            self.initialized = True
            rc = self._run_full_cycle(
                cfg,
                "手动单次同步" if force_full else "守护进程启动首轮对齐",
                mono,
                abortable=(not force_full),
            )
            self._persist_state()
            return 0 if rc == DAEMON_YIELDED_RC else rc

        # 1. Local signature scan
        all_repos, exclude_map = self._discover_repos(cfg)
        pub_skip = set(cfg.publish.skip) if cfg.publish else set()
        current_keys: set[str] = set()
        for repo in all_repos:
            if _daemon_stop_file().exists() or _has_fresh_yield_request():
                self._persist_state()
                return 0
            key = shadow_wip.normalize_repo_key(repo)
            current_keys.add(key)
            self.repo_paths[key] = repo
            sig = scan_repo_signature(repo, skip_rel_dirs=exclude_map.get(repo))
            prev_sig = self.repo_baselines.get(key)
            if prev_sig is None or sig != prev_sig:
                self.repo_baselines[key] = sig
                self.repo_last_change[key] = mono
                if service:
                    service.poll_change(repo)

        # Prune vanished repos (triggers root signature change as well)
        vanished = set(self.repo_baselines) - current_keys
        for key in vanished:
            self.repo_baselines.pop(key, None)
            self.repo_paths.pop(key, None)
            self.repo_last_change.pop(key, None)

        root_sig = scan_root_signature(cfg.code_roots_expanded, pub_skip)
        if self.root_baseline is None or root_sig != self.root_baseline or vanished:
            self.root_baseline = root_sig
            self.root_last_change = mono

        # 2. Root-level changes (new folder, Explorer rename, root loose file)
        root_debounce = min(debounce_sec, 30)
        if self.root_last_change is not None and (mono - self.root_last_change) >= root_debounce:
            rc = self._run_full_cycle(cfg, "根目录结构或散落文件变更", mono)
            self._persist_state()
            return rc

        # 3. Settled per-repo worktree changes
        settled: list[str] = []
        for key, chg_mono in list(self.repo_last_change.items()):
            if (mono - chg_mono) < debounce_sec:
                continue
            repo_path = self.repo_paths.get(key)
            if repo_path is None:
                self.repo_last_change.pop(key, None)
                continue
            if _repo_has_active_lock(repo_path):
                log_daemon(f"仓库 {repo_path.name} 存在活跃 Git 锁或未完成合并，延后同步")
                continue
            settled.append(key)

        if settled:
            rc = self._run_settled_repos_cycle(cfg, settled, mono)
            self._persist_state()
            return rc

        # 4. Check already mapped projects between regular discovery polls.
        # Never infer a deletion, new directory or ownership from a timestamp.
        regular = wake_detected or (mono - self.last_remote_check_mono) >= remote_sec
        quick = (service and self.remote_cache and
                 mono - max(self.last_remote_check_mono, self.last_incoming_check) >= 45)
        if regular or quick:
            self.last_incoming_check = mono
            if regular:
                self.last_remote_check_mono = mono
            owner = cfg.auto_clone.owner if cfg.auto_clone else ""
            backstop = regular and (mono - self.last_full_sync_mono) >= FULL_SYNC_BACKSTOP_SEC
            if owner:
                probed = probe_remote_inventory(owner)
                if probed is not None and probed != self.remote_cache:
                    selected = (service.incoming(owner, self.remote_cache, probed)
                                if service and not backstop and not wake_detected else None)
                    if selected:
                        rc = self._receive(cfg, selected)
                        if rc == 0:
                            self.remote_cache = probed
                        self._persist_state()
                        return 0 if rc == DAEMON_YIELDED_RC else rc
                    if regular:
                        self.remote_cache = probed
                        rc = self._run_full_cycle(
                            cfg, "休眠唤醒远端变更" if wake_detected else "检测到 GitHub 远端变更", mono,
                        )
                        self._persist_state()
                        return rc
                if wake_detected:
                    rc = self._run_full_cycle(cfg, "休眠唤醒全量校准", mono)
                    self._persist_state()
                    return rc
            if backstop:
                rc = self._run_full_cycle(cfg, "定时全量兜底校准", mono)
                self._persist_state()
                return rc

        self._persist_state()
        return 0


# ---------- CLI entrypoints ----------

def run_daemon(*, once: bool = False) -> int:
    """Run the background sync daemon (`--once` runs one cycle and exits)."""
    git_transport.configure_github_ssh_over_443()
    git_transport.configure_http_stall_detection()

    if once:
        engine = DaemonEngine()
        return engine.step(force_full=True)

    if not once:
        # All platforms: the daemon has no human attached (launchd/systemd/pythonw),
        # so interactive prompts such as `gh auth login` must fail fast instead.
        os.environ["CODESYNC_HEADLESS"] = "1"

    lock = DaemonSingleInstanceLock()
    if not lock.acquire():
        running, pid = is_daemon_running()
        pid_note = f" (PID {pid})" if pid else ""
        output.info(f"codesync 守护进程已在后台运行{pid_note}。")
        return 0

    stop_requested = False
    session_watcher = _WindowsSessionWatcher()

    def _request_stop(signum, frame) -> None:
        nonlocal stop_requested
        stop_requested = True
        session_watcher.wakeup_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _request_stop)
            except (OSError, ValueError):
                pass

    stop_file = _daemon_stop_file()
    try:
        stop_file.unlink()
    except OSError:
        pass
    clear_daemon_yield()

    engine = DaemonEngine()
    engine.manual_flush = flush_request.Inbox()
    engine.last_result = "starting"
    engine.last_detail = "守护进程已启动，正在初始化"
    engine._persist_state()

    from codesync import continuity

    service = continuity.Service(session_watcher)
    watcher_ok = session_watcher.start()
    watcher_note = "，已启用 Win+L 锁屏实时监听" if watcher_ok else ""
    log_daemon(f"codesync daemon 启动 (PID {os.getpid()}){watcher_note}")
    try:
        while not stop_requested:
            if stop_file.exists():
                try:
                    stop_file.unlink()
                except OSError:
                    pass
                break
            locked_now = session_watcher.locked_event.is_set()
            unlocked_now = session_watcher.unlocked_event.is_set()
            if locked_now:
                session_watcher.locked_event.clear()
            if unlocked_now:
                session_watcher.unlocked_event.clear()
            session_watcher.wakeup_event.clear()

            try:
                current_cfg = cfg_mod.load()
                if service.running and current_cfg != service.cfg:
                    service.stop()
                    service = continuity.Service(session_watcher)
                service.configure(current_cfg)
            except Exception as exc:
                log_daemon(f"连续草稿配置暂不可用 ({type(exc).__name__})")
            if engine.manual_flush.pending():
                engine.manual_flush.serve(
                    engine._persist_state, lambda: flush_daemon(quiet=True, managed_only=True),
                    busy=locked_now or stop_requested or stop_file.exists() or _has_fresh_yield_request(),
                )
            engine.step(session_locked=locked_now, session_unlocked=unlocked_now or service.take_rescan())
            try:
                cfg = cfg_mod.load()
                sleep_sec = max(1, (cfg.daemon.poll_seconds if cfg.daemon else 15))
            except Exception:
                sleep_sec = 15
            end_mono = time.monotonic() + sleep_sec
            while not stop_requested and time.monotonic() < end_mono:
                if stop_file.exists():
                    try:
                        stop_file.unlink()
                    except OSError:
                        pass
                    stop_requested = True
                    break
                if engine.manual_flush.pending() or session_watcher.wakeup_event.wait(
                    timeout=min(0.5, max(0.05, end_mono - time.monotonic())),
                ):
                    break
    finally:
        service.stop()
        session_watcher.stop()
        log_daemon("codesync daemon 正常退出")
        lock.release()
    return 0


def flush_daemon(*, quiet: bool = False, managed_only: bool = False) -> int:
    """Immediately upload local uncommitted drafts, new folders, and root files."""
    git_transport.configure_github_ssh_over_443()
    git_transport.configure_http_stall_detection()

    with daemon_sync_mutex(timeout_sec=1.0 if managed_only else 60.0) as locked:
        if not locked:
            if not quiet:
                output.warn("后台正在执行另一轮同步，本次 flush 已跳过。")
            return 1

        cfg = cfg_mod.load()
        if managed_only and (not cfg.commit or not cfg.commit.enabled or cfg.commit.mode != "shadow"):
            return 1
        if cfg_mod.code_root_problems(cfg):
            if not quiet:
                output.detail("代码目录暂未挂载，跳过本次 flush。")
            return 1 if managed_only else 0
        from codesync.updater import enforce_up_to_date
        if not enforce_up_to_date(cfg.update):
            return 1

        sync_cfg = cfg.sync or cfg_mod.SyncConfig()
        stall_enabled = sync_cfg.stall_bytes_per_sec > 0 and sync_cfg.stall_seconds > 0
        git_transport.configure_http_stall_detection(
            bytes_per_sec=sync_cfg.stall_bytes_per_sec,
            seconds=sync_cfg.stall_seconds,
        )
        transport = git_transport.configure_ssh_command(
            multiplex_enabled=sync_cfg.ssh_multiplex,
            known_hosts_enabled=sync_cfg.github_known_hosts,
            stall_seconds=sync_cfg.stall_seconds if stall_enabled else 0,
        )
        net_workers = sync_cfg.net_workers or git_ops.default_net_workers(
            multiplexed=transport.mux.enabled,
        )
        local_workers = sync_cfg.local_workers or git_ops.default_local_workers()
        roots = cfg.code_roots_expanded
        followups.clear()

        try:
            output.section("即时推送本地工作区 (daemon flush)")
            if not managed_only and cfg.publish is not None:
                publish.publish_orphans(cfg, quiet_confirm=True)

            if not managed_only and cfg.auto_clone and cfg.auto_clone.owner:
                root_files.sync_root_loose_files(
                    cfg, do_pull=True, do_push=True,
                )

            top_repos = git_ops.find_repos(roots)
            if managed_only and not top_repos:
                return 1
            recurse = (cfg.submodules is None) or cfg.submodules.recurse
            sub_skip = tuple(cfg.submodules.skip) if cfg.submodules else ()
            exclude_map: dict[Path, set[str]] = {}
            writable_repos = list(top_repos)
            if recurse and top_repos:
                owners = git_ops.my_owners(cfg, top_repos)
                nested = git_ops.find_nested_repos(top_repos, owners, skip=sub_skip)
                embedded = [n for n in nested if not n.is_submodule]
                for e in embedded:
                    exclude_map.setdefault(e.outer, set()).add(e.rel)
                writable_repos.extend(e.path for e in embedded if e.pushable)

            commit_cfg = cfg.commit or cfg_mod.CommitConfig()
            skip_commit = set(commit_cfg.skip)
            if commit_cfg.enabled and writable_repos and commit_cfg.mode == "shadow":
                from codesync import workarea
                from codesync import continuity
                for link in workarea.discover(cfg):
                    writable_repos.append(link)
                    exclude_map[link] = continuity.exclusions(link, cfg)
                if managed_only:
                    excluded = git_ops.excluded_checkouts(writable_repos, commit_cfg.shadow_skip)
                    writable_repos = [r for r in writable_repos if r.name not in excluded]
                    if not writable_repos:
                        return 1
                wip_state = shadow_wip.load_wip_state()
                entries = wip_state.get("Entries", {})
                tracked_repo_keys = {k.split("::", 1)[0] for k in entries}
                dirty_or_tracked = []
                for repo in writable_repos:
                    tracked = shadow_wip.normalize_repo_key(repo) in tracked_repo_keys
                    if managed_only:
                        status = proc.run(["git", "-C", str(repo), "status", "--porcelain"],
                                          timeout=proc.T_QUICK)
                        if status.returncode != 0:
                            return 1
                        dirty = bool(status.stdout.strip())
                    else:
                        dirty = not tracked and git_ops._is_dirty(repo)
                    if tracked or dirty or git_ops._needs_push(repo):
                        if managed_only and not git_ops.origin_url(repo):
                            return 1
                        dirty_or_tracked.append(repo)
                if dirty_or_tracked:
                    outcomes = shadow_wip.parallel_shadow_sync(
                        dirty_or_tracked,
                        set(dirty_or_tracked),
                        max_workers=net_workers,
                        skip_names=commit_cfg.shadow_skip,
                        do_pull=False,
                        do_push=True,
                        exclude_map=exclude_map,
                    )
                    incomplete = managed_only and (
                        len(outcomes) != len(dirty_or_tracked)
                        or {o.repo for o in outcomes} != set(dirty_or_tracked)
                        or any(o.conflict or o.yielded or o.oversized_count for o in outcomes)
                    )
                    if incomplete or any(not o.ok for o in outcomes):
                        log_daemon("daemon flush 未完成，草稿仍在本机")
                        return 1
            else:
                if commit_cfg.enabled and writable_repos:
                    git_ops.auto_commit_dirty(
                        writable_repos, skip_commit,
                        max_workers=local_workers, exclude_map=exclude_map,
                    )
                if writable_repos:
                    git_ops.parallel_op(writable_repos, "push", max_workers=net_workers)
            log_daemon("daemon flush 完成")
        finally:
            git_transport.close_github_master(transport.mux)
            followups.print_followups()
    return 0


# ---------- OS service registration (install / uninstall / status) ----------

def _codesync_src_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _windows_pythonw() -> Path:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    if candidate.exists():
        return candidate
    return exe


def _daemon_stop_file() -> Path:
    return paths.config_dir() / "daemon.stop"


def _force_stop_windows_daemon() -> None:
    """Terminate an unresponsive Windows `run_daemon.pyw` process after graceful timeout."""
    if os.name != "nt":
        return
    ps = _find_windows_powershell()
    launcher_str = str(_windows_launcher_path())
    env = {
        **os.environ,
        "CS_DAEMON_MATCH": launcher_str,
        "CS_SELF_PID": str(os.getpid()),
    }
    ps_kill = (
        "$target = $env:CS_DAEMON_MATCH; "
        "$selfPid = [int]$env:CS_SELF_PID; "
        "$procs = Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" -ErrorAction SilentlyContinue; "
        "foreach ($p in $procs) { "
        "  if ($p.ProcessId -ne $selfPid -and $p.CommandLine -and "
        "      ($p.CommandLine.IndexOf($target, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -or "
        "       $p.CommandLine -match 'codesync\\s+daemon\\s+run')) { "
        "    & taskkill /PID $p.ProcessId /T /F *> $null "
        "  } "
        "}"
    )
    proc.run(
        [ps, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_kill],
        timeout=proc.T_LOCAL,
        env=env,
    )


def _signal_daemon_stop(timeout_sec: float = 8.0) -> bool:
    """Request any running daemon to exit cleanly via `daemon.stop`, falling back to termination."""
    running, _ = is_daemon_running()
    stop_file = _daemon_stop_file()
    if not running:
        try:
            stop_file.unlink()
        except OSError:
            pass
        return True
    try:
        paths.ensure_config_dir()
        stop_file.write_text("stop\n", encoding="utf-8")
    except OSError:
        return False
    deadline = time.monotonic() + max(0.5, timeout_sec)
    while time.monotonic() < deadline:
        if not is_daemon_running()[0]:
            try:
                stop_file.unlink()
            except OSError:
                pass
            return True
        time.sleep(0.1)

    if os.name == "nt" and is_daemon_running()[0]:
        _force_stop_windows_daemon()
        force_deadline = time.monotonic() + 3.0
        while time.monotonic() < force_deadline:
            if not is_daemon_running()[0]:
                break
            time.sleep(0.1)

    stopped = not is_daemon_running()[0]
    if stopped:
        try:
            stop_file.unlink()
        except OSError:
            pass
    return stopped


def _set_windows_run_autostart(command: str) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_REG_PATH) as key:
        winreg.SetValueEx(key, WINDOWS_RUN_VALUE_NAME, 0, winreg.REG_SZ, command)


def _remove_windows_run_autostart() -> None:
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, WINDOWS_RUN_REG_PATH, 0, winreg.KEY_SET_VALUE,
        ) as key:
            winreg.DeleteValue(key, WINDOWS_RUN_VALUE_NAME)
    except OSError:
        pass


def _query_windows_run_autostart() -> str | None:
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, WINDOWS_RUN_REG_PATH, 0, winreg.KEY_READ,
        ) as key:
            value, _ = winreg.QueryValueEx(key, WINDOWS_RUN_VALUE_NAME)
            return str(value) if value else None
    except OSError:
        return None


def _start_windows_daemon_detached(pythonw: Path, launcher: Path) -> bool:
    """Spawn `pythonw.exe run_daemon.pyw` invisibly without admin privileges."""
    _signal_daemon_stop(timeout_sec=5.0)
    try:
        _daemon_stop_file().unlink()
    except OSError:
        pass
    ps = _find_windows_powershell()
    env = {
        **os.environ,
        "CS_PYTHONW": str(pythonw),
        "CS_LAUNCHER_ARG": f'"{launcher}"',
        "CS_CMDLINE": f'"{pythonw}" "{launcher}"',
    }
    ps_launch = (
        "try { "
        "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }; "
        "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $env:CS_CMDLINE; ProcessStartupInformation = $si }; "
        "if ($r.ReturnValue -ne 0) { throw 'cim failed' } "
        "} catch { "
        "Start-Process -WindowStyle Hidden -FilePath $env:CS_PYTHONW -ArgumentList @($env:CS_LAUNCHER_ARG) "
        "}"
    )
    res = proc.run(
        [
            ps, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
            "-Command", ps_launch,
        ],
        timeout=proc.T_LOCAL,
        env=env,
    )
    if res.returncode != 0:
        return False
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if is_daemon_running()[0]:
            return True
        time.sleep(0.1)
    return is_daemon_running()[0]


def _windows_launcher_path() -> Path:
    return paths.config_dir() / "run_daemon.pyw"


def _windows_flush_launcher_path() -> Path:
    return paths.config_dir() / "run_flush.pyw"


def _windows_lock_xml_path() -> Path:
    return paths.config_dir() / "lock_task.xml"


def _write_windows_pyw(target: Path, subcommand: str) -> Path:
    paths.ensure_config_dir()
    src_root = str(_codesync_src_root())
    path_env = os.environ.get("PATH", "")
    log_path = str(paths.daemon_log_file())
    script = (
        "import os, sys\n"
        "os.environ['CODESYNC_HEADLESS'] = '1'\n"
        f"log_path = {log_path!r}\n"
        "if sys.stdout is None or sys.stderr is None:\n"
        "    os.makedirs(os.path.dirname(log_path), exist_ok=True)\n"
        "    _log_fh = open(log_path, 'a', encoding='utf-8', errors='replace', buffering=1)\n"
        "    if sys.stdout is None:\n"
        "        sys.stdout = _log_fh\n"
        "    if sys.stderr is None:\n"
        "        sys.stderr = _log_fh\n"
        f"src_root = {src_root!r}\n"
        "if src_root not in sys.path:\n"
        "    sys.path.insert(0, src_root)\n"
        f"extra_path = {path_env!r}\n"
        "if extra_path and extra_path not in os.environ.get('PATH', ''):\n"
        "    os.environ['PATH'] = extra_path + os.pathsep + os.environ.get('PATH', '')\n"
        "from codesync.cli import main\n"
        f"raise SystemExit(main(['daemon', {subcommand!r}]))\n"
    )
    target.write_text(script, encoding="utf-8", newline="\n")
    return target


def _write_windows_launcher() -> Path:
    return _write_windows_pyw(_windows_launcher_path(), "run")


def _write_windows_lock_task_xml(pythonw: Path, flush_launcher: Path) -> Path:
    xml_path = _windows_lock_xml_path()
    cmd_escaped = xml_escape(str(pythonw))
    arg_escaped = xml_escape(f'"{flush_launcher}"')
    xml_body = (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <Triggers>\n"
        "    <SessionStateChangeTrigger>\n"
        "      <Enabled>true</Enabled>\n"
        "      <StateChange>SessionLock</StateChange>\n"
        "    </SessionStateChangeTrigger>\n"
        "  </Triggers>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{cmd_escaped}</Command>\n"
        f"      <Arguments>{arg_escaped}</Arguments>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )
    xml_path.write_text(xml_body, encoding="utf-16")
    return xml_path


def _macos_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{MACOS_LABEL}.plist"


def _linux_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / LINUX_UNIT_NAME


def install_daemon() -> int:
    """Register and immediately start the user-session background daemon."""
    paths.ensure_config_dir()
    src_root = str(_codesync_src_root())
    current_path = os.environ.get("PATH", "")

    if sys.platform == "win32":
        pythonw = _windows_pythonw()
        launcher = _write_windows_launcher()
        flush_launcher = _write_windows_pyw(_windows_flush_launcher_path(), "flush")
        lock_xml = _write_windows_lock_task_xml(pythonw, flush_launcher)
        task_cmd = f'"{pythonw}" "{launcher}"'
        try:
            _set_windows_run_autostart(task_cmd)
        except OSError as exc:
            output.err(f"写入当前用户自启注册表失败: {exc}")
            return 1

        # Clean up any legacy ONLOGON scheduled task so we never double-launch.
        proc.run(["schtasks", "/Delete", "/F", "/TN", WINDOWS_TASK_NAME], timeout=proc.T_LOCAL)

        # Best-effort SessionLock backup task (succeeds when allowed; silently skipped under strict UAC
        # because the running daemon's built-in WTSRegisterSessionNotification listener already covers Win+L).
        lock_hook = proc.run(
            [
                "schtasks", "/Create", "/F",
                "/TN", WINDOWS_LOCK_TASK_NAME,
                "/XML", str(lock_xml),
            ],
            timeout=proc.T_LOCAL,
        )
        lock_hook_ok = lock_hook.returncode == 0

        started = _start_windows_daemon_detached(pythonw, launcher)
        if not started:
            output.warn("已写入开机自启，但立即后台拉起返回非零（下次登录将自动启动）。")
        output.good(f"已安装并启动 Windows 后台守护进程（当前用户免管理员自启: {WINDOWS_RUN_VALUE_NAME}）。")
        if lock_hook_ok:
            output.good(f"已启用 Win+L 锁屏自动快推（进程内实时监听 + {WINDOWS_LOCK_TASK_NAME} 双保险）。")
        else:
            output.good("已启用 Win+L 锁屏自动快推（守护进程内实时监听，无需管理员权限）。")
        output.detail(f"  启动器: {launcher}")
        output.detail(f"  日志:   {paths.daemon_log_file()}")
        return 0

    if sys.platform == "darwin":
        plist_path = _macos_plist_path()
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        plist_data = {
            "Label": MACOS_LABEL,
            "ProgramArguments": [sys.executable, "-m", "codesync", "daemon", "run"],
            "RunAtLoad": True,
            "KeepAlive": True,
            "StandardOutPath": str(paths.daemon_log_file()),
            "StandardErrorPath": str(paths.daemon_log_file()),
            "EnvironmentVariables": {
                "PATH": current_path,
                "PYTHONPATH": src_root,
            },
        }
        plist_path.write_bytes(plistlib.dumps(plist_data))
        proc.run(["launchctl", "unload", str(plist_path)], timeout=proc.T_LOCAL)
        load = proc.run(["launchctl", "load", "-w", str(plist_path)], timeout=proc.T_LOCAL)
        if load.returncode != 0:
            detail = (load.stderr or load.stdout or "").strip()
            output.err(f"加载 macOS LaunchAgent 失败: {detail}")
            return 1
        output.good(f"已安装并启动 macOS LaunchAgent ({MACOS_LABEL})。")
        output.detail(f"  配置: {plist_path}")
        output.detail(f"  日志: {paths.daemon_log_file()}")
        return 0

    unit_path = _linux_unit_path()
    unit_path.parent.mkdir(parents=True, exist_ok=True)
    unit_text = (
        "[Unit]\n"
        "Description=codesync zero-sense background sync daemon\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f'ExecStart="{sys.executable}" -m codesync daemon run\n'
        "Restart=always\n"
        "RestartSec=10\n"
        f'Environment="PATH={current_path}"\n'
        f'Environment="PYTHONPATH={src_root}"\n\n'
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    unit_path.write_text(unit_text, encoding="utf-8", newline="\n")
    proc.run(["systemctl", "--user", "daemon-reload"], timeout=proc.T_LOCAL)
    enable = proc.run(
        ["systemctl", "--user", "enable", "--now", LINUX_UNIT_NAME],
        timeout=proc.T_LOCAL,
    )
    if enable.returncode != 0:
        detail = (enable.stderr or enable.stdout or "").strip()
        output.err(f"启用 systemd 用户服务失败: {detail}")
        return 1
    output.good(f"已安装并启动 systemd 用户服务 ({LINUX_UNIT_NAME})。")
    output.detail(f"  配置: {unit_path}")
    output.detail(f"  日志: {paths.daemon_log_file()}")
    return 0


def uninstall_daemon() -> int:
    """Stop and unregister the user-session background daemon."""
    if sys.platform == "win32":
        _remove_windows_run_autostart()
        _signal_daemon_stop(timeout_sec=5.0)
        proc.run(["schtasks", "/End", "/TN", WINDOWS_TASK_NAME], timeout=proc.T_LOCAL)
        proc.run(["schtasks", "/Delete", "/F", "/TN", WINDOWS_TASK_NAME], timeout=proc.T_LOCAL)
        proc.run(["schtasks", "/End", "/TN", WINDOWS_LOCK_TASK_NAME], timeout=proc.T_LOCAL)
        proc.run(["schtasks", "/Delete", "/F", "/TN", WINDOWS_LOCK_TASK_NAME], timeout=proc.T_LOCAL)
        for extra_file in (
            _windows_launcher_path(),
            _windows_flush_launcher_path(),
            _windows_lock_xml_path(),
            _daemon_stop_file(),
        ):
            try:
                extra_file.unlink()
            except OSError:
                pass
        output.good(f"已停止并卸载 Windows 后台守护进程 ({WINDOWS_RUN_VALUE_NAME})。")
        return 0

    if sys.platform == "darwin":
        plist_path = _macos_plist_path()
        if plist_path.exists():
            proc.run(["launchctl", "unload", "-w", str(plist_path)], timeout=proc.T_LOCAL)
            try:
                plist_path.unlink()
            except OSError:
                pass
        output.good(f"已卸载 macOS LaunchAgent ({MACOS_LABEL})。")
        return 0

    unit_path = _linux_unit_path()
    proc.run(["systemctl", "--user", "disable", "--now", LINUX_UNIT_NAME], timeout=proc.T_LOCAL)
    if unit_path.exists():
        try:
            unit_path.unlink()
        except OSError:
            pass
    proc.run(["systemctl", "--user", "daemon-reload"], timeout=proc.T_LOCAL)
    output.good(f"已卸载 systemd 用户服务 ({LINUX_UNIT_NAME})。")
    return 0


def status_daemon() -> int:
    """Print registration status, live lock state, and recent sync summary."""
    output.section("后台守护进程状态 (codesync daemon)")

    registered = False
    reg_detail = ""
    lock_hook_note = ""
    if sys.platform == "win32":
        reg_val = _query_windows_run_autostart()
        if reg_val:
            registered = True
            reg_detail = f"HKCU\\...\\Run\\{WINDOWS_RUN_VALUE_NAME}"
        else:
            res = proc.run(
                ["schtasks", "/Query", "/TN", WINDOWS_TASK_NAME, "/FO", "LIST"],
                timeout=proc.T_QUICK,
            )
            registered = res.returncode == 0
            reg_detail = WINDOWS_TASK_NAME if registered else "未注册当前用户开机自启"
        lock_res = proc.run(
            ["schtasks", "/Query", "/TN", WINDOWS_LOCK_TASK_NAME, "/FO", "LIST"],
            timeout=proc.T_QUICK,
        )
        if lock_res.returncode == 0:
            lock_hook_note = output.hilite(f"已启用（进程内实时监听 + {WINDOWS_LOCK_TASK_NAME}）", "green")
        else:
            lock_hook_note = output.hilite("已内置（进程内 Win+L 实时监听）", "green") if registered else output.hilite("随守护启用", "gray")
    elif sys.platform == "darwin":
        plist_path = _macos_plist_path()
        registered = plist_path.exists()
        reg_detail = str(plist_path) if registered else "未安装 LaunchAgent"
        lock_hook_note = output.hilite("已内置（锁屏边缘自动快推）", "green") if registered else output.hilite("随守护启用", "gray")
    else:
        unit_path = _linux_unit_path()
        registered = unit_path.exists()
        reg_detail = str(unit_path) if registered else "未安装 systemd 用户服务"
        lock_hook_note = output.hilite("已内置（LockedHint 自动快推）", "green") if registered else output.hilite("随守护启用", "gray")

    running, pid = is_daemon_running()
    state_data = load_daemon_state()

    reg_str = output.hilite("已安装", "green") if registered else output.hilite("未安装", "yellow")
    run_str = (
        output.hilite(f"运行中 (PID {pid})", "green")
        if running and pid
        else (output.hilite("运行中", "green") if running else output.hilite("未运行", "gray"))
    )
    output.info(f"  开机自启: {reg_str}（{reg_detail}）")
    output.info(f"  锁屏快推: {lock_hook_note}")
    output.info(f"  当前进程: {run_str}")

    from codesync import continuity
    live = continuity.status(pid if running else None)
    if live:
        output.info(f"  连续草稿: {live}")
    if state_data:
        active_sync = state_data.get("active_sync")
        if running and active_sync:
            since = state_data.get("active_since")
            since_note = f"（始于 {since}）" if since else ""
            output.info(
                f"  当前任务: {output.hilite(f'正在同步 —— {active_sync}{since_note}', 'cyan')}"
            )
        output.info(f"  最近心跳: {state_data.get('last_heartbeat_at', '-')}")
        output.info(f"  最近扫描: {state_data.get('last_local_scan_at') or '-'}")
        output.info(f"  最近全量: {state_data.get('last_full_sync_at') or '-'}")
        output.info(f"  累计同步: {state_data.get('synced_count', 0)} 次")
        output.info(f"  最近结果: {state_data.get('last_result', '-')} —— {state_data.get('last_detail', '-')}")
        pending = state_data.get("pending_repos") or []
        if pending:
            output.info(f"  防抖等待: {', '.join(pending)}")
    elif running:
        output.detail("  （守护进程刚启动，正在初始化首轮同步状态...）")
    else:
        output.detail("  （尚无守护进程运行记录；可执行 codesync daemon install 启用）")

    output.detail(f"  日志文件: {paths.daemon_log_file()}")
    return 0
