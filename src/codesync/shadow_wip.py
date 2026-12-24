"""Shadow WIP protocol (`refs/codesync/wip/*`) — zero-intrusion draft sync.

Transports uncommitted working-tree state (staged, unstaged, untracked files,
and empty subdirectories) across machines via hidden Git refs without touching
`HEAD` or creating `chore: auto-commit` noise on real branches.

Key safety & convergence invariants:
1. Capture NEVER mutates `.git/index`, `HEAD`, or working-tree files: all staging
   happens inside a private temporary `GIT_INDEX_FILE`.
2. When a repository has no `.gitignore` of its own, capture passes a temporary
   `-c core.excludesFile=<temp>` with default secret & artifact exclusions so
   stray `.env` / keys / `node_modules` are never uploaded, without creating any
   file inside the user's working tree.
3. Single files exceeding `SHADOW_MAX_BLOB_BYTES` (95 MiB) and Windows reserved
   device names are excluded from the snapshot and reported via `followups` so a
   large file never wedges repository sync.
4. Hydration reproduces `index_tree` in `.git/index` and `worktree_tree` +
   `empty_dirs` on disk while leaving `HEAD` untouched, preserving exact editor
   diff highlights (`M `, ` M`, `A `, `D `, ` D`, `??`).
5. Superseded-draft dissolution: `~/.config/codesync/wip-state.json` records the
   exact fingerprint of each published/applied draft. When another machine
   advances the formal branch (`C1`) or publishes a newer draft (`E2`), and this
   machine's dirty worktree still matches its last synced draft `E1` byte-for-byte,
   `E1` is backed up to `refs/codesync/local-backup/<ts>` and cleanly dissolved
   into `C1` / `E2` with zero false conflict.
6. True offline dual-edit conflicts never overwrite local work: the local draft
   is backed up under `refs/codesync/wip-conflict/` and surfaced.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import tempfile
import time
import threading
from functools import wraps
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from codesync import followups, git_ops, output, paths, proc, reserved_names, wip_store, workarea

WIP_SCHEMA = 1
WIP_MARKER = "codesync-wip-v1"
REMOTE_WIP_PREFIX = "refs/codesync/wip/"
LOCAL_REMOTE_WIP_PREFIX = "refs/codesync/remote-wip/"
LOCAL_BACKUP_PREFIX = "refs/codesync/local-backup/"
CONFLICT_WIP_PREFIX = "refs/codesync/wip-conflict/"

# Stay safely under GitHub's 100 MiB hard blob rejection limit.
SHADOW_MAX_BLOB_BYTES = 95 * 1024 * 1024
_INDEX_LOCK_FRESH_SECONDS = 60.0
_STATE_LOCK_TIMEOUT = 10.0
_STALE_LOCK_SECONDS = 300.0

DEFAULT_SHADOW_EXCLUDES = """\
.env
.env.*
!.env.example
!.env.sample
!.env.template
*.pem
*.key
*.pfx
*.p12
*.keystore
*.ppk
id_rsa
id_dsa
id_ecdsa
id_ed25519
credentials.json
credentials.yml
credentials.yaml
secrets.json
secrets.yml
secrets.yaml
service-account*.json
.npmrc
.pypirc
.netrc
.DS_Store
Thumbs.db
*.swp
__pycache__/
*.py[cod]
node_modules/
.venv/
venv/
"""

_EMPTY_SCAN_SKIP_DIRS = {
    ".git", "node_modules", "vendor", "bower_components", "__pycache__",
    ".tox", "venv", ".venv", "env", "site-packages", "dist", "build",
    "out", ".next", ".nuxt", "target", ".gradle", "Pods", ".terraform",
}


# ---------- durable ledger (`wip-state.json`) ----------

def _default_wip_state() -> dict:
    return {"SchemaVersion": 1, "Entries": {}}


def load_wip_state() -> dict:
    f = paths.wip_state_file()
    if not f.exists():
        return _default_wip_state()
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return _default_wip_state()
    if not isinstance(raw, dict) or not isinstance(raw.get("Entries"), dict):
        return _default_wip_state()
    return {"SchemaVersion": 1, "Entries": dict(raw["Entries"])}


@contextmanager
def _wip_state_lock():
    paths.ensure_config_dir()
    lock = paths.wip_state_file().with_suffix(".lock")
    deadline = time.monotonic() + _STATE_LOCK_TIMEOUT
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > _STALE_LOCK_SECONDS:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待 WIP 状态锁超时: {lock}")
            time.sleep(0.05)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def update_wip_state(mutator: Callable[[dict], None]) -> dict:
    with _wip_state_lock():
        state = load_wip_state()
        mutator(state)
        target = paths.wip_state_file()
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        payload = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        try:
            with tmp.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
        return state


def normalize_repo_key(repo: Path) -> str:
    try:
        resolved = repo.resolve()
    except OSError:
        resolved = repo.absolute()
    return os.path.normcase(str(resolved))


def _ledger_key(repo: Path, branch: str) -> str:
    return f"{normalize_repo_key(repo)}::{branch}"


# ---------- Git helpers ----------

def branch_wip_key(branch: str) -> str:
    digest = hashlib.sha256(branch.encode("utf-8")).hexdigest()[:12]
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip("-.")[:40] or "head"
    return f"b-{digest}-{slug}"


def remote_wip_ref(branch: str) -> str:
    return f"{REMOTE_WIP_PREFIX}{branch_wip_key(branch)}"


def conflict_wip_ref(branch: str, oid: str) -> str:
    # The WIP commit already contains the complete branch and host. Avoid
    # repeating them in long Git for Windows paths for managed worktrees.
    if workarea.private_branch(branch):
        return CONFLICT_WIP_PREFIX + oid
    host = re.sub(r"[^A-Za-z0-9_-]+", "-", socket.gethostname()).strip("-") or "host"
    return f"{CONFLICT_WIP_PREFIX}{host}-{branch_wip_key(branch)}-{oid}"


def local_remote_wip_ref(branch: str) -> str:
    return f"{LOCAL_REMOTE_WIP_PREFIX}{branch_wip_key(branch)}"


def _resolve_git_dir(repo: Path) -> Path | None:
    dot_git = repo / ".git"
    try:
        if dot_git.is_dir():
            return dot_git
        if dot_git.is_file():
            first = dot_git.read_text(encoding="utf-8", errors="replace").splitlines()[0]
            prefix, sep, raw = first.partition(":")
            if sep == ":" and prefix.strip().lower() == "gitdir" and raw.strip():
                p = Path(raw.strip())
                return p if p.is_absolute() else (repo / p)
    except (OSError, IndexError):
        return None
    return None


def has_active_index_lock(repo: Path) -> bool:
    git_dir = _resolve_git_dir(repo)
    if git_dir is None:
        return False
    lock = git_dir / "index.lock"
    try:
        st = lock.stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return (time.time() - st.st_mtime) < _INDEX_LOCK_FRESH_SECONDS


def _current_branch(repo: Path) -> str | None:
    r = proc.run(
        ["git", "-C", str(repo), "symbolic-ref", "--quiet", "--short", "HEAD"],
        timeout=proc.T_QUICK,
    )
    branch = (r.stdout or "").strip()
    return branch if r.returncode == 0 and branch else None


def _rev_parse(repo: Path, rev: str) -> str | None:
    r = proc.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", rev],
        timeout=proc.T_QUICK,
    )
    out = (r.stdout or "").strip()
    return out if r.returncode == 0 and len(out) == 40 else None


def _is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    if not ancestor or not descendant:
        return False
    r = proc.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", ancestor, descendant],
        timeout=proc.T_QUICK,
    )
    return r.returncode == 0


def _valid_rel_posix_path(rel: str) -> bool:
    if not rel or any(p.casefold() == ".git" for p in rel.split("/")) or "\\" in rel or "\x00" in rel or rel.startswith("/"):
        return False
    if ":" in rel.split("/", 1)[0]:
        return False
    parts = rel.split("/")
    return all(part and part not in {".", ".."} for part in parts)


def _safe_repo_subpath(repo: Path, rel: str) -> Path | None:
    if not _valid_rel_posix_path(rel):
        return None
    try:
        root_res = repo.resolve(strict=True)
    except OSError:
        return None
    cur = repo
    for part in rel.split("/"):
        cur = cur / part
        try:
            st = cur.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return None
        if reserved_names._is_link_or_reparse(st):
            return None
    try:
        resolved = cur.resolve(strict=False)
        resolved.relative_to(root_res)
    except (OSError, ValueError):
        return None
    return cur


# ---------- Snapshot Data Model ----------

@dataclass(frozen=True)
class WipSnapshot:
    oid: str
    base_head: str
    branch: str
    worktree_tree: str
    index_tree: str
    empty_dirs: tuple[str, ...] = ()
    machine: str = ""
    timestamp: str = ""

    @property
    def fingerprint(self) -> str:
        return compute_fingerprint(
            self.base_head, self.worktree_tree, self.index_tree, self.empty_dirs,
        )

    def carries_no_file_changes(self, head_tree_oid: str) -> bool:
        """True for a legacy (<= v2.40.6) snapshot that only recorded empty dirs."""
        return (
            bool(head_tree_oid)
            and self.worktree_tree == head_tree_oid
            and self.index_tree == head_tree_oid
        )


@dataclass
class WorktreeInspection:
    ok: bool
    branch: str = ""
    head_oid: str = ""
    head_tree_oid: str = ""
    worktree_tree_oid: str = ""
    index_tree_oid: str = ""
    empty_dirs: tuple[str, ...] = ()
    oversized: list[tuple[Path, int]] = field(default_factory=list)
    error: str = ""

    @property
    def is_clean(self) -> bool:
        """True when no file content differs from `HEAD` (v2.40.7).

        Empty subdirectories alone never make a worktree dirty: they carry no
        content, Git itself ignores them, and counting them caused cross-machine
        churn (empty-dir-only drafts published, hydrated and deleted every cycle)
        and false `wip-conflict`s that blocked real remote drafts from landing.
        Empty dirs still ride along inside a draft that has real file changes.
        """
        if not self.ok:
            return False
        return (
            self.worktree_tree_oid == self.head_tree_oid
            and self.index_tree_oid == self.head_tree_oid
        )

    @property
    def fingerprint(self) -> str:
        return compute_fingerprint(
            self.head_oid, self.worktree_tree_oid, self.index_tree_oid, self.empty_dirs,
        )


def compute_fingerprint(
    base_head: str, worktree_tree: str, index_tree: str, empty_dirs: tuple[str, ...] | list[str],
) -> str:
    payload = json.dumps(
        {
            "base_head": base_head,
            "worktree_tree": worktree_tree,
            "index_tree": index_tree,
            "empty_dirs": sorted(empty_dirs),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _wholly_ignored_dirs(repo: Path, excludes_file: Path | None) -> set[str]:
    """Repo-relative POSIX paths of directories git ignores as a whole.

    `git ls-files -o -i --directory` reports an ignored directory by name and
    does not descend into it, so this stays fast even when `.runtime/`, data
    dumps or virtualenvs hold hundreds of thousands of files.
    """
    cmd = ["git", "-C", str(repo)]
    if excludes_file is not None:
        cmd += ["-c", f"core.excludesFile={excludes_file}"]
    cmd += ["ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"]
    r = proc.run(cmd, timeout=proc.T_LOCAL)
    if r.returncode != 0:
        return set()
    return {
        item.rstrip("/")
        for item in (r.stdout or "").split("\0")
        if item.endswith("/")
    }


def _find_empty_subdirs(repo: Path, excludes_file: Path | None) -> tuple[str, ...]:
    candidates: list[str] = []
    # Prune wholly ignored trees: any empty dir inside them is ignored too and
    # would be dropped by the check-ignore pass below anyway. Walking them used
    # to lstat every directory of e.g. bundled Python runtimes, which took over
    # an hour per repo on a slow external disk and stalled the whole daemon.
    ignored_trees = _wholly_ignored_dirs(repo, excludes_file)
    for dirpath, dirnames, filenames in os.walk(repo):
        p = Path(dirpath)
        if p != repo and (p / ".git").exists():
            dirnames[:] = []
            continue
        kept_dirs: list[str] = []
        for d in dirnames:
            if d in _EMPTY_SCAN_SKIP_DIRS:
                continue
            child = p / d
            if ignored_trees and child.relative_to(repo).as_posix() in ignored_trees:
                continue
            try:
                st = child.lstat()
            except OSError:
                continue
            if reserved_names._is_link_or_reparse(st):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        if p != repo and not kept_dirs and not filenames:
            try:
                # Re-verify truly empty on disk (no skipped entries hidden inside).
                if not any(p.iterdir()):
                    rel = p.relative_to(repo).as_posix()
                    if _valid_rel_posix_path(rel):
                        candidates.append(rel)
            except OSError:
                continue

    if not candidates:
        return ()

    ignored: set[str] = set()
    # Filter ignored empty directories in bounded chunks.
    chunk_size = 100
    for i in range(0, len(candidates), chunk_size):
        batch = candidates[i:i + chunk_size]
        cmd = ["git", "-C", str(repo)]
        if excludes_file is not None:
            cmd += ["-c", f"core.excludesFile={excludes_file}"]
        cmd += ["check-ignore", "--no-index", "--", *(f"{c}/" for c in batch)]
        r = proc.run(cmd, timeout=proc.T_QUICK)
        if r.returncode in {0, 1} and r.stdout:
            for line in r.stdout.splitlines():
                cleaned = line.strip().rstrip("/")
                if cleaned:
                    ignored.add(cleaned)
    return tuple(sorted(c for c in candidates if c not in ignored))


def _portable_file_modes(
    repo: Path, branch: str, head: str, index: str, files: str,
    env: dict[str, str], received: WipSnapshot | None,
) -> str:
    """Retain POSIX execute bits in a private index on core.fileMode=false.

    Git normally infers unstaged modes from the index. On a filesystem that
    cannot represent them, a received +x (especially on an untracked file)
    would be silently published as -x. Honor explicit changes to index modes,
    deletions, ignores and file type changes. Never copy a previous blob.
    """
    if received is None:
        entry = load_wip_state()["Entries"].get(_ledger_key(repo, branch), {})
        previous = entry.get("last_applied_wip_oid")
        if not previous or entry.get("base_head_oid") != head:
            return files
    git = ["git", "-C", str(repo)]
    mode = proc.run([*git, "config", "--bool", "--get", "core.filemode"], timeout=proc.T_QUICK)
    if mode.returncode == 1 or (not mode.returncode and mode.stdout.strip() == "true"):
        return files
    if mode.returncode or mode.stdout.strip() != "false":
        return ""
    if received is None:
        received = read_wip_commit(repo, previous)
    if not received or (received.branch, received.base_head) != (branch, head):
        return files
    if files == received.worktree_tree:
        return files

    def modes(old: str, new: str) -> dict[str, tuple[str, str]] | None:
        if old == new:
            return {}
        result = proc.run(
            [*git, "diff-tree", "--raw", "--no-renames", "-r", "-z", old, new],
            timeout=proc.T_LOCAL, env=env,
        )
        if result.returncode or "\ufffd" in result.stdout:
            return None
        rows = result.stdout.split("\0")
        changes = {}
        for i in range(0, len(rows) - 1, 2):
            fields = rows[i].split()
            if len(fields) != 5 or not fields[0].startswith(":") or not rows[i + 1]:
                return None
            before, after = fields[0][1:], fields[1]
            if before != after:
                changes[rows[i + 1]] = (before, after)
        return changes

    changes = modes(received.worktree_tree, files)
    if changes is None:
        return ""
    regular = {"100644", "100755"}
    selected = {name: old for name, (old, new) in changes.items() if {old, new} == regular}
    if not selected:
        return files
    staged = modes(received.index_tree, index)
    if staged is None:
        return ""
    for name, desired in selected.items():
        if name in staged:
            continue
        flag = "+x" if desired == "100755" else "-x"
        res = proc.run([*git, "update-index", "--chmod=" + flag, "--", name],
                       timeout=proc.T_LOCAL, env=env)
        if res.returncode:
            return ""
    result = proc.run([*git, "write-tree"], timeout=proc.T_LOCAL, env=env)
    return result.stdout.strip() if not result.returncode else ""


def inspect_worktree(
    repo: Path,
    *,
    exclude_nested: set[str] | None = None,
    report_issues: bool = True,
    received: WipSnapshot | None = None,
) -> WorktreeInspection:
    """Inspect working tree + index into tree OIDs without mutating `.git/index`."""
    if git_ops.in_progress_operation(repo) is not None:
        return WorktreeInspection(ok=False, error="存在未完成的 rebase/merge 操作")
    if has_active_index_lock(repo):
        return WorktreeInspection(ok=False, error="存在活跃的 .git/index.lock")

    branch = _current_branch(repo)
    if not branch:
        return WorktreeInspection(ok=False, error="处于 detached HEAD 状态")

    head_oid = _rev_parse(repo, "HEAD") or ""
    head_tree_oid = _rev_parse(repo, "HEAD^{tree}") or ""
    git_dir = _resolve_git_dir(repo)
    if git_dir is None:
        return WorktreeInspection(ok=False, error="无法解析 .git 目录")

    with tempfile.TemporaryDirectory(prefix="codesync-wip-") as tmp:
        tmp_dir = Path(tmp)
        tmp_index = tmp_dir / "index"
        real_index = git_dir / "index"
        if real_index.is_file():
            try:
                shutil.copy2(real_index, tmp_index)
            except OSError as exc:
                return WorktreeInspection(ok=False, error=f"无法复制临时索引: {exc}")

        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(tmp_index)

        # 1. Capture current staged tree (empty tree if unborn and nothing staged).
        wt_staged = proc.run(
            ["git", "-C", str(repo), "write-tree"],
            timeout=proc.T_LOCAL,
            env=env,
        )
        if wt_staged.returncode != 0:
            return WorktreeInspection(ok=False, error="git write-tree (index) 失败")
        index_tree_oid = (wt_staged.stdout or "").strip()
        if not head_tree_oid:
            # Empty tree OID in SHA-1 Git (`git hash-object -t tree /dev/null`).
            head_tree_oid = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

        excludes_file: Path | None = None
        if not (repo / ".gitignore").exists():
            excludes_file = tmp_dir / "default.exclude"
            excludes_file.write_text(DEFAULT_SHADOW_EXCLUDES, encoding="utf-8")

        git_base = ["git", "-C", str(repo)]
        if excludes_file is not None:
            git_base += ["-c", f"core.excludesFile={excludes_file}"]

        # 2. Scan candidate dirty/untracked paths for reserved names & >95 MiB blobs.
        st_res = proc.run(
            [*git_base, "status", "--porcelain=v1", "-z", "--untracked-files=all"],
            timeout=proc.T_LOCAL,
            env=env,
        )
        if st_res.returncode != 0:
            return WorktreeInspection(ok=False, error="git status 扫描失败")

        reserved_paths: list[str] = []
        oversized: list[tuple[Path, int]] = []
        excluded_rels: list[str] = []
        records = iter((st_res.stdout or "").split("\0"))
        for record in records:
            if not record or len(record) < 4:
                continue
            xy = record[:2]
            rel = record[3:]
            if "R" in xy or "C" in xy:
                next(records, None)
            if reserved_names.applies() and any(
                reserved_names.is_reserved(part) for part in rel.split("/")
            ):
                reserved_paths.append(rel)
                excluded_rels.append(rel)
                continue
            full = repo.joinpath(*rel.split("/"))
            try:
                if full.is_file() and not full.is_symlink():
                    sz = full.stat().st_size
                    if sz > SHADOW_MAX_BLOB_BYTES:
                        oversized.append((full, sz))
                        excluded_rels.append(rel)
            except OSError:
                continue

        if report_issues and reserved_paths:
            followups.report_reserved_names(
                repo,
                [repo.joinpath(*r.split("/")) for r in reserved_paths],
                "影子同步已排除 Windows 保留名文件",
            )
        if report_issues and oversized:
            oversized.sort(key=lambda item: item[1], reverse=True)
            sample = "，".join(
                f"{p.relative_to(repo).as_posix()} ({sz / (1024 * 1024):.1f} MB)"
                for p, sz in oversized[:3]
            )
            followups.add(
                f"{repo.name} 含超过 95 MB 的大文件（已排除在影子同步外）",
                f"为防止触发 GitHub 100 MB 硬上限卡死仓库，以下文件未纳入自动同步：{sample}\n"
                "建议将其加入 .gitignore 或改用外部存储。",
                [f'git -C "{repo}" status --short'],
                "oversized-wip",
                identity=str(repo),
            )

        # 3. Stage everything eligible into the PRIVATE temp index.
        add_cmd = [
            *git_base, "add", "-A", "--", ".",
            *(f":(exclude,literal){rel}" for rel in excluded_rels),
        ]
        add_res = proc.run(add_cmd, timeout=proc.T_LOCAL, env=env)
        if add_res.returncode != 0:
            detail = ((add_res.stderr or add_res.stdout or "").strip().splitlines() or [""])[-1][:200]
            suffix = f"：{detail}" if detail else ""
            return WorktreeInspection(ok=False, error=f"临时索引 git add 失败{suffix}")

        # Unstage nested embedded repos & dirty submodule gitlinks in temp index.
        nested_to_reset = set(exclude_nested or set())
        for sub in git_ops._dirty_submodules(repo):
            nested_to_reset.add(sub)
        if nested_to_reset:
            reset_target = ["HEAD", "--"] if head_oid else ["--"]
            proc.run(
                ["git", "-C", str(repo), "reset", "-q", *reset_target, *sorted(nested_to_reset)],
                timeout=proc.T_QUICK,
                env=env,
            )

        wt_all = proc.run(
            ["git", "-C", str(repo), "write-tree"],
            timeout=proc.T_LOCAL,
            env=env,
        )
        if wt_all.returncode != 0:
            return WorktreeInspection(ok=False, error="git write-tree (worktree) 失败")
        worktree_tree_oid = (wt_all.stdout or "").strip()
        worktree_tree_oid = _portable_file_modes(
            repo, branch, head_oid, index_tree_oid, worktree_tree_oid, env, received,
        )
        if not worktree_tree_oid:
            return WorktreeInspection(ok=False, error="无法核实跨平台文件执行权限")
        empty_dirs = _find_empty_subdirs(repo, excludes_file)

    return WorktreeInspection(
        ok=True,
        branch=branch,
        head_oid=head_oid,
        head_tree_oid=head_tree_oid,
        worktree_tree_oid=worktree_tree_oid,
        index_tree_oid=index_tree_oid,
        empty_dirs=empty_dirs,
        oversized=oversized,
    )


def create_wip_commit(
    repo: Path,
    inspection: WorktreeInspection,
    *,
    parent_wip_oid: str = "",
) -> WipSnapshot | None:
    """Create a commit object in `.git/objects` without updating `HEAD`."""
    now_iso = datetime.now(timezone.utc).isoformat()
    host = socket.gethostname()
    meta = {
        "schema": WIP_SCHEMA,
        "base_head": inspection.head_oid,
        "branch": inspection.branch,
        "worktree_tree": inspection.worktree_tree_oid,
        "index_tree": inspection.index_tree_oid,
        "empty_dirs": list(inspection.empty_dirs),
        "machine": host,
        "timestamp": now_iso,
    }
    msg = f"{WIP_MARKER}: {host} ({inspection.branch})\n\n{json.dumps(meta, ensure_ascii=False, sort_keys=True)}\n"

    with tempfile.TemporaryDirectory(prefix="codesync-wipmsg-") as tmp:
        index_parent_oid = ""
        if (
            inspection.index_tree_oid
            and inspection.index_tree_oid != inspection.worktree_tree_oid
            and inspection.index_tree_oid != inspection.head_tree_oid
        ):
            # Attach an index tree commit as a parent (like `git stash`) so
            # staged-only blobs/trees are reachable and transferred on push/fetch.
            idx_msg_file = Path(tmp) / "INDEX_MSG"
            idx_msg_file.write_text("codesync-wip-index\n", encoding="utf-8")
            idx_cmd = ["git", "-C", str(repo), "commit-tree", inspection.index_tree_oid]
            if inspection.head_oid:
                idx_cmd += ["-p", inspection.head_oid]
            idx_cmd += ["-F", str(idx_msg_file)]
            idx_res = proc.run(idx_cmd, timeout=proc.T_QUICK)
            if idx_res.returncode != 0:
                idx_res = proc.run(
                    [
                        "git", "-C", str(repo),
                        "-c", "user.name=codesync",
                        "-c", "user.email=codesync@noreply.local",
                        *idx_cmd[3:],
                    ],
                    timeout=proc.T_QUICK,
                )
            cand_idx = (idx_res.stdout or "").strip()
            if idx_res.returncode or len(cand_idx) != 40:
                return None
            index_parent_oid = cand_idx

        msg_file = Path(tmp) / "COMMIT_MSG"
        msg_file.write_text(msg, encoding="utf-8")
        cmd = ["git", "-C", str(repo), "commit-tree", inspection.worktree_tree_oid]
        if inspection.head_oid:
            cmd += ["-p", inspection.head_oid]
        if index_parent_oid:
            cmd += ["-p", index_parent_oid]
        if (
            parent_wip_oid
            and parent_wip_oid not in {inspection.head_oid, index_parent_oid}
            and _rev_parse(repo, f"{parent_wip_oid}^{{commit}}")
        ):
            cmd += ["-p", parent_wip_oid]
        cmd += ["-F", str(msg_file)]
        r = proc.run(cmd, timeout=proc.T_QUICK)
        if r.returncode != 0:
            r = proc.run(
                [
                    "git", "-C", str(repo),
                    "-c", "user.name=codesync",
                    "-c", "user.email=codesync@noreply.local",
                    *cmd[3:],
                ],
                timeout=proc.T_QUICK,
            )
    oid = (r.stdout or "").strip()
    if r.returncode != 0 or len(oid) != 40:
        return None
    return WipSnapshot(
        oid=oid,
        base_head=inspection.head_oid,
        branch=inspection.branch,
        worktree_tree=inspection.worktree_tree_oid,
        index_tree=inspection.index_tree_oid,
        empty_dirs=inspection.empty_dirs,
        machine=host,
        timestamp=now_iso,
    )


def read_wip_commit(repo: Path, ref_or_oid: str) -> WipSnapshot | None:
    """Parse a `codesync-wip-v1` commit object if present and valid."""
    oid = _rev_parse(repo, f"{ref_or_oid}^{{commit}}")
    if not oid:
        return None
    r = proc.run(
        ["git", "-C", str(repo), "cat-file", "-p", oid],
        timeout=proc.T_QUICK,
    )
    if r.returncode != 0 or not r.stdout:
        return None
    header, sep, body = r.stdout.partition("\n\n")
    if not sep or not body.lstrip().startswith(WIP_MARKER):
        return None
    tree_oid = ""
    for line in header.splitlines():
        if line.startswith("tree "):
            tree_oid = line.removeprefix("tree ").strip()
            break
    lines = body.strip().splitlines()
    if len(lines) < 2:
        return None
    try:
        meta = json.loads(lines[-1])
    except json.JSONDecodeError:
        return None
    if not isinstance(meta, dict) or meta.get("schema") != WIP_SCHEMA:
        return None
    raw_empty = meta.get("empty_dirs") or []
    if not isinstance(raw_empty, list) or not all(
        isinstance(x, str) and _valid_rel_posix_path(x) for x in raw_empty
    ):
        return None
    worktree_tree = str(meta.get("worktree_tree") or tree_oid)
    index_tree = str(meta.get("index_tree") or worktree_tree)
    base_head = str(meta.get("base_head") or "")
    branch = str(meta.get("branch") or "")
    if (worktree_tree != tree_oid or not re.fullmatch("[0-9a-f]{40}", index_tree)
            or (base_head and not re.fullmatch("[0-9a-f]{40}", base_head))):
        return None
    return WipSnapshot(
        oid=oid,
        base_head=base_head,
        branch=branch,
        worktree_tree=worktree_tree,
        index_tree=index_tree,
        empty_dirs=tuple(sorted(set(raw_empty))),
        machine=str(meta.get("machine") or ""),
        timestamp=str(meta.get("timestamp") or ""),
    )


def _save_local_backup_ref(repo: Path, wip_oid: str) -> bool:
    if not wip_oid:
        return False
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    ref = f"{LOCAL_BACKUP_PREFIX}{stamp}-{wip_oid}"
    return not proc.run(["git", "-C", str(repo), "update-ref", ref, wip_oid], timeout=proc.T_QUICK).returncode


def published_exactly(repo: Path, draft: WipSnapshot, tip: str) -> bool:
    """A single published commit covers the draft, including its index state.

    An unrelated advance or an intermediate staged version is not evidence
    that the other writer finished. The caller must also verify the draft
    against its local ledger and obtain the tip from the actual remote.
    """
    if not tip or tip == draft.base_head or not draft.base_head:
        return False
    parents = proc.run(["git", "-C", str(repo), "rev-list", "--parents", "-1", tip],
                       timeout=proc.T_QUICK)
    if parents.returncode or parents.stdout.split() != [tip, draft.base_head]:
        return False
    return (_rev_parse(repo, tip + "^{tree}") == draft.worktree_tree
            and draft.index_tree in (draft.worktree_tree, _rev_parse(repo, draft.base_head + "^{tree}")))


def _same_content(a: WorktreeInspection, b: WorktreeInspection) -> bool:
    # A newly created empty directory does not change the user's files.
    return (a.ok and b.ok and a.branch == b.branch and a.head_oid == b.head_oid
            and a.worktree_tree_oid == b.worktree_tree_oid and a.index_tree_oid == b.index_tree_oid)


def _replace_snapshot(
    repo: Path, before: WorktreeInspection, worktree: str, index: str,
    *, previous: WipSnapshot | None, exclude_nested: set[str] | None,
) -> tuple[bool, str]:
    """Apply only a two-tree delta. Never force checkout an entire directory.

    The real index lock protects staging while Git verifies the old files and
    replaces changed paths. An ignored/untracked collision must stop the swap.
    Prepare both temporary indexes before touching a single tracked file.
    """
    git_dir = _resolve_git_dir(repo)
    changed = "工作区或暂存区在传输期间变化，保留现场"
    if not git_dir or not before.ok or before.oversized:
        return False, changed
    if not before.is_clean:
        if not (previous and previous.base_head == before.head_oid
                and previous.index_tree == before.index_tree_oid
                and previous.worktree_tree == before.worktree_tree_oid
                and _save_local_backup_ref(repo, previous.oid)):
            return False, "无法确认并备份上次草稿，保留现场"

    def run(tmp: Path, *args: str) -> bool:
        result = proc.run(
            ["git", "-C", str(repo), *args], timeout=proc.T_LOCAL,
            env={**os.environ, "GIT_INDEX_FILE": str(tmp.resolve())},
        )
        return result.returncode == 0

    lock = git_dir / "index.lock"
    try:
        with tempfile.TemporaryDirectory(prefix="codesync-swap-", dir=git_dir) as tmp:
            files, staged = Path(tmp) / "files", Path(tmp) / "staged"
            if not run(staged, "read-tree", index) or not run(files, "read-tree", before.worktree_tree_oid):
                return False, "无法验证快照索引"
            if not run(files, "update-index", "--really-refresh", "-q"):
                return False, changed
            current = inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False)
            if not _same_content(current, before) or current.oversized:
                return False, changed
            # Use Git's normal lock convention, including for linked worktrees.
            out = lock.open("xb")
            installed = False
            try:
                with out:
                    with staged.open("rb") as src:
                        shutil.copyfileobj(src, out)
                if (_current_branch(repo) != before.branch or (_rev_parse(repo, "HEAD") or "") != before.head_oid
                        or git_ops.in_progress_operation(repo) is not None):
                    return False, changed
                check = Path(tmp) / "check"
                if (git_dir / "index").exists():
                    shutil.copyfile(git_dir / "index", check)
                now = proc.run(["git", "-C", str(repo), "write-tree"], timeout=proc.T_LOCAL,
                               env={**os.environ, "GIT_INDEX_FILE": str(check.resolve())})
                if now.returncode or now.stdout.strip() != before.index_tree_oid:
                    return False, changed
                # Two-tree checkout may replace a path ignored by this machine.
                # Reject any newly introduced leaf that is already on disk.
                added = proc.run(
                    ["git", "-C", str(repo), "diff-tree", "--no-renames", "--diff-filter=A",
                     "--name-only", "-r", "-z", before.worktree_tree_oid, worktree],
                    timeout=proc.T_LOCAL,
                )
                if added.returncode or "\ufffd" in added.stdout:
                    return False, "无法核实新增文件范围"
                for name in added.stdout.split("\0"):
                    if name:
                        destination = _safe_repo_subpath(repo, name)
                        if destination is None or os.path.lexists(destination):
                            return False, "新增文件路径已被占用，保留现场"
                if not run(files, "read-tree", "-m", "-u", before.worktree_tree_oid, worktree):
                    return False, "文件已改变或存在路径冲突，未强制覆盖"
                os.replace(lock, git_dir / "index")
                installed = True
            finally:
                if not installed:
                    lock.unlink(missing_ok=True)
    except OSError:
        return False, "索引锁或文件访问失败，请复核现场"
    return True, ""


def _dissolve_known_draft_to_clean_head(
    repo: Path, previous: WipSnapshot | None, before: WorktreeInspection, exclude_nested: set[str] | None,
) -> bool:
    tree = before.head_tree_oid
    return _replace_snapshot(repo, before, tree, tree, previous=previous, exclude_nested=exclude_nested)[0]


def hydrate_snapshot(
    repo: Path,
    target: WipSnapshot,
    *,
    before: WorktreeInspection,
    prev_wip: WipSnapshot | None = None,
    exclude_nested: set[str] | None = None,
) -> tuple[bool, str]:
    """Apply an incoming private draft without resetting HEAD or unrelated files."""
    ok, error = _replace_snapshot(
        repo, before, target.worktree_tree, target.index_tree,
        previous=prev_wip, exclude_nested=exclude_nested,
    )
    if not ok:
        return False, error
    for rel in target.empty_dirs:
        sub = _safe_repo_subpath(repo, rel)
        if sub is not None:
            try:
                sub.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
    return True, ""


def is_repo_wip_synced(repo: Path, state_snapshot: dict | None = None) -> bool:
    """Fast local check: True when dirty worktree matches last published/applied WIP."""
    branch = _current_branch(repo)
    if not branch:
        return False
    state = state_snapshot if state_snapshot is not None else load_wip_state()
    entry = state.get("Entries", {}).get(_ledger_key(repo, branch))
    if not entry:
        return False
    insp = inspect_worktree(repo, report_issues=False)
    if not insp.ok or insp.is_clean:
        return False
    fp = insp.fingerprint
    return fp == (entry.get("last_applied_worktree_fingerprint")
                  or entry.get("last_published_worktree_fingerprint"))


@dataclass
class ShadowRepoOutcome:
    repo: Path
    ok: bool = True
    hydrated: bool = False
    published_wip: bool = False
    cleared_remote_wip: bool = False
    dissolved_stale_draft: bool = False
    conflict: bool = False
    yielded: bool = False
    oversized_count: int = 0
    detail: str = ""
    inspection: WorktreeInspection | None = field(default=None, repr=False)
    draft: str = ""
    project_key: str = ""
    source_key: str = ""
    sources: tuple[str, ...] = field(default=(), repr=False)


# The daemon can transmit another project's draft while a large full scan
# is in flight. Mutations of the same checkout are always serialized.
_guard_lock = threading.Lock()
_guards: dict[str, threading.RLock] = {}


def common_dir(repo: Path) -> Path:
    git_dir = _resolve_git_dir(repo)
    if git_dir is None:
        raise ValueError("无法解析工作树")
    common = git_dir / "commondir"
    if common.is_file():
        git_dir = git_dir / common.read_text(encoding="utf-8").strip()
    return git_dir.resolve(strict=True)


def fetch_guard(repo: Path):
    """All linked checkouts share the same Git reference store."""
    return repo_guard(common_dir(repo))


def repo_guard(repo: Path):
    with _guard_lock:
        return _guards.setdefault(normalize_repo_key(repo), threading.RLock())


def _serial(function):
    @wraps(function)
    def run(repo, *args, **kwargs):
        with repo_guard(repo):
            return function(repo, *args, **kwargs)
    return run


def _fetch(repo: Path, route: wip_store.Route, do_pull: bool, links: bool = False) -> None:
    layout = []
    if links and do_pull:
        from codesync.linked import PREFIX, CACHE
        layout = [f"+{route.ref(PREFIX)}*:{CACHE}*"]
    heads = "+refs/heads/*:refs/remotes/origin/*"
    drafts = f"+{route.ref(REMOTE_WIP_PREFIX)}*:{LOCAL_REMOTE_WIP_PREFIX}*"
    if do_pull and route.separate:
        route.fetch(repo, drafts, *layout)
        fetch = proc.run(
            ["git", "-C", str(repo), "fetch", "--quiet", "--prune", "origin", heads],
            timeout=proc.T_NET_LONG,
        )
        if fetch.returncode:
            raise wip_store.Unavailable("正式分支拉取失败")
    elif do_pull:
        route.fetch(repo, heads, drafts, *layout)
    else:
        route.fetch(repo, drafts, *layout)


@_serial
def sync_repo_shadow(
    repo: Path,
    *,
    do_pull: bool = True,
    do_push: bool = True,
    pushable: bool = True,
    skip_wip: bool = False,
    rebase: bool = True,
    exclude_nested: set[str] | None = None,
    inventory: wip_store.Inventory | None = None,
    safe_resume: bool = False,
    links: bool = False,
    fetched: set[tuple[Path, wip_store.Route]] | None = None,
) -> ShadowRepoOutcome:
    """Full single-repo reconciliation in Shadow WIP mode (`pull` + `wip` + `push`)."""
    if safe_resume:
        do_push = False
        if not do_pull or skip_wip or not pushable:
            return ShadowRepoOutcome(repo=repo, ok=False, detail="当前工作区未启用私有草稿")
    if git_ops.in_progress_operation(repo) is not None:
        op_name = git_ops.in_progress_operation(repo)
        return ShadowRepoOutcome(
            repo=repo, ok=False, detail=f"存在未完成的 {op_name}，已跳过",
        )
    if has_active_index_lock(repo):
        return ShadowRepoOutcome(
            repo=repo, ok=False, detail="存在活跃的 .git/index.lock，稍后重试",
        )

    origin = git_ops.origin_url(repo)
    if not origin:
        return ShadowRepoOutcome(repo=repo, ok=True, detail="无 origin")

    branch = _current_branch(repo)
    if not branch:
        return ShadowRepoOutcome(
            repo=repo, ok=False, detail="处于 detached HEAD 状态，已跳过同步",
        )

    managed = workarea.is_inside(repo)
    if (managed != workarea.private_branch(branch)
            or managed and (skip_wip or not pushable or branch != workarea.branch(repo.name)
                            or not workarea.valid(repo.parent))):
        return ShadowRepoOutcome(repo=repo, ok=False, detail="无法确认后台工作树，保留本地内容")
    if do_push and pushable and not managed:
        try:
            wip_store.guard_formal_push(repo)
        except wip_store.Unavailable as exc:
            return ShadowRepoOutcome(repo=repo, ok=False, detail=str(exc))

    if skip_wip or not pushable:
        if do_pull:
            pull_res = git_ops._run_one(repo, "pull", rebase=rebase)
            if not pull_res.ok:
                return ShadowRepoOutcome(repo=repo, ok=False, detail=pull_res.detail)
        if do_push and pushable:
            push_res = git_ops._run_one(repo, "push")
            if not push_res.ok:
                return ShadowRepoOutcome(repo=repo, ok=False, detail=push_res.detail)
        return ShadowRepoOutcome(repo=repo, ok=True)

    insp = inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=True)
    if not insp.ok:
        return ShadowRepoOutcome(repo=repo, ok=False, detail=insp.error)

    outcome = ShadowRepoOutcome(repo=repo, oversized_count=len(insp.oversized))
    key = _ledger_key(repo, branch)
    wip_state = load_wip_state()
    ledger = dict(wip_state.get("Entries", {}).get(key) or {})

    # Only the latest acknowledged snapshot authorizes replacement. Editing
    # back to the contents of an older publication is a real local change.
    synced_fps = {ledger.get("last_applied_worktree_fingerprint")
                  or ledger.get("last_published_worktree_fingerprint")}
    is_clean = insp.is_clean
    is_synced_draft = (not is_clean) and (insp.fingerprint in synced_fps)
    is_unsynced_local = (not is_clean) and (not is_synced_draft)

    prev_wip_oid = str(
        ledger.get("last_applied_wip_oid") or ledger.get("last_published_wip_oid") or ""
    )
    prev_wip = read_wip_commit(repo, prev_wip_oid) if prev_wip_oid else None

    # Resolve and fetch before changing any local files. A failed lookup or
    # failed fetch must never make a stale local ref look authoritative.
    if not do_pull and not do_push:
        return outcome
    try:
        route = (inventory or wip_store.Inventory()).resolve(origin)
        tip_ref = f"refs/remotes/origin/{branch}"
        if do_pull or not is_clean or managed:
            shared = common_dir(repo)
            with fetch_guard(repo):
                group = (shared, route)
                # Within one full pass all linked checkouts use identical
                # wildcard refspecs. Don't race dozens of git fetch --prune.
                if not (do_pull and fetched is not None and group in fetched):
                    _fetch(repo, route, do_pull, links)
                    if do_pull and fetched is not None:
                        fetched.add(group)
                if managed:
                    private_key, initial_tip = workarea.read_tip(repo, route)
                    tip_ref = workarea.TIP_CACHE + private_key
    except wip_store.Unavailable as exc:
        return ShadowRepoOutcome(repo=repo, ok=False, detail=str(exc))
    except (OSError, ValueError):
        return ShadowRepoOutcome(repo=repo, ok=False, detail="暂时无法读取远端或共享引用，已保留本地内容")

    rem_wip_ref = local_remote_wip_ref(branch)
    expected = _rev_parse(repo, rem_wip_ref) or ""
    remote_wip = read_wip_commit(repo, expected) if expected else None
    if expected and (not remote_wip or remote_wip.branch != branch):
        return ShadowRepoOutcome(repo=repo, ok=False, detail="远端草稿格式或分支异常，已停止同步")

    def clear_ledger(st: dict) -> None:
        st["Entries"].pop(key, None)

    def record_applied(current: WorktreeInspection, draft: WipSnapshot) -> None:
        def save(st: dict) -> None:
            st["Entries"][key] = {
                **dict(st["Entries"].get(key) or {}),
                "last_applied_wip_oid": draft.oid,
                "last_applied_worktree_fingerprint": current.fingerprint,
                "base_head_oid": current.head_oid,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        update_wip_state(save)
        from codesync.checkpoint import pending_ref
        proc.run(["git", "-C", str(repo), "update-ref", "-d", pending_ref(branch), draft.oid],
                 timeout=proc.T_QUICK)

    def review(detail: str) -> ShadowRepoOutcome:
        return ShadowRepoOutcome(repo=repo, ok=False, detail=detail)

    if (branch != insp.branch or _current_branch(repo) != branch or git_ops.origin_url(repo) != origin
            or _rev_parse(repo, "HEAD") != insp.head_oid or git_ops.in_progress_operation(repo) is not None
            or has_active_index_lock(repo)):
        return review("项目、分支或索引在传输期间变化，已保留本机内容")

    # The reply to a successful upload may have been lost, or an independent
    # checkout may contain exactly the same draft. Verify both trees once.
    if (remote_wip and not is_clean and prev_wip_oid != remote_wip.oid
            and remote_wip.base_head == insp.head_oid and not insp.oversized
            and remote_wip.worktree_tree == insp.worktree_tree_oid
            and remote_wip.index_tree == insp.index_tree_oid):
        if not _same_content(insp, inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False)):
            return review("确认草稿时本地内容变化，稍后重试")
        record_applied(insp, remote_wip)
        prev_wip, prev_wip_oid = remote_wip, remote_wip.oid
        synced_fps = {insp.fingerprint}
        is_synced_draft, is_unsynced_local = True, False

    def preserve_conflict() -> ShadowRepoOutcome:
        outcome.conflict = True
        if managed and is_clean:
            if do_push and pushable:
                try:
                    workarea.backup(repo, route, private_key, insp.head_oid)
                except wip_store.Unavailable as exc:
                    return ShadowRepoOutcome(repo=repo, ok=False, conflict=True, detail=str(exc))
            outcome.detail = "后台开发提交已分叉，保留双方版本"
            return outcome
        if do_push and pushable:
            local_snap = create_wip_commit(repo, insp, parent_wip_oid=prev_wip_oid)
            if not local_snap:
                return ShadowRepoOutcome(repo=repo, ok=False, conflict=True, detail="冲突快照创建失败")
            ref = conflict_wip_ref(branch, local_snap.oid)
            try:
                route.push(repo, ref, local_snap.oid, expected="")
            except wip_store.Unavailable as exc:
                return ShadowRepoOutcome(repo=repo, ok=False, conflict=True, detail=str(exc))
        followups.add(
            f"{repo.name} 存在跨机未提交草稿冲突",
            "远端与本机均有修改，未覆盖工作区。请对比后手动合并。",
            [f'git -C "{repo}" status --short --branch', f'git -C "{repo}" diff {rem_wip_ref}'],
            "wip-conflict", identity=str(repo),
        )
        return outcome

    if managed and initial_tip != insp.head_oid:
        # Even an entirely committed local change needs a private recovery
        # point when another device advanced the same workspace separately.
        local_behind = _is_ancestor(repo, insp.head_oid, initial_tip)
        if not local_behind and (not _is_ancestor(repo, initial_tip, insp.head_oid)
                                 or (remote_wip and expected != prev_wip_oid)):
            return preserve_conflict()
        if local_behind and not do_pull:
            if is_unsynced_local:
                return preserve_conflict()
            return review("私有开发提交已前进，请先核对接收")
    if not remote_wip and prev_wip_oid and not is_clean:
        if not do_pull:
            # A flush cannot resurrect a remote discard or consume a deletion.
            return outcome if is_synced_draft else preserve_conflict()
        if not is_synced_draft:
            return preserve_conflict()
        try:
            archived = route.retired(repo, prev_wip_oid)
        except wip_store.Unavailable as exc:
            return review(str(exc))
        # Older clients did not write retirement markers. Exact incorporation
        # in a verified fast-forward commit is also sufficient evidence.
        target = _rev_parse(repo, tip_ref)
        covered = (target and target != insp.head_oid and _is_ancestor(repo, insp.head_oid, target)
                   and _rev_parse(repo, target + "^{tree}") == insp.worktree_tree_oid)
        if not archived and not covered:
            return review("旧草稿不在活动引用中且无法确认归档，未覆盖或重新发布")
        if not _dissolve_known_draft_to_clean_head(repo, prev_wip, insp, exclude_nested):
            return review("工作区已变化，保留本机草稿")
        outcome.dissolved_stale_draft = True
        update_wip_state(clear_ledger)
        previous_head = insp.head_oid
        insp = inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False)
        if not insp.is_clean or insp.head_oid != previous_head or insp.branch != branch:
            return review("旧草稿已备份，工作区再次变化")
        is_clean, is_synced_draft = True, False
        prev_wip, prev_wip_oid = None, ""
    elif not remote_wip and prev_wip_oid and is_clean and do_pull:
        update_wip_state(clear_ledger)
        prev_wip, prev_wip_oid = None, ""

    if do_pull and is_unsynced_local and remote_wip and remote_wip.oid != prev_wip_oid:
        # Fetching a newer formal commit must not autostash or rebase over a
        # genuine simultaneous draft. Preserve the exact pre-merge version.
        if (remote_wip.base_head != insp.head_oid or remote_wip.fingerprint != insp.fingerprint) and not (
            remote_wip.base_head == insp.head_oid and remote_wip.carries_no_file_changes(insp.head_tree_oid)
        ):
            return preserve_conflict()
    if do_pull and safe_resume and (not _same_content(
        insp, inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False),
    ) or insp.oversized):
        return ShadowRepoOutcome(repo=repo, ok=False, detail="本地修改未稳定或无法完整传输，保留现场")

    covered_by_tip = False
    if do_pull:
        remote_branch_oid = _rev_parse(repo, tip_ref)
        # The source may have slept immediately after pushing its commit.
        # Never consume an unknown snapshot, independent edit or staged delta.
        covered_by_tip = bool(
            remote_wip and remote_wip.oid == prev_wip_oid and remote_branch_oid
            and not insp.oversized and (is_clean or is_synced_draft)
            and insp.head_oid in (remote_branch_oid, remote_wip.base_head)
            and published_exactly(repo, remote_wip, remote_branch_oid)
        )
        if remote_branch_oid and insp.head_oid and remote_branch_oid != insp.head_oid:
            local_is_behind_only = _is_ancestor(repo, insp.head_oid, remote_branch_oid)
            remote_is_behind_only = _is_ancestor(repo, remote_branch_oid, insp.head_oid)

            if managed and not (local_is_behind_only or remote_is_behind_only):
                return preserve_conflict()
            if safe_resume and (not local_is_behind_only or is_unsynced_local):
                return review("本机有独立修改或分支分叉，需要复核")
            if (safe_resume and remote_wip and remote_wip.base_head != remote_branch_oid
                    and not covered_by_tip):
                return review("远端草稿基线不同，未确认是否已收尾")
            if not remote_is_behind_only and not is_clean:
                # A formal commit on another machine is not proof that it
                # contains an outstanding draft. Never autostash dirty work.
                if is_unsynced_local:
                    return preserve_conflict()
                if not covered_by_tip and not (
                    local_is_behind_only and remote_wip and remote_wip.oid != prev_wip_oid
                    and remote_wip.base_head == remote_branch_oid
                ):
                    return review("远端正式提交前进，仍有未收尾草稿，已保留双方版本")
            if (not _same_content(insp, inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False))
                    or _rev_parse(repo, tip_ref) != remote_branch_oid
                    or (covered_by_tip and _rev_parse(repo, rem_wip_ref) != expected)
                    or git_ops.origin_url(repo) != origin):
                return ShadowRepoOutcome(repo=repo, ok=False, detail="拉取期间本地工作区或远端记录变化，已停止对齐")
            if local_is_behind_only:
                # Remote branch moved forward!
                if is_synced_draft:
                    # Tuesday-morning case: dissolve already-uploaded old draft cleanly.
                    if _dissolve_known_draft_to_clean_head(repo, prev_wip, insp, exclude_nested):
                        outcome.dissolved_stale_draft = True
                        is_clean = True
                        is_synced_draft = False
                    else:
                        return ShadowRepoOutcome(repo=repo, ok=False, detail="本地草稿已变化，保留现场")
                if is_clean:
                    ff = proc.run(
                        ["git", "-C", str(repo), "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", remote_branch_oid],
                        timeout=proc.T_LOCAL,
                    )
                    if ff.returncode != 0:
                        return ShadowRepoOutcome(
                            repo=repo, ok=False,
                            detail=git_ops._short_err(ff.stderr or "", ff.stdout or ""),
                        )
                else:
                    return review("本地改动尚未安全保存")
            elif not remote_is_behind_only:
                if not is_clean:
                    return review("仅在工作区干净时处理分叉的正式提交")
                pull_res = git_ops._run_one(repo, "pull", rebase=rebase)
                if not pull_res.ok:
                    return ShadowRepoOutcome(repo=repo, ok=False, detail=pull_res.detail)

            # Re-inspect after HEAD moved.
            insp = inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False)
            if not insp.ok:
                return ShadowRepoOutcome(repo=repo, ok=False, detail=insp.error)
            is_clean = insp.is_clean
            is_synced_draft = (not is_clean) and (insp.fingerprint in synced_fps)
            is_unsynced_local = (not is_clean) and (not is_synced_draft)

    # 2. Reconcile remote Shadow WIP snapshot for current branch.
    should_delete_remote_wip = False
    if (
        remote_wip is not None
        and remote_wip.base_head == insp.head_oid
        and remote_wip.carries_no_file_changes(insp.head_tree_oid)
    ):
        # Legacy empty-dir-only draft (<= v2.40.6): nothing to hydrate and nothing
        # to conflict with. Clean machines retire it; dirty ones overwrite it.
        remote_wip = None
        should_delete_remote_wip = True

    known_oids = {prev_wip_oid}
    if not do_pull and remote_wip and not is_clean and remote_wip.oid not in known_oids:
        if is_unsynced_local:
            return preserve_conflict()
        # Flush must not republish a previously synced draft over a newer one.
        return outcome

    if do_pull and remote_wip is not None:
        if remote_wip.base_head and insp.head_oid and remote_wip.base_head != insp.head_oid:
            if remote_wip.oid in known_oids and _is_ancestor(repo, remote_wip.base_head, insp.head_oid):
                should_delete_remote_wip = True
            elif not is_clean:
                # A different base does not prove this machine incorporated
                # another writer's draft. Never retire an unseen snapshot.
                return preserve_conflict()
            else:
                return review("私有草稿与正式分支基线不同，请先核对")
        elif remote_wip.base_head == insp.head_oid:
            if remote_wip.oid in known_oids:
                if is_clean:
                    # This machine already had this WIP and user deliberately cleaned/reverted it!
                    should_delete_remote_wip = True
            else:
                # Brand-new WIP snapshot from another machine!
                if is_clean or is_synced_draft:
                    ok, msg = hydrate_snapshot(
                        repo, remote_wip, before=insp, prev_wip=prev_wip, exclude_nested=exclude_nested,
                    )
                    if not ok:
                        return ShadowRepoOutcome(repo=repo, ok=False, detail=msg)
                    outcome.hydrated = True
                    insp = inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False,
                                            received=remote_wip)
                    if (not insp.ok or insp.branch != branch or insp.head_oid != remote_wip.base_head
                            or insp.worktree_tree_oid != remote_wip.worktree_tree
                            or insp.index_tree_oid != remote_wip.index_tree):
                        return ShadowRepoOutcome(repo=repo, ok=False, detail="草稿写回后又有修改，未确认接收")
                    record_applied(insp, remote_wip)
                    is_clean = insp.is_clean
                    is_synced_draft = not is_clean
                    is_unsynced_local = False
                else:
                    return preserve_conflict()

    if safe_resume:
        if (not is_clean and not outcome.hydrated and (
                not remote_wip or remote_wip.base_head != insp.head_oid
                or remote_wip.worktree_tree != insp.worktree_tree_oid
                or remote_wip.index_tree != insp.index_tree_oid
        )) or (is_clean and remote_wip is not None and not (
            covered_by_tip and insp.head_oid == remote_branch_oid and insp.head_tree_oid == remote_wip.worktree_tree
        )) or (not remote_branch_oid and not (repo / ".git").is_file()):
            return ShadowRepoOutcome(repo=repo, ok=False, detail="当前草稿或正式版本尚未确认，保留本机内容")

    # 3. Push formal branch commits (if ahead) and publish/clean Shadow WIP ref.
    if do_push and pushable:
        need_publish = not is_clean and not outcome.conflict and (
            is_unsynced_local or remote_wip is None
            or remote_wip.worktree_tree != insp.worktree_tree_oid
            or remote_wip.index_tree != insp.index_tree_oid
        )

        def publish_draft(oid: str) -> None:
            if managed:
                workarea.advance(repo, route, private_key, initial_tip, insp.head_oid,
                                 draft=oid, expected=expected)
            else:
                route.push(repo, remote_wip_ref(branch), oid, expected=expected)

        if managed:
            if not do_pull and is_clean and initial_tip != insp.head_oid and remote_wip:
                if remote_wip.oid != prev_wip_oid or not published_exactly(repo, remote_wip, insp.head_oid):
                    return preserve_conflict()
                should_delete_remote_wip = True
            if not need_publish and not (should_delete_remote_wip and is_clean):
                try:
                    workarea.advance(repo, route, private_key, initial_tip, insp.head_oid)
                except wip_store.Unavailable as exc:
                    return review(str(exc))
        else:
            push_res = git_ops._run_one(repo, "push")
            if not push_res.ok:
                return ShadowRepoOutcome(repo=repo, ok=False, detail=push_res.detail)

        if should_delete_remote_wip and is_clean:
            if not _same_content(insp, inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False)):
                return ShadowRepoOutcome(repo=repo, ok=False, detail="拉取期间本地工作区变化，保留远端草稿")
            try:
                publish_draft("")
            except wip_store.Unavailable as exc:
                return ShadowRepoOutcome(repo=repo, ok=False, detail=str(exc))
            proc.run(["git", "-C", str(repo), "update-ref", "-d", rem_wip_ref, expected], timeout=proc.T_QUICK)
            outcome.cleared_remote_wip = True

            update_wip_state(clear_ledger)
        elif not is_clean and not outcome.conflict:
            if need_publish:
                parent_oid = remote_wip.oid if (remote_wip and remote_wip.base_head == insp.head_oid) else prev_wip_oid
                snap = create_wip_commit(repo, insp, parent_wip_oid=parent_oid)
                if snap is None:
                    return ShadowRepoOutcome(repo=repo, ok=False, detail="创建影子快照失败")
                try:
                    publish_draft(snap.oid)
                except wip_store.Unavailable as exc:
                    return ShadowRepoOutcome(repo=repo, ok=False, detail=str(exc))
                proc.run(["git", "-C", str(repo), "update-ref", rem_wip_ref, snap.oid], timeout=proc.T_QUICK)
                outcome.published_wip = True

                def save_published(st: dict) -> None:
                    st["Entries"][key] = {
                        "last_published_wip_oid": snap.oid,
                        "last_published_worktree_fingerprint": insp.fingerprint,
                        "last_applied_wip_oid": snap.oid,
                        "last_applied_worktree_fingerprint": insp.fingerprint,
                        "base_head_oid": insp.head_oid,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                update_wip_state(save_published)

    outcome.inspection = insp
    outcome.project_key = route.project_key
    outcome.source_key = wip_store.source_key(origin)
    if route.target:
        outcome.sources = tuple(n.casefold() for n in (route.source_name, route.target.full_name) if n)
    if not insp.is_clean:
        outcome.draft = (snap.oid if outcome.published_wip else (remote_wip.oid if remote_wip else ""))
    return outcome


def parallel_shadow_sync(
    pull_repos: list[Path],
    pushable_set: set[Path],
    *,
    max_workers: int,
    skip_names: set[str] | None = None,
    do_pull: bool = True,
    do_push: bool = True,
    rebase: bool = True,
    exclude_map: dict[Path, set[str]] | None = None,
    link_config=None,
    receive_only: bool = False,
) -> list[ShadowRepoOutcome]:
    """Run Shadow WIP sync across repositories in parallel with retry on transient error."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    skipped = git_ops.excluded_checkouts(pull_repos, skip_names or set())
    total = len(pull_repos)
    if total == 0:
        output.detail("(无 repo 可操作)")
        return []

    width = len(str(total))
    done = 0
    quiet_count = 0
    outcomes: list[ShadowRepoOutcome] = []
    lock = threading.Lock()

    inventory = wip_store.Inventory()
    fetched: set[tuple[Path, wip_store.Route]] = set()

    def run_single(repo: Path) -> ShadowRepoOutcome:
        from codesync import daemon as daemon_mod
        if daemon_mod.should_abort_background_sync():
            return ShadowRepoOutcome(repo=repo, ok=True, yielded=True)
        result = sync_repo_shadow(
            repo,
            do_pull=do_pull,
            do_push=do_push,
            pushable=(repo in pushable_set),
            skip_wip=(repo.name in skipped),
            inventory=inventory,
            fetched=fetched,
            links=link_config is not None,
            safe_resume=receive_only,
            rebase=rebase,
            exclude_nested=(exclude_map or {}).get(repo),
        )
        if do_pull and repo in pushable_set and repo.name not in skipped:
            from codesync import continuity
            continuity.observed(result)
        return result

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(run_single, r): r for r in pull_repos}
        for fut in as_completed(futures):
            res = fut.result()
            with lock:
                done += 1
                idx = done
                outcomes.append(res)
            if res.yielded:
                continue
            active_event = (
                res.hydrated or res.published_wip or res.cleared_remote_wip
                or res.dissolved_stale_draft or res.conflict or not res.ok
            )
            if not active_event:
                quiet_count += 1
                continue
            name = res.repo.name
            if not res.ok or res.conflict:
                tag = output.hilite("✗" if not res.ok else "⚠", "red" if not res.ok else "yellow")
                note = res.detail or ("跨机草稿冲突，已保留双方现场" if res.conflict else "")
                output.info(f"  [{idx:>{width}}/{total}] {tag} {name}  {output.hilite(note, 'yellow')}")
            else:
                tags: list[str] = []
                if res.dissolved_stale_draft:
                    tags.append("旧草稿已消融")
                if res.hydrated:
                    tags.append("已铺回远端草稿")
                if res.published_wip:
                    tags.append("已上传影子草稿")
                if res.cleared_remote_wip:
                    tags.append("已清理过期远端草稿")
                extra = f"  {output.hilite(' · '.join(tags), 'cyan')}" if tags else ""
                output.info(f"  [{idx:>{width}}/{total}] {output.hilite('✓', 'green')} {name}{extra}")

    if link_config and do_pull and (do_push or receive_only) and not any(o.yielded for o in outcomes):
        from codesync.linked import reconcile_batch
        outcomes.extend(reconcile_batch(link_config, inventory, outcomes, fetched, receive_only=receive_only))
    if quiet_count:
        output.detail(f"  · {quiet_count} 个 repo 已同步且草稿无变化")
    return outcomes
