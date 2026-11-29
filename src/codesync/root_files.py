"""Sync loose files placed directly inside `code_roots` (Dropbox root parity).

To avoid placing a `.git` repository directly at `D:\\SyncRepos\\.git` (which
would sit above hundreds of independent child repositories), root-level regular
files are mirrored into an isolated workspace `~/.config/codesync/root-files/<owner>/`
backed by a hidden private repository `<owner>/codesync-root-files`.

 Deletions at the root are never permanent: when a remote deletion is applied
locally, the displaced local file is preserved in `<root>/.codesync-trash/root-files/`.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import uuid
from datetime import datetime, timezone
from pathlib import Path

from codesync import auth, followups, git_ops, ignore_rules, output, paths, proc, shadow_wip

ROOT_FILES_REPO = "codesync-root-files"

_SYSTEM_JUNK_FILES = frozenset({
    ".ds_store", "thumbs.db", "desktop.ini", "icon\r",
})


def _sha256_file(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while chunk := fh.read(65536):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _load_ledger() -> dict[str, dict[str, str]]:
    f = paths.root_files_state_file()
    if not f.exists():
        return {}
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_ledger(data: dict[str, dict[str, str]]) -> None:
    paths.ensure_config_dir()
    target = paths.root_files_state_file()
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _eligible_root_files(root: Path) -> tuple[dict[str, Path], list[tuple[Path, int]]]:
    """Return `{filename: path}` of syncable loose files directly in `root`."""
    rules = ignore_rules.read_root_ignore(root)
    files: dict[str, Path] = {}
    oversized: list[tuple[Path, int]] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return {}, []

    for entry in entries:
        name = entry.name
        if name.lower() in _SYSTEM_JUNK_FILES or name.endswith(".tmp"):
            continue
        if name.startswith(".") and name != ignore_rules.CODESYNC_IGNORE_FILENAME:
            continue
        if name != ignore_rules.CODESYNC_IGNORE_FILENAME and rules.matches(name):
            continue
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            sz = entry.stat().st_size
        except OSError:
            continue
        if sz > shadow_wip.SHADOW_MAX_BLOB_BYTES:
            oversized.append((entry, sz))
            continue
        files[name] = entry
    return files, oversized


def _workspace_files(ws: Path) -> dict[str, Path]:
    result: dict[str, Path] = {}
    try:
        for entry in ws.iterdir():
            if entry.name == ".git" or entry.is_symlink() or not entry.is_file():
                continue
            result[entry.name] = entry
    except OSError:
        pass
    return result


def _copy_atomic(src: Path, dst: Path) -> bool:
    tmp = dst.with_name(f".{dst.name}.codesync-{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def _trash_root_file(path: Path, root: Path) -> None:
    trash_dir = root / ".codesync-trash" / "root-files"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    try:
        trash_dir.mkdir(parents=True, exist_ok=True)
        dest = trash_dir / f"{stamp}--{path.name}"
        os.replace(path, dest)
    except OSError:
        pass


def sync_root_loose_files(
    cfg,
    *,
    do_pull: bool = True,
    do_push: bool = True,
    remote_ssh_url: str | None = None,
) -> bool:
    """Bidirectionally sync loose regular files in `auto_clone.target`."""
    if cfg.auto_clone is None or not cfg.auto_clone.owner or not cfg.auto_clone.target:
        return True
    if cfg.daemon is not None and not cfg.daemon.sync_root_files:
        return True

    owner = cfg.auto_clone.owner
    root = Path(paths.expand(cfg.auto_clone.target))
    if not root.is_dir():
        return True

    local_files, oversized = _eligible_root_files(root)
    if oversized:
        sample = "，".join(f"{p.name} ({sz / (1024 * 1024):.1f} MB)" for p, sz in oversized[:3])
        followups.add(
            "根目录含超过 95 MB 的散落单文件（未纳入同步）",
            f"以下文件超过 GitHub 单文件限制：{sample}",
            [],
            "root-file-oversize",
            identity=str(root),
        )

    ws = paths.root_files_workspace_dir(owner)
    ws_has_git = (ws / ".git").is_dir()

    # Zero-cost fast path when neither local loose files nor remote workspace exist.
    if not local_files and not ws_has_git and not remote_ssh_url:
        return True

    # Ensure workspace exists and is synced with remote if remote exists.
    remote_exists = bool(remote_ssh_url)
    if not ws_has_git and remote_ssh_url and do_pull:
        ws.parent.mkdir(parents=True, exist_ok=True)
        if ws.exists():
            git_ops.rmtree_repo(ws)
        cl = proc.run(
            ["git", "clone", "--quiet", remote_ssh_url, str(ws)],
            timeout=proc.T_NET_CLONE,
        )
        if cl.returncode != 0:
            output.warn(f"根目录单文件仓库 clone 失败: {(cl.stderr or '').strip()[:120]}")
            return False
        ws_has_git = True
    elif ws_has_git and do_pull and git_ops.origin_url(ws):
        remote_exists = True
        pull_res = git_ops._run_one(ws, "pull", rebase=True)
        if not pull_res.ok:
            output.warn(f"根目录单文件拉取失败: {pull_res.detail}")
            return False

    if not ws_has_git:
        if not local_files or not do_push:
            return True
        if not auth.ensure_gh_authenticated():
            return False
        ws.mkdir(parents=True, exist_ok=True)
        if proc.run(["git", "-C", str(ws), "init", "-b", "main"], timeout=proc.T_QUICK).returncode != 0:
            return False
        proc.run(
            [
                "git", "-C", str(ws),
                "-c", "user.name=codesync",
                "-c", "user.email=codesync@noreply.local",
                "commit", "--allow-empty", "-m", "chore: init root files",
            ],
            timeout=proc.T_QUICK,
        )
        ws_has_git = True

    all_ledgers = _load_ledger()
    root_key = os.path.normcase(str(root.resolve()))
    ledger = dict(all_ledgers.get(root_key) or {})

    ws_files = _workspace_files(ws)
    all_names = sorted(set(local_files) | set(ws_files) | set(ledger))
    new_ledger: dict[str, str] = {}

    for name in all_names:
        loc_path = local_files.get(name)
        rem_path = ws_files.get(name)
        loc_hash = _sha256_file(loc_path) if loc_path else None
        rem_hash = _sha256_file(rem_path) if rem_path else None
        base_hash = ledger.get(name)

        if loc_hash and rem_hash:
            if loc_hash == rem_hash:
                new_ledger[name] = loc_hash
            elif base_hash == loc_hash and do_pull:
                # Remote updated, local untouched -> update local
                if _copy_atomic(rem_path, root / name):
                    new_ledger[name] = rem_hash
            elif base_hash == rem_hash:
                # Local updated, remote untouched -> stage into ws
                if _copy_atomic(loc_path, ws / name):
                    new_ledger[name] = loc_hash
            else:
                # Both changed differently -> preserve both!
                host = socket.gethostname() or "remote"
                p_obj = Path(name)
                conflict_copy = root / f"{p_obj.stem}.remote-{host}{p_obj.suffix}"
                if do_pull:
                    _copy_atomic(rem_path, conflict_copy)
                _copy_atomic(loc_path, ws / name)
                new_ledger[name] = loc_hash
                followups.add(
                    f"根目录文件 {name} 存在双机修改冲突",
                    f"已保留本机 {root / name}，并将远端版本另存为 {conflict_copy.name}。",
                    [],
                    "root-file-conflict",
                    identity=str(root / name),
                )
        elif loc_hash and not rem_hash:
            if base_hash is not None and base_hash == loc_hash and do_pull and remote_exists:
                # Deleted on another machine, local untouched -> move local to trash
                _trash_root_file(loc_path, root)
            else:
                # Newly created (or modified) locally -> copy to ws
                if _copy_atomic(loc_path, ws / name):
                    new_ledger[name] = loc_hash
        elif rem_hash and not loc_hash:
            if base_hash is not None and do_push:
                # Existed in ledger, deleted locally -> propagate deletion to ws
                try:
                    rem_path.unlink()
                except OSError:
                    pass
            elif do_pull:
                # Newly created on another machine -> copy to root
                if _copy_atomic(rem_path, root / name):
                    new_ledger[name] = rem_hash

    _save_ledger({**all_ledgers, root_key: new_ledger})

    if not do_push:
        return True

    if git_ops._is_dirty(ws):
        proc.run(["git", "-C", str(ws), "add", "-A"], timeout=proc.T_LOCAL)
        proc.run(
            [
                "git", "-C", str(ws),
                "-c", "user.name=codesync",
                "-c", "user.email=codesync@noreply.local",
                "commit", "-m", f"chore: sync root files ({socket.gethostname()})",
            ],
            timeout=proc.T_LOCAL,
        )

    if not git_ops.origin_url(ws):
        if not new_ledger:
            return True
        if not auth.ensure_gh_authenticated():
            return False
        cr = proc.run(
            [
                "gh", "repo", "create", f"{owner}/{ROOT_FILES_REPO}",
                "--private", "--source=.", "--remote=origin", "--push",
                "--description", "codesync root loose files mirror (managed by codesync)",
            ],
            cwd=str(ws),
            timeout=proc.T_NET_CLONE,
        )
        if cr.returncode != 0:
            # Remote may have been created by another machine in the meantime; try linking it.
            ssh_url = f"git@github.com:{owner}/{ROOT_FILES_REPO}.git"
            proc.run(["git", "-C", str(ws), "remote", "add", "origin", ssh_url], timeout=proc.T_QUICK)
            pull_res = git_ops._run_one(ws, "pull", rebase=True)
            if not pull_res.ok:
                return False
            push_res = git_ops._run_one(ws, "push")
            return push_res.ok
        return True

    push_res = git_ops._run_one(ws, "push")
    return push_res.ok
