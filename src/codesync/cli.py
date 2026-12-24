from __future__ import annotations

import argparse
import sys
import tomllib

from codesync import output
from codesync.git_transport import (
    configure_github_ssh_over_443,
    configure_http_stall_detection,
    configure_ssh_command,
)


def _positive_worker_count(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("worker 数必须是整数") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("worker 数必须 >= 1")
    return parsed


# Subcommands that can issue a git/gh operation against GitHub, and therefore
# need codesync's GIT_SSH_COMMAND (known_hosts for ssh.github.com:443 plus the
# ServerAlive keepalive) installed. Everything else — --version, --update,
# config-path, migrate-config, plain --help, `trash list` — is local-only and
# must not pay for SSH setup, which can block on an HTTPS host-key probe.
_SSH_COMMANDS = frozenset({
    "sync", "resume", "workspace", "pull", "push", "init", "fork-setup", "rename", "delete",
})

_CODE_ROOT_COMMANDS = frozenset({
    "sync", "resume", "workspace", "pull", "push", "fork-setup", "rename", "delete", "trash",
})


def _needs_ssh(args: argparse.Namespace) -> bool:
    if getattr(args, "version", False) or getattr(args, "update", False):
        return False
    command = getattr(args, "command", None)
    if command == "trash":
        # list reads local manifests only; restore/purge talk to GitHub.
        return getattr(args, "trash_command", None) in {"restore", "purge"}
    if command == "daemon":
        return getattr(args, "daemon_command", None) in {"run", "flush"}
    return command in _SSH_COMMANDS


def _configure_ssh_if_needed(args: argparse.Namespace) -> None:
    """Install codesync's GIT_SSH_COMMAND, but only for network subcommands.

    This used to run before argparse for every invocation. ensure_github_443_
    known_hosts() can fall through to an HTTPS request to api.github.com, so on
    a machine with no cached host keys and no github.com entry in
    ~/.ssh/known_hosts, `codesync --version`, `config-path` and even `--help`
    each blocked on that request — and since nothing was written on the failure
    path, a blocked network paid it again on every single run. That is worst
    precisely on the GFW-hampered networks this 443 routing exists to serve.

    Multiplexing stays off here: only run_sync re-configures with the user's
    [sync] settings and owns the master connection's lifecycle.
    """
    if not _needs_ssh(args):
        return
    from codesync.config import peek_github_known_hosts_enabled
    configure_ssh_command(
        multiplex_enabled=False,
        known_hosts_enabled=peek_github_known_hosts_enabled(),
    )


def _uses_code_roots(args: argparse.Namespace) -> bool:
    command = getattr(args, "command", None)
    if command == "daemon":
        return getattr(args, "daemon_command", None) in {"install", "run", "flush"}
    return command in _CODE_ROOT_COMMANDS


def _can_prompt() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, OSError):
        return False


def _runtime_root_problems(cfg, args):
    from codesync import config

    if args.command == "daemon":
        # Daemon install/run/flush must tolerate unmounted removable drives
        # (e.g. external H:\SyncRepos unplugged at boot or lock screen): the
        # daemon loop polls code_root_problems every tick and syncs automatically
        # as soon as the drive mounts.
        return []
    problems = config.code_root_problems(cfg)
    if problems or args.command not in {"sync", "pull", "push"}:
        return problems
    if getattr(args, "allow_empty", False) or getattr(args, "rebaseline", False):
        return []
    return config.project_root_problems(
        cfg, include_unpublished=(args.command == "sync" and not args.no_publish),
    )


class _PreflightCancelled(Exception):
    """Ctrl+C during a preflight prompt: main() exits 130, like other cancels."""


def _ensure_runtime_config(args: argparse.Namespace) -> bool:
    """Fail before repo/network work when configured roots cannot be scanned."""
    if not _uses_code_roots(args):
        return True

    from codesync import config, paths

    cfg_file = paths.config_file()
    needs_setup = (not cfg_file.exists()) or config.is_template_unedited()
    if needs_setup:
        from codesync.wizard import run_first_run_wizard
        run_first_run_wizard()
        if not cfg_file.exists():
            config.write_template_if_missing()
        if config.is_template_unedited():
            output.warn(f"配置未生成 / 仍是未编辑模板: {cfg_file}")
            output.warn("可以：")
            output.warn("  1. 重跑 `codesync init`（推荐 —— 自动检测 gh 并填配置）")
            output.warn("  2. 或手动编辑该文件后重跑当前命令")
            return False

    try:
        cfg = config.load()
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError, ValueError) as exc:
        output.err(f"配置文件无法读取或解析: {cfg_file}")
        output.detail(f"  {exc}")
        output.detail("请运行 `codesync init` 重新生成，或手动修复该文件。")
        return False

    problems = _runtime_root_problems(cfg, args)
    if not problems:
        return True

    empty_roots = all(p.reason == config.NO_PROJECTS_REASON for p in problems)
    if empty_roots and _can_prompt():
        try:
            if _first_clone_offer(cfg, args, problems):
                return True
        except KeyboardInterrupt:
            # Ctrl+C at the clone prompt means "stop", not "decline and show
            # me the code_roots repair prompt next".
            print()
            output.info("已取消。")
            raise _PreflightCancelled from None

    output.section("启动配置检查")
    output.warn("当前已配置的同步路径不可用或没有可同步项目，未执行任何仓库或网络操作：")
    output.detail("同步范围取自配置文件，不会自动切换到当前运行目录。")
    for problem in problems:
        if problem.expanded is None:
            output.detail(f"  - {problem.reason}")
        else:
            output.detail(f"  - {problem.expanded}（{problem.reason}）")
    output.detail(f"配置文件: {cfg_file}")
    if empty_roots and args.command in {"pull", "push"}:
        output.detail(
            "pull / push 只处理本机已有的仓库，不会从 GitHub 克隆新仓库；"
            "新机器首次克隆请先运行 codesync sync"
        )

    if _can_prompt():
        from codesync.wizard import repair_code_roots
        if repair_code_roots(cfg, problems):
            try:
                repaired = config.load()
            except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError, ValueError):
                repaired = None
            remaining = _runtime_root_problems(repaired, args) if repaired is not None else []
            if repaired is not None and not remaining:
                output.good("配置检查通过，继续执行当前命令。")
                return True
            output.warn("修复后的配置仍不可用，当前命令已停止。")
            for problem in remaining:
                output.detail(f"  - {problem.expanded}: {problem.reason}")
            return False

    output.detail("请在交互式终端重跑当前命令完成修复，或手动编辑上述文件。")
    if empty_roots and args.command == "sync":
        output.detail(
            "看起来是新机器：在交互终端直接运行 codesync sync 会询问是否首次克隆；"
            "脚本里请用 codesync sync --allow-empty"
            "（本机已有旧仓库清单时请用 codesync sync --rebaseline）。"
        )
    return False


def _same_path(a, b) -> bool:
    """Whether two configured paths name the same directory (local stat only).

    samefile covers case-insensitive filesystems (incl. macOS), symlinks and
    Windows junctions; when either path does not exist yet, fall back to a
    resolved, case-normalised string comparison.
    """
    import os
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except (OSError, ValueError):
        pass

    def norm(p) -> str:
        return os.path.normcase(os.path.realpath(os.path.abspath(str(p))))
    try:
        return norm(a) == norm(b)
    except (OSError, ValueError):
        return False


def _first_clone_offer(cfg, args: argparse.Namespace, problems) -> bool:
    """Offer the new-machine first clone for an interactive, empty-root sync.

    Every check here is local (stat / shutil.which / reading one JSON file):
    no Git, no network, as invariant #9 requires of the preflight. Returns
    True only after an explicit y/yes/是, having set ``args.allow_empty`` and,
    when the state file still lists Known repos, ``args.rebaseline``.

    Why rebaseline too: an empty local scan plus a stale Known makes every
    known repo look "deleted locally". The bulk-missing guard normally stops
    that, but with abort_if_local_missing_pct = 100 it does not, and the run
    would archive them all on GitHub. Rebaseline narrows Known to what is
    actually local (nothing) and persists it before any clone, so this path
    can never archive. main() passes the mutated args straight to run_sync.
    """
    from codesync import auth, paths, state
    from codesync.wizard import confirm_first_clone

    if args.command != "sync" or getattr(args, "status", False):
        return False
    ac = cfg.auto_clone
    if ac is None:
        output.detail(
            "配置里没有 [auto_clone]，codesync 不知道要从哪个 GitHub 账号克隆；"
            "运行 codesync init 生成完整配置。"
        )
        return False
    target = paths.expand(ac.target)
    if not any(_same_path(target, root) for root in cfg.code_roots_expanded):
        output.detail(
            f"auto_clone.target（{target}）不在 code_roots 中，克隆下来的仓库不会被同步扫描到；"
            "请先修正配置。"
        )
        return False
    if getattr(args, "no_publish", False):
        # --no-publish hides unpublished plain directories from the candidate
        # check; recount them (scandir only) before calling this a new machine.
        from codesync import config
        recheck = config.project_root_problems(cfg, include_unpublished=True)
        if not recheck:
            output.detail(
                "目录里有尚未发布的项目目录（--no-publish 下不计入），不像新机器，未提供首次克隆。"
            )
            return False
        unreadable = [p for p in recheck if p.reason != config.NO_PROJECTS_REASON]
        if unreadable:
            # Root became unreadable between the two scans: uncertain, not empty.
            output.detail("复查同步目录时出错，未提供首次克隆：")
            for problem in unreadable:
                output.detail(f"  - {problem.expanded}（{problem.reason}）")
            return False
    if not auth.gh_available():
        output.detail("未找到 GitHub CLI（gh），无法从 GitHub 克隆；安装 gh 后重跑 codesync sync。")
        return False
    try:
        sync_state = state.load_state()
    except ValueError as exc:
        output.detail(f"无法读取本机仓库状态，未提供首次克隆：{exc}")
        return False

    if not confirm_first_clone(cfg, problems, sync_state):
        output.info("  未克隆。")
        return False
    args.allow_empty = True
    if sync_state.get("Known"):
        args.rebaseline = True
    return True


_TOP_EPILOG = """\
常用场景：
  日常同步（克隆、发布、影子同步、拉取、推送）  codesync sync
  只看状态，不做任何修改                        codesync sync --status
  开启开机自启与锁屏自动同步                    codesync daemon install
  新机器：直接运行，按提示输入 y                codesync sync
  新机器（脚本 / 非交互环境）                   codesync sync --allow-empty
  新机器且本机留有旧仓库清单（脚本）            codesync sync --rebaseline
  只拉取本机已有仓库                            codesync pull
  只同步并推送本机已有仓库                      codesync push
  把仓库移入垃圾箱（加 --local-only 不归档 GitHub）
                                                codesync delete <名称>
  显示配置文件位置                              codesync config-path

完整参数：codesync <命令> --help 或 codesync help all
"""

_SYNC_DESCRIPTION = """\
一条命令完成同步：自动克隆 GitHub 上的新仓库 → 发布本地新目录（含空目录）
→ 影子同步未提交草稿（不制造脏 commit）→ pull --rebase → 更新子模块 → 推送。
同步范围取自配置文件的 code_roots（含根目录散落单文件与 .codesyncignore）。

新机器首次同步：配置的目录为空时，在交互终端直接运行 codesync sync，
会询问是否从 GitHub 克隆，输入 y 即可；脚本里使用 --allow-empty / --rebaseline。
"""


def _add_worker_args(group) -> None:
    group.add_argument(
        "--workers", type=_positive_worker_count, default=None, metavar="N",
        help="网络 Git 操作（pull / push / submodule）的最大并发数，覆盖 [sync].net_workers",
    )
    group.add_argument(
        "--local-workers", type=_positive_worker_count, default=None, metavar="N",
        help="本地 Git 元数据扫描的最大并发数，覆盖 [sync].local_workers",
    )


def _build_parser() -> argparse.ArgumentParser:
    from codesync.cli_help import ZhArgumentParser

    p = ZhArgumentParser(
        prog="codesync",
        description=(
            "codesync —— 个人多机 Git 仓库同步工具；\n"
            "同步范围取自配置文件的 code_roots，不会自动切换到当前目录。"
        ),
        epilog=_TOP_EPILOG,
    )
    general = p.add_argument_group("通用")
    general.add_argument(
        "--version", action="store_true",
        help="显示当前版本以及是否为最新版，然后退出",
    )
    upgrade = p.add_argument_group("自升级（配合 -U/--update）")
    upgrade.add_argument(
        "-U", "--update",
        action="store_true",
        help="升级 codesync 自身（已是最新则跳过）后退出",
    )
    upgrade.add_argument(
        "--foreground",
        action="store_true",
        help="配合 --update：在前台同步运行 pip 并实时显示输出（Windows 默认在后台升级）",
    )
    upgrade.add_argument(
        "--force",
        action="store_true",
        help="配合 --update：即使已是最新版也重新安装（用于修复）",
    )

    sub = p.add_subparsers(dest="command", metavar="<命令>", title="命令")

    p_resume = sub.add_parser(
        "resume",
        help="换机接续当前受管一级工作区，只接收已确认的版本",
        description="仅核对当前受管仓库和分支，接收可安全快进的提交及私有草稿。不会推送或切换分支。",
    )
    p_resume.add_argument("--json", action="store_true", help="输出本次接续状态，便于开发工具读取")

    p_workspace = sub.add_parser(
        "workspace",
        help="从主目录核对或创建受管开发工作树",
        description="create 创建并登记后台工作树。refresh 核对私库，仅补齐新工作树。",
    )
    p_workspace.add_argument("action", choices=["create", "refresh"], help="创建独立工作树或接收新登记")
    p_workspace.add_argument("--json", action="store_true", help="仅输出本机接续信息")

    p_sync = sub.add_parser(
        "sync",
        help="一键同步：克隆、发布、自动提交、拉取（rebase）、推送",
        description=_SYNC_DESCRIPTION,
    )
    # Deprecated no-op (push is the default since v2.3.0). Kept so old scripts
    # still parse; hidden because showing it only confuses users.
    p_sync.add_argument("--push", action="store_true", help=argparse.SUPPRESS)
    scope = p_sync.add_argument_group("同步范围")
    scope.add_argument(
        "--no-push", action="store_true",
        help="不推送本地提交，其余阶段照常",
    )
    scope.add_argument(
        "--no-publish", action="store_true",
        help="不自动发布孤儿目录（新建但没有 Git 的目录，或没有 origin 的仓库）",
    )
    scope.add_argument(
        "--no-commit", action="store_true",
        help="本次不交换工作区草稿，也不自动生成提交",
    )
    scope.add_argument(
        "--commit", action="store_true",
        help="单次强制把脏工作区打包为正式 Git commit（覆盖默认 shadow 影子同步）",
    )
    scope.add_argument(
        "--status", action="store_true",
        help="只读：只显示状态，不克隆、不发布、不提交、不拉取、不推送",
    )
    first = p_sync.add_argument_group(
        "新机器 / 首次同步",
        "交互终端里一般不需要这两个参数：目录为空时 codesync sync 会直接询问。\n"
        "它们都不绕过目录有效性检查和版本门禁。",
    )
    first.add_argument(
        "--allow-empty", action="store_true",
        help="允许配置的同步目录为空，直接从 GitHub 首次克隆（脚本 / 非交互环境用）",
    )
    first.add_argument(
        "--rebaseline", action="store_true",
        help="重建本机仓库清单：把本地缺失的已知仓库视为本机从未有过，重新克隆，"
             "不触发批量归档保护；保留删除记录、垃圾箱和删除日志",
    )
    _add_worker_args(p_sync.add_argument_group("并发"))
    p_sync.add_argument_group("输出").add_argument(
        "--problems", action="store_true",
        help="状态表只显示需要处理的仓库，隐藏 clean 的仓库",
    )

    for name, blurb, description in (
        (
            "pull", "只拉取本机已有仓库的最新代码（不推送、不克隆新仓库、不发布）",
            "先自动提交有改动的仓库，再对本机已有仓库执行 pull --rebase --autostash。\n"
            "不会克隆新仓库、发布或归档；新机器首次克隆请用 codesync sync。\n"
            "默认仍会初始化 / 更新已有仓库的子模块（submodule update --init），\n"
            "可在配置 [submodules] recurse = false 关闭。",
        ),
        (
            "push", "只提交并推送本机已有仓库（不拉取）",
            "先自动提交有改动的仓库，再推送有待推送提交的仓库。\n"
            "不拉取，也不更新子模块；已分叉的仓库会被 Git 拒绝推送，\n"
            "请用 codesync sync 收敛。\n"
            "不会克隆新仓库、发布或归档；新机器首次克隆请用 codesync sync。",
        ),
    ):
        p_op = sub.add_parser(name, help=blurb, description=description)
        p_op.add_argument(
            "--no-commit", action="store_true",
            help="本次不交换工作区草稿，也不自动生成提交",
        )
        p_op.add_argument(
            "--commit", action="store_true",
            help="单次强制把脏工作区打包为正式 Git commit（覆盖默认 shadow 影子同步）",
        )
        _add_worker_args(p_op)
        p_op.add_argument(
            "--problems", action="store_true",
            help="结尾的状态表只显示需要处理的仓库",
        )

    sub.add_parser(
        "init",
        help="运行首次配置向导（gh 登录 + 生成 config.toml）",
        description="运行首次配置向导：检测 gh 登录、读取 GitHub 用户名并生成 config.toml。\n"
                    "没有配置文件时，codesync sync 也会自动触发。",
    )

    sub.add_parser(
        "fork-setup",
        help="为本地 fork 仓库补充 upstream 远端",
        description="扫描本地仓库，给缺少 upstream 远端的 fork 补上指向原仓库的 upstream。",
    )

    p_rename = sub.add_parser(
        "rename",
        help="同时改名本地目录和 GitHub 仓库",
        description="同时改名本地目录和 GitHub 仓库，其他机器 sync 时会自动跟着改。\n"
                    "  codesync rename <新名>          在仓库目录里运行，旧名取当前目录名\n"
                    "  codesync rename <旧名> <新名>   在任意位置运行，在 code_roots 中查找旧名",
    )
    p_rename.add_argument(
        "names", nargs="+", metavar="NAME",
        help="一个名称（新名，旧名取当前目录）或两个名称（旧名 新名）",
    )
    p_rename.add_argument(
        "--local-only", action="store_true",
        help="只改本地目录名，不动 GitHub 仓库和 origin",
    )

    p_delete = sub.add_parser(
        "delete",
        help="把仓库移入垃圾箱（本地 + GitHub 改名并归档）",
        description="把仓库移入本地 .codesync-trash，并把 GitHub 仓库改为垃圾箱名后归档。\n"
                    "不是永久删除：可用 codesync trash restore 恢复，\n"
                    "用 codesync trash purge 永久清理。",
    )
    p_delete.add_argument(
        "name", nargs="?", metavar="NAME",
        help="code_roots 下的直接子目录名；在仓库目录里运行时可省略",
    )
    p_delete.add_argument(
        "-y", "--yes", action="store_true",
        help="跳过 5 秒确认倒计时",
    )
    p_delete.add_argument(
        "--local-only", action="store_true",
        help="只把本地目录移入垃圾箱，不改名、不归档 GitHub 仓库；"
             "但删除前仍会自动提交并推送本地改动"
             "（并读取 Repository ID，防止 sync 重新克隆）",
    )

    p_trash = sub.add_parser(
        "trash",
        help="查看、恢复或永久清理仓库垃圾箱",
        description="管理 codesync delete 产生的仓库垃圾箱。",
    )
    trash_sub = p_trash.add_subparsers(
        dest="trash_command", required=True, metavar="<子命令>", title="子命令",
    )
    trash_sub.add_parser(
        "list", help="列出本地 .codesync-trash 中的条目",
        description="列出各 code_root 下 .codesync-trash 中的条目（只读，不联网）。",
    )
    p_restore = trash_sub.add_parser(
        "restore", help="在本地和 GitHub 上恢复一个已删除的仓库",
        description="把仓库从本地垃圾箱移回原位置，并在 GitHub 上取消归档、改回原名。",
    )
    p_restore.add_argument("name", metavar="NAME", help="要恢复的仓库原名")
    p_purge = trash_sub.add_parser(
        "purge", help="在本地和 GitHub 上永久删除一个垃圾箱中的仓库",
        description="永久删除：先确认删除日志，再删除 GitHub 仓库，最后删除本地垃圾箱目录。\n"
                    "无法撤销。",
    )
    p_purge.add_argument("name", metavar="NAME", help="要永久删除的仓库原名")
    p_purge.add_argument("-y", "--yes", action="store_true", help="跳过输入仓库名的确认步骤")

    p_daemon = sub.add_parser(
        "daemon",
        help="管理跨平台后台零感自动同步守护进程",
        description=(
            "管理开机自启的后台静默同步服务：本地停笔防抖上传 Shadow WIP 草稿、\n"
            "定时巡检 GitHub 远端变化、休眠唤醒自动追平。\n"
            "日常静默无弹窗，仅在双机离线冲突或超大文件跳过时发送系统通知。"
        ),
    )
    daemon_sub = p_daemon.add_subparsers(
        dest="daemon_command", required=True, metavar="<子命令>", title="子命令",
    )
    daemon_sub.add_parser(
        "install",
        help="注册开机自启后台守护服务并立即启动",
        description=(
            "按当前系统注册用户级开机自启服务并立即启动：\n"
            "Windows 使用计划任务（pythonw 无黑框）、macOS 使用 LaunchAgent、\n"
            "Linux 使用 systemd --user。"
        ),
    )
    daemon_sub.add_parser(
        "uninstall",
        help="停止并移除开机自启后台守护服务",
        description="停止后台守护进程并移除当前系统的开机自启配置（不改动任何代码仓库）。",
    )
    daemon_sub.add_parser(
        "status",
        help="查看后台守护进程状态、心跳与最近同步摘要",
        description="只读查看守护服务注册状态、当前锁进程、最近同步时间和日志路径。",
    )
    p_daemon_run = daemon_sub.add_parser(
        "run",
        help="在前台运行后台守护循环（供系统服务或调试调用）",
        description="运行守护主循环：本地防抖监测 + 远端增量轮询 + 休眠唤醒检测。",
    )
    p_daemon_run.add_argument(
        "--once", action="store_true",
        help="只执行一轮全量静默同步并更新守护状态后退出",
    )
    daemon_sub.add_parser(
        "request-flush",
        help="请求本机守护进程快推受管仓库的草稿，按本次回执返回 JSON",
        description=(
            "通过正在运行的本机守护进程快推受管仓库中的私有草稿和待推送的提交。\n"
            "返回本次请求的 JSON 回执。未确认完成时退出码非零。"
        ),
    )
    daemon_sub.add_parser(
        "flush",
        help="立即静默上传本机未提交草稿、新建目录与根目录单文件",
        description=(
            "无需等待防抖，立即把脏工作区草稿（Shadow WIP）、新建目录、根目录单文件\n"
            "以及待推送正式提交上传到 GitHub；适合锁屏钩子或离开电脑前快速调用。"
        ),
    )

    sub.add_parser(
        "migrate-config",
        help="把 V1 的 config.local.ps1 一次性迁移为 TOML 配置",
        description="查找 V1 的 config.local.ps1，迁移成\n"
                    "~/.config/codesync/config.toml（旧文件不动）。",
    )

    sub.add_parser(
        "config-path",
        help="显示配置文件路径后退出",
        description="打印解析后的配置文件路径后退出。",
    )

    p_help = sub.add_parser(
        "help",
        help="显示帮助：codesync help [命令|all]",
        description="显示帮助，不读取配置、不联网。\n"
                    "  codesync help              总览\n"
                    "  codesync help <命令>       某个命令的完整参数（等同 codesync <命令> --help）\n"
                    "  codesync help trash purge  子命令的完整参数\n"
                    "  codesync help all          一次列出全部命令和参数",
    )
    p_help.add_argument(
        "topic", nargs="*", metavar="COMMAND",
        help="要查看的命令名（可带子命令），或 all 表示全部",
    )

    return p


def main(argv: list[str] | None = None) -> int:
    # Force UTF-8 output streams. Our output uses ✓ ▸ ⚠ and Chinese text; when
    # stdout is redirected (`codesync sync > log.txt`) Python falls back to the
    # locale encoding — GBK on Chinese Windows, ASCII under a POSIX locale on
    # Kylin/older Linux — and print() raises UnicodeEncodeError. errors=replace
    # keeps even a genuinely non-UTF-8 terminal from crashing us.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass  # exotic stream (tests, embedders) — keep whatever it is

    # Keep all GitHub SSH traffic spawned by this codesync process on GitHub's
    # official SSH-over-HTTPS endpoint. This is environment-only: repository
    # remotes and the user's ~/.ssh/config are deliberately left unchanged.
    configure_github_ssh_over_443()
    # Defaults for every subcommand: delete/rename push over the network too,
    # and without a stall policy a dead HTTPS connection there hangs for the
    # whole proc.T_NET_LONG backstop (15 minutes). run_sync() re-applies the
    # user's [sync] values. Both of these are pure os.environ writes with no
    # I/O, so they stay pre-parse — unlike configure_ssh_command below.
    configure_http_stall_detection()

    parser = _build_parser()
    args = parser.parse_args(argv)

    if (args.command == "daemon" and args.daemon_command == "request-flush"
            and not args.version and not args.update):
        # No network, configuration bootstrap or update banners in the relay.
        from codesync.flush_request import run
        return run()

    # Report the outcome of a prior background --update (v2.12.0), so the user
    # learns whether it finished without having to guess. Best-effort, no network.
    from codesync.updater import report_pending_update
    report_pending_update()

    if args.version:
        from codesync.updater import print_version_cli
        print_version_cli()
        return 0

    if args.update:
        from codesync.updater import self_update
        return self_update(foreground=args.foreground, force=args.force)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "help":
        # Config-free and network-free by design (not in _CODE_ROOT_COMMANDS
        # nor _SSH_COMMANDS), so it is handled before the runtime preflight.
        from codesync.cli_help import print_help_command
        return print_help_command(parser, args.topic)

    # This filesystem-only preflight stays before SSH setup and every repo
    # operation. A moved/unmounted root must not look like a successful empty
    # scan, nor be interpreted as remote-archive intent by a write command.
    try:
        if not _ensure_runtime_config(args):
            return 2
    except _PreflightCancelled:
        return 130

    # SSH setup can reach the network; pay that cost only after the local
    # configuration has passed preflight.
    _configure_ssh_if_needed(args)

    if args.command == "workspace":
        from codesync.workspace import run
        return run(machine=args.json, refresh=args.action == "refresh")

    if args.command == "resume":
        from codesync.resume import run
        return run(machine=args.json)

    if args.command == "sync":
        from codesync.sync import run_sync
        return run_sync(
            status_only=args.status,
            net_workers=args.workers,
            local_workers=args.local_workers,
            problems_only=args.problems,
            no_publish=args.no_publish,
            no_push=args.no_push,
            no_commit=args.no_commit,
            rebaseline=args.rebaseline,
            interactive=_can_prompt(),
            force_commit=args.commit,
        )

    if args.command in {"pull", "push"}:
        # Presets over run_sync, not separate pipelines — repo discovery,
        # nested-repo handling, the write-operation version gate, the safety
        # countdown and the SSH master lifecycle all live there and must not be
        # reimplemented twice.
        from codesync.sync import run_pull, run_push
        runner = run_pull if args.command == "pull" else run_push
        return runner(
            net_workers=args.workers,
            local_workers=args.local_workers,
            problems_only=args.problems,
            no_commit=args.no_commit,
            force_commit=args.commit,
        )

    if args.command == "init":
        from codesync.wizard import run_first_run_wizard
        return 0 if run_first_run_wizard() else 1

    if args.command == "fork-setup":
        from codesync.fork_setup import run_fork_setup
        return run_fork_setup()

    if args.command == "rename":
        from codesync.updater import enforce_up_to_date
        if not enforce_up_to_date():
            return 1
        from codesync.daemon import acquire_foreground_sync_lock, is_daemon_running
        from codesync.rename import rename_repo
        if is_daemon_running()[0]:
            try:
                with acquire_foreground_sync_lock(timeout_sec=300.0) as locked:
                    if not locked:
                        return 1
                    return rename_repo(args.names, local_only=args.local_only)
            except KeyboardInterrupt:
                output.info("已取消。")
                return 130
        return rename_repo(args.names, local_only=args.local_only)

    if args.command == "delete":
        from codesync.updater import enforce_up_to_date
        if not enforce_up_to_date():
            return 1
        from codesync.daemon import acquire_foreground_sync_lock, is_daemon_running
        from codesync.delete import delete_repo
        if is_daemon_running()[0]:
            try:
                with acquire_foreground_sync_lock(timeout_sec=300.0) as locked:
                    if not locked:
                        return 1
                    return delete_repo(
                        args.name, yes=args.yes, local_only=args.local_only,
                    )
            except KeyboardInterrupt:
                output.info("已取消。")
                return 130
        return delete_repo(
            args.name, yes=args.yes, local_only=args.local_only,
        )

    if args.command == "trash":
        from codesync.updater import enforce_up_to_date
        if args.trash_command != "list" and not enforce_up_to_date():
            return 1
        from codesync.config import load
        from codesync.trash import list_trash, purge_trash, restore_trash
        roots = load().code_roots_expanded
        if args.trash_command == "list":
            return list_trash(roots)
        if args.trash_command == "restore":
            return restore_trash(args.name, roots)
        return purge_trash(args.name, roots, yes=args.yes)

    if args.command == "daemon":
        from codesync.daemon import (
            flush_daemon,
            install_daemon,
            run_daemon,
            status_daemon,
            uninstall_daemon,
        )
        if args.daemon_command == "install":
            return install_daemon()
        if args.daemon_command == "uninstall":
            return uninstall_daemon()
        if args.daemon_command == "status":
            return status_daemon()
        if args.daemon_command == "flush":
            return flush_daemon()
        return run_daemon(once=args.once)

    if args.command == "migrate-config":
        from codesync.config import migrate_from_ps1
        return migrate_from_ps1()

    if args.command == "config-path":
        from codesync.config import config_file_path
        print(config_file_path())
        return 0

    output.err(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
