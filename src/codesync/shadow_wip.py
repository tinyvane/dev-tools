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
   is backed up to `refs/codesync/wip-conflict/<host>-<branch_key>` and surfaced.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import stat
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from codesync import followups, git_ops, output, paths, proc, reserved_names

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
    if not rel or "\\" in rel or "\x00" in rel or rel.startswith("/"):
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


def inspect_worktree(
    repo: Path,
    *,
    exclude_nested: set[str] | None = None,
    report_issues: bool = True,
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
            if idx_res.returncode == 0 and len(cand_idx) == 40:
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
    if len(worktree_tree) != 40 or len(index_tree) != 40:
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


def _tree_paths(repo: Path, tree_oid: str) -> set[str] | None:
    if not tree_oid or tree_oid == "4b825dc642cb6eb9a060e54bf8d69288fbee4904":
        return set()
    r = proc.run(
        ["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "-z", tree_oid],
        timeout=proc.T_LOCAL,
    )
    if r.returncode != 0:
        return None
    return {p for p in (r.stdout or "").split("\0") if p}


def _save_local_backup_ref(repo: Path, wip_oid: str) -> None:
    if not wip_oid:
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    ref = f"{LOCAL_BACKUP_PREFIX}{stamp}-{wip_oid[:8]}"
    proc.run(["git", "-C", str(repo), "update-ref", ref, wip_oid], timeout=proc.T_QUICK)


def _unlink_safe(path: Path, stop_at: Path) -> None:
    try:
        if path.is_symlink() or path.is_file():
            try:
                path.unlink()
            except PermissionError:
                os.chmod(path, stat.S_IWRITE)
                path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return
    parent = path.parent
    while parent != stop_at and stop_at in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def _dissolve_known_draft_to_clean_head(repo: Path, prev_wip: WipSnapshot | None, head_tree: str) -> bool:
    """Cleanly dissolve an already-synced draft back to `HEAD` so branch FF succeeds."""
    head_paths = _tree_paths(repo, head_tree)
    if head_paths is None:
        return False
    prev_paths = _tree_paths(repo, prev_wip.worktree_tree) if prev_wip else set()
    if prev_paths is None:
        return False

    if prev_wip:
        _save_local_backup_ref(repo, prev_wip.oid)
        for rel in prev_paths - head_paths:
            target = _safe_repo_subpath(repo, rel)
            if target is not None:
                _unlink_safe(target, repo)
        for rel in prev_wip.empty_dirs:
            target = _safe_repo_subpath(repo, rel)
            if target is not None and target.is_dir():
                try:
                    target.rmdir()
                except OSError:
                    pass

    r = proc.run(
        ["git", "-C", str(repo), "reset", "--hard", "-q", "HEAD"],
        timeout=proc.T_LOCAL,
    )
    return r.returncode == 0


def hydrate_snapshot(
    repo: Path,
    target: WipSnapshot,
    *,
    prev_wip: WipSnapshot | None = None,
    head_tree_oid: str = "",
) -> tuple[bool, str]:
    """Materialize `target` into working tree + `.git/index` without moving `HEAD`."""
    target_paths = _tree_paths(repo, target.worktree_tree)
    head_paths = _tree_paths(repo, head_tree_oid)
    prev_paths = _tree_paths(repo, prev_wip.worktree_tree) if prev_wip else set()
    if target_paths is None or head_paths is None or prev_paths is None:
        return False, "无法读取快照目录树"

    if prev_wip:
        _save_local_backup_ref(repo, prev_wip.oid)

    # 1. Remove files that existed in HEAD or previous synced WIP but are deleted in target.
    for rel in (head_paths | prev_paths) - target_paths:
        sub = _safe_repo_subpath(repo, rel)
        if sub is not None:
            _unlink_safe(sub, repo)

    if prev_wip:
        keep_empty = set(target.empty_dirs)
        for rel in prev_wip.empty_dirs:
            if rel not in keep_empty:
                sub = _safe_repo_subpath(repo, rel)
                if sub is not None and sub.is_dir():
                    try:
                        sub.rmdir()
                    except OSError:
                        pass

    # 2. Materialize all files in target.worktree_tree via private temp index.
    with tempfile.TemporaryDirectory(prefix="codesync-hydrate-") as tmp:
        tmp_index = Path(tmp) / "index"
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(tmp_index)
        rt = proc.run(
            ["git", "-C", str(repo), "read-tree", target.worktree_tree],
            timeout=proc.T_LOCAL,
            env=env,
        )
        if rt.returncode != 0:
            return False, "git read-tree (worktree) 失败"
        co = proc.run(
            ["git", "-C", str(repo), "checkout-index", "-a", "-f"],
            timeout=proc.T_LOCAL,
            env=env,
        )
        if co.returncode != 0:
            return False, f"git checkout-index 失败: {(co.stderr or '').strip()[:100]}"

    # 3. Restore exact staged state into the REAL `.git/index` without touching `HEAD`.
    idx = proc.run(
        ["git", "-C", str(repo), "read-tree", target.index_tree],
        timeout=proc.T_LOCAL,
    )
    if idx.returncode != 0:
        return False, "恢复暂存区索引失败"
    proc.run(
        ["git", "-C", str(repo), "update-index", "-q", "--refresh"],
        timeout=proc.T_LOCAL,
    )

    # 4. Recreate empty subdirectories recorded in snapshot metadata.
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
    return fp in {
        entry.get("last_published_worktree_fingerprint"),
        entry.get("last_applied_worktree_fingerprint"),
    }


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


def sync_repo_shadow(
    repo: Path,
    *,
    do_pull: bool = True,
    do_push: bool = True,
    pushable: bool = True,
    skip_wip: bool = False,
    rebase: bool = True,
    exclude_nested: set[str] | None = None,
) -> ShadowRepoOutcome:
    """Full single-repo reconciliation in Shadow WIP mode (`pull` + `wip` + `push`)."""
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

    if skip_wip:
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

    synced_fps = {
        fp for fp in (
            ledger.get("last_published_worktree_fingerprint"),
            ledger.get("last_applied_worktree_fingerprint"),
        ) if fp
    }
    is_clean = insp.is_clean
    is_synced_draft = (not is_clean) and (insp.fingerprint in synced_fps)
    is_unsynced_local = (not is_clean) and (not is_synced_draft)

    prev_wip_oid = str(
        ledger.get("last_applied_wip_oid") or ledger.get("last_published_wip_oid") or ""
    )
    prev_wip = read_wip_commit(repo, prev_wip_oid) if prev_wip_oid else None

    # 1. Fetch formal branches + hidden WIP refs in one network round-trip.
    if do_pull:
        fetch = proc.run(
            [
                "git", "-C", str(repo), "fetch", "--prune", "--quiet", "origin",
                "+refs/heads/*:refs/remotes/origin/*",
                f"+{REMOTE_WIP_PREFIX}*:{LOCAL_REMOTE_WIP_PREFIX}*",
            ],
            timeout=proc.T_NET_LONG,
        )
        if fetch.returncode != 0:
            err = git_ops._short_err(fetch.stderr or "", fetch.stdout or "")
            return ShadowRepoOutcome(repo=repo, ok=False, detail=err or "git fetch 失败")

        remote_branch_oid = _rev_parse(repo, f"refs/remotes/origin/{branch}")
        if remote_branch_oid and insp.head_oid and remote_branch_oid != insp.head_oid:
            local_is_behind_only = _is_ancestor(repo, insp.head_oid, remote_branch_oid)
            remote_is_behind_only = _is_ancestor(repo, remote_branch_oid, insp.head_oid)

            if local_is_behind_only:
                # Remote branch moved forward!
                if is_synced_draft:
                    # Tuesday-morning case: dissolve already-uploaded old draft cleanly.
                    if _dissolve_known_draft_to_clean_head(repo, prev_wip, insp.head_tree_oid):
                        outcome.dissolved_stale_draft = True
                        is_clean = True
                        is_synced_draft = False
                if is_clean:
                    ff = proc.run(
                        ["git", "-C", str(repo), "merge", "--ff-only", "--quiet", f"refs/remotes/origin/{branch}"],
                        timeout=proc.T_LOCAL,
                    )
                    if ff.returncode != 0:
                        return ShadowRepoOutcome(
                            repo=repo, ok=False,
                            detail=git_ops._short_err(ff.stderr or "", ff.stdout or ""),
                        )
                else:
                    # Genuine unsynced local edits + remote formal commit -> pull --rebase --autostash
                    pull_res = git_ops._run_one(repo, "pull", rebase=rebase)
                    if not pull_res.ok:
                        return ShadowRepoOutcome(repo=repo, ok=False, detail=pull_res.detail)
            elif not remote_is_behind_only:
                # Formal commits diverged across machines -> pull --rebase --autostash
                if is_synced_draft:
                    _dissolve_known_draft_to_clean_head(repo, prev_wip, insp.head_tree_oid)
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
    if not do_pull and do_push and pushable and not is_clean:
        # Push-only / daemon flush: still probe remote WIP refs so we never
        # overwrite another machine's newer draft without conflict detection.
        proc.run(
            [
                "git", "-C", str(repo), "fetch", "--prune", "--quiet", "origin",
                f"+{REMOTE_WIP_PREFIX}*:{LOCAL_REMOTE_WIP_PREFIX}*",
            ],
            timeout=proc.T_NET_LONG,
        )

    rem_wip_ref = local_remote_wip_ref(branch)
    remote_wip = read_wip_commit(repo, rem_wip_ref)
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

    if not do_pull and do_push and pushable and remote_wip is not None and not is_clean:
        known_oids = {
            ledger.get("last_published_wip_oid"),
            ledger.get("last_applied_wip_oid"),
        }
        if remote_wip.oid not in known_oids and is_unsynced_local:
            outcome.conflict = True
            local_snap = create_wip_commit(repo, insp, parent_wip_oid=prev_wip_oid)
            host_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", socket.gethostname()).strip("-") or "host"
            conflict_ref = f"{CONFLICT_WIP_PREFIX}{host_slug}-{branch_wip_key(branch)}"
            if local_snap:
                proc.run(
                    ["git", "-C", str(repo), "push", "--quiet", "origin", f"+{local_snap.oid}:{conflict_ref}"],
                    timeout=proc.T_NET_LONG,
                )
            followups.add(
                f"{repo.name} 存在跨机未提交草稿冲突（两边均已安全保留）",
                f"远端存在来自 {remote_wip.machine or '另一台电脑'} 的未提交草稿，"
                "而本机同时也有尚未同步的本地修改；请运行 codesync sync 对齐。",
                [
                    f'git -C "{repo}" status --short --branch',
                    f'git -C "{repo}" diff {rem_wip_ref}',
                ],
                "wip-conflict",
                identity=str(repo),
            )
            return outcome

    if do_pull and remote_wip is not None:
        if remote_wip.base_head and insp.head_oid and remote_wip.base_head != insp.head_oid:
            if _is_ancestor(repo, remote_wip.base_head, insp.head_oid):
                # Formal commit has superseded this older WIP snapshot.
                should_delete_remote_wip = True
        elif remote_wip.base_head == insp.head_oid:
            known_oids = {
                ledger.get("last_published_wip_oid"),
                ledger.get("last_applied_wip_oid"),
            }
            if remote_wip.oid in known_oids:
                if is_clean:
                    # This machine already had this WIP and user deliberately cleaned/reverted it!
                    should_delete_remote_wip = True
            else:
                # Brand-new WIP snapshot from another machine!
                if is_clean or is_synced_draft:
                    ok, msg = hydrate_snapshot(
                        repo, remote_wip, prev_wip=prev_wip, head_tree_oid=insp.head_tree_oid,
                    )
                    if not ok:
                        return ShadowRepoOutcome(repo=repo, ok=False, detail=msg)
                    outcome.hydrated = True
                    insp = inspect_worktree(repo, exclude_nested=exclude_nested, report_issues=False)
                    applied_fp = insp.fingerprint if insp.ok else remote_wip.fingerprint

                    def save_applied(st: dict) -> None:
                        st["Entries"][key] = {
                            **dict(st["Entries"].get(key) or {}),
                            "last_applied_wip_oid": remote_wip.oid,
                            "last_applied_worktree_fingerprint": applied_fp,
                            "base_head_oid": insp.head_oid,
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        }
                    update_wip_state(save_applied)
                    is_clean = insp.is_clean
                    is_synced_draft = not is_clean
                    is_unsynced_local = False
                else:
                    # Both machines have unsynced offline draft edits -> preserve both!
                    outcome.conflict = True
                    local_snap = create_wip_commit(repo, insp, parent_wip_oid=prev_wip_oid)
                    host_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", socket.gethostname()).strip("-") or "host"
                    conflict_ref = f"{CONFLICT_WIP_PREFIX}{host_slug}-{branch_wip_key(branch)}"
                    if local_snap and do_push and pushable:
                        proc.run(
                            ["git", "-C", str(repo), "push", "--quiet", "origin", f"+{local_snap.oid}:{conflict_ref}"],
                            timeout=proc.T_NET_LONG,
                        )
                    followups.add(
                        f"{repo.name} 存在跨机未提交草稿冲突（两边均已安全保留）",
                        f"远端存在来自 {remote_wip.machine or '另一台电脑'} 的未提交草稿，"
                        "而本机同时也有尚未同步的本地修改；codesync 未覆盖任何文件。",
                        [
                            f'git -C "{repo}" status --short --branch',
                            f'git -C "{repo}" diff {rem_wip_ref}',
                        ],
                        "wip-conflict",
                        identity=str(repo),
                    )
                    return outcome

    # 3. Push formal branch commits (if ahead) and publish/clean Shadow WIP ref.
    if do_push and pushable:
        push_res = git_ops._run_one(repo, "push")
        if not push_res.ok:
            return ShadowRepoOutcome(repo=repo, ok=False, detail=push_res.detail)

        if should_delete_remote_wip and is_clean:
            del_res = proc.run(
                ["git", "-C", str(repo), "push", "--quiet", "origin", f":{remote_wip_ref(branch)}"],
                timeout=proc.T_NET_LONG,
            )
            if del_res.returncode == 0:
                proc.run(["git", "-C", str(repo), "update-ref", "-d", rem_wip_ref], timeout=proc.T_QUICK)
                outcome.cleared_remote_wip = True

                def clear_ledger(st: dict) -> None:
                    st["Entries"].pop(key, None)
                update_wip_state(clear_ledger)
        elif not is_clean and not outcome.conflict:
            need_publish = (
                is_unsynced_local
                or remote_wip is None
                or remote_wip.fingerprint != insp.fingerprint
            )
            if need_publish:
                parent_oid = remote_wip.oid if (remote_wip and remote_wip.base_head == insp.head_oid) else prev_wip_oid
                snap = create_wip_commit(repo, insp, parent_wip_oid=parent_oid)
                if snap is None:
                    return ShadowRepoOutcome(repo=repo, ok=False, detail="创建影子快照失败")
                p_wip = proc.run(
                    [
                        "git", "-C", str(repo), "push", "--quiet", "origin",
                        f"+{snap.oid}:{remote_wip_ref(branch)}",
                    ],
                    timeout=proc.T_NET_LONG,
                )
                if p_wip.returncode != 0:
                    err = git_ops._short_err(p_wip.stderr or "", p_wip.stdout or "")
                    return ShadowRepoOutcome(repo=repo, ok=False, detail=err or "推送影子快照失败")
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
) -> list[ShadowRepoOutcome]:
    """Run Shadow WIP sync across repositories in parallel with retry on transient error."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import threading

    skipped = skip_names or set()
    total = len(pull_repos)
    if total == 0:
        output.detail("(无 repo 可操作)")
        return []

    width = len(str(total))
    done = 0
    quiet_count = 0
    outcomes: list[ShadowRepoOutcome] = []
    lock = threading.Lock()

    def run_single(repo: Path) -> ShadowRepoOutcome:
        from codesync import daemon as daemon_mod
        if daemon_mod.should_abort_background_sync():
            return ShadowRepoOutcome(repo=repo, ok=True, yielded=True)
        return sync_repo_shadow(
            repo,
            do_pull=do_pull,
            do_push=do_push,
            pushable=(repo in pushable_set),
            skip_wip=(repo.name in skipped),
            rebase=rebase,
            exclude_nested=(exclude_map or {}).get(repo),
        )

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

    if quiet_count:
        output.detail(f"  · {quiet_count} 个 repo 已同步且草稿无变化")
    return outcomes
