"""Project-scoped, receive-only hand-off for editors and coding tools."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from typing import Any

from codesync import (
    checkpoint, config, continuity, daemon, output, shadow_wip as w, updater, wip_store, workarea,
)


def locate(cfg: config.Config, cwd: Path) -> Path | None:
    """Only an exact configured first-level Git checkout can be resumed."""
    actual = cwd.resolve(strict=True)
    found = []
    for root in cfg.code_roots_expanded:
        if workarea.is_inside(actual):
            root = root / workarea.AREA
        if actual.parent == root.resolve():
            candidate = root / actual.name
            if candidate.samefile(actual) and checkpoint.managed(cfg, candidate):
                found.append(candidate)
    return found[0] if len(found) == 1 else None


def receive(cfg: config.Config, cwd: Path) -> dict[str, Any]:
    if config.code_root_problems(cfg):
        return {"state": "unavailable"}
    repo = locate(cfg, cwd)
    if repo is None:
        return {"state": "excluded"}
    before = w._current_branch(repo)
    if not before or w.has_active_index_lock(repo):
        return {"state": "busy"}
    if not updater.enforce_up_to_date(cfg.update):
        return {"state": "unavailable"}
    with daemon.acquire_foreground_sync_lock(timeout_sec=20) as held:
        if not held:
            return {"state": "busy"}
        if config.load() != cfg or locate(cfg, cwd) != repo or w._current_branch(repo) != before:
            return {"state": "changed"}
        # Do not call the global foreground completion hook. Only this checkout
        # was inspected; the daemon must not discard other pending edits.
        old_head = w._rev_parse(repo, "HEAD")
        result = w.sync_repo_shadow(repo, safe_resume=True,
                                    exclude_nested=continuity.exclusions(repo, cfg))
        if result.conflict:
            return {"state": "conflict"}
        if not result.ok or result.oversized_count or not result.inspection:
            return {"state": "review"}
        scan = result.inspection
        if scan.branch != before:
            return {"state": "changed"}
        return {
            **continuity.observation("clean" if scan.is_clean else "saved", scan, result.draft,
                                     result.project_key, result.source_key),
            "received": result.hydrated, "advanced": old_head != scan.head_oid, "project": repo.name,
        }


def run(*, machine: bool = False) -> int:
    messages = {
        "excluded": "请选择已启用私有草稿的一级 Git 工作区。",
        "busy": "Git 或后台同步正在运行，稍后重新检查。",
        "changed": "工作区或分支有变化，请重新核实。",
        "unavailable": "无法核实配置、版本或远端状态，保留本地工作。",
        "review": "无法确认工作区与远端一致，请核对分支、本地修改和私有草稿。",
        "conflict": "双方都有未同步的修改，未覆盖本机文件。",
    }
    try:
        if machine:
            with redirect_stdout(io.StringIO()):
                data = receive(config.load(), Path.cwd())
        else:
            data = receive(config.load(), Path.cwd())
    except (OSError, RuntimeError, ValueError, wip_store.Unavailable):
        data = {"state": "unavailable"}
    state = data["state"]
    if machine:
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    elif state in messages:
        output.warn(messages[state])
    else:
        action = "已接收私有草稿" if data["received"] else (
            "已接续正式提交" if data.get("advanced") else "已核对远端版本"
        )
        output.good(f"{data['project']} · {data['branch']} · {data['head'][:10]} · {action}")
    return 0 if state in {"saved", "clean"} else 1
