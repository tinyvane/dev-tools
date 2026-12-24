from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

from codesync import config as cfg_mod
from codesync import followups, git_ops, git_transport, output, proc, status as status_mod
from codesync.known_hosts import KnownHostsState


def _format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _report_damaged_repos(damaged: list[git_ops.DamagedRepo]) -> None:
    husks = [item.path for item in damaged if item.kind == "husk"]
    incomplete = [item.path for item in damaged if item.kind == "incomplete-clone"]
    if husks:
        output.warn(f"{len(husks)} 个目录的 .git 残缺（疑似删除未完成留下的残骸），已跳过同步:")
        for repo in husks:
            output.warn(f"  {repo.name}  →  移入本地垃圾箱: codesync delete {repo.name}")
            followups.add(
                f"{repo.name} 是半删除残骸",
                f"{repo} 的 .git 不完整；工作区可能仍有用户文件，不会自动删除。",
                [f"codesync delete {repo.name}"],
                "husk",
                identity=str(repo),
            )
    if incomplete:
        output.warn(f"{len(incomplete)} 个目录是未完成的 clone 残骸，已跳过同步:")
        for repo in incomplete:
            output.warn(f"  {repo.name}  →  移入本地 .codesync-trash 后，下轮 sync 会重新 clone")
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            trash_target = (
                repo.parent / ".codesync-trash"
                / f"incomplete-clone--{stamp}--{repo.name}"
            )
            move = (
                f'New-Item -ItemType Directory -Force "{trash_target.parent}"; '
                f'Move-Item -LiteralPath "{repo}" -Destination "{trash_target}"'
                if os.name == "nt"
                else f'mkdir -p "{trash_target.parent}" && mv "{repo}" "{trash_target}"'
            )
            followups.add(
                f"{repo.name} 是未完成的 clone 残骸",
                f"{repo} 没有可用分支或工作区文件；先完整移入本地垃圾箱，再重新 clone。",
                [move, "codesync sync"],
                "stale-clone",
                identity=str(repo),
            )


def _safety_countdown(
    net_workers: int,
    local_workers: int,
    mux_enabled: bool,
    mux_reason: str = "",
    known_hosts: KnownHostsState | None = None,
    seconds: int = 10,
) -> bool:
    """Explain network safeguards and allow Ctrl+C before sync writes/network."""
    output.section("同步安全提示")
    output.info("  GitHub SSH 将走官方端点 ssh.github.com:443，不连接 github.com:22")
    output.info("  push 只处理真正 ahead / 有提交的仓库，已同步仓库不会建立 push 连接")
    output.info(
        f"  本次 Git 并发：网络操作 workers={net_workers}，"
        f"本地扫描 workers={local_workers}"
    )
    if mux_enabled:
        output.info("  SSH 连接复用：已启用（一条连接承载全部 GitHub 操作）")
    else:
        output.info(f"  SSH 连接复用：未启用（{mux_reason or '不可用'}）")
    if known_hosts is not None and known_hosts.enabled:
        output.info(f"  GitHub 443 known_hosts：已启用（来源 {known_hosts.source}）")
    else:
        reason = known_hosts.reason if known_hosts is not None else "不可用"
        output.info(f"  GitHub 443 known_hosts：未启用（{reason or '不可用'}）")
    if seconds > 0:
        output.warn(f"{seconds} 秒后开始同步；如不希望继续，请按 Ctrl+C 中断。")
    else:
        output.warn("同步倒计时已关闭，即将开始同步。")
    try:
        for remaining in range(seconds, 0, -1):
            output.detail(f"  {remaining}...")
            time.sleep(1)
    except KeyboardInterrupt:
        output.info("已取消同步，尚未执行 clone / publish / commit / pull / push。")
        return False
    return True


def _has_network_work(cfg: cfg_mod.Config) -> bool:
    """Whether this run will issue any network Git command (gates the prewarm).

    Deliberately cheap: auto_clone always does a remote inventory, and every
    discovered repo gets pulled. any_repo short-circuits at the first hit
    instead of building and sorting the full list, which step 3 rebuilds
    anyway — deliberately, since step 3 must run AFTER auto-clone and publish
    so freshly created repos are included. The orphan scan is NOT consulted —
    it spawns a `git config --get` per directory, and paying that just to
    decide whether to open one SSH connection would reintroduce exactly the
    duplicated scanning this exists to remove.
    """
    if cfg.auto_clone is not None:
        return True
    return git_ops.any_repo(cfg.code_roots_expanded)


def run_sync(status_only: bool = False, net_workers: int | None = None,
             local_workers: int | None = None,
             problems_only: bool = False, no_publish: bool = False,
             no_push: bool = False, no_commit: bool = False,
             no_pull: bool = False, no_clone: bool = False,
             _command: str = "sync",
             *, rebaseline: bool = False, interactive: bool = False,
             force_commit: bool = False, daemon_mode: bool = False,
             ) -> int:
    """Run sync and always close any SSH master created during the run."""
    followups.clear()
    mux_state: list[git_transport.SshMultiplexState] = []

    def _invoke() -> int:
        return _run_sync(
            status_only=status_only,
            net_workers=net_workers,
            local_workers=local_workers,
            problems_only=problems_only,
            no_publish=no_publish,
            no_push=no_push,
            no_commit=no_commit,
            no_pull=no_pull,
            no_clone=no_clone,
            _command=_command,
            _mux_state=mux_state,
            rebaseline=rebaseline,
            interactive=interactive,
            force_commit=force_commit,
            daemon_mode=daemon_mode,
        )

    try:
        if not status_only and not daemon_mode:
            from codesync.daemon import (
                acquire_foreground_sync_lock,
                is_daemon_running,
                notify_foreground_sync_completed,
            )
            if is_daemon_running()[0]:
                try:
                    with acquire_foreground_sync_lock(timeout_sec=300.0) as locked:
                        if not locked:
                            return 1
                        rc = _invoke()
                except KeyboardInterrupt:
                    output.info("已取消同步。")
                    return 130
                if _command == "sync" and rc in {0, 2}:
                    notify_foreground_sync_completed()
                return rc
            rc = _invoke()
            if _command == "sync" and rc in {0, 2}:
                notify_foreground_sync_completed()
            return rc
        return _invoke()
    finally:
        try:
            if mux_state:
                git_transport.close_github_master(mux_state[0])
        finally:
            # Always surface work already discovered, including when _run_sync
            # exits through a safety guard or an unexpected exception.
            followups.print_followups()


def run_pull(net_workers: int | None = None, local_workers: int | None = None,
             problems_only: bool = False, no_commit: bool = False,
             force_commit: bool = False) -> int:
    """`codesync pull` — bring every local repo up to date, and nothing else."""
    return run_sync(
        net_workers=net_workers, local_workers=local_workers,
        problems_only=problems_only, no_commit=no_commit,
        no_push=True, no_publish=True, no_clone=True,
        _command="pull", force_commit=force_commit,
    )


def run_push(net_workers: int | None = None, local_workers: int | None = None,
             problems_only: bool = False, no_commit: bool = False,
             force_commit: bool = False) -> int:
    """`codesync push` — upload local work (via Shadow WIP or formal commit) without pulling."""
    return run_sync(
        net_workers=net_workers, local_workers=local_workers,
        problems_only=problems_only, no_commit=no_commit,
        no_pull=True, no_publish=True, no_clone=True,
        _command="push", force_commit=force_commit,
    )


def _run_sync(status_only: bool = False, net_workers: int | None = None,
              local_workers: int | None = None,
              problems_only: bool = False, no_publish: bool = False,
              no_push: bool = False, no_commit: bool = False,
              no_pull: bool = False, no_clone: bool = False,
              _command: str = "sync",
              _mux_state: list[git_transport.SshMultiplexState] | None = None,
              *, rebaseline: bool = False, interactive: bool = False,
              force_commit: bool = False, daemon_mode: bool = False,
              ) -> int:
    """The one-command sync (v2.3.0+).

    Default flow does everything: clone missing GitHub repos, publish local
    orphans, auto-commit, rebase-pull, push local commits. Opt out of pieces with
    no_publish / no_push. status_only short-circuits to a read-only report.

    push is the DEFAULT now (was opt-in via --push pre-v2.3.0). This matches the
    "I want every local change uploaded without thinking about it" workflow.
    """
    do_push = not no_push

    # 1. load config
    cfg = cfg_mod.load()

    # 1a. Show current + latest version up front, on every run incl. --status
    #     (v2.10.0). Cheap/fail-open; the gate below reuses the cached lookup.
    from codesync.updater import print_version_status
    print_version_status(cfg.update)

    # 1b. Version gate (v2.7.0): refuse to run destructive sync on an outdated
    #     codesync. Read-only --status is exempt. Fails open on network errors;
    #     Strict and fresh for every write-capable sync; no config/CLI bypass.
    if not status_only:
        from codesync.updater import enforce_up_to_date
        if not enforce_up_to_date(cfg.update):
            return 1

    sync_cfg = cfg.sync or cfg_mod.SyncConfig()
    pull_cfg = cfg.pull or cfg_mod.PullConfig()
    stall_enabled = sync_cfg.stall_bytes_per_sec > 0 and sync_cfg.stall_seconds > 0
    # Called unconditionally: cli.main() already installed the defaults, so
    # skipping here would leave a `stall_bytes_per_sec = 0` config unable to
    # switch the policy off.
    git_transport.configure_http_stall_detection(
        bytes_per_sec=sync_cfg.stall_bytes_per_sec,
        seconds=sync_cfg.stall_seconds,
    )
    transport = git_transport.configure_ssh_command(
        multiplex_enabled=sync_cfg.ssh_multiplex,
        known_hosts_enabled=sync_cfg.github_known_hosts,
        stall_seconds=sync_cfg.stall_seconds if stall_enabled else 0,
    )
    mux = transport.mux
    if _mux_state is not None:
        _mux_state.append(mux)

    resolved_net_workers = (
        net_workers
        or sync_cfg.net_workers
        or git_ops.default_net_workers(multiplexed=mux.enabled)
    )
    resolved_local_workers = (
        local_workers
        or sync_cfg.local_workers
        or git_ops.default_local_workers()
    )

    # Put the confirmation before auto-clone/publish as well as pull/push: once
    # the countdown begins, Ctrl+C still guarantees no sync mutation occurred.
    countdown_sec = 0 if daemon_mode else sync_cfg.countdown_seconds
    if not status_only and not daemon_mode and not _safety_countdown(
        resolved_net_workers,
        resolved_local_workers,
        mux.enabled,
        mux.reason,
        transport.known_hosts,
        seconds=countdown_sec,
    ):
        return 130

    # mux.enabled first: prewarm_github_master returns immediately when
    # multiplexing is off (always, on Windows — no ControlMaster), so scanning
    # the roots to decide whether to prewarm was pure waste there.
    if not status_only and mux.enabled and _has_network_work(cfg):
        git_transport.prewarm_github_master(mux, timeout=proc.T_NET)

    def _bg_aborted() -> bool:
        if not daemon_mode:
            return False
        from codesync.daemon import should_abort_background_sync
        return should_abort_background_sync()

    _YIELD_RC = 75
    if _bg_aborted():
        return _YIELD_RC

    migrations: list[tuple[str, str]] = []
    blocked_publish_paths: set[Path] = set()
    remote_inventory: dict = {}
    if cfg.auto_clone and not status_only and not no_clone:
        from codesync import github_auto, rename as rename_mod
        auto_migrate = (cfg.rename is None) or cfg.rename.auto_migrate
        claude_projects = rename_mod._resolve_claude_projects(cfg.rename)
        ga_kwargs: dict = {
            "push": do_push,
            "auto_migrate": auto_migrate,
            "claude_projects": claude_projects,
            "local_workers": resolved_local_workers,
            "blocked_publish_paths": blocked_publish_paths,
            "rebaseline": rebaseline,
            "interactive": interactive,
        }
        if daemon_mode:
            allow_arch = bool(cfg.daemon.archive_on_delete) if cfg.daemon else False
            ga_kwargs["allow_archive"] = allow_arch
            ga_kwargs["remote_inventory_out"] = remote_inventory
        else:
            import inspect
            sig = inspect.signature(github_auto.run)
            if "remote_inventory_out" in sig.parameters:
                ga_kwargs["remote_inventory_out"] = remote_inventory
        migrations = github_auto.run(
            cfg.auto_clone, cfg.code_roots_expanded, **ga_kwargs,
        )
    elif cfg.auto_clone is None and not status_only and not no_clone:
        output.detail("（未配置 [auto_clone]，其他机器新建的 repo 不会自动克隆到本机 —— `codesync init` 可补）")

    if _bg_aborted():
        return _YIELD_RC

    # 2b. Publish local orphans (dirs with no .git, or .git without origin, incl. empty dirs).
    if not status_only and not no_publish:
        from codesync import publish
        if daemon_mode:
            publish.publish_orphans(cfg, exclude_paths=blocked_publish_paths, quiet_confirm=True)
        else:
            publish.publish_orphans(cfg, exclude_paths=blocked_publish_paths)

    if _bg_aborted():
        return _YIELD_RC

    # 2c. Sync root-level loose files (Dropbox parity for files directly in code_root).
    if not status_only and not no_clone and cfg.auto_clone is not None:
        from codesync import root_files
        root_files.sync_root_loose_files(
            cfg,
            do_pull=not no_pull,
            do_push=do_push,
            remote_ssh_url=remote_inventory.get("root_files_ssh_url"),
        )

    if _bg_aborted():
        return _YIELD_RC

    # 3. discover repos (AFTER publish, so freshly-published repos are included)
    toplevel = git_ops.find_repos(cfg.code_roots_expanded)
    output.section("扫描代码目录")
    for root in cfg.code_roots_expanded:
        if root.exists():
            output.detail(f"扫描 {root}")
        else:
            output.detail(f"跳过不存在的目录 {root}")
    output.detail(f"发现 {len(toplevel)} 个 repo")

    # One authoritative top-level origin scan feeds the two read-only consumers
    # below. github_auto and publish deliberately keep their independent scans.
    origins = git_ops.scan_origins(
        toplevel, max_workers=resolved_local_workers,
    )

    # 3a. damaged .git directories: half-deleted husks and interrupted clones.
    #     Surface each once with the recovery hint for its specific shape.
    damaged = git_ops.find_corrupt_repos(cfg.code_roots_expanded)
    _report_damaged_repos(damaged)

    # 3b. discover nested repos (v2.8.0). EMBEDDED repos sync as independent
    #     repos (third-party = pull-only); PROPER submodules get a submodule
    #     update after pull. The outer repo's auto-commit excludes the nested
    #     path so a moving gitlink isn't baked into the superproject.
    recurse = (cfg.submodules is None) or cfg.submodules.recurse
    sub_skip = tuple(cfg.submodules.skip) if cfg.submodules else ()
    embedded: list[git_ops.NestedRepo] = []
    submodule_parents: list = []
    if recurse:
        owners = git_ops.my_owners(cfg, toplevel, origins=origins)
        nested = git_ops.find_nested_repos(toplevel, owners, skip=sub_skip)
        embedded = [n for n in nested if not n.is_submodule]
        submodule_parents = [r for r in toplevel if (r / ".gitmodules").exists()]
        if embedded or submodule_parents:
            n_push = sum(1 for e in embedded if e.pushable)
            n_pull = len(embedded) - n_push
            output.detail(
                f"嵌套 repo：{len(embedded)} 个嵌入式（{n_push} 可同步 / "
                f"{n_pull} 第三方 pull-only），{len(submodule_parents)} 个含 submodule"
            )

    # Repos for each phase:
    #   pull  : every repo (top-level + all embedded; third-party pulled too)
    #   commit/push : top-level + embedded that are mine (pull-only ones skipped)
    embedded_all = [e.path for e in embedded]
    embedded_pushable = [e.path for e in embedded if e.pushable]
    pull_repos = toplevel + embedded_all
    push_repos = toplevel + embedded_pushable

    # Interrupted transfers leave tmp_pack_* files behind. Check every scanned
    # top-level/embedded repo plus damaged top-level leftovers. Only files older
    # than 24h are eligible so concurrent sync or manual fetch stays untouched.
    if not status_only and sync_cfg.cleanup_stale_packs:
        cleanup_repos = list(dict.fromkeys(
            toplevel + [item.path for item in damaged] + embedded_all
        ))
        cleanup = git_ops.cleanup_stale_packs(cleanup_repos)
        if cleanup.before_count:
            output.detail(
                f"过期 tmp_pack 清理前 {cleanup.before_count} 个/"
                f"{_format_bytes(cleanup.before_bytes)}；清理后 "
                f"{cleanup.after_count} 个/{_format_bytes(cleanup.after_bytes)}；"
                f"释放 {_format_bytes(cleanup.freed_bytes)}"
            )
    # outer-repo → nested rel paths to keep out of the outer's auto-commit
    exclude_map: dict = {}
    for e in embedded:
        exclude_map.setdefault(e.outer, set()).add(e.rel)

    # 3c. duplicate-origin advisory (v2.14.0): the same remote checked out into
    #     2+ top-level folders (old date-prefixed clone + canonical clone) wastes
    #     disk and risks editing the wrong copy. Top-level only — embedded repos
    #     sharing their outer's origin is a separate (known) shape. Read-only:
    #     report, never auto-fix.
    dup_origins = git_ops.find_duplicate_origins(
        toplevel, max_workers=resolved_local_workers, origins=origins,
    )
    if dup_origins:
        output.warn(f"{len(dup_origins)} 个 origin 被多个本地目录共用（同一 repo 克隆了多份，建议保留一份）:")
        for origin_key, repo_paths in sorted(dup_origins.items()):
            names = ", ".join(p.name for p in repo_paths)
            output.detail(f"  {origin_key}  ←  {names}")

    # 4. status-only mode
    if status_only:
        output.section("repo 状态")
        status_mod.print_status(
            pull_repos,
            problems_only=problems_only,
            max_workers=resolved_local_workers,
        )
        return 0

    # 5. Uncommitted draft & branch synchronization.
    #    v2.40.0+: Default is Shadow WIP (`mode = "shadow"`): drafts sync via
    #    `refs/codesync/wip/*` without advancing `HEAD` or polluting branch logs.
    #    `--commit` or `[commit].mode = "commit"` uses legacy `chore: auto-commit`.
    commit_enabled = (cfg.commit is None) or cfg.commit.enabled
    skip_names = git_ops.excluded_checkouts(push_repos, set(cfg.commit.skip) if cfg.commit else {"dev-tools"})
    auto_commit_enabled = not no_commit and commit_enabled
    configured_mode = cfg.commit.mode if cfg.commit else "shadow"
    use_shadow_wip = auto_commit_enabled and not force_commit and configured_mode == "shadow"

    pull_summary = None
    push_summary = None
    failed_pull_repos: set[Path] = set()
    failed_push_repos: set[Path] = set()
    wip_synced_repos: set[Path] = set()

    if _bg_aborted():
        return _YIELD_RC

    if use_shadow_wip:
        from codesync import continuity, shadow_wip, workarea
        for link in workarea.discover(cfg):
            pull_repos.append(link)
            push_repos.append(link)
            exclude_map[link] = continuity.exclusions(link, cfg)
        output.section(f"并发影子同步与分支对齐 (workers={resolved_net_workers})")
        outcomes = shadow_wip.parallel_shadow_sync(
            pull_repos,
            set(push_repos),
            max_workers=resolved_net_workers,
            skip_names=cfg.commit.shadow_skip if cfg.commit else skip_names,
            do_pull=not no_pull,
            do_push=do_push,
            rebase=pull_cfg.rebase,
            **({"link_config": cfg} if (
                cfg.daemon and cfg.daemon.continuous and cfg.daemon.linked_worktrees
                and not no_clone and not no_pull and do_push and daemon_mode
            ) else {}),
            exclude_map=exclude_map,
        )
        if _bg_aborted() or any(o.yielded for o in outcomes):
            return _YIELD_RC
        for out_item in outcomes:
            if not out_item.ok:
                if not no_pull:
                    failed_pull_repos.add(out_item.repo)
                elif do_push:
                    failed_push_repos.add(out_item.repo)

        eligible_submodule_parents = [
            repo for repo in submodule_parents if repo not in failed_pull_repos
        ]
        if submodule_parents and failed_pull_repos:
            skipped = len(submodule_parents) - len(eligible_submodule_parents)
            if skipped:
                output.warn(f"因父仓库同步失败，已跳过 {skipped} 个 submodule update")
        if eligible_submodule_parents and not no_pull:
            git_ops.update_submodules(
                eligible_submodule_parents, max_workers=resolved_net_workers,
            )

        wip_state_snap = shadow_wip.load_wip_state()
        for out_item in outcomes:
            if out_item.ok and not out_item.conflict and out_item.oversized_count == 0:
                if shadow_wip.is_repo_wip_synced(out_item.repo, wip_state_snap):
                    wip_synced_repos.add(out_item.repo)
    else:
        if auto_commit_enabled:
            output.section("自动提交本地改动")
            committed = git_ops.auto_commit_dirty(
                push_repos,
                skip_names,
                max_workers=resolved_local_workers,
                exclude_map=exclude_map,
            )
            if committed:
                output.detail(f"已 commit {len(committed)} 个 repo（将随 push 上传）")

        if _bg_aborted():
            return _YIELD_RC

        if not no_pull:
            output.section(f"并发 pull (workers={resolved_net_workers})")
            pull_summary = git_ops.parallel_op(
                pull_repos,
                "pull",
                max_workers=resolved_net_workers,
                rebase=pull_cfg.rebase,
            )
            git_ops.print_summary(pull_summary)
        else:
            output.detail("(跳过 pull)")

        if _bg_aborted():
            return _YIELD_RC

        failed_pull_repos = {
            result.repo for result in pull_summary.failed
        } if pull_summary is not None else set()
        eligible_submodule_parents = [
            repo for repo in submodule_parents if repo not in failed_pull_repos
        ]
        if submodule_parents and failed_pull_repos:
            skipped = len(submodule_parents) - len(eligible_submodule_parents)
            if skipped:
                output.warn(f"因父仓库 pull 失败，已跳过 {skipped} 个 submodule update")
        if eligible_submodule_parents and not no_pull:
            git_ops.update_submodules(
                eligible_submodule_parents, max_workers=resolved_net_workers,
            )

        if _bg_aborted():
            return _YIELD_RC

        if do_push:
            eligible_push_repos = [
                repo for repo in push_repos if repo not in failed_pull_repos
            ]
            skipped_after_pull = len(push_repos) - len(eligible_push_repos)
            if skipped_after_pull:
                output.warn(
                    f"因 pull 失败，已跳过 {skipped_after_pull} 个 repo 的 push；"
                    "避免在未取得远端最新状态时继续推送"
                )
            output.section(f"并发 push (workers={resolved_net_workers})")
            push_summary = git_ops.parallel_op(
                eligible_push_repos, "push", max_workers=resolved_net_workers,
            )
            git_ops.print_summary(push_summary)
            failed_push_repos = {result.repo for result in push_summary.failed}
        else:
            output.detail("(--no-push：跳过推送)")

    if _bg_aborted():
        return _YIELD_RC

    # 6c. Highlight cross-machine renames picked up this run, so the changed repo
    #     name doesn't slip by unnoticed in the scroll-back.
    if migrations:
        output.section("⚠ 检测到其他机器改名（本机已自动迁移）")
        for old, new in migrations:
            output.info(output.hilite(f"  {old}  →  {new}", "yellow"))

    # 7. final status summary
    output.section("状态总览")
    status_mod.print_status(
        pull_repos,
        problems_only=problems_only,
        max_workers=resolved_local_workers,
        resolution=status_mod.ResolutionContext(
            command=_command,
            pushable_repos=frozenset(push_repos),
            commit_skipped_repos=frozenset(
                repo for repo in push_repos if repo.name in skip_names
            ) if not use_shadow_wip else frozenset(),
            auto_commit_enabled=auto_commit_enabled,
            shadow_mode=use_shadow_wip,
            wip_synced_repos=frozenset(wip_synced_repos),
            pull_enabled=not no_pull,
            push_enabled=do_push,
            pull_failed_repos=frozenset(failed_pull_repos),
            push_failed_repos=frozenset(failed_push_repos),
        ),
    )

    # Bubble up failure if any repo failed.
    if failed_pull_repos or failed_push_repos:
        return 2
    return 0
