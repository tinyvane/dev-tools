from __future__ import annotations

import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from codesync import (
    auth,
    followups,
    git_ops,
    ignore_rules,
    journal,
    output,
    paths,
    proc,
    reserved_names,
    root_files,
    state as state_mod,
    trash as trash_mod,
    wip_store,
)
from codesync.config import AutoCloneConfig
from codesync.remote_url import parse_github_remote


# ---------- local repo scanning ----------

def _local_repos_by_owner(
    roots: list[Path], owner: str, *, max_workers: int = 1,
) -> tuple[dict[str, Path], bool]:
    entries: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for entry in root.iterdir():
            if (entry.is_dir() and (entry / ".git").exists()
                    and git_ops.is_corrupt_repo(entry) is None):
                entries.append(entry)

    def origin_of(entry: Path) -> tuple[Path, git_ops.OriginUrlResult]:
        return entry, git_ops.read_origin_url(entry)

    found: dict[str, Path] = {}
    degraded = False
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        # map yields in input order, preserving the serial scan's deterministic
        # last-write-wins result when duplicate GitHub repo names are present.
        for entry, result in ex.map(origin_of, entries):
            if not result.certain:
                degraded = True
                continue
            if not result.url:
                continue
            parsed = parse_github_remote(result.url)
            if parsed is None:
                continue
            # GitHub logins are case-insensitive — an origin URL with odd casing
            # must not make the repo invisible to the scan.
            if parsed.owner.lower() == owner.lower():
                found[parsed.name] = entry
    return found, degraded


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_HELD_PROBE_BUDGET_SEC = 60.0


def _move_incomplete_clone_to_trash(
    path: Path,
) -> tuple[bool, Path, str]:
    """Atomically preserve an interrupted clone in its root-local trash."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dirname = f"incomplete-clone--{stamp}--{uuid.uuid4().hex[:8]}--{path.name}"
    target = path.parent / trash_mod.LOCAL_TRASH_DIR / dirname
    record = {
        "repo_id": "",
        "owner": "",
        "original_name": path.name,
        "remote_name": "",
        "local_dirname": dirname,
        "local_only": True,
        "incomplete_clone": True,
    }
    ok, moved, msg = trash_mod.move_local_to_trash(path, record)
    return ok, moved or target, msg


def _manual_trash_move_command(source: Path, target: Path) -> str:
    if os.name == "nt":
        return (
            f'New-Item -ItemType Directory -Force "{target.parent}"; '
            f'Move-Item -LiteralPath "{source}" -Destination "{target}"'
        )
    return f'mkdir -p "{target.parent}" && mv "{source}" "{target}"'


def _report_held_unavailable(name: str, path: Path, reason: str) -> None:
    output.warn(f"[{name}] 无法确认（{reason}）: {path}")
    output.detail("  本地保持不动，下轮 sync 会重试。")
    followups.add(
        f"{name} 的 GitHub 状态暂时无法确认",
        f"{reason}\n本地目录保持不动，下轮 sync 会重试。",
        ["gh auth status", "codesync sync"],
        "remote-unavailable",
        identity=str(path),
    )


def _report_held_remotes(held: list[tuple[str, Path]]) -> None:
    """Diagnose local repos missing from the active GitHub inventory."""
    if not held:
        return
    output.warn(
        f"{len(held)} 个 repo 在 GitHub active 列表中消失，"
        "但没有可信垃圾箱信号，保持本地不动："
    )
    if len(held) > 20:
        output.detail("  可能是转移、权限变化或列表异常；请人工核对，不会自动删除。")
        output.detail("  数量过多，跳过逐个确诊，避免 GitHub 列表异常触发大量 API 调用。")
        followups.add(
            f"{len(held)} 个 repo 未出现在 GitHub active 列表",
            "本轮为保护远端 API 配额而跳过逐个确诊；所有本地目录均保持不动。",
            ["gh auth status", "codesync sync"],
            "remote-missing-bulk",
        )
        return

    probe_started = time.monotonic()
    for index, (name, path) in enumerate(held):
        if time.monotonic() - probe_started >= _HELD_PROBE_BUDGET_SEC:
            reason = "已达本轮确诊时间预算，其余项下轮再查"
            for pending_name, pending_path in held[index:]:
                _report_held_unavailable(pending_name, pending_path, reason)
            break

        cur = git_ops.origin_url(path) or ""
        parsed = parse_github_remote(cur) if cur else None
        if parsed is None:
            output.detail(
                f"  - {name}（GitHub 列表中消失但未看到明确 archive 信号）: {path}"
            )
            output.detail("    origin 无法解析为 GitHub repo；请人工核对，不会自动删除。")
            followups.add(
                f"{name} 未出现在 GitHub active 列表",
                f"{path} 的 origin 无法解析，codesync 无法进一步确诊；本地目录保持不动。",
                [
                    f'git -C "{path}" config --get remote.origin.url',
                    "gh auth status",
                ],
                "remote-missing",
                identity=str(path),
            )
            continue

        elapsed = time.monotonic() - probe_started
        remaining = _HELD_PROBE_BUDGET_SEC - elapsed
        if remaining <= 0:
            reason = "已达本轮确诊时间预算，其余项下轮再查"
            for pending_name, pending_path in held[index:]:
                _report_held_unavailable(pending_name, pending_path, reason)
            break

        # A per-command timeout larger than the remaining batch budget makes
        # the nominal 60-second guard ineffective: one gh call could consume
        # proc.T_NET (currently 120 seconds).  Cap every probe to the actual
        # remainder so the whole diagnosis has a hard upper bound.
        status, identity, msg = trash_mod.get_remote_identity(
            parsed.owner,
            parsed.name,
            timeout=min(proc.T_NET, remaining),
        )
        if status == "not_found":
            output.warn(f"[{name}] GitHub 上已确认不存在（404）: {path}")
            output.detail(
                f"  若确属已删除：codesync delete {name} --local-only"
            )
            output.detail(
                "  若要重新发布："
                f'gh repo create {parsed.owner}/{parsed.name} --private --source="{path}" --push'
            )
            output.detail("  若怀疑 token 权限不足：先运行 gh auth status，别急着删。")
            followups.add(
                f"{name} 的 GitHub 远端已不存在",
                "GitHub 已明确返回 404；请确认是保留本地、重新发布，还是当前 token 看不到。",
                [
                    f"codesync delete {name} --local-only",
                    f'gh repo create {parsed.owner}/{parsed.name} --private --source="{path}" --push',
                    "gh auth status",
                ],
                "remote-gone",
                identity=str(path),
            )
            continue

        if status == "ok" and identity is not None:
            redirected = (
                identity.owner.casefold() != parsed.owner.casefold()
                or identity.name.casefold() != parsed.name.casefold()
            )
            if redirected:
                command = (
                    f'git -C "{path}" remote set-url origin '
                    f"git@github.com:{identity.owner}/{identity.name}.git"
                )
                output.warn(
                    f"[{name}] 已重定向到 {identity.owner}/{identity.name}"
                    f"（转移或改名）: {path}"
                )
                output.detail(f"  {command}")
                output.detail("  改完后下轮 sync 即恢复正常。")
                followups.add(
                    f"{name} 已转移或改名",
                    f"GitHub 已重定向到 {identity.owner}/{identity.name}；更新本地 origin 后即可恢复同步。",
                    [command, "codesync sync"],
                    "remote-redirected",
                    identity=str(path),
                )
                continue

            output.warn(
                f"[{name}] GitHub 上仍然存在（可能已 archive 或不在本次列表结果里）: {path}"
            )
            output.detail(f"  is_archived={identity.is_archived}")
            commands = [f"gh repo view {identity.owner}/{identity.name}"]
            detail = "远端身份仍与本地 origin 一致，但没有出现在 active 列表结果中。"
            if identity.is_archived:
                unarchive = f"gh repo unarchive {identity.owner}/{identity.name}"
                output.detail(f"  恢复可写：{unarchive}")
                commands = [unarchive, "codesync sync"]
                detail = "远端身份一致且 is_archived=True；解除 archive 后可恢复写入。"
            followups.add(
                f"{name} 未出现在 GitHub active 列表",
                detail,
                commands,
                "remote-inactive",
                identity=str(path),
            )
            continue

        brief = " ".join((msg or status).split())[:120]
        _report_held_unavailable(name, path, f"网络或权限异常: {brief}")


# ---------- gh interactions ----------

# GitHub is the authority for "which repos exist" — `active` below is derived
# straight from this list, and destructive decisions (clone / local-delete /
# archive) hang off it, NOT off the local SyncRepos count. So this list must be
# COMPLETE: `gh repo list` silently truncates at --limit, and a truncated list
# makes real GitHub repos look absent → they fall into ¬active → a known+local
# one would be deleted locally, and the shrink guard won't catch a small
# truncation (e.g. 205 repos, limit 200 → 2.4% shrink, under the 20% default).
# Set the cap far above any personal account's repo count rather than paginate.
_GH_REPO_LIST_LIMIT = "4000"


def _gh_repo_list(owner: str) -> list[dict]:
    r = proc.run(
        ["gh", "repo", "list", owner, "--limit", _GH_REPO_LIST_LIMIT,
         "--json", "id,name,isFork,isArchived,sshUrl,owner,pushedAt"],
        timeout=proc.T_NET_LONG,
    )
    if r.returncode != 0 or not r.stdout.strip():
        if proc.timed_out(r):
            output.warn(
                f"gh repo list 超时（>{proc.T_NET_LONG}s），本轮跳过所有 GitHub 操作："
                "不 clone、不归档、不移动本地目录"
            )
            return []
        output.warn(f"gh repo list 失败 (exit {r.returncode})，跳过")
        if r.stderr:
            output.detail(r.stderr.strip())
        return []
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        output.warn("gh repo list 返回非法 JSON，跳过")
        return []


def _validate_roots(code_roots: list[Path]) -> None:
    """A missing/unreadable root can look exactly like a deliberate bulk delete."""
    for root in code_roots:
        if not root.is_dir():
            raise SystemExit(f"code_root 不存在或不可读，停止 GitHub/垃圾箱操作: {root}")
        try:
            list(root.iterdir())
        except OSError as exc:
            raise SystemExit(f"code_root 扫描失败，停止 GitHub/垃圾箱操作: {root}: {exc}")


def _move_signalled_repo(
    candidate: Path, sync_state: dict, *, repo_id: str, owner: str,
    original: str, remote_name: str, trashed_at: str, via: str = "",
) -> bool:
    """Share the local trash transaction for archived and journal signals."""
    record = {
        "repo_id": repo_id,
        "owner": owner,
        "original_name": original,
        "original_path": str(candidate.resolve()),
        "remote_name": remote_name,
        "trashed_at": trashed_at,
    }
    if via:
        record["via"] = via
    if not remote_name:
        record["local_dirname"] = trash_mod.make_remote_trash_name(original, repo_id)
    ok, dest, msg = trash_mod.move_local_to_trash(candidate, record)
    if not ok or dest is None:
        output.warn(f"[{original}] 垃圾箱移动失败，将在下次 sync 重试: {msg}")
        return False
    record["local_path"] = str(dest)
    sync_state["Trash"][repo_id] = record
    sync_state["Repositories"].pop(repo_id, None)
    sync_state["Tombstones"][repo_id] = trashed_at
    sync_state["Known"] = [n for n in sync_state["Known"]
                           if str(n).casefold() != original.casefold()]
    signal = "删除日志" if via == "journal" else "GitHub 垃圾箱信号"
    output.good(f"[{original}] 已按{signal}移动到 {dest}")
    return True


def _persist_trash_signals(current: dict, sync_state: dict, moved: list[str]) -> None:
    current["Trash"].update(sync_state["Trash"])
    current["Tombstones"].update(sync_state["Tombstones"])
    current.setdefault("JournalSeen", {}).update(sync_state.get("JournalSeen", {}))
    for repo_id in sync_state["Trash"]:
        current["Repositories"].pop(repo_id, None)
    moved_fold = {n.casefold() for n in moved}
    current["Known"] = [n for n in current["Known"] if str(n).casefold() not in moved_fold]


def _apply_journal_signals(
    parsed: list[dict], local_owned: dict[str, Path], owner: str, sync_state: dict,
    skip: set[str], excluded_forks: set[str],
) -> tuple[list[str], list[str] | None]:
    """Apply unseen entries; None listing disables backfill after uncertainty."""
    moved: list[str] = []
    try:
        paths = journal.backend.list_paths(owner)
    except journal.JournalUnavailable as exc:
        output.warn(f"删除日志不可用，本轮不处理跨机删除，其余同步照常: {exc}")
        return moved, None
    seen = sync_state.setdefault("JournalSeen", {})
    seen_before = set(seen)
    active_ids = {str(r.get("id")) for r in parsed if not r.get("isArchived")}
    skip_fold = {n.casefold() for n in skip}
    local_fold = {n.casefold(): p for n, p in local_owned.items()}
    repos_state = sync_state["Repositories"]
    available = True
    for path in sorted(paths):
        if not path.startswith("deletions/") or not path.endswith(".json") or path in seen:
            continue
        try:
            entry = journal.read_entry(owner, path)
        except journal.JournalUnavailable as exc:
            output.warn(f"删除日志读取失败，停止本轮日志处理与回填，其余同步照常: {exc}")
            available = False
            break
        if entry is None:
            output.warn(f"删除日志条目无效，保留待下轮检查: {path}")
            continue
        repo_id, original = entry["repo_id"], entry["original_name"]
        if (entry["owner"].casefold() != owner.casefold() or repo_id in active_ids
                or original.casefold() in skip_fold or repo_id in excluded_forks):
            continue
        if repo_id in sync_state["Trash"]:
            seen[path] = _now_iso()
            continue
        try:
            candidate = None
            previous_path = repos_state.get(repo_id, {}).get("path")
            if previous_path:
                previous = Path(str(previous_path))
                if previous.is_dir() and any(previous.resolve() == p.resolve()
                                             for p in local_owned.values()):
                    # Repositories is only ever updated, so an old ID can still
                    # point at a path an active repo now records as its own.
                    reused = any(
                        rid != repo_id and rid in active_ids and record.get("path")
                        and Path(str(record["path"])).resolve() == previous.resolve()
                        for rid, record in repos_state.items()
                    )
                    if reused:
                        output.warn(f"[{original}] 删除日志的旧路径已被仍 active 的 repo 使用，暂不移动: {previous}")
                        followups.add(
                            f"{original} 的删除日志身份有歧义",
                            f"{previous} 同时记录为另一个仍 active 的 Repository ID；本轮保持原位。",
                            [], "journal-identity", identity=str(previous.resolve()),
                        )
                        continue
                    candidate = previous
            if candidate is None and original.casefold() in local_fold:
                fallback = local_fold[original.casefold()]
                resolved = fallback.resolve()
                other_id = any(
                    rid != repo_id and record.get("path")
                    and Path(str(record["path"])).resolve() == resolved
                    for rid, record in repos_state.items()
                )
                if not other_id:
                    ambiguous = any(
                        str(r.get("name", "")).casefold() == original.casefold()
                        and str(r.get("id")) != repo_id for r in parsed
                    )
                    if ambiguous:
                        output.warn(f"[{original}] 删除日志与同名不同 ID 的 repo 冲突，暂不移动: {resolved}")
                        followups.add(
                            f"{original} 的删除日志身份有歧义",
                            f"请核对 {resolved} 属于哪个 Repository ID；本轮保持原位。",
                            [], "journal-identity", identity=str(resolved),
                        )
                        continue
                    candidate = fallback
            if candidate is not None:
                if not _move_signalled_repo(
                    candidate, sync_state, repo_id=repo_id, owner=entry["owner"],
                    original=original, remote_name=entry["remote_name"],
                    trashed_at=entry["deleted_at"], via="journal",
                ):
                    continue
                moved.append(original)
            seen[path] = _now_iso()
        except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as exc:
            output.warn(f"[{original}] 删除日志路径无法可靠处理，下次重试: {exc}")
    if moved or set(seen) != seen_before:
        try:
            state_mod.update_state(lambda current: _persist_trash_signals(current, sync_state, moved))
        except (OSError, ValueError, TimeoutError) as exc:
            output.warn(f"删除日志处理状态暂未落盘，本轮结束时重试，其余同步照常: {exc}")
            available = False
    return moved, paths if available else None


def _apply_remote_trash_signals(
    parsed: list[dict], local_owned: dict[str, Path], owner: str, sync_state: dict,
    skip: set[str],
) -> list[str]:
    """Move old local copies before clone logic can see a new same-name repo."""
    moved: list[str] = []
    repos_state = sync_state["Repositories"]
    local_fold = {n.casefold(): (n, p) for n, p in local_owned.items()}
    skip_fold = {n.casefold() for n in skip}
    active_ids_by_name: dict[str, set[str]] = {}
    for item in parsed:
        if not item.get("isArchived"):
            active_ids_by_name.setdefault(str(item.get("name", "")).casefold(), set()).add(
                str(item.get("id", ""))
            )

    for remote in parsed:
        remote_owner = str(remote.get("owner", {}).get("login", ""))
        if remote_owner.casefold() != owner.casefold() or not remote.get("isArchived"):
            continue
        repo_id = str(remote.get("id") or "")
        remote_name = str(remote.get("name") or "")
        if not repo_id or not remote_name:
            continue
        previous = repos_state.get(repo_id, {})
        original = str(previous.get("name") or trash_mod.parse_original_name(remote_name) or remote_name)
        if original.casefold() in skip_fold:
            continue
        candidate: Path | None = None
        previous_path = previous.get("path")
        if previous_path and Path(str(previous_path)).is_dir():
            candidate = Path(str(previous_path))
        elif original.casefold() in local_fold:
            candidate = local_fold[original.casefold()][1]
        if candidate is None:
            continue

        # If a new active repo already reused the old name, an origin URL alone
        # cannot prove which immutable ID is checked out. Refuse an ambiguous move.
        same_name_active = active_ids_by_name.get(original.casefold(), set()) - {repo_id}
        if same_name_active and not previous:
            output.warn(f"[{original}] 同名新旧 Repository ID 并存但本机缺少旧 ID baseline，暂不移动；先人工核对。")
            continue

        if _move_signalled_repo(
            candidate, sync_state, repo_id=repo_id, owner=remote_owner, original=original,
            remote_name=remote_name, trashed_at=remote.get("archivedAt") or _now_iso(),
        ):
            moved.append(original)
    return moved


def _apply_remote_restore_signals(parsed: list[dict], sync_state: dict, skip: set[str]) -> list[str]:
    """Restore local trash when the same immutable ID is active under its old name."""
    restored: list[str] = []
    active_by_id = {str(r.get("id")): r for r in parsed if r.get("id") and not r.get("isArchived")}
    skip_fold = {n.casefold() for n in skip}
    for repo_id, record in list(sync_state["Trash"].items()):
        if record.get("local_only"):
            continue
        remote = active_by_id.get(repo_id)
        if remote is None:
            continue
        original = str(record.get("original_name") or "")
        if original.casefold() in skip_fold:
            continue
        if str(remote.get("name", "")).casefold() != original.casefold():
            continue
        ok, path, msg = trash_mod.restore_local_record(record)
        if not ok or path is None:
            output.warn(f"[{original}] GitHub 已恢复，但本地垃圾箱恢复失败: {msg}")
            continue
        sync_state["Trash"].pop(repo_id, None)
        sync_state["Tombstones"].pop(repo_id, None)
        sync_state["Repositories"][repo_id] = {
            "name": original,
            "path": str(path),
            "owner": str(remote.get("owner", {}).get("login", "")),
        }
        if not any(str(name).casefold() == original.casefold()
                   for name in sync_state["Known"]):
            sync_state["Known"].append(original)
        restored.append(original)
        output.good(f"[{original}] 已按 GitHub 恢复信号移回 {path}")
    return restored


def _sole_matching_nested_repo(
    dest: Path, owner: str, name: str,
) -> Path | None:
    """Return the sole child repo when a clone target is nested one level too deep.

    This is deliberately strict and read-only.  Any extra entry, damaged repo,
    unreadable directory, absent origin, or owner/name mismatch means "unknown"
    and leaves the generic conflict handling in charge.
    """
    try:
        entries = list(dest.iterdir())
    except OSError:
        return None
    if len(entries) != 1:
        return None
    child = entries[0]
    try:
        if not child.is_dir() or not (child / ".git").exists():
            return None
    except OSError:
        return None
    if git_ops.is_corrupt_repo(child) is not None:
        return None
    cur = git_ops.origin_url(child) or ""
    parsed = parse_github_remote(cur) if cur else None
    if (
        parsed is None
        or parsed.owner.casefold() != owner.casefold()
        or parsed.name.casefold() != name.casefold()
    ):
        return None
    return child


# ---------- main entry ----------

def _prompt_rebaseline() -> bool:
    try:
        return input("是否按新机器首次同步处理（重建本机仓库清单）并继续克隆？[y/N] ").strip().lower() in {"y", "yes", "是"}
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def run(ac: AutoCloneConfig, code_roots: list[Path], *, push: bool,
        auto_migrate: bool = True, claude_projects: Path | None = None,
        local_workers: int = 1,
        blocked_publish_paths: set[Path] | None = None,
        rebaseline: bool = False, interactive: bool = False,
        allow_archive: bool = True,
        remote_inventory_out: dict | None = None) -> list[tuple[str, str]]:
    """Returns the list of (old, new) renames auto-migrated from other machines
    (empty unless another machine renamed a repo and `auto_migrate` is on)."""
    output.section("GitHub repo 自动同步")

    if not auth.ensure_gh_authenticated():
        output.detail("跳过 GitHub repo 同步")
        return []

    _validate_roots(code_roots)
    state_existed = paths.known_repos_file().exists()
    try:
        sync_state = state_mod.load_state()
    except ValueError as exc:
        raise SystemExit(f"{exc}；状态不可信，停止所有 GitHub/垃圾箱操作") from exc

    raw_parsed = _gh_repo_list(ac.owner)
    internal_repos = {
        journal.JOURNAL_REPO.casefold(),
        wip_store.VAULT,
        root_files.ROOT_FILES_REPO.casefold(),
    }
    if remote_inventory_out is not None:
        for item in raw_parsed:
            if (
                str(item.get("owner", {}).get("login", "")).casefold() == ac.owner.casefold()
                and str(item.get("name", "")).casefold() == root_files.ROOT_FILES_REPO.casefold()
                and not item.get("isArchived")
            ):
                remote_inventory_out["root_files_ssh_url"] = str(item.get("sshUrl") or "")
        remote_inventory_out["pushed_at"] = {
            str(item.get("name") or ""): str(item.get("pushedAt") or "")
            for item in raw_parsed
            if item.get("name") and not item.get("isArchived")
        }

    parsed = [r for r in raw_parsed if not (
        str(r.get("owner", {}).get("login", "")).casefold() == ac.owner.casefold()
        and str(r.get("name", "")).casefold() in internal_repos
    )]
    if not parsed:
        return []

    def scan_local() -> tuple[dict[str, Path], bool]:
        owned, scan_degraded = _local_repos_by_owner(
            code_roots, ac.owner, max_workers=local_workers,
        )
        return {n: p for n, p in owned.items()
                if n.casefold() not in internal_repos}, scan_degraded

    all_owned = [r for r in parsed
                 if str(r.get("owner", {}).get("login", "")).casefold() == ac.owner.casefold()]
    all_owned_by_name = {str(r.get("name", "")).casefold(): r for r in all_owned}
    literal_skip, root_ignore_matchers = ignore_rules.combined_ignored_names(code_roots, ac.skip)

    def _is_skipped(repo_name: str) -> bool:
        if any(s.casefold() == repo_name.casefold() for s in literal_skip):
            return True
        return any(m.matches(repo_name) for m in root_ignore_matchers)

    skip = {
        n for n in ({str(r.get("name", "")) for r in all_owned} | set(literal_skip))
        if n and _is_skipped(n)
    }
    signal_owned = [r for r in all_owned if ac.include_forks or not r.get("isFork")]
    restored_from_trash = _apply_remote_restore_signals(signal_owned, sync_state, skip)
    if restored_from_trash:
        def persist_restores(current: dict) -> None:
            for repo_id, record in sync_state["Repositories"].items():
                if record.get("name") in restored_from_trash:
                    current["Repositories"][repo_id] = record
                    current["Trash"].pop(repo_id, None)
                    current["Tombstones"].pop(repo_id, None)
            current["Known"] = sorted(set(current["Known"]) | set(restored_from_trash), key=str.casefold)
        state_mod.update_state(persist_restores)
    # Independently of the exclusion logic below, keep a set of all forks-you-own —
    # used after clone (v2.2.9+) to auto-configure the `upstream` remote.
    all_forks: set[str] = {r["name"] for r in all_owned if r.get("isFork")}
    # ac.include_forks (default True, v2.2.8+) controls whether forks-you-own are
    # treated as auto_clone-managed repos:
    #   True  → forks behave just like own repos (cloned, tracked, archived on
    #           local-delete --push)
    #   False → forks excluded entirely (pre-v2.2.8 behavior; useful when you fork
    #           upstream just to read code and don't want clutter locally)
    # Archived repos are always skipped from active regardless of include_forks.
    if ac.include_forks:
        fork_set: set[str] = set()
        active = {r["name"]: r["sshUrl"]
                  for r in all_owned if not r.get("isArchived")}
    else:
        fork_set = {r["name"] for r in all_owned if r.get("isFork")}
        active = {r["name"]: r["sshUrl"]
                  for r in all_owned if not r.get("isFork") and not r.get("isArchived")}

    local_owned, degraded = scan_local()
    degraded_warned = False

    def warn_degraded() -> None:
        nonlocal degraded_warned
        if degraded and not degraded_warned:
            output.warn(
                "本地 origin 扫描退化（超时或 git 不可用）：本轮禁止归档、"
                "垃圾箱本地移动和自动改名，known 只增不减；clone 仍可继续。"
            )
            degraded_warned = True

    warn_degraded()

    # Trash moves must precede rename migration and clone. A newly-created repo
    # may already reuse the old name; immutable Repository IDs disambiguate it.
    moved_to_trash = [] if degraded else _apply_remote_trash_signals(
        signal_owned, local_owned, ac.owner, sync_state, skip,
    )
    if moved_to_trash:
        state_mod.update_state(
            lambda current: _persist_trash_signals(current, sync_state, moved_to_trash),
        )
        local_owned, scan_degraded = scan_local()
        degraded = degraded or scan_degraded
        warn_degraded()

    journal_paths = None
    if not degraded:
        excluded_forks = set() if ac.include_forks else {
            str(r.get("id")) for r in all_owned if r.get("isFork")
        }
        journal_moves, journal_paths = _apply_journal_signals(
            parsed, local_owned, ac.owner, sync_state, skip, excluded_forks,
        )
        if journal_moves:
            local_owned, scan_degraded = scan_local()
            degraded = degraded or scan_degraded
            warn_degraded()

    # v2.5.0: pick up repos renamed on ANOTHER machine before computing the
    # clone/delete sets. A rename shows up here as "origin name gone from GitHub,
    # new name appears" — which the naive logic below would read as
    # delete-local + clone-fresh (losing local uncommitted work). Migrating first
    # (mv dir + origin set-url) then re-scanning makes the repo look in-sync.
    migrations: list[tuple[str, str]] = []
    if auto_migrate and not degraded:
        from codesync import rename as rename_mod
        migrations = rename_mod.detect_and_migrate(
            local_owned, active, ac.owner, claude_projects=claude_projects,
        )
        if migrations:
            local_owned, scan_degraded = scan_local()
            degraded = degraded or scan_degraded
            warn_degraded()
        if push and not degraded:
            explorer_renames = rename_mod.detect_explorer_renames(
                local_owned, active, all_owned_by_name, sync_state, ac.owner,
                claude_projects=claude_projects,
            )
            if explorer_renames:
                migrations.extend(explorer_renames)
                local_owned, scan_degraded = scan_local()
                degraded = degraded or scan_degraded
                warn_degraded()

    local_managed = {n: p for n, p in local_owned.items()
                     if n not in fork_set and not _is_skipped(n)}
    active_managed = {n: url for n, url in active.items() if not _is_skipped(n)}

    known = list(sync_state.get("Known") or [])
    tombstones = dict(sync_state.get("Tombstones") or {})
    first_run = not state_existed
    known_set = set(known) if known else set()

    # GitHub repo names are case-insensitive-unique. Compare every membership
    # case-folded — otherwise an origin URL whose casing differs from the
    # canonical name reads as "this name deleted locally" + "that name new on
    # GitHub", i.e. a delete + re-clone of the same repo (the flap).
    local_fold = {n.lower() for n in local_managed}
    known_fold = {n.lower() for n in known_set}
    active_fold = {n.lower() for n in active_managed}
    tomb_ids = {str(key) for key in tombstones if str(key)}
    local_only_ids = {str(record["repo_id"]) for record in sync_state["Trash"].values()
                      if record.get("local_only") and record.get("repo_id")}
    active_canon = {n.lower(): n for n in active_managed}

    def _remote_id(name: str) -> str:
        # Tombstones record intent, not a destructive safety boundary. Missing
        # remote IDs therefore fail open: silently omitting a local repo is
        # harder to detect than cloning one extra copy.
        return str((all_owned_by_name.get(name.casefold()) or {}).get("id") or "")

    to_clone: list[str] = []
    tomb_blocked: list[str] = []
    held_rm: list[tuple[str, Path]] = []
    to_archive: list[str] = []
    missing_for_archive: list[str] = []

    if rebaseline and degraded:
        output.warn("本地 origin 扫描退化，不重建 baseline（本机仓库清单）；按普通 degraded 流程继续，known 只增不减。")
        rebaseline = False

    if first_run:
        if rebaseline:
            output.detail("已是首次运行，无需重建 baseline（本机仓库清单）。")
        output.detail("首次运行（无 state 文件），建立 baseline，不做破坏性操作")
        to_clone = [n for n in active_managed
                    if n.lower() not in local_fold
                    and _remote_id(n) not in tomb_ids
                    and not n.startswith(trash_mod.REMOTE_TRASH_PREFIX)]
    else:
        if len(known_set) > 0:
            shrink = (len(known_set) - len(active_managed)) * 100.0 / len(known_set)
            if shrink > ac.abort_if_shrink_pct:
                output.err(
                    f"GitHub 列表骤减 {shrink:.1f}%（>{ac.abort_if_shrink_pct}%），可能 API 异常，abort"
                )
                raise SystemExit(
                    f"GitHub 列表骤减保护触发（known={len(known_set)}, active={len(active_managed)}）"
                )
        # Keep the shrink guard above tied to the original baseline. Both the
        # flag and explicit interactive consent use this same planning pass;
        # re-planning uses existing scan/list data, with no extra subprocesses.
        def truly_missing(name: str) -> bool:
            previous = next((r for r in sync_state["Repositories"].values()
                             if str(r.get("name", "")).casefold() == name.casefold()), None)
            if previous and Path(str(previous.get("path", ""))).exists():
                return False
            return not any((root / name).exists() for root in code_roots)

        def _same_known_repo_id(name: str) -> bool:
            """Return False when `Repositories` proves `name` belonged to an OLD ID
            and a brand-new repository has since reused `name` on GitHub."""
            rem_id = _remote_id(name)
            if not rem_id:
                return True
            recorded_ids = [
                rid for rid, rec in sync_state.get("Repositories", {}).items()
                if isinstance(rec, dict)
                and str(rec.get("owner", "")).casefold() == ac.owner.casefold()
                and str(rec.get("name", "")).casefold() == name.casefold()
            ]
            if not recorded_ids:
                return True
            return rem_id in recorded_ids

        # Drop stale Known names superseded by a brand-new repo reusing the name,
        # so the new repo enters `to_clone` instead of `missing_for_archive`.
        reused_names = {
            n for n in known_set
            if n.lower() in active_fold and n.lower() not in local_fold and not _same_known_repo_id(n)
        }
        if reused_names:
            known_set -= reused_names
            known_fold = {n.lower() for n in known_set}

        while True:
            if rebaseline:
                retained = {n for n in known_set if n.lower() in local_fold}
                removed = sorted(known_set - retained, key=str.casefold)
                known_set = retained
                known_fold = {n.lower() for n in known_set}
                if removed:
                    # Persist BEFORE any clone: an interrupted run would
                    # otherwise leave the old Known on disk, and the next plain
                    # sync would read the not-yet-cloned names as local deletes
                    # (below the guard threshold) and archive them.
                    gone = {n.casefold() for n in removed}

                    def persist_rebaseline(current: dict) -> None:
                        current["Known"] = [n for n in current["Known"]
                                            if str(n).casefold() not in gone]
                        current["PendingArchives"] = {
                            repo_id: record
                            for repo_id, record in current["PendingArchives"].items()
                            if str(record.get("name", "")).casefold() not in gone
                        }
                    state_mod.update_state(persist_rebaseline)
                    output.warn(
                        f"重建 baseline：从 Known 移除了 {len(removed)} 个本地缺失名字；"
                        "它们将按现有排除规则 clone，保留 tombstone / 垃圾箱 / 删除日志记录，"
                        "本轮不会归档任何 repo。"
                    )
                    names = ", ".join(removed[:20])
                    if len(removed) > 20:
                        names += f" …等 {len(removed)} 个"
                    output.detail(names)
                else:
                    output.detail("Known 中没有本地缺失名字，无需重建 baseline。")
            to_clone = [n for n in active_managed
                        if n.lower() not in known_fold
                        and n.lower() not in local_fold
                        and _remote_id(n) not in tomb_ids
                        and not n.startswith(trash_mod.REMOTE_TRASH_PREFIX)]
            # A tombstoned repo reappearing in active (most likely unarchived on the
            # web) is NOT auto-resurrected — the deletion intent stays until the
            # user restores it by cloning it back manually.
            # Local-only deletions deliberately leave the remote active.
            tomb_blocked = [n for n in active_managed
                            if _remote_id(n) in tomb_ids and n.lower() not in local_fold
                            and _remote_id(n) not in local_only_ids]
            # Absence from the list is NOT a delete signal: transfer, permission
            # changes and partial API data are indistinguishable. Only an explicit
            # isArchived record is acted on by _apply_remote_trash_signals above.
            local_paths_fold = {n.lower(): p for n, p in local_managed.items()}
            held_rm = [(n, local_paths_fold[n.lower()])
                       for n in known_set
                       if n.lower() in local_paths_fold
                       and n.lower() not in active_fold]
            if not degraded:
                # A tombstoned ID means "deliberately absent, leave the remote
                # alone" (e.g. delete --local-only); a stale Known name must not
                # turn it into an archive.
                missing_for_archive = [n for n in known_set
                                       if n.lower() in active_fold
                                       and n.lower() not in local_fold
                                       and _remote_id(n) not in tomb_ids
                                       and truly_missing(n)]
                if remote_inventory_out is not None and missing_for_archive:
                    remote_inventory_out["missing_for_archive"] = list(missing_for_archive)
            if push and allow_archive and not degraded:
                to_archive = list(missing_for_archive)
                # Symmetric to the GitHub-shrink guard above, but for the LOCAL side.
                # to_archive fires when a known+active repo is missing locally — the
                # intended signal being "user deleted it locally". But if a LARGE
                # fraction of should-be-local repos vanished at once (code_roots
                # misconfigured, unmounted drive, failed scan, or — pre-v2.6.2 — repos
                # that were never cloned but got seeded into `known`), that's almost
                # certainly not a deliberate bulk delete. Abort before archiving
                # anything rather than mirror a phantom deletion to GitHub.
                should_be_local = [n for n in known_set if n.lower() in active_fold]
                if should_be_local:
                    missing_pct = len(to_archive) * 100.0 / len(should_be_local)
                    if missing_pct > ac.abort_if_local_missing_pct:
                        output.err(
                            f"本地缺失 {missing_pct:.0f}% 的应在本地 repo "
                            f"（{len(to_archive)}/{len(should_be_local)} 个扫不到），"
                            f"超过 {ac.abort_if_local_missing_pct}% 阈值 — 可能 code_roots 配错/"
                            f"盘没挂/扫描异常，abort（不归档任何 repo）"
                        )
                        present = len(should_be_local) - len(to_archive)
                        if present * 10 <= len(should_be_local):
                            output.warn("看起来像是新机器 / 新盘，本地几乎没有已知 repo。")
                        else:
                            output.warn(
                                f"本地仍有 {present} 个已知 repo，不像新机器；"
                                "更可能是 code_roots 配错或盘没挂。"
                            )
                        output.detail("配置的 code_roots：")
                        for root in code_roots:
                            output.detail(f"  - {root}")
                        output.detail(
                            f"应在本地 {len(should_be_local)}、找到 {present}、缺失 {len(to_archive)}"
                        )
                        output.detail(
                            "如确属有意批量删除，把 [auto_clone] abort_if_local_missing_pct "
                            "调高（或设 100）再跑"
                        )
                        if interactive:
                            output.detail(
                                "输入 y（新机器首次同步 / 重建本机仓库清单）：只从 Known 移除本地缺失名字，保留 tombstone / 垃圾箱 / "
                                "删除日志记录，本轮按现有排除规则 clone 它们，不归档任何 repo。"
                            )
                            output.detail("默认 N：退出，不做任何改动；请检查 code_roots / 盘符。")
                            if _prompt_rebaseline():
                                rebaseline = True
                                continue
                        output.detail(
                            "确认 code_roots 指向正确的盘、确实是新机器 / 新盘后，"
                            "可运行 codesync sync --rebaseline（新机器首次同步 / 重建本机仓库清单）；"
                            "只重置 Known 中缺失的名字，保留其他状态（tombstone / 垃圾箱 / 删除日志记录）。"
                        )
                        raise SystemExit(
                            f"批量归档保护触发（missing={len(to_archive)}, "
                            f"should_be_local={len(should_be_local)}）"
                        )
            break

    # Delete signals held back because local-only work would be lost. Printed
    # outside the countdown — these are NOT acted on, only surfaced (and they
    # re-surface every run until resolved).
    _report_held_remotes(held_rm)

    # Tombstoned repos that reappeared on GitHub — visible, but never auto-cloned.
    if tomb_blocked:
        output.warn(f"{len(tomb_blocked)} 个曾被删除的 repo 又出现在 GitHub 上（可能被 unarchive），不自动 clone：")
        for n in tomb_blocked:
            output.detail(f"  - {n} —— 想恢复就手动 clone 回 code_roots，下次 sync 自动解除标记")

    # confirm destructive
    destructive = len(to_archive)
    if destructive > 0:
        print()
        if to_archive:
            output.warn(f"即将归档 GitHub 上 {len(to_archive)} 个 repo（本地已删除）:")
            for n in to_archive:
                output.detail(f"  - {n}")
        print()
        if not ac.skip_confirmation:
            output.info("  5 秒后执行（Ctrl+C 取消）...")
            try:
                for i in range(5, 0, -1):
                    output.detail(f"{i}...")
                    time.sleep(1)
            except KeyboardInterrupt:
                output.info("已取消")
                return migrations

    # clone
    if to_clone:
        output.detail(f"clone 缺失的 {len(to_clone)} 个 repo:")
        target = Path(paths.expand(ac.target))
        target.mkdir(parents=True, exist_ok=True)
        # Lazy import: fork_setup imports auth which is fine, but keeping it lazy
        # mirrors the rest of this module and avoids cycles if structure shifts.
        from codesync.fork_setup import add_upstream_for_fork
        from codesync import daemon as daemon_mod
        for name in to_clone:
            if daemon_mod.should_abort_background_sync():
                break
            url = active_managed[name]
            dest = target / name

            def block_publish() -> None:
                # A path that failed auto-clone classification must not be
                # reinterpreted as an orphan by the later publish phase in this
                # same run.  Keep the API optional for standalone callers.
                if blocked_publish_paths is not None:
                    blocked_publish_paths.add(dest)

            if dest.exists():
                damage = git_ops.is_corrupt_repo(dest)
                cur = git_ops.origin_url(dest) or ""
                parsed_cur = parse_github_remote(cur) if cur else None
                same_origin = (
                    parsed_cur is not None
                    and parsed_cur.owner.casefold() == ac.owner.casefold()
                    and parsed_cur.name.casefold() == name.casefold()
                )

                if damage == "husk":
                    output.warn(
                        f"[{name}] 目标路径是半删除残骸，工作区可能仍有用户文件；"
                        f"不自动删除。请运行：codesync delete {name}"
                    )
                    followups.add(
                        f"{name} 是半删除残骸",
                        f"{dest} 的 .git 缺少 HEAD，工作区可能仍有用户文件。",
                        [f"codesync delete {name}"],
                        "husk",
                        identity=str(dest),
                    )
                    block_publish()
                    continue

                if damage == "incomplete-clone" and same_origin:
                    # Recheck immediately before moving. The directory may have
                    # changed since the first classification above; anything but
                    # the exact empty-worktree clone fingerprint stays in place.
                    damage = git_ops.is_corrupt_repo(dest)
                    if damage == "incomplete-clone":
                        moved, trash_dest, move_msg = _move_incomplete_clone_to_trash(dest)
                        if moved:
                            output.detail(
                                f"[{name}] 未完成的 clone 残骸已移入 .codesync-trash，重新 clone"
                            )
                        else:
                            command = _manual_trash_move_command(dest, trash_dest)
                            output.warn(
                                f"[{name}] 未完成的 clone 残骸移动失败，不 clone: {move_msg}\n"
                                f"    源路径: {dest}\n"
                                f"    垃圾箱目标: {trash_dest}\n"
                                f"    手动移动：{command}"
                            )
                            followups.add(
                                f"{name} 的 clone 残骸移动失败",
                                f"自动移动 {dest} 到本地垃圾箱失败；目录保持原位且本轮不会 clone。",
                                [command, "codesync sync"],
                                "stale-clone",
                                identity=str(dest),
                            )
                            block_publish()
                            continue

                if dest.exists() and same_origin:
                    output.warn(
                        f"[{name}] 目标目录已经是该 repo，本轮跳过 clone: {dest}"
                    )
                    followups.add(
                        f"{name} 已存在但未进入本轮 repo 扫描",
                        f"{dest} 的 origin 归属正确；请检查 Git 状态后重跑 sync。",
                        [f'git -C "{dest}" status', "codesync sync"],
                        "existing-clone",
                        identity=str(dest),
                    )
                    block_publish()
                    continue

                empty_target = False
                if not cur and damage is None and reserved_names.is_plain_directory(dest):
                    try:
                        empty_target = not any(dest.iterdir())
                    except OSError:
                        pass
                if empty_target:
                    # Never clone INTO the existing directory: when a clone fails,
                    # git empties a pre-existing target, taking along anything
                    # written there mid-transfer. rmdir refuses atomically if the
                    # directory is no longer empty; git then owns a fresh one.
                    try:
                        dest.rmdir()
                    except OSError:
                        empty_target = False
                    else:
                        output.detail(f"[{name}] 目标目录为空，移除后重新 clone: {dest}")
                if not empty_target and dest.exists():
                    if not cur and reserved_names.applies() and reserved_names.only_reserved(dest):
                        followups.report_reserved_names(
                            dest, reserved_names.find_reserved(dest),
                            "目标目录只有 Windows 保留名文件，通常是 bash 的 >nul 误建，"
                            "不是项目内容",
                        )
                        block_publish()
                        continue
                    move = f'mv "{dest}" "{dest.parent / ("." + dest.name + "-local")}"'
                    if cur:
                        set_url = f'git -C "{dest}" remote set-url origin {url}'
                        output.warn(
                            f"[{name}] 目标路径已存在且不属于期望 repo，不覆盖\n"
                            f"    本地 origin: {cur}\n"
                            f"    期望 origin: {url}\n"
                            f"    目标路径: {dest}\n"
                            f"    确认内容属于期望 repo：{set_url}\n"
                            f"    内容是别的东西：{move}"
                        )
                        commands = [set_url, move, "codesync sync"]
                    else:
                        nested = _sole_matching_nested_repo(dest, ac.owner, name)
                        if nested is not None:
                            backup = dest.with_name(f"{dest.name}.layout-backup")
                            lift = f'mv "{backup / nested.name}" "{dest}"'
                            output.warn(
                                f"[{name}] 仓库多嵌套了一层，本轮不 clone、也不 publish\n"
                                f"    外层目录: {dest}\n"
                                f"    实际 repo: {nested}\n"
                                f"    匹配 origin: {url}\n"
                                "    Codesync 不自动移动用户目录；请先确认工作区干净，再调整布局。"
                            )
                            commands = [
                                f'git -C "{nested}" status --short --branch',
                                f'mv "{dest}" "{backup}"',
                                lift,
                                "codesync sync",
                            ]
                            followups.add(
                                f"{name} 的仓库多嵌套一层",
                                f"{dest} 本身不是 repo；唯一子目录 {nested} 才是期望的 "
                                f"{ac.owner}/{name}。本轮已同时阻止 clone 和 publish。",
                                commands,
                                "nested-clone-layout",
                                identity=str(dest),
                            )
                            block_publish()
                            continue
                        output.warn(
                            f"[{name}] 目标路径已存在但没有可解析的 GitHub origin，不覆盖\n"
                            f"    期望 origin: {url}\n"
                            f"    目标路径: {dest}\n"
                            f"    内容是别的东西：{move}\n"
                            "    本轮 publish 同样跳过此路径；请先人工确认目录身份。"
                        )
                        commands = [move, "codesync sync"]
                    followups.add(
                        f"{name} 的 clone 目标目录有冲突",
                        f"{dest} 不属于期望的 {ac.owner}/{name}；codesync 不会覆盖现有内容。",
                        commands,
                        "clone-conflict",
                        identity=str(dest),
                    )
                    block_publish()
                    continue
            output.detail(f"[{name}] clone -> {dest}")
            r = proc.run(
                ["git", "clone", url, str(dest)],
                timeout=proc.T_NET_CLONE,
                capture=False,
            )
            if r.returncode != 0:
                if proc.timed_out(r):
                    output.warn(
                        f"[{name}] git clone 超时（>{proc.T_NET_CLONE}s）；"
                        f"半成品目录可能保留在 {dest}，请人工核对"
                    )
                else:
                    output.warn(f"[{name}] git clone 失败: {(r.stderr or '').strip()}")
                block_publish()
                continue
            if git_ops.mark_successful_empty_clone(dest):
                output.detail(f"[{name}] 远端尚无提交，已记录为合法空 repo")
            # v2.2.9+: for fresh clone of a fork, auto-configure `upstream` so the
            # user's "fetch from upstream + cherry-pick" workflow is ready out of
            # the box. Best-effort; failure here just logs a warning (user can
            # run `codesync fork-setup` later or add manually).
            if name in all_forks:
                ok, msg = add_upstream_for_fork(dest, ac.owner, name)
                if ok:
                    output.detail(f"[{name}] upstream → {msg}")
                else:
                    output.warn(f"[{name}] upstream 未配置: {msg}（可后续 `codesync fork-setup` 补）")

    # Move a locally-deleted repo to GitHub trash (push mode only). The local
    # directory is already gone; GitHub retains the complete pushed history.
    deferred_archive: set[str] = set(missing_for_archive)
    if to_archive:
        output.detail("把 GitHub repo 移入垃圾箱:")
        for name in to_archive:
            canon = active_canon[name.lower()]
            remote = all_owned_by_name.get(canon.casefold())
            if remote and remote.get("isArchived"):
                remote = None
            if remote is None:
                deferred_archive.add(name)
                continue
            ident = trash_mod.RepoIdentity(
                repo_id=str(remote.get("id") or ""), owner=ac.owner, name=canon,
            )
            output.detail(f"[{canon}] rename zz-trash + archive")
            ok, record, msg = trash_mod.trash_remote(ident)
            if not ok or record is None:
                output.warn(f"[{canon}] GitHub 垃圾箱操作失败，将在下次 sync 重试: {msg}")
                deferred_archive.add(name)
                continue
            # Keep the listing's active-ID gate consistent with our successful archive.
            remote["isArchived"] = True
            sync_state["Trash"][ident.repo_id] = record
            sync_state["Tombstones"][ident.repo_id] = record["trashed_at"]
            sync_state["Repositories"].pop(ident.repo_id, None)
            sync_state["PendingArchives"].pop(ident.repo_id, None)
            deferred_archive.discard(name)

    # update state
    #
    # v2.6.2: `known` now records ONLY repos actually present locally after this
    # run — NOT every active GitHub repo. The old seeding (active_managed.keys()
    # ∪ local) was the root cause of the mass-archive incident: a GitHub repo you
    # never cloned on this machine got written into `known`, and the next push
    # run saw it as known+active+not-local and archived it as a "local deletion".
    #
    # Local-only `known` keeps the clone-vs-archive disambiguation correct:
    #   - active, not local, NOT in known  → genuinely new (or never-cloned) → clone
    #   - active, not local, IS in known   → was local last run, now gone → archive
    # A failed/absent clone simply stays out of `known`, so it's retried (cloned)
    # next run instead of being archived. The deliberate-delete case still works:
    # the repo was in `known` from the prior run when it was local.
    final_local, final_scan_degraded = scan_local()
    degraded = degraded or final_scan_degraded
    warn_degraded()
    final_local_managed = [n for n in final_local
                           if n not in fork_set and not _is_skipped(n)]
    # A deferred local deletion stays known, otherwise a --no-push run or one
    # transient archive failure would erase the intent and re-clone it next time.
    if degraded:
        new_known = sorted(set(known_set) | set(final_local_managed), key=str.casefold)
    else:
        new_known = sorted(set(final_local_managed) | deferred_archive, key=str.casefold)
    final_records: dict[str, dict] = {}
    for local_name, local_path in final_local.items():
        if local_name not in final_local_managed:
            continue
        remote = all_owned_by_name.get(local_name.casefold())
        if remote and remote.get("id"):
            repo_id = str(remote["id"])
            prev_rec = sync_state.get("Repositories", {}).get(repo_id) or {}
            rec_entry: dict = {
                "name": local_name,
                "path": str(local_path.resolve()),
                "owner": ac.owner,
            }
            if prev_rec.get("local_only_rename") and local_path.name.casefold() != local_name.casefold():
                rec_entry["local_only_rename"] = True
            final_records[repo_id] = rec_entry
    pending: dict[str, dict] = {}
    for name in deferred_archive:
        remote = all_owned_by_name.get(name.casefold())
        if remote and remote.get("isArchived"):
            remote = None
        if remote and remote.get("id"):
            pending[str(remote["id"])] = {"name": name, "since": _now_iso()}

    if push and not degraded and journal_paths is not None:
        active_ids = {str(r.get("id")) for r in parsed if not r.get("isArchived")}
        for record in sync_state["Trash"].values():
            repo_id = str(record.get("repo_id") or "")
            if (record.get("local_only") or not repo_id or repo_id in active_ids
                    or str(record.get("owner", "")).casefold() != ac.owner.casefold()
                    or any(p.startswith(journal.entry_prefix(repo_id)) for p in journal_paths)):
                continue
            if journal.publish_deletion(record):
                journal_paths.append(journal.entry_prefix(repo_id))

    def persist_final(current: dict) -> None:
        current.setdefault("JournalSeen", {}).update(sync_state.get("JournalSeen", {}))
        current["Known"] = new_known
        current["Repositories"].update(final_records)
        current["Trash"].update(sync_state["Trash"])
        current["Tombstones"].update(sync_state["Tombstones"])
        for repo_id in final_records:
            current["Tombstones"].pop(repo_id, None)
        current["PendingArchives"] = pending
        for repo_id in current["Trash"]:
            current["Repositories"].pop(repo_id, None)
    saved = state_mod.update_state(persist_final)
    extra = f", trash={len(saved['Trash'])}, pending={len(pending)}"
    output.detail(f"state 已更新（known={len(new_known)}{extra}）")
    return migrations
