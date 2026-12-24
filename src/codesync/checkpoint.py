"""A private save: no checkout, pull, rebase or formal branch publication.

A snapshot is pinned locally before any network call and retained across a
failed version/visibility check, laptop sleep, or a lost push acknowledgement.
Only a matching remote lease may advance the private draft.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from codesync import config, git_ops, proc, reserved_names, shadow_wip as w, wip_store, workarea


@dataclass(frozen=True)
class Capture:
    repo: Path
    origin: str
    inspection: w.WorktreeInspection
    previous: str
    snapshot: w.WipSnapshot | None

    @property
    def branch(self) -> str:
        return self.inspection.branch

    @property
    def pending_ref(self) -> str:
        return pending_ref(self.branch)


class Deferred(Exception):
    """Incomplete evidence: do not acknowledge the change."""


def pending_ref(branch: str) -> str:
    return "refs/codesync/pending/" + w.branch_wip_key(branch)


def _previous(repo: Path, branch: str) -> str:
    entry = w.load_wip_state()["Entries"].get(w._ledger_key(repo, branch), {})
    return str(entry.get("last_applied_wip_oid") or entry.get("last_published_wip_oid") or "")


def _pin(repo: Path, ref: str, oid: str, old: str) -> None:
    if proc.run(["git", "-C", str(repo), "update-ref", ref, oid, old or "0" * 40],
                timeout=proc.T_QUICK).returncode:
        raise Deferred("未能保存本机恢复点")


def capture(repo: Path, exclude: set[str] | None = None) -> Capture:
    """Pin the current index and worktree atomically relative to other syncs."""
    with w.repo_guard(repo):
        origin = git_ops.origin_url(repo)
        if not origin:
            raise Deferred("无可核实的远端")
        if not workarea.is_inside(repo):
            wip_store.guard_formal_push(repo)
        scan = w.inspect_worktree(repo, exclude_nested=exclude, report_issues=False)
        if not scan.ok or scan.oversized or not scan.head_oid:
            raise Deferred("暂存区忙、存在未完成的 Git 操作或文件超限")
        previous = _previous(repo, scan.branch)
        snap = None
        if not scan.is_clean:
            ref = pending_ref(scan.branch)
            pending = w._rev_parse(repo, ref) or ""
            latest = w.read_wip_commit(repo, pending or previous) if pending or previous else None
            if pending and (not latest or latest.branch != scan.branch):
                raise Deferred("本机恢复点不可读")
            if latest and latest.branch == scan.branch and latest.fingerprint == scan.fingerprint:
                snap = latest
            else:
                # Preserve previous untransmitted edits in the next local snapshot.
                # Do not import a stale branch's objects into another project.
                parent = pending or previous
                if parent and w._rev_parse(repo, parent) != parent:
                    raise Deferred("上次草稿对象缺失，需要重新校准")
                snap = w.create_wip_commit(repo, scan, parent_wip_oid=parent)
                if not snap:
                    raise Deferred("创建本地草稿失败")
                _pin(repo, ref, snap.oid, pending)
        return Capture(repo, origin, scan, previous, snap)


def _ack(item: Capture, snap: w.WipSnapshot | None) -> None:
    repo = item.repo
    key = w._ledger_key(repo, item.branch)

    def update(data: dict) -> None:
        if snap is None:
            data["Entries"].pop(key, None)
            return
        data["Entries"][key] = {
            "last_published_wip_oid": snap.oid,
            "last_published_worktree_fingerprint": snap.fingerprint,
            "last_applied_wip_oid": snap.oid,
            "last_applied_worktree_fingerprint": snap.fingerprint,
            "base_head_oid": snap.base_head,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    w.update_wip_state(update)
    if item.snapshot:
        proc.run(["git", "-C", str(repo), "update-ref", "-d", item.pending_ref, item.snapshot.oid],
                 timeout=proc.T_QUICK)


def _backup_conflict(item: Capture, route: wip_store.Route) -> str:
    assert item.snapshot
    ref = w.conflict_wip_ref(item.branch, item.snapshot.oid)
    route.push(item.repo, ref, item.snapshot.oid, expected="")
    return "conflict"


def _published(item: Capture, remote: w.WipSnapshot, route: wip_store.Route) -> bool:
    """Require a fresh, exact upstream branch match, never a stale tracking ref."""
    repo, head = item.repo, item.inspection.head_oid
    if (remote.oid != item.previous or not w.published_exactly(repo, remote, head)
            or not route.matches_source(repo)):
        return False
    ref = "refs/heads/" + item.branch
    result = proc.run(["git", "-C", str(repo), "-c", "http.followRedirects=false",
                       "ls-remote", "--refs", "origin", ref], timeout=proc.T_NET)
    if result.returncode:
        raise Deferred("暂时无法核实正式分支")
    if (not route.matches_source(repo) or w._current_branch(repo) != item.branch
            or w._rev_parse(repo, "HEAD") != head or git_ops.in_progress_operation(repo) is not None
            or w.has_active_index_lock(repo)):
        raise Deferred("核验正式提交期间项目已变化")
    return result.stdout.strip() == head + "\t" + ref


def publish(item: Capture, inventory: wip_store.Inventory) -> tuple[str, str]:
    """Return status and the exact confirmed private object, never a stale guess."""
    repo = item.repo
    with w.repo_guard(repo):
        if (git_ops.origin_url(repo) != item.origin or w._current_branch(repo) != item.branch
                or w._rev_parse(repo, "HEAD") != item.inspection.head_oid
                or git_ops.in_progress_operation(repo) is not None or w.has_active_index_lock(repo)):
            raise Deferred("项目、分支或索引正在变化")
        if item.snapshot:
            pinned = w._rev_parse(repo, item.pending_ref) or item.previous
            if pinned != item.snapshot.oid:
                raise Deferred("已有较新的本地恢复点")
        route = inventory.resolve(item.origin)
        remote_ref = w.remote_wip_ref(item.branch)
        local_ref = w.local_remote_wip_ref(item.branch)
        # A wildcard also works when the ref is absent. Fetch only this branch.
        with w.fetch_guard(repo):
            route.fetch(repo, f"+{route.ref(remote_ref)}*:{local_ref}*")
            if workarea.is_inside(repo):
                key, tip = workarea.read_tip(repo, route)
        expected = w._rev_parse(repo, local_ref) or ""
        remote = w.read_wip_commit(repo, expected) if expected else None
        if expected and (remote is None or remote.branch != item.branch):
            raise Deferred("无法校验私有草稿")
        managed = workarea.is_inside(repo)
        head = item.inspection.head_oid
        if managed:
            def separate() -> tuple[str, str]:
                if item.snapshot:
                    return _backup_conflict(item, route), ""
                if not w._is_ancestor(repo, head, tip):
                    workarea.backup(repo, route, key, head)
                    return "conflict", ""
                return "incoming", ""

            if (expected != item.previous and (not remote or not item.snapshot
                                              or item.snapshot.fingerprint != remote.fingerprint)):
                return separate()
            if tip != head and not w._is_ancestor(repo, tip, head):
                return separate()
            if remote and remote.base_head != tip:
                return separate()
        if remote and item.snapshot and item.snapshot.fingerprint == remote.fingerprint:
            # Previous push succeeded but its reply or the local ledger write was lost.
            _ack(item, remote)
            return "saved", remote.oid
        if _previous(repo, item.branch) != item.previous:
            raise Deferred("后台对齐已改变基线，重新读取")
        if managed and not item.snapshot:
            if not remote:
                workarea.advance(repo, route, key, tip, head)
                return "clean", ""
            if tip == head:
                return "review", ""
            if not w.published_exactly(repo, remote, head):
                return separate()
            workarea.advance(repo, route, key, tip, head, draft="", expected=expected)
            proc.run(["git", "-C", str(repo), "update-ref", "-d", local_ref, expected],
                     timeout=proc.T_QUICK)
            _ack(item, None)
            return "clean", ""
        if not item.snapshot:
            # Clean after a checkout/commit/revert is ambiguous. Let regular
            # reconciliation decide whether to retire a known remote draft.
            if remote and not _published(item, remote, route):
                return "review", ""
            return "clean", ""
        if expected != item.previous:
            if item.previous:
                old = w.read_wip_commit(repo, item.previous)
                if old and old.fingerprint == item.snapshot.fingerprint:
                    return "incoming", ""
            return _backup_conflict(item, route), ""
        if remote and remote.base_head != item.inspection.head_oid:
            # A continuation on a newly published base must retain the old
            # snapshot as an ancestor. The push itself still uses its lease.
            if (not w._is_ancestor(repo, remote.oid, item.snapshot.oid)
                    or (not managed and not _published(item, remote, route))):
                return _backup_conflict(item, route), ""
        if managed:
            # A partial commit changes the base. The new draft still contains
            # the old draft as a parent, including its separate index tree.
            workarea.advance(repo, route, key, tip, head, draft=item.snapshot.oid, expected=expected)
        else:
            route.push(repo, remote_ref, item.snapshot.oid, expected=expected)
        _pin(repo, local_ref, item.snapshot.oid, expected)
        _ack(item, item.snapshot)
        return "saved", item.snapshot.oid


def managed(cfg: config.Config, repo: Path) -> bool:
    """Only a single, directly managed, writable checkout can auto-participate."""
    commit = cfg.commit or config.CommitConfig()
    if not commit.enabled or commit.mode != "shadow":
        return False
    try:
        marker = repo / ".git"
        if (not reserved_names.is_plain_directory(repo)
                or reserved_names._is_link_or_reparse(marker.lstat())
                or not (marker.is_dir() or marker.is_file())):
            return False
        roots = [root.resolve(strict=True) for root in cfg.code_roots_expanded]
        owner = repo.resolve(strict=True).parent
        inside = workarea.is_inside(repo)
        if inside:
            if (not cfg.daemon or not cfg.daemon.linked_worktrees or not cfg.daemon.continuous
                    or not marker.is_file() or not workarea.branch(repo.name)
                    or not workarea.valid(repo.parent) or owner in roots):
                return False
            owner = owner.parent
        if roots.count(owner) != 1:
            return False
        skipped = {name.casefold() for name in commit.shadow_skip}
        if repo.name.casefold() in skipped:
            return False
        if (repo / ".git").is_file():
            # Linked worktrees inherit opt-outs from the primary checkout.
            common = w.common_dir(repo)
            git_dir = w._resolve_git_dir(repo)
            if (common.name != ".git" or common.parent.parent not in roots or not git_dir
                    or common.parent.name.casefold() in skipped
                    or git_dir.resolve(strict=True).parent != common / "worktrees"):
                return False
            if inside and (common.parent.parent != owner
                           or not reserved_names.is_plain_directory(common.parent)
                           or not reserved_names.is_plain_directory(common)
                           or not reserved_names.is_plain_directory(common / "worktrees")
                           or not reserved_names.is_plain_directory(git_dir)):
                return False
            backlink = git_dir / "gitdir"
            if not backlink.is_file() or backlink.is_symlink():
                return False
            if not (git_dir / backlink.read_text(encoding="utf-8").strip()).samefile(marker):
                return False
            if inside and w._current_branch(repo) != workarea.branch(repo.name):
                return False
        return True
    except (OSError, RuntimeError, ValueError):
        return False
