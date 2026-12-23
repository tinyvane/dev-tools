from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from codesync import output, paths, proc


# ---------- schema ----------

@dataclass
class AutoCloneConfig:
    owner: str
    target: str
    skip: list[str] = field(default_factory=list)
    skip_confirmation: bool = False
    abort_if_shrink_pct: int = 20
    # v2.6.2+: symmetric guard to abort_if_shrink_pct, but for the LOCAL side.
    # archive-on-local-delete archives a GitHub repo when it's known + active but
    # missing from the local scan. If a large fraction of should-be-local repos
    # are suddenly absent (misconfigured code_roots / failed scan / unmounted
    # drive), that's almost certainly NOT a deliberate bulk delete — abort before
    # archiving anything. Percent of (known ∩ active) missing locally that trips
    # the abort. Set to 100 to effectively disable (allow any bulk archive).
    abort_if_local_missing_pct: int = 50
    # v2.2.8+: also auto-clone repos you forked from others. Default True since most
    # personal users treat forks as "mine" (either keeping a copy or deep-modifying);
    # set false to skip forks (pre-v2.2.8 behavior). Forks counted under your owner;
    # archived forks still skipped via the existing archive filter.
    include_forks: bool = True


@dataclass
class PublishConfig:
    """Controls `codesync sync`'s auto-publish step (v2.3.0+).
    See src/codesync/publish.py for the orphan-publishing flow."""
    skip: list[str] = field(default_factory=list)        # dir names to never publish
    skip_confirmation: bool = True                       # true → immediate (no 5-sec countdown)
    allow_empty_dirs: bool = True                        # v2.40+: sync empty top-level dirs too


@dataclass
class CommitConfig:
    """Controls how uncommitted working-tree changes are synced.

    v2.40.0+: ``mode = 'shadow'`` (default) transports uncommitted drafts via
    hidden ``refs/codesync/wip/*`` snapshots without advancing ``HEAD`` or
    polluting branch history. ``mode = 'commit'`` preserves legacy
    ``chore: auto-commit`` commits on the checked-out branch."""
    enabled: bool = True
    skip: list[str] = field(default_factory=lambda: ["dev-tools"])
    mode: str = "shadow"
    # An explicit subset of skip. Formal auto-commit always sees the original
    # exclusions, even with --commit or after changing modes.
    private_drafts: list[str] = field(default_factory=list)

    def __post_init__(self):
        names = self.private_drafts
        if (not isinstance(names, list)
                or any(not isinstance(n, str) or not n.strip() or n not in self.skip for n in names)
                or len(set(names)) != len(names)):
            raise ValueError("[commit].private_drafts 只能列出 skip 中不重复的项目目录名")

    @property
    def shadow_skip(self) -> set[str]:
        return set(self.skip).difference(self.private_drafts) if self.mode == "shadow" else set(self.skip)


@dataclass
class PullConfig:
    """Controls how `codesync sync` integrates remote commits."""
    rebase: bool = True


@dataclass
class RenameConfig:
    """Controls cross-machine rename auto-migration during `sync` (v2.5.0+).
    When a repo is renamed on one machine (via `codesync rename`), other machines
    detect it during sync and apply the rename locally (mv dir + origin set-url).
    See src/codesync/rename.py::detect_and_migrate.

    sync_claude_projects (v2.5.1+): also rename the matching Claude Code
    conversation directory under claude_projects_dir, so conversation history
    follows the repo's new path. For users who sync ~/.claude/projects across
    machines (e.g. Dropbox + junction). Default on; idempotent and best-effort."""
    auto_migrate: bool = True
    sync_claude_projects: bool = True
    claude_projects_dir: str = "~/.claude/projects"


@dataclass
class SubmodulesConfig:
    """Controls recursive sync of nested git repos (v2.8.0+).
    See src/codesync/git_ops.py::find_nested_repos.

    When recurse is on, `sync` descends into each top-level repo and also syncs
    git repos nested inside it:
      - EMBEDDED repos (a nested .git NOT registered in the parent's .gitmodules)
        are treated as independent repos — pulled/committed/pushed on their own
        origin. Third-party ones (origin owner != yours) are pull-only.
      - PROPER submodules (registered in .gitmodules) get `git submodule update
        --init --recursive` after the parent's pull, checking out recorded commits.
    The nested path is excluded from the OUTER repo's auto-commit so a moving
    gitlink pointer never gets baked into the superproject (which would make the
    outer perpetually dirty/conflicting across machines).

    skip: nested dir names (or paths relative to the outer) to never recurse into."""
    recurse: bool = True
    skip: list[str] = field(default_factory=list)


@dataclass
class SyncConfig:
    """Controls sync transport safeguards, countdown and concurrency."""
    net_workers: int | None = None
    local_workers: int | None = None
    countdown_seconds: int = 0
    ssh_multiplex: bool = True
    github_known_hosts: bool = True
    stall_bytes_per_sec: int = 1000
    stall_seconds: int = 300
    cleanup_stale_packs: bool = True


@dataclass
class ContextConfig:
    """Machine-local paths for the separate Codex context command family."""
    sessions_dir: str | None = None
    transport_root: str | None = None


@dataclass
class UpdateConfig:
    """Controls the informational version banner.

    Since v2.17.0 the write-capable sync gate is always fresh, fail-closed and
    cannot be disabled. These legacy settings only affect the read-only banner
    and are retained so existing config files remain parseable."""
    check: bool = True
    block_if_outdated: bool = True
    ttl_hours: int = 12


@dataclass
class DaemonConfig:
    """Controls the cross-platform background zero-sense sync daemon (v2.40.0+)."""
    poll_seconds: int = 15
    debounce_seconds: int = 180
    remote_interval_seconds: int = 600
    archive_on_delete: bool = False
    sync_root_files: bool = True
    notifications: bool = True
    continuous: bool = False
    quiet_seconds: int = 5
    checkpoint_seconds: int = 30
    linked_worktrees: bool = False
    session_watch: bool = False


@dataclass
class Config:
    code_roots: list[str] = field(default_factory=list)
    auto_clone: AutoCloneConfig | None = None
    publish: PublishConfig | None = None
    commit: CommitConfig | None = None
    pull: PullConfig | None = None
    rename: RenameConfig | None = None
    update: UpdateConfig | None = None
    submodules: SubmodulesConfig | None = None
    sync: SyncConfig | None = None
    context: ContextConfig | None = None
    daemon: DaemonConfig | None = None

    @property
    def code_roots_expanded(self) -> list[Path]:
        return [Path(paths.expand(r)) for r in self.code_roots]


@dataclass(frozen=True)
class CodeRootProblem:
    """One unusable ``code_roots`` entry found before repo operations start."""

    configured: str | None
    expanded: Path | None
    reason: str


def code_root_problems(cfg: Config) -> list[CodeRootProblem]:
    """Return every unusable code root without creating or modifying anything.

    A missing mount or moved directory must not quietly become an empty repo
    scan: write-capable sync could otherwise interpret that absence as deletion
    intent. Even read-only commands fail so scripts cannot mistake incomplete
    output for a healthy empty configuration.
    """
    if not cfg.code_roots:
        return [CodeRootProblem(None, None, "没有配置任何 code_roots")]

    problems: list[CodeRootProblem] = []
    for configured in cfg.code_roots:
        if not isinstance(configured, str) or not configured.strip():
            problems.append(
                CodeRootProblem(
                    configured if isinstance(configured, str) else None,
                    None,
                    "路径为空或不是字符串",
                )
            )
            continue

        expanded = Path(paths.expand(configured))
        try:
            mode = expanded.stat().st_mode
        except FileNotFoundError:
            problems.append(CodeRootProblem(configured, expanded, "目录不存在"))
        except (OSError, ValueError) as exc:
            problems.append(
                CodeRootProblem(configured, expanded, f"目录不可访问: {exc}")
            )
        else:
            if not stat.S_ISDIR(mode):
                problems.append(CodeRootProblem(configured, expanded, "路径不是目录"))
            else:
                try:
                    with os.scandir(expanded) as entries:
                        next(entries, None)
                except OSError as exc:
                    problems.append(CodeRootProblem(configured, expanded, f"目录不可读取: {exc}"))
    return problems


# Reason used when every configured root is readable but holds no project
# candidate. cli matches on it to offer the new-machine first-clone prompt.
NO_PROJECTS_REASON = "未发现可同步的项目目录"


def project_root_problems(cfg: Config, *, include_unpublished: bool) -> list[CodeRootProblem]:
    """Cheap local preflight: require a project candidate, not a healthy Git HEAD.

    Damaged/empty .git entries still reach the pipeline's detailed diagnostics.
    Hidden folders, build artifacts, excluded and empty orphan directories are
    not candidates. Never run Git, authenticate, or inspect remote inventories.
    """
    from codesync import reserved_names
    from codesync.publish import NEVER_PUBLISH_NAMES

    skipped = set(cfg.publish.skip) if cfg.publish else set()
    found = False
    problems: list[CodeRootProblem] = []
    for configured in cfg.code_roots:
        root = Path(paths.expand(configured))
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    if not entry.is_dir():
                        continue
                    directory = Path(entry.path)
                    try:
                        (directory / ".git").lstat()
                    except FileNotFoundError:
                        pass
                    else:
                        found = True
                        break
                    if (not include_unpublished or entry.name.startswith(".")
                            or entry.name in NEVER_PUBLISH_NAMES or entry.name in skipped):
                        continue
                    if reserved_names.applies() and reserved_names.only_reserved(directory):
                        continue
                    with os.scandir(directory) as children:
                        if next(children, None) is not None:
                            found = True
                            break
        except OSError as exc:
            problems.append(CodeRootProblem(configured, root, f"项目目录无法检查: {exc}"))
    if problems or found:
        return problems
    return [CodeRootProblem(value, Path(paths.expand(value)), NO_PROJECTS_REASON)
            for value in cfg.code_roots]


# ---------- load ----------

CONFIG_TEMPLATE = """\
# codesync config — auto-generated.
# Edit and re-run `codesync sync`.
#
# code_roots: directories that hold git repos (scanned recursively, one level deep).
code_roots = [
    "~/SyncRepos",
    # "~/code",
    # "D:/projects",
]

# Optional: GitHub repo auto-sync (clone missing / rm local archived / -Push archives missing-local).
# Delete this whole table if you don't want it.
# [auto_clone]
# owner               = "your-github-username"
# target              = "~/SyncRepos"
# skip                = []
# skip_confirmation   = false
# abort_if_shrink_pct = 20
# abort_if_local_missing_pct = 50   # abort if >this% of should-be-local repos are missing (guards mass-archive)
# include_forks       = true   # also clone repos you forked from others (set false to skip forks)

# Optional: auto-publish orphan dirs (mkdir but no .git, or .git but no origin).
# Delete this whole table if you don't want auto-publish. Defaults are sensible
# if you keep it but leave both fields default.
# [publish]
# skip              = []        # dir names to never publish (e.g., ["experiments", "tmp"])
# skip_confirmation = true       # true → create private GitHub repos immediately without 5s pause

# Optional: auto-commit dirty repos before pull/rebase, so working-tree changes
# enter Git before history changes and sync without a manual commit. Default ON.
# skip lists repos whose history you craft by hand (the codesync repo 'dev-tools'
# is skipped by default).
# [commit]
# enabled = true
# skip    = ["dev-tools"]
# private_drafts = []  # opt in skipped names for shadow drafts only

# Optional: replay local, not-yet-pushed commits on the remote tip during pull.
# Default ON; false restores the v2.20.0 --ff-only behavior.
# [pull]
# rebase = true

# Optional: cross-machine rename auto-migration. When you rename a repo on one
# machine with `codesync rename`, other machines pick it up during `sync` and
# rename the local dir + origin to match. Default ON. Set false to disable.
# [rename]
# auto_migrate         = true
# sync_claude_projects = true                  # rename ~/.claude/projects/<path> too
# claude_projects_dir  = "~/.claude/projects"  # where Claude Code stores conversations

# Optional version-banner cache. Every write-capable sync independently makes
# a fresh, fail-closed version check that cannot be disabled. --status is
# read-only and may use this cached informational check.
# [update]
# check             = true
# block_if_outdated = true    # legacy; write gate is always strict
# ttl_hours         = 12      # read-only banner cache only

# Optional: recursively sync git repos nested inside your repos. EMBEDDED repos
# (a nested .git not in the parent's .gitmodules) sync as independent repos on
# their own origin (third-party ones — origin owner != yours — are pull-only).
# PROPER submodules (.gitmodules) get `git submodule update --init` after pull.
# The nested path is excluded from the outer repo's auto-commit. Default ON.
# [submodules]
# recurse = true
# skip    = []        # nested dir names/paths to never recurse into

# Optional: separate local metadata concurrency from network Git concurrency.
# SSH multiplexing lets concurrent GitHub operations share one TCP connection.
# [sync]
# net_workers   = 4       # omit to use 8 with SSH multiplexing, otherwise 4
# local_workers = 16      # omit to derive from CPU count (maximum 32)
# countdown_seconds = 0   # 0 starts sync immediately while still printing safety notes
# ssh_multiplex = true    # false disables process-scoped SSH ControlMaster reuse
# github_known_hosts = true  # false if you manage ssh.github.com:443 trust yourself
# stall_bytes_per_sec = 1000 # abort HTTP when below this rate for stall_seconds
# stall_seconds = 300        # 0 (or bytes/sec=0) disables HTTP/SSH stall detection
# cleanup_stale_packs = true # remove interrupted-transfer tmp_pack_* older than 24h

"""


def config_file_path() -> str:
    return str(paths.config_file())


def write_template_if_missing() -> bool:
    f = paths.config_file()
    if f.exists():
        return False
    paths.ensure_config_dir()
    f.write_text(CONFIG_TEMPLATE, encoding="utf-8")
    return True


def is_template_unedited() -> bool:
    """True iff config.toml exists and contents match CONFIG_TEMPLATE byte-for-byte —
    i.e. an old-style "auto-generated, please edit" template the user never touched.

    The CLI uses this to re-trigger the first-run wizard for v2.2.5-era users who
    saw the old "edit and rerun" message and got stuck with the template on disk:
    file exists, so v2.2.6's "no config → wizard" check misses it.

    Exact-match check is intentional. Any edit (even a comment, even whitespace)
    is treated as "user has touched this, don't overwrite or re-prompt".
    """
    f = paths.config_file()
    if not f.exists():
        return False
    try:
        return f.read_text(encoding="utf-8") == CONFIG_TEMPLATE
    except OSError:
        return False


def peek_github_known_hosts_enabled() -> bool:
    """Read only the early SSH opt-out without invoking the full config loader.

    ``cli.main`` must configure SSH before dispatching delete/rename/etc., while
    the full config (and first-run wizard) is intentionally loaded later. A
    missing, unreadable, or invalid config keeps the secure default enabled;
    the normal loader remains responsible for reporting parse errors.
    """
    f = paths.config_file()
    try:
        raw = tomllib.loads(f.read_text(encoding="utf-8", errors="replace"))
    except (OSError, tomllib.TOMLDecodeError):
        return True
    sync_raw = raw.get("sync")
    if not isinstance(sync_raw, dict):
        return True
    return bool(sync_raw.get("github_known_hosts", True))


def _parse_context_config(raw: object) -> ContextConfig | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("[context] 必须是 TOML table")

    def optional_path(name: str) -> str | None:
        value = raw.get(name)
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"[context].{name} 必须是非空字符串")
        return value

    return ContextConfig(
        sessions_dir=optional_path("sessions_dir"),
        transport_root=optional_path("transport_root"),
    )


def load_context_config() -> ContextConfig | None:
    """Read only ``[context]`` without creating a template or checking roots."""
    f = paths.config_file()
    if not f.exists():
        return None
    raw = tomllib.loads(f.read_text(encoding="utf-8"))
    return _parse_context_config(raw.get("context"))


def load() -> Config:
    f = paths.config_file()
    if not f.exists():
        write_template_if_missing()
        output.warn(f"配置文件不存在，已生成模板: {f}")
        output.warn("请编辑后重新运行 `codesync sync`。")
        raise SystemExit(1)

    raw = tomllib.loads(f.read_text(encoding="utf-8"))

    code_roots = list(raw.get("code_roots") or [])

    ac_raw = raw.get("auto_clone")
    auto_clone = None
    if ac_raw:
        auto_clone = AutoCloneConfig(
            owner=ac_raw["owner"],
            target=ac_raw["target"],
            skip=list(ac_raw.get("skip") or []),
            skip_confirmation=bool(ac_raw.get("skip_confirmation", False)),
            abort_if_shrink_pct=int(ac_raw.get("abort_if_shrink_pct", 20)),
            abort_if_local_missing_pct=int(ac_raw.get("abort_if_local_missing_pct", 50)),
            include_forks=bool(ac_raw.get("include_forks", True)),
        )

    pub_raw = raw.get("publish")
    publish = None
    if pub_raw:
        publish = PublishConfig(
            skip=list(pub_raw.get("skip") or []),
            skip_confirmation=bool(pub_raw.get("skip_confirmation", True)),
            allow_empty_dirs=bool(pub_raw.get("allow_empty_dirs", True)),
        )

    # [commit]: absent → defaults (enabled=True, skip=["dev-tools"], mode="shadow").
    commit_raw = raw.get("commit")
    if commit_raw is None:
        commit = CommitConfig()
    else:
        skip_val = commit_raw.get("skip")
        raw_mode = str(commit_raw.get("mode", "shadow")).strip().lower()
        if raw_mode not in {"shadow", "commit"}:
            output.warn(f"[commit].mode={raw_mode!r} 无效，已回落到 'shadow'。")
            raw_mode = "shadow"
        commit = CommitConfig(
            enabled=bool(commit_raw.get("enabled", True)),
            skip=list(skip_val) if skip_val is not None else ["dev-tools"],
            mode=raw_mode,
            private_drafts=commit_raw.get("private_drafts", []),
        )

    # [pull]: absent → defaults (rebase=True). False restores the pre-v2.22
    # fast-forward-only behavior as an explicit compatibility escape hatch.
    pull_raw = raw.get("pull")
    if pull_raw is None:
        pull = PullConfig()
    else:
        pull = PullConfig(rebase=bool(pull_raw.get("rebase", True)))

    # [rename]: absent → defaults (auto_migrate=True). Present → read auto_migrate.
    rename_raw = raw.get("rename")
    if rename_raw is None:
        rename = RenameConfig()
    else:
        rename = RenameConfig(
            auto_migrate=bool(rename_raw.get("auto_migrate", True)),
            sync_claude_projects=bool(rename_raw.get("sync_claude_projects", True)),
            claude_projects_dir=str(rename_raw.get("claude_projects_dir", "~/.claude/projects")),
        )

    # [update]: absent → defaults (check=True, block_if_outdated=True, ttl=12).
    update_raw = raw.get("update")
    if update_raw is None:
        update = UpdateConfig()
    else:
        update = UpdateConfig(
            check=bool(update_raw.get("check", True)),
            block_if_outdated=bool(update_raw.get("block_if_outdated", True)),
            ttl_hours=int(update_raw.get("ttl_hours", 12)),
        )

    # [submodules]: absent → defaults (recurse=True). Present → read recurse + skip.
    sub_raw = raw.get("submodules")
    if sub_raw is None:
        submodules = SubmodulesConfig()
    else:
        submodules = SubmodulesConfig(
            recurse=bool(sub_raw.get("recurse", True)),
            skip=list(sub_raw.get("skip") or []),
        )

    context = _parse_context_config(raw.get("context"))

    # [sync]: absent → defaults. Invalid worker counts are configuration errors,
    # but not fatal sync errors: warn and fall back to the code defaults.
    sync_raw = raw.get("sync")
    if sync_raw is None:
        sync = SyncConfig()
    else:
        def worker_value(name: str) -> int | None:
            value = sync_raw.get(name)
            if value is None:
                return None
            if type(value) is not int or value < 1:
                output.warn(f"[sync].{name} 必须是 >= 1 的整数，已改用默认值。")
                return None
            return value

        countdown = sync_raw.get("countdown_seconds", 0)
        if type(countdown) is not int or countdown < 0:
            output.warn("[sync].countdown_seconds 必须是 >= 0 的整数，已回落到 0。")
            countdown = 0

        def stall_value(name: str, default: int) -> int:
            value = sync_raw.get(name, default)
            if type(value) is not int or value < 0:
                output.warn(f"[sync].{name} 必须是 >= 0 的整数，已回落到 {default}。")
                return default
            return value

        stall_seconds = stall_value("stall_seconds", 300)
        # Stall detection only ever fires if it runs out BEFORE the wall-clock
        # backstop kills the subprocess. A window at or above the backstop makes
        # the whole policy unreachable — exactly the bug that shipped when
        # pull/push sat on a 120s timeout with a 300s window. Warn rather than
        # refuse: a bad number must never stop a sync from running.
        if stall_seconds >= proc.T_NET_LONG:
            output.warn(
                f"[sync].stall_seconds={stall_seconds} >= 子进程超时上限 "
                f"{proc.T_NET_LONG}s，卡死检测永远不会触发（超时会先杀掉进程）。"
                f"建议设成明显小于 {proc.T_NET_LONG} 的值。"
            )

        sync = SyncConfig(
            net_workers=worker_value("net_workers"),
            local_workers=worker_value("local_workers"),
            countdown_seconds=countdown,
            ssh_multiplex=bool(sync_raw.get("ssh_multiplex", True)),
            github_known_hosts=bool(sync_raw.get("github_known_hosts", True)),
            stall_bytes_per_sec=stall_value("stall_bytes_per_sec", 1000),
            stall_seconds=stall_seconds,
            cleanup_stale_packs=bool(sync_raw.get("cleanup_stale_packs", True)),
        )

    daemon_raw = raw.get("daemon")
    daemon = None
    if isinstance(daemon_raw, dict):
        def _pos_int(name: str, default: int) -> int:
            val = daemon_raw.get(name, default)
            if type(val) is not int or val < 1:
                output.warn(f"[daemon].{name} 必须是 >= 1 的整数，已回落到 {default}。")
                return default
            return val

        daemon = DaemonConfig(
            poll_seconds=_pos_int("poll_seconds", 15),
            debounce_seconds=_pos_int("debounce_seconds", 180),
            remote_interval_seconds=_pos_int("remote_interval_seconds", 600),
            archive_on_delete=bool(daemon_raw.get("archive_on_delete", False)),
            sync_root_files=bool(daemon_raw.get("sync_root_files", True)),
            notifications=bool(daemon_raw.get("notifications", True)),
            continuous=daemon_raw.get("continuous") is True,
            quiet_seconds=_pos_int("quiet_seconds", 5),
            checkpoint_seconds=_pos_int("checkpoint_seconds", 30),
            linked_worktrees=daemon_raw.get("linked_worktrees") is True,
            session_watch=daemon_raw.get("session_watch") is True,
        )

    return Config(
        code_roots=code_roots,
        auto_clone=auto_clone,
        publish=publish,
        commit=commit,
        pull=pull,
        rename=rename,
        update=update,
        submodules=submodules,
        sync=sync,
        context=context,
        daemon=daemon,
    )


# ---------- one-shot migration from V1 config.local.ps1 ----------

# Old format example:
#   $CodeRoots = @("C:\Users\me\SyncRepos")
#   $AutoClone = @{ Owner = 'x'; Target = '...'; Skip = @(); SkipConfirmation = $false; AbortIfShrinkPct = 20 }
#   ($DbSyncTargets is ignored — DB sync was removed in v2.13.0.)

_PS_STRING = r"""['"]([^'"]*)['"]"""
_PS_BOOL = r"\$(true|false)"
_PS_INT = r"(\d+)"


def _ps_strings(text: str) -> list[str]:
    return re.findall(_PS_STRING, text)


def _ps_hash_field(block: str, name: str) -> str | None:
    m = re.search(rf"{name}\s*=\s*{_PS_STRING}", block, re.IGNORECASE)
    return m.group(1) if m else None


def _ps_hash_bool(block: str, name: str) -> bool | None:
    m = re.search(rf"{name}\s*=\s*{_PS_BOOL}", block, re.IGNORECASE)
    return m.group(1) == "true" if m else None


def _ps_hash_int(block: str, name: str) -> int | None:
    m = re.search(rf"{name}\s*=\s*{_PS_INT}", block, re.IGNORECASE)
    return int(m.group(1)) if m else None


def _strip_ps_comments(text: str) -> str:
    # Strip `#` comments line-by-line. PS comment syntax matches Python's enough for this.
    out_lines = []
    for line in text.splitlines():
        i = line.find("#")
        out_lines.append(line if i < 0 else line[:i])
    return "\n".join(out_lines)


def _extract_block(text: str, var: str) -> str | None:
    """Find `$Var = @{ ... }` or `$Var = @( ... )` and return inner content."""
    m = re.search(rf"\${var}\s*=\s*@[\({{]", text)
    if not m:
        return None
    start = m.end() - 1
    open_ch = text[start]
    close_ch = ")" if open_ch == "(" else "}"
    depth = 0
    i = start
    while i < len(text):
        c = text[i]
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    return None


def parse_v1_ps1(text: str) -> Config:
    text = _strip_ps_comments(text)
    cfg = Config()

    cr_block = _extract_block(text, "CodeRoots")
    if cr_block is not None:
        cfg.code_roots = _ps_strings(cr_block)

    ac_block = _extract_block(text, "AutoClone")
    if ac_block:
        owner = _ps_hash_field(ac_block, "Owner")
        target = _ps_hash_field(ac_block, "Target")
        if owner and target:
            skip_match = re.search(r"Skip\s*=\s*@\(([^)]*)\)", ac_block, re.IGNORECASE)
            skip_items = _ps_strings(skip_match.group(1)) if skip_match else []
            cfg.auto_clone = AutoCloneConfig(
                owner=owner,
                target=target,
                skip=skip_items,
                skip_confirmation=_ps_hash_bool(ac_block, "SkipConfirmation") or False,
                abort_if_shrink_pct=_ps_hash_int(ac_block, "AbortIfShrinkPct") or 20,
            )

    # V1 $DbSyncTargets is intentionally NOT migrated: DB sync was removed in
    # v2.13.0 (see CLAUDE.md). Old PS1 DB config is simply ignored.

    return cfg


def _toml_str(s: str) -> str:
    """Quote a string for TOML. Prefer literal (single-quote) to avoid escape headaches
    on Windows paths (`\\U` would be a Unicode escape in basic strings). Fall back to
    basic string if the value contains characters a literal string can't carry: the
    single quote itself, or line breaks.
    """
    if "'" not in s and "\n" not in s and "\r" not in s:
        return f"'{s}'"
    escaped = (s.replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("\n", "\\n")
                .replace("\r", "\\r"))
    return f'"{escaped}"'


def _to_toml(cfg: Config) -> str:
    lines: list[str] = []
    lines.append("# codesync config — generated by codesync.\n")

    lines.append("code_roots = [")
    for r in cfg.code_roots:
        lines.append(f"    {_toml_str(r)},")
    lines.append("]\n")

    if cfg.auto_clone:
        ac = cfg.auto_clone
        lines.append("[auto_clone]")
        lines.append(f"owner               = {_toml_str(ac.owner)}")
        lines.append(f"target              = {_toml_str(ac.target)}")
        skip_str = ", ".join(_toml_str(s) for s in ac.skip)
        lines.append(f"skip                = [{skip_str}]")
        lines.append(f"skip_confirmation   = {'true' if ac.skip_confirmation else 'false'}")
        lines.append(f"abort_if_shrink_pct = {ac.abort_if_shrink_pct}")
        lines.append(
            "abort_if_local_missing_pct = "
            f"{ac.abort_if_local_missing_pct}"
        )
        lines.append(f"include_forks       = {'true' if ac.include_forks else 'false'}")
        lines.append("")

    if cfg.publish:
        p = cfg.publish
        lines.append("[publish]")
        publish_skip_str = ", ".join(_toml_str(s) for s in p.skip)
        lines.append(f"skip              = [{publish_skip_str}]")
        lines.append(f"skip_confirmation = {'true' if p.skip_confirmation else 'false'}")
        lines.append(f"allow_empty_dirs  = {'true' if p.allow_empty_dirs else 'false'}")
        lines.append("")

    if cfg.commit:
        c = cfg.commit
        lines.append("[commit]")
        lines.append(f"enabled = {'true' if c.enabled else 'false'}")
        lines.append(f"mode    = {_toml_str(c.mode)}")
        commit_skip_str = ", ".join(_toml_str(s) for s in c.skip)
        lines.append(f"skip    = [{commit_skip_str}]")
        if c.private_drafts:
            names = ", ".join(_toml_str(s) for s in c.private_drafts)
            lines.append(f"private_drafts = [{names}]")
        lines.append("")

    if cfg.pull:
        lines.append("[pull]")
        lines.append(f"rebase = {'true' if cfg.pull.rebase else 'false'}")
        lines.append("")

    if cfg.rename:
        rn = cfg.rename
        lines.append("[rename]")
        lines.append(f"auto_migrate         = {'true' if rn.auto_migrate else 'false'}")
        lines.append(f"sync_claude_projects = {'true' if rn.sync_claude_projects else 'false'}")
        lines.append(f"claude_projects_dir  = {_toml_str(rn.claude_projects_dir)}")
        lines.append("")

    if cfg.update:
        u = cfg.update
        lines.append("[update]")
        lines.append(f"check             = {'true' if u.check else 'false'}")
        lines.append(
            f"block_if_outdated = {'true' if u.block_if_outdated else 'false'}"
        )
        lines.append(f"ttl_hours         = {u.ttl_hours}")
        lines.append("")

    if cfg.submodules:
        sm = cfg.submodules
        lines.append("[submodules]")
        lines.append(f"recurse = {'true' if sm.recurse else 'false'}")
        submodule_skip = ", ".join(_toml_str(s) for s in sm.skip)
        lines.append(f"skip    = [{submodule_skip}]")
        lines.append("")

    if cfg.context:
        cx = cfg.context
        lines.append("[context]")
        if cx.sessions_dir is not None:
            lines.append(f"sessions_dir   = {_toml_str(cx.sessions_dir)}")
        if cx.transport_root is not None:
            lines.append(f"transport_root = {_toml_str(cx.transport_root)}")
        lines.append("")

    if cfg.sync:
        s = cfg.sync
        lines.append("[sync]")
        if s.net_workers is not None:
            lines.append(f"net_workers   = {s.net_workers}")
        if s.local_workers is not None:
            lines.append(f"local_workers = {s.local_workers}")
        lines.append(f"countdown_seconds = {s.countdown_seconds}")
        lines.append(f"ssh_multiplex = {'true' if s.ssh_multiplex else 'false'}")
        lines.append(
            f"github_known_hosts = {'true' if s.github_known_hosts else 'false'}"
        )
        lines.append(f"stall_bytes_per_sec = {s.stall_bytes_per_sec}")
        lines.append(f"stall_seconds = {s.stall_seconds}")
        lines.append(
            f"cleanup_stale_packs = {'true' if s.cleanup_stale_packs else 'false'}"
        )
        lines.append("")

    if cfg.daemon:
        dm = cfg.daemon
        lines.append("[daemon]")
        lines.append(f"continuous              = {'true' if dm.continuous else 'false'}")
        lines.append(f"quiet_seconds           = {dm.quiet_seconds}")
        lines.append(f"checkpoint_seconds      = {dm.checkpoint_seconds}")
        lines.append(f"session_watch           = {'true' if dm.session_watch else 'false'}")
        lines.append(f"linked_worktrees        = {'true' if dm.linked_worktrees else 'false'}")
        lines.append(f"poll_seconds            = {dm.poll_seconds}")
        lines.append(f"debounce_seconds        = {dm.debounce_seconds}")
        lines.append(f"remote_interval_seconds = {dm.remote_interval_seconds}")
        lines.append(f"archive_on_delete       = {'true' if dm.archive_on_delete else 'false'}")
        lines.append(f"sync_root_files         = {'true' if dm.sync_root_files else 'false'}")
        lines.append(f"notifications           = {'true' if dm.notifications else 'false'}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def save(cfg: Config, *, backup: bool = False) -> Path | None:
    """Atomically save a complete config, optionally preserving its old bytes.

    The numbered backup is created before the temporary file replaces the live
    config. A failed write therefore leaves the original config usable.
    """
    target = paths.config_file()
    paths.ensure_config_dir()
    backup_path: Path | None = None
    if backup and target.exists():
        backup_path = target.with_name(target.name + ".bak")
        suffix = 1
        while backup_path.exists():
            backup_path = target.with_name(f"{target.name}.bak.{suffix}")
            suffix += 1
        shutil.copy2(target, backup_path)

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=target.name + ".tmp-",
            delete=False,
        ) as handle:
            handle.write(_to_toml(cfg))
            handle.flush()
            os.fsync(handle.fileno())
            temp_path = Path(handle.name)
        os.replace(temp_path, target)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()
    return backup_path


def _is_codesync_self_dir(path_str: str) -> bool:
    """True if a code_roots entry points at the codesync/dev-tools repo itself.

    V1 sometimes had ~/dev-tools listed as a code_root because users hand-edited
    the config to include "the directory I'm running from". In V2 the tool is
    pip-installed and updates via `codesync --update`, so the source repo no
    longer needs to be in code_roots (and being there is at best a no-op,
    at worst clutter that shows up in status output).

    Definitive markers: V1's `sync.ps1` or V2's `src/codesync/__init__.py`.
    Anything missing both is treated as a normal repo dir (don't second-guess).
    """
    p = Path(paths.expand(path_str))
    if not p.is_dir():
        return False
    if (p / "sync.ps1").is_file():
        return True
    if (p / "src" / "codesync" / "__init__.py").is_file():
        return True
    return False


def filter_codesync_self_dirs(roots: list[str]) -> tuple[list[str], list[str]]:
    """Split code_roots into (kept, dropped). Dropped entries point at the
    codesync source repo itself — see _is_codesync_self_dir."""
    kept: list[str] = []
    dropped: list[str] = []
    for r in roots:
        (dropped if _is_codesync_self_dir(r) else kept).append(r)
    return kept, dropped


def migrate_from_ps1() -> int:
    """Find old V1 config.local.ps1 (search likely locations) and write a fresh config.toml."""
    candidates: list[Path] = []
    # Repo path used during V1 era — most users had it under ~/dev-tools or ~/SyncRepos/dev-tools.
    for parent in (Path.home(), Path.home() / "SyncRepos", Path.home() / "code"):
        candidates.append(parent / "dev-tools" / "config.local.ps1")
    # Plus: cwd, if user runs from inside the V1 repo checkout.
    candidates.append(Path.cwd() / "config.local.ps1")

    src: Path | None = None
    for c in candidates:
        if c.exists():
            src = c
            break

    if src is None:
        output.err("找不到 V1 config.local.ps1。已检查:")
        for c in candidates:
            output.detail(f"  - {c}")
        output.detail("请把旧文件放到 ~/dev-tools/config.local.ps1 后重试，或手动编辑 codesync 的 TOML。")
        return 2

    output.section(f"读取 V1 配置: {src}")
    cfg = parse_v1_ps1(src.read_text(encoding="utf-8", errors="replace"))

    cfg.code_roots, dropped_roots = filter_codesync_self_dirs(cfg.code_roots)

    out = paths.config_file()
    if out.exists():
        backup = out.with_suffix(".toml.bak")
        out.rename(backup)
        output.warn(f"现有 config.toml 已备份到 {backup}")

    paths.ensure_config_dir()
    out.write_text(_to_toml(cfg), encoding="utf-8")

    output.section("已生成")
    output.good(f"{out}")
    output.detail(f"  code_roots:  {len(cfg.code_roots)} 个")
    if dropped_roots:
        output.detail(f"  (跳过 {len(dropped_roots)} 个指向 codesync 源码本身的 root，V2 通过 --update 升级，不需要它在 code_roots 里:)")
        for r in dropped_roots:
            output.detail(f"    - {r}")
    output.detail(f"  auto_clone:  {'是' if cfg.auto_clone else '否'}")
    output.detail("旧 .ps1 未删除，请自行核对 TOML 后处理。")
    return 0
