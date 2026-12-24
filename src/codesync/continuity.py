"""Continuous private drafts, independent of the long periodic full pass."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
import time
import uuid

from codesync import (
    checkpoint, config, file_events, git_ops, paths, power_events, proc,
    shadow_wip as w, updater, wip_store, workarea,
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Change:
    first: float
    last: float
    retry: float = 0
    attempts: int = 0
    urgent: bool = False

    def due(self, quiet: int, cap: int) -> float:
        if self.urgent:
            return 0
        return max(self.retry, min(self.last + quiet, self.first + cap))


class Schedule:
    """Claim removes one generation; finishing never erases subsequent edits."""
    def __init__(self, quiet: int, cap: int):
        self.quiet = quiet
        self.cap = cap
        self.waiting: dict[Path, Change] = {}
        self.active: set[Path] = set()

    def mark(self, path: Path, stamp: float, urgent: bool = False) -> None:
        change = self.waiting.setdefault(path, Change(stamp, stamp))
        change.last = max(change.last, stamp)
        change.urgent |= urgent

    def expedite(self) -> None:
        for change in self.waiting.values():
            change.urgent = True

    def claim(self, stamp: float) -> tuple[Path, Change] | None:
        candidates = ((change.due(self.quiet, self.cap), path)
                      for path, change in self.waiting.items() if path not in self.active)
        due, path = min(candidates, default=(float("inf"), None))
        if path is None or stamp < due:
            return None
        self.active.add(path)
        return path, self.waiting.pop(path)

    def finish(self, path: Path, change: Change, stamp: float, *, retry: bool) -> None:
        self.active.discard(path)
        if retry:
            latest = self.waiting.setdefault(path, Change(change.first, change.last))
            latest.first = min(latest.first, change.first)
            latest.attempts = min(change.attempts + 1, 7)
            latest.retry = stamp + min(2 ** latest.attempts, 120)


def active(cfg: config.Config) -> bool:
    commit = cfg.commit or config.CommitConfig()
    return bool(cfg.daemon and cfg.daemon.continuous and commit.enabled and commit.mode == "shadow")


def _state_file() -> Path:
    return paths.config_dir() / "continuity.json"


def _write(data: dict) -> None:
    paths.ensure_config_dir()
    dest = _state_file()
    temp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=True, separators=(",", ":"))
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def status(pid: int | None) -> str:
    """A short local capability summary, never a claim of cross-device equality."""
    try:
        path = _state_file()
        if not path.exists():
            return ""
        if not pid or path.is_symlink() or path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError
        live = json.loads(path.read_text(encoding="utf-8"))
        heartbeat = datetime.fromisoformat(live["heartbeat"])
        age = (datetime.now(timezone.utc) - heartbeat).total_seconds()
        if (live.get("schema") != 1 or live["pid"] != pid or live["running"] is not True
                or not -5 <= age <= 60):
            raise ValueError
        events = "文件监听" if live["events"] is True else "轮询校准"
        sleep = "休眠通知已接入" if live["power"] is True else "休眠通知未核实"
        states = [x["state"] for x in live["projects"].values()]
        pending = sum(s in ("saving", "pending", "retry", "local") for s in states)
        review = sum(s in ("conflict", "review", "blocked", "ambiguous", "incoming") for s in states)
        return f"{events}，{sleep}，待保存 {pending}，需核对 {review}"
    except (OSError, AttributeError, ValueError, KeyError, TypeError, OverflowError):
        return "暂无当前进程的有效回执"


def observation(status: str, scan: w.WorktreeInspection | None = None, draft: str = "",
                project_key: str = "", source_key: str = "") -> dict:
    data = {"state": status, "at": now()}
    if scan and scan.ok:
        data.update(head=scan.head_oid, branch=scan.branch, tree=scan.worktree_tree_oid,
                    index=scan.index_tree_oid, dirty=not scan.is_clean, draft=draft,
                    identity=project_key, source=source_key)
    return data


def exclusions(repo: Path, cfg: config.Config) -> set[str]:
    # Never add embedded repositories' contents to the enclosing project.
    skip = tuple(cfg.submodules.skip) if cfg.submodules else ()
    return {e.rel for e in git_ops.find_nested_repos([repo], set(), skip=skip) if not e.is_submodule}


def all_ignored(repo: Path, names: set[str]) -> bool:
    """Ignore chatty logs/cache events without excluding tracked files."""
    if not names or "" in names or len(names) > 48:
        return False
    if any(len(n) > 320 or "\0" in n for n in names):
        return False
    result = proc.run(["git", "-C", str(repo), "-c", "core.quotePath=true",
                       "check-ignore", "--", *("./" + n for n in names)],
                      timeout=proc.T_QUICK)
    return result.returncode == 0 and len(result.stdout.splitlines()) == len(names)


# Installed only inside 'daemon run'. Regular CLI commands don't share a
# process or publish synthetic observations into the daemon's live status.
_service: Service | None = None


def screen_locked() -> None:
    if _service and _service.running:
        _service.power(True)


def observed(result: w.ShadowRepoOutcome) -> None:
    service = _service
    if service and service.running and not result.yielded:
        service.observed(result)


def current(cfg: config.Config) -> Service | None:
    s = _service
    return s if s and s.running and s.cfg == cfg else None


class Service:
    def __init__(self, session):
        self.session = session
        self.cfg: config.Config | None = None
        self.running = False
        self.lock = threading.RLock()
        self.rescan = threading.Event()
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.hints: dict[Path, set[str]] = {}
        self.records: dict[Path, dict] = {}
        self.parents: dict[Path, str] = {}
        self.sources: dict[Path, tuple[str, ...]] = {}
        self.watchers: dict[Path, threading.Event] = {}
        self.power_ready = threading.Event()
        self.queue = Schedule(5, 30)
        self.urgent_until = 0.0
        self.changed = True
        self.threads: list[threading.Thread] = []
        self.sessions: dict | None = None

    def _spawn(self, fn, *args):
        t = threading.Thread(target=fn, args=args, name=f"codesync-{fn.__name__}", daemon=True)
        self.threads.append(t)
        t.start()

    def configure(self, cfg: config.Config) -> None:
        global _service
        if self.running:
            if cfg == self.cfg:
                return
            self.stop()
        if not active(cfg):
            return
        # Reconfiguration uses a fresh stop signal for all newly started threads.
        if self.stop_event.is_set():
            return
        self.running = True
        self.cfg = cfg
        self.queue = Schedule(cfg.daemon.quiet_seconds, cfg.daemon.checkpoint_seconds)
        self.session.on_power = self.power
        _service = self
        for root in cfg.code_roots_expanded:
            ready = self.watchers[root] = threading.Event()
            self._spawn(self._watch, root, ready)
        if sys.platform != "win32":
            self._spawn(self._power)
        if cfg.daemon.session_watch:
            self._spawn(self._sessions)
        self._spawn(self._loop)
        for _ in range(2):
            self._spawn(self._worker)

    def stop(self):
        global _service
        self.running = False
        if _service is self:
            _service = None
        self.session.on_power = None
        self.stop_event.set()
        self.wake.set()
        if self.threads:
            self._persist()

    def _sessions(self):
        from codesync import sessions
        while not self.stop_event.is_set():
            stamp = now()
            try:
                report = sessions.inspect(self.cfg)
            except Exception:
                report = {"state": "unavailable"}
            with self.lock:
                self.sessions = {**report, "at": stamp}
                self.changed = True
            self.wake.set()
            self.stop_event.wait(20)

    def _watch(self, root, ready):
        from codesync import daemon
        def changed(path):
            if path is None:
                self.rescan.set()
                self.session.wakeup_event.set()
                return
            self.hint(root, path.relative_to(actual).parts)

        while not self.stop_event.is_set():
            try:
                actual = root.resolve(strict=True)
                file_events.watch(actual, changed, self.stop_event, ready)
            except Exception as exc:
                ready.clear()
                daemon.log_daemon(f"文件事件监听暂不可用，保留轮询 ({type(exc).__name__})")
                if not self.stop_event.wait(30):
                    changed(None)

    def _power(self):
        from codesync import daemon
        while not self.stop_event.is_set():
            try:
                power_events.listen(self.session.power, self.stop_event, self.power_ready)
                return
            except Exception as exc:
                self.power_ready.clear()
                daemon.log_daemon(f"休眠通知暂不可用，保留锁屏检查 ({type(exc).__name__})")
                self.stop_event.wait(60)

    def take_rescan(self) -> bool:
        if not self.rescan.is_set():
            return False
        self.rescan.clear()
        return True

    def power(self, sleeping: bool):
        # Never block the OS notification thread on Git or the network.
        with self.lock:
            self.urgent_until = time.monotonic() + 4
            self.queue.expedite()
            self.changed = True
        self.wake.set()

    def hint(self, root: Path, parts: tuple[str, ...]):
        if not parts or not file_events.useful(parts):
            return
        root, parts = workarea.split(root, parts)
        repo = root / parts[0]
        with self.lock:
            if len(self.hints) > 2048:
                self.rescan.set()
                return
            rel = "/".join(parts[1:])
            if ".git" in parts:
                if parts[1:3] == (".git", "worktrees") and len(parts) >= 4:
                    # Resolve the registered gitdir backlink at dispatch time.
                    rel = ".git/worktrees/" + parts[3]
                else:
                    rel = ""
            names = self.hints.setdefault(repo, set())
            if len(names) < 64 or not rel:
                names.add(rel)
        self.wake.set()

    def _drain(self):
        with self.lock:
            hints, self.hints = self.hints, {}
        for repo, filenames in hints.items():
            for rel in list(filenames):
                if rel.startswith(".git/worktrees/"):
                    try:
                        linked = Path((repo / rel / "gitdir").read_text(encoding="utf-8").strip()).parent
                        base = repo.parent / workarea.AREA if workarea.is_inside(linked) else repo.parent
                        if (linked.parent.resolve(strict=True) == base.resolve(strict=True)
                                and checkpoint.managed(self.cfg, linked)
                                and w.common_dir(linked) == w.common_dir(repo)):
                            self.mark(base / linked.name)
                    except (OSError, ValueError):
                        pass
                    filenames.discard(rel)
            if (filenames and checkpoint.managed(self.cfg, repo)
                    and not all_ignored(repo, filenames)):
                self.mark(repo)

    def poll_change(self, repo: Path):
        """When native events are down, queue the signature delta promptly."""
        watcher = self.watchers.get(repo.parent.parent if workarea.is_inside(repo) else repo.parent)
        if watcher is not None and not watcher.is_set() and checkpoint.managed(self.cfg, repo):
            self.mark(repo)

    def mark(self, repo: Path):
        stamp = time.monotonic()
        with self.lock:
            self.queue.mark(repo, stamp, stamp < self.urgent_until)
            self.changed = True

    def _remember_parent(self, repo: Path):
        # Display hint only. A handoff verifies the live Git link and the
        # private registration independently, including after a rename.
        try:
            if (repo / ".git").is_file() and checkpoint.managed(self.cfg, repo):
                name = w.common_dir(repo).parent.name
                with self.lock:
                    self.parents[repo] = name
                return
        except (OSError, RuntimeError, ValueError):
            pass
        with self.lock:
            self.parents.pop(repo, None)

    def observed(self, result: w.ShadowRepoOutcome):
        if not checkpoint.managed(self.cfg, result.repo):
            return
        self._remember_parent(result.repo)
        scan = result.inspection
        if result.conflict:
            state = "conflict"
        elif not result.ok or result.oversized_count:
            state = "blocked"
        elif not scan:
            return
        else:
            state = "clean" if scan.is_clean else "saved" if result.draft else "local"
        with self.lock:
            if result.sources:
                self.sources[result.repo] = result.sources
            self.records[result.repo] = observation(state, scan, result.draft, result.project_key, result.source_key)
            self.changed = True

    def incoming(self, owner: str, before: dict, after: dict) -> list[Path] | None:
        """An inventory delta is a hint only. Select known managed checkouts,
        then recheck their Git identity and actual private refs in the receiver.
        Return None for changes requiring normal full discovery.
        """
        if not owner or not before or before.keys() != after.keys():
            return None
        changed = {name for name in before if before[name] != after[name]}
        if not changed or any(before[k][1] or after[k][1] or not after[k][0] for k in changed):
            return None
        names = {f"{owner}/{name}".casefold() for name in changed}
        with self.lock:
            known = dict(self.sources)
        matched = {repo: set(origins) & names for repo, origins in known.items()}
        matches = {repo: n for repo, n in matched.items() if n}
        if not matches or len(matches) > 64 or set.union(*matches.values()) != names:
            return None
        # A prior checkout may have been renamed or repointed during a scan.
        for repo in matches:
            if not checkpoint.managed(self.cfg, repo):
                return None
            try:
                origin = git_ops.origin_url(repo)
                if not origin or wip_store._name(origin) not in known[repo]:
                    return None
            except wip_store.Unavailable:
                return None
        return sorted(matches)

    def _restore(self):
        try:
            previous = json.loads(_state_file().read_text(encoding="utf-8"))
            pending = {k for k, v in previous["projects"].items() if v["state"] in
                       {"pending", "saving", "local", "retry"}}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return
        # A saved queue cannot select arbitrary paths on startup.
        for repo in git_ops.find_repos(self.cfg.code_roots_expanded) + workarea.discover(self.cfg):
            if repo.name in pending and checkpoint.managed(self.cfg, repo):
                self.mark(repo)

    def _persist(self):
        from codesync import daemon
        with self.lock:
            rows = dict(self.records)
            for path in self.queue.active:
                rows[path] = observation("saving")
            for path in self.queue.waiting:
                rows[path] = observation("retry" if self.queue.waiting[path].attempts else "pending")
            projects = {}
            for path, record in rows.items():
                if path.name in projects:
                    projects[path.name] = observation("ambiguous")
                else:
                    home = self.parents.get(path)
                    projects[path.name] = dict(record, primary=home) if home else record
            data = dict(schema=1, pid=os.getpid(), heartbeat=now(), running=self.running,
                        events=bool(self.watchers) and all(r.is_set() for r in self.watchers.values()),
                        power=self.power_ready.is_set() or self.session.power_active,
                        quiet=self.queue.quiet, cap=self.queue.cap, projects=projects)
            if self.sessions is not None:
                data["sessions"] = self.sessions
            self.changed = False
        try:
            _write(data)
        except OSError:
            daemon.log_daemon("无法写入连续草稿回执")

    def _loop(self):
        from codesync import daemon
        heartbeat = 0
        try:
            self._restore()
        except (OSError, ValueError, RuntimeError):
            self.rescan.set()
        while not self.stop_event.is_set():
            try:
                self._drain()
                if self.changed or time.monotonic() >= heartbeat:
                    self._persist()
                    heartbeat = time.monotonic() + 10
            except Exception as exc:
                daemon.log_daemon(f"文件事件处理异常，保留全量校准 ({type(exc).__name__})")
                self.rescan.set()
            self.wake.wait(0.35)
            self.wake.clear()
            self.stop_event.wait(0.1)

    def _save(self, repo: Path) -> dict | None:
        from codesync import daemon
        if not checkpoint.managed(self.cfg, repo):
            return observation("excluded")
        with daemon._background.enter(0.2) as owned:
            if not owned or daemon._has_fresh_yield_request():
                # No inspection has started. The queue masks the last proof
                # with retry until we can compare a new capture against it.
                return None
            if config.load() != self.cfg or config.code_root_problems(self.cfg):
                raise checkpoint.Deferred("配置或根目录变化")
            item = checkpoint.capture(repo, exclusions(repo, self.cfg))
            scan = item.inspection
            register = self.cfg.daemon.linked_worktrees and (repo / ".git").is_file()
            # Git may refresh its stat cache without changing a single entry.
            # Preserve the original receipt and its age in that case.
            with self.lock:
                previous = self.records.get(repo)
            if previous and previous["state"] in ("clean", "saved"):
                current = observation(previous["state"], scan, item.previous, previous.get("identity", ""),
                                      wip_store.source_key(item.origin))
                if (not item.snapshot or item.snapshot.oid == item.previous) and all(
                    current[k] == previous.get(k) for k in current if k != "at"
                ):
                    return previous
            if scan.is_clean and not item.previous and not register:
                return observation("observed", scan)
            if not updater.enforce_up_to_date(self.cfg.update):
                raise checkpoint.Deferred("等待确认版本")
            if self.stop_event.is_set() or daemon._has_fresh_yield_request():
                raise checkpoint.Deferred("等待前台操作")
            inventory = wip_store.Inventory()
            state, oid = checkpoint.publish(item, inventory)
            if register:
                from codesync import linked
                linked.advertise(repo, self.cfg, inventory)
            return observation(state, scan, oid, inventory.resolve(item.origin).project_key,
                               wip_store.source_key(item.origin))

    def _worker(self):
        from codesync import daemon
        while not self.stop_event.is_set():
            with self.lock:
                ticket = self.queue.claim(time.monotonic())
                if ticket:
                    self.changed = True
            if not ticket:
                self.stop_event.wait(0.2)
                continue
            repo, change = ticket
            retry = False
            try:
                row = self._save(repo)
                if row is None:
                    retry = True
                else:
                    self._remember_parent(repo)
                    if row["state"] in ("saved", "conflict", "incoming"):
                        daemon.log_daemon(f"连续草稿 {repo.name} {row['state']}")
            except Exception as exc:
                retry = True
                row = observation("retry")
                if change.attempts in (0, 4):
                    daemon.log_daemon(f"连续草稿保留在本机并重试 {repo.name} ({type(exc).__name__})")
            with self.lock:
                if row is not None:
                    self.records[repo] = row
                self.queue.finish(repo, change, time.monotonic(), retry=retry)
                self.changed = True
