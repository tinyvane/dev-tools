"""Create an isolated working copy without changing the project entry point."""
from __future__ import annotations

from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import secrets

from codesync import (
    checkpoint, config, continuity, daemon, git_ops, linked, output, proc, resume,
    shadow_wip as w, updater, wip_store, workarea,
)


def _create(cfg: config.Config, primary: Path) -> dict:
    if (not cfg.daemon or not cfg.daemon.continuous or not cfg.daemon.linked_worktrees
            or not (primary / ".git").is_dir() or not checkpoint.managed(cfg, primary)
            or w.common_dir(primary) != (primary / ".git").resolve()):
        return {"state": "excluded"}
    state = w.inspect_worktree(primary, report_issues=False)
    if not state.ok or not state.is_clean or state.oversized:
        return {"state": "review"}
    origin = git_ops.origin_url(primary)
    if not origin:
        return {"state": "excluded"}
    route = wip_store.Inventory().resolve(origin)
    # Base only on the current, published default. No checkout, implicit push,
    # staging or merge in the primary directory, even on a retry.
    remote = proc.run(["git", "-C", str(primary), "-c", "http.followRedirects=false",
                       "ls-remote", "--symref", "origin", "HEAD"], timeout=proc.T_NET)
    if (remote.returncode or remote.stdout.splitlines() != [
            f"ref: refs/heads/{state.branch}\tHEAD", f"{state.head_oid}\tHEAD"]
            or not route.matches_source(primary)
            or not linked._known(primary, state.head_oid)):
        return {"state": "review"}
    name = "csw-" + secrets.token_hex(16)
    entry = linked.Entry(linked._scope(route), primary.name, name, workarea.branch(name),
                         state.head_oid, "managed-v1")
    entry.validate(primary, route, cfg)
    if (not checkpoint.managed(cfg, primary)
            or state != w.inspect_worktree(primary, report_issues=False)):
        return {"state": "changed"}
    folder = linked._install(primary, entry, cfg)
    linked.reconcile(primary, cfg, route, [folder], receive=False)
    if not checkpoint.managed(cfg, folder):
        return {"state": "review"}
    with w.fetch_guard(primary):
        key, tip = workarea.read_tip(folder, route)
    if (tip != state.head_oid or key != entry.key() or not linked._matches(primary, folder, entry)
            or w._rev_parse(folder, "HEAD") != tip
            or state != w.inspect_worktree(primary, report_issues=False)):
        return {"state": "changed"}
    return {"state": "ready", "project": primary.name, "workspace": name, "branch": entry.branch,
            "head": tip, "directory": str(folder)}


def _foreground_proof(cfg: config.Config, folder: Path, hint: dict, route: wip_store.Route,
                      origin: str) -> dict | None:
    """A cold daemon may have no receipt yet. Check this actual local copy.

    This does not declare it current on the network. Only the subsequent,
    scoped resume can make that decision. Never infer an unsaved edit from a
    remote timestamp, or use an independent local commit as a starting point.
    """
    scan = w.inspect_worktree(folder, exclude_nested=continuity.exclusions(folder, cfg), report_issues=False)
    if (not scan.ok or scan.oversized or scan.branch != hint["branch"]
            or w.has_active_index_lock(folder) or git_ops.in_progress_operation(folder)
            or git_ops.origin_url(folder) != origin or not checkpoint.managed(cfg, folder)
            or not w._is_ancestor(folder, scan.head_oid, hint["head"])):
        return None
    draft = ""
    if not scan.is_clean:
        draft = hint["draft"]
        snap = w.read_wip_commit(folder, draft) if draft else None
        if (not snap or snap.branch != scan.branch or snap.base_head != scan.head_oid
                or snap.index_tree != scan.index_tree_oid or snap.worktree_tree != scan.worktree_tree_oid
                or checkpoint._previous(folder, scan.branch) != draft):
            return None
        # Hydration keeps pre-existing empty directories. Both Git trees
        # must still match, and only the exact acknowledged local variant
        # is eligible when its directory metadata differs.
        if snap.fingerprint != scan.fingerprint and not w.is_repo_wip_synced(folder):
            return None
    return continuity.observation("clean" if scan.is_clean else "saved", scan, draft,
                                  route.project_key, wip_store.source_key(origin))


def _needs_proof(row: dict, hint: dict) -> bool:
    if not row or row.get("state") == "observed":
        return True
    if row.get("state") not in ("clean", "saved"):
        return False
    if row.get("head") != hint["head"]:
        return True
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(row["at"])).total_seconds()
    except (KeyError, ValueError, TypeError, OverflowError):
        return True
    # An idle checkout may outlive one full daemon interval. Verify its
    # content now, without renewing the daemon or controller's timestamps.
    return not 0 <= age < daemon.FULL_SYNC_BACKSTOP_SEC


def _refresh(cfg: config.Config, primary: Path) -> dict:
    """Fetch the project's private layout before a continuation.

    Do not run a global sync. Never replay local additions or publish refs.
    Only newly created links receive files here. Existing ones are left for
    the final scoped resume after the caller has chosen a single task.
    """
    if (not cfg.daemon or not cfg.daemon.continuous or not cfg.daemon.linked_worktrees
            or not checkpoint.managed(cfg, primary)):
        return {"state": "excluded"}
    origin = git_ops.origin_url(primary)
    current = w._current_branch(primary)
    head = w._rev_parse(primary, "HEAD")
    if (not origin or not current or not head or git_ops.in_progress_operation(primary)
            or w.has_active_index_lock(primary)):
        return {"state": "review"}
    inventory = wip_store.Inventory()
    route = inventory.resolve(origin)
    if not route.matches_source(primary):
        return {"state": "review"}
    with w.fetch_guard(primary):
        w._fetch(primary, route, True, links=True)
        entries = linked._refs(primary, linked.CACHE)
        created = linked.reconcile(primary, cfg, route, [], refreshed=True)
        manifest = {key: linked.Entry.load(primary, oid) for key, oid in entries.items()}
        existing = [key for key, entry in manifest.items()
                    if entry.area and entry.location(primary) not in created]
        if existing:
            route.fetch(primary, *(workarea.refspec(route, key) for key in existing))
        hints = []
        folders = []
        for key, oid in entries.items():
            entry = manifest[key]
            target = entry.location(primary)
            if current == entry.branch and not target.exists():
                continue
            if (not checkpoint.managed(cfg, target) or not linked._matches(primary, target, entry)
                    or w._rev_parse(primary, linked.SEEN + key) != oid):
                return {"state": "review"}
            ref = workarea.TIP_CACHE + key if entry.area else "refs/remotes/origin/" + entry.branch
            tip = w._rev_parse(primary, ref)
            if entry.area and (not tip or not w._is_ancestor(primary, entry.anchor, tip)):
                return {"state": "review"}
            folders.append(target)
            hints.append({"branch": entry.branch, "head": tip or entry.anchor,
                          "draft": w._rev_parse(primary, w.local_remote_wip_ref(entry.branch)) or ""})
        folders.append(primary)
        official = w._rev_parse(primary, "refs/remotes/origin/" + current)
        hints.append({"branch": current, "head": official or head,
                      "draft": w._rev_parse(primary, w.local_remote_wip_ref(current)) or ""})
    receipts = {}
    for folder in created:
        result = w.sync_repo_shadow(folder, safe_resume=True, inventory=inventory,
                                    exclude_nested=continuity.exclusions(folder, cfg))
        scan = result.inspection
        if (not result.ok or result.conflict or result.oversized_count or not scan or not scan.ok
                or result.project_key != route.project_key):
            return {"state": "review"}
        receipts[folder.name] = continuity.observation("clean" if scan.is_clean else "saved", scan,
                                                       result.draft, result.project_key, result.source_key)
    if (w._rev_parse(primary, "HEAD") != head or w._current_branch(primary) != current
            or git_ops.origin_url(primary) != origin or not route.matches_source(primary)):
        return {"state": "changed"}
    # Creating a link writes the primary's .git/worktrees directory. The
    # watcher can briefly mark the primary pending even though its files and
    # index are unchanged. Provide a fresh proof, never recycle a stale one.
    try:
        live = json.loads(continuity._state_file().read_text(encoding="utf-8"))["projects"]
        if not isinstance(live, dict):
            return {"state": "review"}
    except (OSError, ValueError, KeyError, TypeError):
        live = {}
    verified = {}
    for folder, hint in zip(folders, hints, strict=True):
        if folder in created or (folder == primary and not official):
            continue
        row = live.get(folder.name, {})
        if not isinstance(row, dict):
            return {"state": "review"}
        pending_link = folder == primary and created and not hint["draft"] and hint["head"] == head
        if pending_link or _needs_proof(row, hint):
            proof = _foreground_proof(cfg, folder, hint, route, origin)
            if proof:
                verified[folder.name] = proof
    return {"state": "ready", "project": primary.name, "identity": route.project_key,
            "hints": hints, "created": receipts, "verified": verified}


def create(cfg: config.Config, cwd: Path, *, refresh: bool = False) -> dict:
    if config.code_root_problems(cfg):
        return {"state": "unavailable"}
    primary = resume.locate(cfg, cwd)
    if not primary or not (primary / ".git").is_dir():
        return {"state": "excluded"}
    if not updater.enforce_up_to_date(cfg.update):
        return {"state": "unavailable"}
    with daemon.acquire_foreground_sync_lock(timeout_sec=20) as held:
        if not held:
            return {"state": "busy"}
        if config.load() != cfg or resume.locate(cfg, cwd) != primary:
            return {"state": "changed"}
        with w.repo_guard(primary):
            return _refresh(cfg, primary) if refresh else _create(cfg, primary)


def run(*, machine: bool = False, refresh: bool = False) -> int:
    try:
        with redirect_stdout(io.StringIO()):
            result = create(config.load(), Path.cwd(), refresh=refresh)
    except (OSError, RuntimeError, ValueError, linked.Blocked, wip_store.Unavailable):
        result = {"state": "unavailable"}
    if machine:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    elif refresh:
        if result["state"] == "ready":
            output.good(f"已核对本项目的私有登记，补齐 {len(result['created'])} 个工作区。已有工作区保持原样。")
        else:
            output.warn("未核实本项目的开发进度，保留本地版本。")
    elif result["state"] == "ready":
        output.good("已建立私有开发工作树，主目录保持原样。")
        output.detail(result["directory"])
    else:
        output.warn("未确认创建完成。请核对默认分支、本机修改、工作树登记和私库，勿重复创建。")
    return 0 if result["state"] == "ready" else 1
