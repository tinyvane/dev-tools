"""Additive discovery of named, sibling Git worktrees via private Git refs.

A manifest is immutable. It names a sibling directory and branch, not an
absolute path or remote URL. Only a commit independently reachable from the
verified formal project is eligible for automatic checkout.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata

from codesync import checkpoint, config, git_ops, proc, reserved_names, shadow_wip as w, wip_store, workarea

PREFIX = "refs/codesync/linked-v1/"
CACHE = "refs/codesync/linked-cache/"
SEEN = "refs/codesync/linked-seen/"
MARKER = "codesync-linked-v1"
_MAX = 128


class Blocked(Exception):
    """Leave existing folders and branches untouched."""


def _git(repo: Path, *args: str) -> str:
    result = proc.run(["git", "-C", str(repo), *args], timeout=proc.T_LOCAL)
    if result.returncode or "\ufffd" in result.stdout:
        raise Blocked("无法确认工作树或分支")
    return result.stdout.strip()


def _scope(route: wip_store.Route) -> str:
    number = route.source_id or (route.target.number if route.target else None)
    if number:
        return str(number)
    if not wip_store._local(route.url):
        raise Blocked("仓库身份不可用")
    return hashlib.sha256(route.url.encode()).hexdigest()


def safe_name(name: str) -> bool:
    return bool(isinstance(name, str) and re.fullmatch(r"\w[\w. -]{0,159}", name)
                and not name.endswith((" ", ".")) and not reserved_names.is_reserved(name)
                and unicodedata.normalize("NFC", name) == name
                and name.casefold() not in {"codesync-journal", "codesync-private-wip"})


@dataclass(frozen=True)
class Entry:
    project: str
    primary: str
    folder: str
    branch: str
    anchor: str
    area: str = ""

    def location(self, repo: Path) -> Path:
        return (repo.parent / workarea.AREA if self.area else repo.parent) / self.folder

    def key(self) -> str:
        raw = "\0".join((self.project, self.primary.casefold(), self.folder.casefold()))
        return hashlib.sha256(raw.encode()).hexdigest()

    def validate(self, repo: Path, route: wip_store.Route, cfg: config.Config) -> None:
        if not all(isinstance(x, str) for x in asdict(self).values()):
            raise Blocked("登记字段无效")
        skip = {name.casefold() for name in (cfg.commit or config.CommitConfig()).shadow_skip}
        if (self.project != _scope(route) or self.primary != repo.name
                or not safe_name(self.primary) or not safe_name(self.folder)
                or self.folder.casefold() in skip | {self.primary.casefold()}
                or not re.fullmatch("[a-f0-9]{40}", self.anchor)
                or self.branch.startswith(("-", "refs/")) or self.branch in {"HEAD", "@"}
                or len(self.branch.encode()) > 220
                or any(ord(ch) < 32 for ch in self.branch)):
            raise Blocked("工作树登记与本项目不匹配或被排除")
        if ((self.area and (self.area != "managed-v1" or workarea.branch(self.folder) != self.branch))
                or (not self.area and (workarea.private_branch(self.branch) or workarea.branch(self.folder)))):
            raise Blocked("后台工作树与登记分支不符")
        _git(repo, "check-ref-format", "refs/heads/" + self.branch)

    def store(self, repo: Path) -> str:
        # A parentless metadata-only object. Never publish local file contents
        # or unpublished history as a side effect of registering a directory.
        tree = _git(repo, "hash-object", "-w", "-t", "tree", "--stdin")
        # Keep the existing sibling format readable by older clients. An old
        # client must reject the new area field rather than use a visible path.
        data = asdict(self)
        if not self.area:
            del data["area"]
        message = MARKER + "\n\n" + json.dumps(data, ensure_ascii=True, sort_keys=True)
        return _git(repo, "-c", "user.name=codesync", "-c", "user.email=codesync@noreply.local",
                    "commit-tree", tree, "-m", message)

    @classmethod
    def load(cls, repo: Path, oid: str) -> Entry:
        if not re.fullmatch("[a-f0-9]{40}", oid) or int(_git(repo, "cat-file", "-s", oid)) > 4096:
            raise Blocked("工作树登记过大或无效")
        text = _git(repo, "cat-file", "commit", oid)
        _, sep, payload = text.partition("\n\n" + MARKER + "\n\n")
        try:
            if sep:
                return cls(**json.loads(payload))
        except (ValueError, TypeError):
            pass
        raise Blocked("工作树登记格式无效")


def _refs(repo: Path, prefix: str) -> dict[str, str]:
    rows = _git(repo, "for-each-ref", f"--count={_MAX + 1}",
                "--format=%(refname) %(objectname)", prefix).splitlines()
    if len(rows) > _MAX:
        raise Blocked("工作树登记过多，暂停自动接入")
    return {ref.removeprefix(prefix): oid for ref, oid in (row.split() for row in rows)}


def _known(repo: Path, oid: str) -> bool:
    return bool(_git(repo, "for-each-ref", "--count=1", "--contains=" + oid,
                     "--format=%(refname)", "refs/remotes/origin/"))


def _matches(repo: Path, folder: Path, entry: Entry) -> bool:
    # Check both directions of Git's link, including the resolved volume path.
    try:
        if (entry.area and not workarea.valid(folder.parent)):
            return False
        if (reserved_names._is_link_or_reparse(folder.lstat()) or not folder.is_dir()
                or not (folder / ".git").is_file() or (folder / ".git").is_symlink()):
            return False
        gitdir = w._resolve_git_dir(folder)
        if gitdir is None or gitdir.resolve(strict=True).parent != (repo / ".git/worktrees").resolve(strict=True):
            return False
        backlink = (gitdir / "gitdir").read_text(encoding="utf-8").strip()
        return ((gitdir / backlink).samefile(folder / ".git")
                and w.common_dir(folder) == w.common_dir(repo)
                and w._current_branch(folder) == entry.branch)
    except (OSError, ValueError, RuntimeError):
        return False


def _install(repo: Path, entry: Entry, cfg: config.Config) -> Path:
    destination = entry.location(repo)
    for root in cfg.code_roots_expanded:
        for base in (root, root / workarea.AREA):
            if base != root and not workarea.valid(base):
                continue
            if any(unicodedata.normalize("NFC", p.name).casefold() == entry.folder.casefold()
                   for p in base.iterdir()):
                raise Blocked("目标名称被占用")
    origin_ref = "refs/remotes/origin/" + entry.branch
    remote = w._rev_parse(repo, origin_ref)
    if entry.area and remote:
        raise Blocked("后台工作树不能与正式远端分支重名")
    tip = remote or entry.anchor
    if not _known(repo, tip):
        raise Blocked("等待正式仓库可验证的分支基线")
    if remote and remote != entry.anchor and not w._is_ancestor(repo, entry.anchor, remote):
        raise Blocked("远端分支与原登记已分叉")
    local = w._rev_parse(repo, "refs/heads/" + entry.branch)
    if local:
        raise Blocked("已有本地分支，未自动签出或移动")
    # Exclusive mkdir prevents reuse of a pre-existing empty folder. Git will
    # reject checked-out branches. Never use -B, --force, prune or reset.
    if entry.area:
        workarea.ensure(repo.parent)
    destination.mkdir(mode=0o700)
    try:
        _git(repo, "-c", "core.hooksPath=" + os.devnull, "-c", "submodule.recurse=false",
             "worktree", "add", "--track" if remote else "--no-track",
             "-b", entry.branch, str(destination), origin_ref if remote else tip)
    except Blocked:
        # Intentionally leave a possibly interrupted checkout for inspection.
        raise Blocked("工作树接入未完成，请检查本地目录") from None
    if not _matches(repo, destination, entry) or w._rev_parse(destination, "HEAD") != tip:
        raise Blocked("新工作树验收失败")
    return destination


def reconcile(repo: Path, cfg: config.Config, route: wip_store.Route,
              siblings: list[Path], *, refreshed: bool = False, receive: bool = True) -> list[Path]:
    """Advertise linked siblings and materialize only new, unambiguous entries."""
    if not (cfg.daemon and cfg.daemon.linked_worktrees and cfg.daemon.continuous
            and checkpoint.managed(cfg, repo) and (repo / ".git").is_dir()
            and not (repo / ".git").is_symlink()):
        return []
    if (not safe_name(repo.name) or w.common_dir(repo) != (repo / ".git").resolve()
            or not route.matches_source(repo)):
        raise Blocked("工作树来源未核实")
    with w.fetch_guard(repo):
        if not refreshed:
            route.fetch(repo, f"+{route.ref(PREFIX)}*:{CACHE}*")
        cache, seen = _refs(repo, CACHE), _refs(repo, SEEN)
        entries: dict[str, Entry] = {}
        for key, oid in cache.items():
            item = Entry.load(repo, oid)
            item.validate(repo, route, cfg)
            if key != item.key() or (key in seen and seen[key] != oid):
                raise Blocked("同名工作树登记发生变化，保留现场")
            entries[key] = item
        # Verify all new private branch tips before creating any directory.
        # Existing links have a separate exact check in workarea.read_tip.
        needed = [(key, e) for key, e in entries.items()
                  if receive and e.area and key not in seen]
        if needed:
            route.fetch(repo, *(workarea.refspec(route, key) for key, _ in needed))
            for key, entry in needed:
                tip = w._rev_parse(repo, workarea.TIP_CACHE + key)
                if (not tip or w._rev_parse(repo, tip + "^{commit}") != tip
                        or not w._is_ancestor(repo, entry.anchor, tip)):
                    raise Blocked("新工作树的私有基线无法核实")
        additions = {}
        for folder in siblings:
            if not checkpoint.managed(cfg, folder):
                continue
            entry = Entry(_scope(route), repo.name, folder.name, w._current_branch(folder) or "",
                          w._rev_parse(folder, "HEAD") or "",
                          "managed-v1" if workarea.is_inside(folder) else "")
            entry.validate(repo, route, cfg)
            if (not entry.location(repo).samefile(folder) or not _matches(repo, folder, entry)):
                raise Blocked("工作树反向链接不匹配")
            key = entry.key()
            if key in entries:
                if (entries[key].branch, entries[key].folder, entries[key].area) != (entry.branch, entry.folder, entry.area):
                    raise Blocked("目录对应不同分支，未切换")
                continue
            if key in seen:
                raise Blocked("已确认的登记缺失，未重新发布")
            if not _known(repo, entry.anchor):
                raise Blocked("等待正式基线到达")
            additions[key] = entry.store(repo)
            entries[key] = entry
        if additions:
            if len(entries) > _MAX:
                raise Blocked("工作树登记数量超限")
            try:
                publication = {PREFIX + key: oid for key, oid in additions.items()}
                publication.update({workarea.TIPS + key: entries[key].anchor
                                    for key in additions if entries[key].area})
                route.create_refs(repo, publication)
            except wip_store.RegistrationUnconfirmed:
                # Concurrent initial scans can publish the same manifest with
                # different commit dates. Also handle an interrupted reply.
                # Never replay the write or trust the rejected local object.
                if not route.matches_source(repo):
                    raise
                route.fetch(repo, f"+{route.ref(PREFIX)}*:{CACHE}*")
                fresh = _refs(repo, CACHE)
                if any(fresh.get(key) != oid for key, oid in cache.items()):
                    raise Blocked("既有工作树登记发生变化，保留现场") from None
                for key in additions:
                    oid = fresh.get(key)
                    if not oid:
                        raise
                    remote = Entry.load(repo, oid)
                    remote.validate(repo, route, cfg)
                    if remote.area:
                        route.fetch(repo, workarea.refspec(route, key))
                        if w._rev_parse(repo, workarea.TIP_CACHE + key) != remote.anchor:
                            raise Blocked("后台工作树已变化，保留本机内容") from None
                    if remote != entries[key] or not _matches(repo, remote.location(repo), remote):
                        raise Blocked("并发登记的工作树与本地不符，保留现场") from None
                cache = fresh
            else:
                for key, oid in additions.items():
                    _git(repo, "update-ref", CACHE + key, oid, "0" * 40)
                cache.update(additions)
        created = []
        for key, entry in entries.items():
            folder = entry.location(repo)
            if key in seen:
                # Disappearance is not permission to recreate a removed folder.
                continue
            if os.path.lexists(folder):
                if not _matches(repo, folder, entry):
                    raise Blocked("同名目录已存在，未覆盖")
            elif receive:
                if w._current_branch(repo) == entry.branch:
                    # Another machine has already separated its development
                    # checkout. Keep this one where it is. Don't acknowledge
                    # the folder until a future pass sees a real matching link.
                    from codesync import followups
                    followups.add(
                        f"{repo.name} 的开发分支仍在主目录",
                        "保留当前工作区。请在原会话结束后确认开发目录和主分支。",
                        [], "linked-primary", identity=str(repo),
                    )
                    continue
                created.append(_install(repo, entry, cfg))
            else:
                continue
            _git(repo, "update-ref", SEEN + key, cache[key], "0" * 40)
        return created


def advertise(folder: Path, cfg: config.Config, inventory: wip_store.Inventory) -> None:
    """Register at the first change, including the .git marker of a new link."""
    primary = w.common_dir(folder).parent
    base = folder.parent.parent if workarea.is_inside(folder) else folder.parent
    if primary.parent != base.resolve(strict=True):
        raise Blocked("附加目录必须与主目录同级")
    origin = _git(primary, "remote", "get-url", "origin")
    route = inventory.resolve(origin)
    # An existing registration has already passed reciprocal validation.
    # Do not re-download and parse every sibling manifest on each keystroke.
    key = Entry(_scope(route), primary.name, folder.name, "", "").key()
    seen = w._rev_parse(primary, SEEN + key)
    if seen and seen == w._rev_parse(primary, CACHE + key):
        entry = Entry.load(primary, seen)
        entry.validate(primary, route, cfg)
        if (entry.key() != key or entry.folder != folder.name or not entry.location(primary).samefile(folder)
                or not _matches(primary, folder, entry)):
            raise Blocked("已有的工作树登记与本机不符")
        return
    reconcile(primary, cfg, route, [folder], receive=False)


def _cached_layout(common: Path) -> bool:
    if (common / CACHE).is_dir() or (common / "reftable").exists():
        return True
    try:
        with (common / "packed-refs").open("rb") as refs:
            return any((" " + CACHE).encode() in line for line in refs)
    except FileNotFoundError:
        return False


def reconcile_batch(cfg: config.Config, inventory: wip_store.Inventory,
                    outcomes: list[w.ShadowRepoOutcome], fetched: set, *,
                    receive_only: bool = False) -> list[w.ShadowRepoOutcome]:
    from codesync import continuity, daemon, output

    groups: dict[Path, list[Path]] = {}
    primaries: dict[Path, Path] = {}
    failures = []
    for result in outcomes:
        p = result.repo
        if (not result.ok or result.conflict or not result.inspection
                or not checkpoint.managed(cfg, p)):
            continue
        try:
            common = w.common_dir(p)
            if (p / ".git").is_dir():
                primaries[common] = p
            else:
                groups.setdefault(common, []).append(p)
        except (OSError, ValueError):
            continue
    for common, repo in primaries.items():
        if daemon.should_abort_background_sync():
            break
        try:
            if common not in groups and not _cached_layout(common):
                continue
            route = inventory.resolve(git_ops.origin_url(repo) or "")
            if (common, route) not in fetched:
                continue
            with w.repo_guard(repo):
                siblings = [] if receive_only else groups.get(common, [])
                created = reconcile(repo, cfg, route, siblings, refreshed=True)
            for folder in created:
                result = w.sync_repo_shadow(folder, do_push=False, inventory=inventory,
                                            fetched=fetched, safe_resume=True)
                continuity.observed(result)
                if not result.ok or result.conflict:
                    failures.append(result)
                output.detail(f"{folder.name} 已建立附加工作树，" +
                              ("接续通过" if result.ok and not result.conflict else "需要复核"))
        except (Blocked, wip_store.Unavailable, OSError, ValueError) as exc:
            detail = str(exc) if isinstance(exc, (Blocked, wip_store.Unavailable)) else "工作树目录不可用"
            output.warn(f"{repo.name} 附加工作树未完全对齐：{detail}")
            error = w.ShadowRepoOutcome(repo, ok=False, detail=detail)
            continuity.observed(error)
            failures.append(error)
    return failures
