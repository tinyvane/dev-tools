"""Resolve a private home for drafts independently of the formal Git remote."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import unquote, urlsplit
import uuid

from codesync import proc, workarea

VAULT = "codesync-private-wip"
_GH = re.compile(
    r"(?P<protocol>https://github[.]com/|git@github[.]com:|ssh://git@github[.]com(?::22)?/"
    r"|ssh://git@ssh[.]github[.]com:443/)"
    r"(?P<owner>[a-z0-9-]+)/(?P<repo>[a-z0-9_.-]+?)(?:[.]git)?/?",
    re.ASCII | re.IGNORECASE,
)
_QUERY = """query($endCursor:String) {
  viewer {
    login
    repositories(first:100,after:$endCursor,ownerAffiliations:[OWNER],isArchived:false) {
      pageInfo {hasNextPage endCursor}
      nodes {databaseId nameWithOwner visibility isPrivate isFork isArchived isDisabled}
    }
  }
}"""
_FILTER = (
    ".data.viewer as $v | $v.repositories.nodes[] | "
    "[$v.login,.databaseId,.nameWithOwner,.visibility,.isPrivate,.isFork,.isArchived,.isDisabled] | @tsv"
)


class Unavailable(Exception):
    """Do not fall back to origin when visibility or identity is uncertain."""


class RegistrationUnconfirmed(Unavailable):
    """A private manifest push was attempted but the acknowledgement is uncertain."""


@dataclass(frozen=True)
class Project:
    number: int
    full_name: str
    private: bool
    fork: bool


def _inventory() -> dict[str, Project]:
    res = proc.run(
        ["gh", "api", "--hostname", "github.com", "graphql", "--paginate",
         "-f", f"query={_QUERY}", "--jq", _FILTER],
        timeout=proc.T_NET,
    )
    if res.returncode != 0 or not (res.stdout or "").strip():
        raise Unavailable("无法核实 GitHub 仓库可见性，已保留本机草稿")
    items: dict[str, Project] = {}
    ids: set[int] = set()
    viewer = ""
    for row in res.stdout.splitlines():
        fields = row.split("\t")
        if len(fields) != 8:
            raise Unavailable("GitHub 仓库清单不完整，暂停草稿同步")
        login, raw_id, name, visibility, private, fork, archived, disabled = fields
        viewer = viewer or login
        key = name.casefold()
        if (
            not login or login != viewer or not key.startswith(login.casefold() + "/")
            or not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", name)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", raw_id)
            or key in items or int(raw_id) in ids
            or (visibility, private) not in {("PRIVATE", "true"), ("PUBLIC", "false")}
            or any(flag not in {"true", "false"} for flag in (fork, archived, disabled))
        ):
            raise Unavailable("GitHub 仓库身份或可见性不确定，暂停草稿同步")
        ids.add(int(raw_id))
        if archived == disabled == "false":
            items[key] = Project(int(raw_id), name, private == "true", fork == "true")
    return items


def _name(url: str) -> str:
    match = _GH.fullmatch(url)
    if not match or match["repo"] in {".", ".."}:
        raise Unavailable("无法核实此远端的私有性，已保留本机草稿")
    return f'{match["owner"]}/{match["repo"]}'.casefold()


def _local(url: str) -> bool:
    # Local bare repositories are used for offline synchronization. Do not
    # interpret an unsupported network URL or remote helper as a local path.
    if url.startswith("file:///"):
        parts = urlsplit(url)
        if parts.netloc or parts.query or parts.fragment:
            return False
        url = unquote(parts.path)
    return not url.startswith(("//", "\\\\")) and Path(url).is_absolute() and Path(url).is_dir()


def guard_formal_push(repo: Path) -> None:
    """Ordinary git push must not mirror local draft/backup refs to origin."""
    res = proc.run(
        ["git", "-C", str(repo), "config", "--get-regexp", r"^(remote\..*\.(mirror|push)|push\.default)$"],
        timeout=proc.T_QUICK,
    )
    if res.returncode == 1 and not res.stdout and not res.stderr:
        return
    if res.returncode or not res.stdout:
        raise Unavailable("无法核实正式推送范围")
    for line in res.stdout.splitlines():
        key, _, value = line.partition(" ")
        if key == "push.default":
            if value.casefold() == "matching":
                # A name collision may have appeared on origin since the
                # workspace was created. Matching pushes other checked-out
                # branches as well as the current one.
                refs = proc.run(["git", "-C", str(repo), "for-each-ref", "--count=1",
                                 "--format=%(refname)", "refs/heads/codesync/work-*"],
                                timeout=proc.T_QUICK)
                if refs.returncode or refs.stdout.strip() or refs.stderr.strip():
                    raise Unavailable("同名分支批量推送可能包含后台工作树，已暂停推送")
            continue
        if key.endswith(".mirror") and value.casefold() in {"no", "false", "off", "0"}:
            continue
        source = value.removeprefix("+").split(":", 1)[0]
        if key.endswith(".push") and (source == "HEAD" or (
            source.startswith("refs/heads/") and not any(s in source for s in ("*", "^", "~", "@{", ".."))
            and not workarea.private_branch(source.removeprefix("refs/heads/"))
        )):
            continue
        raise Unavailable("镜像或自定义推送范围可能包含本地草稿，已暂停推送")


def _verify_private(project: Project) -> None:
    """Check the actual destination again immediately before EVERY mutation."""
    res = proc.run(
        ["gh", "api", "--hostname", "github.com", f"repos/{project.full_name}"],
        timeout=proc.T_NET,
    )
    try:
        data = json.loads(res.stdout or "") if res.returncode == 0 else None
    except ValueError:
        data = None
    if not (
        isinstance(data, dict) and type(data.get("id")) is int
        and data["id"] == project.number and data.get("full_name") == project.full_name
        and data.get("private") is True and data.get("visibility") == "private"
        and data.get("fork") is project.fork and data.get("archived") is False
        and data.get("disabled") is False and isinstance(data.get("permissions"), dict)
        and data["permissions"].get("push") is True
    ):
        raise Unavailable("无法确认草稿目标仍为同一私有仓库，未上传或删除草稿")


@dataclass(frozen=True)
class Route:
    url: str
    target: Project | None = None
    source_id: int | None = None
    source_name: str = ""

    @property
    def project_key(self) -> str:
        """Bind receipts to immutable source identity without exposing a URL."""
        number = self.source_id or (self.target.number if self.target else None)
        value = f"github:{number}" if number else f"local:{self.url}"
        return hashlib.sha256(value.encode()).hexdigest()

    def matches_source(self, repo: Path) -> bool:
        result = proc.run(["git", "-C", str(repo), "remote", "get-url", "origin"], timeout=proc.T_QUICK)
        if result.returncode:
            return False
        origin = result.stdout.strip()
        if not self.target:
            return _local(origin) and origin == self.url
        owner = self.source_name if self.separate else self.target.full_name
        return bool(owner) and _name(origin) == owner.casefold()

    def create_refs(self, repo: Path, entries: dict[str, str]) -> None:
        """Atomic, create-only private layout publication with empty leases."""
        git, name = self._remote(repo, write=True)
        if not entries or any(not re.fullmatch(r"refs/codesync/(?:linked|work)-v1/[a-f0-9]{64}", ref)
                              or not re.fullmatch("[a-f0-9]{40}", oid)
                              or ref.replace("/work-v1/", "/linked-v1/") not in entries
                              for ref, oid in entries.items()):
            raise Unavailable("工作树登记范围无效")
        res = proc.run(
            [*git, "push", "--atomic", "--quiet", "--no-follow-tags", "--recurse-submodules=no",
             *(f"--force-with-lease={self.ref(ref)}:" for ref in entries), name,
             *(f"{oid}:{self.ref(ref)}" for ref, oid in entries.items())],
            timeout=proc.T_NET_LONG,
        )
        if res.returncode:
            raise RegistrationUnconfirmed("私有工作树登记未确认，需要重新比对")

    @property
    def separate(self) -> bool:
        return self.source_id is not None

    def ref(self, ref: str) -> str:
        if not self.separate:
            return ref
        return f"refs/codesync/private/{self.source_id}/" + ref.removeprefix("refs/codesync/")

    def _remote(self, repo: Path, *, write: bool) -> tuple[list[str], str]:
        # A per-command remote ignores origin.pushurl, custom origin fetch
        # refspecs and mirror settings. Check the effective URL *after* Git
        # applies insteadOf / pushInsteadOf, including SSH-over-443.
        name = "codesync-wip-" + uuid.uuid4().hex
        git = ["git", "-C", str(repo), "-c", "http.followRedirects=false",
               "-c", f"remote.{name}.url={self.url}"]
        # Git 2.43 rejects command-scoped remotes in remote get-url.
        # remote -v includes their effective fetch and push addresses.
        check = proc.run([*git, "remote", "-v"], timeout=proc.T_QUICK,
                         env={**os.environ, "LC_ALL": "C"})
        suffix = " (push)" if write else " (fetch)"
        urls = [
            line.removeprefix(name + "\t").removesuffix(suffix)
            for line in (check.stdout or "").splitlines()
            if line.startswith(name + "\t") and line.endswith(suffix)
        ]
        if check.returncode or len(urls) != 1:
            raise Unavailable("无法核实草稿传输地址")
        if self.target:
            if _name(urls[0]) != self.target.full_name.casefold():
                raise Unavailable("Git 地址重写改变了草稿目标，已停止")
            if write:
                _verify_private(self.target)
        elif urls[0] != self.url or not _local(self.url):
            raise Unavailable("本地草稿目标被重定向，已停止")
        return git, name

    def fetch(self, repo: Path, *refspecs: str) -> None:
        git, name = self._remote(repo, write=False)
        for attempt in range(2):
            res = proc.run(
                [*git, "fetch", "--quiet", "--prune", "--no-tags", "--no-recurse-submodules",
                 "--no-write-fetch-head", name, *refspecs],
                timeout=proc.T_NET_LONG,
            )
            if not res.returncode:
                return
            # Only reads are retryable. Never replay a push with an uncertain
            # outcome. A missing permission or bad URL needs intervention.
            error = (res.stderr or "").casefold()
            if attempt or any(t in error for t in (
                "authentication failed", "permission denied", "repository not found",
                "host key verification failed", "could not read username", "403", "401",
            )):
                break
            time.sleep(0.5)
        raise Unavailable("私有草稿拉取失败，保留本地内容，不会回退到公开仓库")

    def retirement(self, oid: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{40}", oid):
            raise Unavailable("已归档的私有草稿标识无效")
        return self.ref("refs/codesync/retired/" + oid)

    def retired(self, repo: Path, oid: str) -> bool:
        """Absence alone is never authorization to remove another copy."""
        marker = self.retirement(oid)
        git, name = self._remote(repo, write=False)
        result = proc.run([*git, "ls-remote", "--refs", name, marker], timeout=proc.T_NET)
        if result.returncode:
            raise Unavailable("无法核实旧草稿的私有归档，保留本机内容")
        return result.stdout.strip() == oid + "\t" + marker

    def push(self, repo: Path, ref: str, oid: str, *, expected: str,
             advance: tuple[str, str, str] | None = None) -> None:
        """Move a draft and its private workspace tip in the same Git transaction."""
        remote_ref = self.ref(ref)
        git, name = self._remote(repo, write=True)
        leases = [f"--force-with-lease={remote_ref}:{expected}"]
        changes = [f"{oid}:{remote_ref}"]
        if advance is not None:
            key, old, head = advance
            if (not ref.startswith("refs/codesync/wip/") or old == head
                    or not re.fullmatch("[0-9a-f]{64}", key)
                    or not all(re.fullmatch("[0-9a-f]{40}", value) for value in (old, head))):
                raise Unavailable("后台工作树提交范围无法核实")
            tip = self.ref(workarea.TIPS + key)
            leases.append(f"--force-with-lease={tip}:{old}")
            changes.append(f"{head}:{tip}")
        if not oid and ref.startswith("refs/codesync/wip/"):
            # Move a known draft into a recoverable private archive in the
            # *same* transaction. Never accept a partial archive or deletion.
            archive = self.retirement(expected)
            leases.append(f"--force-with-lease={archive}:")
            changes.append(f"{expected}:{archive}")
        if len(changes) > 1:
            leases.append("--atomic")
        res = proc.run(
            [*git, "push", "--quiet", "--no-follow-tags", "--recurse-submodules=no",
             *leases, name, *changes], timeout=proc.T_NET_LONG,
        )
        if res.returncode:
            raise Unavailable("私有草稿写入失败或远端已变化，未覆盖本地工作，请重试同步")


def source_key(origin: str) -> str:
    return hashlib.sha256(origin.encode()).hexdigest()


class Inventory:
    """One authenticated inventory per sync, shared by its worker threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded: dict[str, Project] | None = None
        self._failure: str | None = None

    def resolve(self, origin: str) -> Route:
        if _local(origin):
            return Route(origin)
        key = _name(origin)
        with self._lock:
            if self._failure:
                raise Unavailable(self._failure)
            if self._loaded is None:
                try:
                    self._loaded = _inventory()
                except Unavailable as exc:
                    self._failure = str(exc)
                    raise
            projects = self._loaded
        project = projects.get(key)
        if not project or key.split("/")[1] == VAULT:
            raise Unavailable("未确认仓库归属或这是内部草稿库，未同步草稿")
        if project.private:
            return Route(origin, project)
        store = projects.get(key.split("/")[0] + "/" + VAULT)
        if not store or not store.private or store.fork:
            raise Unavailable(f"公开项目需要账号下独立的私有仓库 {VAULT}，草稿保留在本机")
        protocol = "https://github.com/" if origin.lower().startswith("https:") else "git@github.com:"
        return Route(protocol + store.full_name + ".git", store, project.number, project.full_name)
