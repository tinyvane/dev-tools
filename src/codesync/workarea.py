"""Storage for tool-created worktrees. Never add this area to code_roots.

Only registered Git links are eligible for private drafts. General discovery,
auto-publish, trash, rename, root-file sync and legacy auto-commit must not
treat the container or its children as independent clones.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re

from codesync import reserved_names

AREA = ".codesync-worktrees"
_MARKER = ".owner-v1"
_OWNER = b"CodeSync managed worktrees v1\n"
_KEY = re.compile(r"csw-([0-9a-f]{32})")


def branch(name: str) -> str | None:
    match = _KEY.fullmatch(name)
    return "codesync/work-" + match[1] if match else None


def private_branch(ref: str) -> bool:
    """These refs belong to private workspaces even if someone moves a link."""
    return re.fullmatch(r"codesync/work-[0-9a-f]{32}", ref) is not None


def is_inside(repo: Path) -> bool:
    return repo.parent.name.casefold() == AREA


def valid(area: Path) -> bool:
    marker = area / _MARKER
    try:
        return (area.name == AREA and reserved_names.is_plain_directory(area)
                and not os.path.lexists(area / ".git")
                and not reserved_names._is_link_or_reparse(marker.lstat())
                and marker.is_file() and marker.stat().st_size == len(_OWNER)
                and marker.read_bytes() == _OWNER)
    except OSError:
        return False


def ensure(root: Path) -> Path:
    area = root / AREA
    if not os.path.lexists(area):
        area.mkdir(mode=0o700)
        with (area / _MARKER).open("xb") as stream:
            stream.write(_OWNER)
    if not valid(area):
        raise ValueError("后台工作目录未通过核对，保留原目录")
    return area


def split(root: Path, parts: tuple[str, ...]) -> tuple[Path, tuple[str, ...]]:
    if len(parts) >= 2 and parts[0] == AREA and branch(parts[1]):
        return root / AREA, parts[1:]
    return root, parts


def discover(cfg) -> list[Path]:
    from codesync import checkpoint
    if not cfg.daemon or not (cfg.daemon.continuous and cfg.daemon.linked_worktrees):
        return []
    result = []
    for root in cfg.code_roots_expanded:
        area = root / AREA
        if not valid(area):
            continue
        for p in area.iterdir():
            if branch(p.name) and checkpoint.managed(cfg, p):
                result.append(p)
    return sorted(result)


TIPS = "refs/codesync/work-v1/"
TIP_CACHE = "refs/codesync/work-cache/"


def refspec(route, key: str) -> str:
    return f"+{route.ref(TIPS + key)}:{TIP_CACHE}{key}"


def read_tip(repo: Path, route) -> tuple[str, str]:
    """Fetch the exact private branch paired with this verified Git link."""
    from codesync import linked, shadow_wip as w, wip_store
    bad = wip_store.Unavailable("后台工作树身份或私有基线无法核实")
    try:
        primary = w.common_dir(repo).parent
        key = linked.Entry(linked._scope(route), primary.name, repo.name, "", "").key()
        seen = w._rev_parse(repo, linked.SEEN + key)
        if not seen or seen != w._rev_parse(repo, linked.CACHE + key):
            raise bad
        entry = linked.Entry.load(primary, seen)
        if (entry.area != "managed-v1" or entry.project != linked._scope(route)
                or entry.primary != primary.name or entry.folder != repo.name or entry.key() != key
                or entry.branch != branch(repo.name) or not re.fullmatch("[a-f0-9]{40}", entry.anchor)
                or not entry.location(primary).samefile(repo) or not linked._matches(primary, repo, entry)
                or not route.matches_source(repo)):
            raise bad
        # A layout may disappear independently of its tip. Check both
        # against the same remote before acknowledging or advancing anything.
        route.fetch(repo, refspec(route, key),
                    f"+{route.ref(linked.PREFIX + key)}:{linked.CACHE}{key}")
        tip = w._rev_parse(repo, TIP_CACHE + key)
        if (w._rev_parse(repo, linked.CACHE + key) != seen or not tip
                or w._rev_parse(repo, tip + "^{commit}") != tip
                or not w._is_ancestor(repo, entry.anchor, tip)):
            raise bad
        return key, tip
    except (OSError, ValueError, TypeError, RuntimeError, linked.Blocked) as exc:
        raise bad from exc


def backup(repo: Path, route, key: str, head: str) -> None:
    """Keep the independent clean commit without replacing either active ref."""
    from codesync import git_ops, shadow_wip as w, wip_store
    if (not re.fullmatch("[0-9a-f]{64}", key) or not re.fullmatch("[0-9a-f]{40}", head)
            or not route.matches_source(repo) or w._current_branch(repo) != branch(repo.name)
            or w._rev_parse(repo, "HEAD") != head or git_ops.in_progress_operation(repo)
            or w.has_active_index_lock(repo)):
        raise wip_store.Unavailable("分叉的开发提交已变化，请复核本机现场")
    # Keep the Git lock path bounded on Windows without truncating identities.
    name = hashlib.sha256(f"{key}-{head}".encode("ascii")).hexdigest()
    route.push(repo, f"refs/codesync/work-conflict/{name}", head, expected="")


def advance(repo: Path, route, key: str, old: str, head: str, *,
            draft: str | None = None, expected: str = "") -> None:
    """None leaves the draft alone. The empty string archives a known draft."""
    from codesync import git_ops, proc, shadow_wip as w, wip_store
    if (not head or not old or not w._is_ancestor(repo, old, head)
            or w._rev_parse(repo, "HEAD") != head or w._current_branch(repo) != branch(repo.name)
            or w._rev_parse(repo, TIP_CACHE + key) != old or not route.matches_source(repo)
            or w.has_active_index_lock(repo) or git_ops.in_progress_operation(repo)):
        raise wip_store.Unavailable("后台开发进度有变化，请核对私库和当前工作")
    if draft is not None:
        ref = w.remote_wip_ref(branch(repo.name))
        if (not draft and not expected) or (w._rev_parse(repo, w.local_remote_wip_ref(branch(repo.name))) or "") != expected:
            raise wip_store.Unavailable("后台工作树草稿已变化，请重新读取私库")
        route.push(repo, ref, draft, expected=expected, advance=(key, old, head) if old != head else None)
    elif old != head:
        route.push(repo, TIPS + key, head, expected=old)
    if old != head:
        if proc.run(["git", "-C", str(repo), "update-ref", TIP_CACHE + key, head, old],
                    timeout=proc.T_QUICK).returncode:
            raise wip_store.Unavailable("后台开发进度已保存，需要重新读取私库")
