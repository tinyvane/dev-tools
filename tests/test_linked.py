from pathlib import Path

import pytest

from codesync import config, linked, shadow_wip as w, wip_store
from tests.test_shadow_wip import _git, _setup_two_machines, _as_machine


def cfg(repo: Path):
    return config.Config(code_roots=[str(repo.parent)], daemon=config.DaemonConfig(
        continuous=True, linked_worktrees=True))


def source(tmp_path):
    bare, a, b, ca, cb = _setup_two_machines(tmp_path)
    link = a.parent / "proj-topic"
    _git(a, "worktree", "add", "-b", "topic/a", str(link))
    route = wip_store.Route(str(bare))
    assert linked.reconcile(a, cfg(a), route, [link]) == []
    return bare, a, b, ca, cb, link, route


def test_new_worktree_with_private_draft_and_no_formal_branch(tmp_path, monkeypatch):
    from codesync import checkpoint as cp

    bare, a, b, ca, cb, link, route = source(tmp_path)
    assert not _git(bare, "for-each-ref", "refs/heads/topic/")
    assert len(_git(bare, "for-each-ref", linked.PREFIX).splitlines()) == 1
    with _as_machine(monkeypatch, ca, "office"):
        (link / "edited.py").write_text("pending")
        (link / "new.py").write_text("unsaved on main")
        assert cp.publish(cp.capture(link), wip_store.Inventory())[0] == "saved"
    with _as_machine(monkeypatch, cb, "home"):
        dest = b.parent / link.name
        assert linked.reconcile(b, cfg(b), route, []) == [dest]
        assert _git(dest, "branch", "--show-current").strip() == "topic/a"
        assert w.sync_repo_shadow(dest, do_push=False).hydrated
        assert (dest / "edited.py").read_text() == "pending"
        assert not (b / "new.py").exists()
        assert linked.reconcile(b, cfg(b), route, [dest]) == []
        assert not _git(bare, "for-each-ref", "refs/heads/topic/")
        assert not _git(a, "status", "--porcelain")
        assert not _git(b, "status", "--porcelain")


def test_private_layout_is_additive_and_not_recreated_after_local_removal(tmp_path):
    bare, a, b, ca, cb, link, route = source(tmp_path)
    _git(link, "push", "-u", "origin", "topic/a")
    _git(b, "fetch", "origin")
    dest, = linked.reconcile(b, cfg(b), route, [])
    assert _git(dest, "rev-parse", "--abbrev-ref", "@{upstream}").strip() == "origin/topic/a"
    _git(b, "worktree", "remove", str(dest))
    assert linked.reconcile(b, cfg(b), route, []) == []
    assert not dest.exists()


def test_layout_refuses_existing_folder_same_name_branch_and_symlink(tmp_path):
    bare, a, b, ca, cb, link, route = source(tmp_path)
    dest = b.parent / link.name
    dest.mkdir()
    marker = dest / "private"
    marker.write_text("preserve")
    with pytest.raises(linked.Blocked):
        linked.reconcile(b, cfg(b), route, [])
    assert marker.read_text() == "preserve"
    dest.rename(b.parent / "keep")
    _git(b, "branch", "topic/a")
    with pytest.raises(linked.Blocked):
        linked.reconcile(b, cfg(b), route, [])
    assert not dest.exists()
    try:
        dest.symlink_to(b.parent / "keep", target_is_directory=True)
    except OSError:
        return
    with pytest.raises(linked.Blocked):
        linked.reconcile(b, cfg(b), route, [])
    assert marker.read_text() == "preserve"


@pytest.mark.parametrize("folder", ["../../other", "/absolute", r"a\b", "q:a", ".git",
                                    ".codesync-trash", "NUL.js", "test.", "test ", "a\nb",
                                    "codesync-journal", "codesync-private-wip"])
def test_unsafe_sibling_names(folder):
    assert not linked.safe_name(folder)


def test_invalid_identity_unsafe_branch_and_disabled_config(tmp_path):
    bare, a, b, ca, cb, link, route = source(tmp_path)
    params = (linked._scope(route), a.name, "valid", "branch", "a" * 40)
    for i, bad in [(0, "another-project"), (1, "unknown"), (2, "dev-tools"),
                   (3, "../../test"), (3, "--force"), (4, "main")]:
        new = list(params)
        new[i] = bad
        with pytest.raises(linked.Blocked):
            linked.Entry(*new).validate(a, route, cfg(a))
    options = cfg(b)
    options.daemon.linked_worktrees = False
    assert linked.reconcile(b, options, route, []) == []
    assert not (b.parent / link.name).exists()


def test_full_daemon_pass_installs_draft_and_fetches_shared_refs_only_once(tmp_path, monkeypatch):
    bare, a, b, ca, cb = _setup_two_machines(tmp_path)
    link = a.parent / "proj-feature"
    _git(a, "worktree", "add", "-b", "topic/feature", str(link))
    (link / "new.py").write_text("continue")
    old = wip_store.Route.fetch
    calls = []

    def counted(self, repo, *refs):
        calls.append((repo, refs))
        return old(self, repo, *refs)

    monkeypatch.setattr(wip_store.Route, "fetch", counted)
    with _as_machine(monkeypatch, ca, "office"):
        rows = w.parallel_shadow_sync([a, link], {a, link}, max_workers=2, link_config=cfg(a))
        assert all(r.ok for r in rows)
        assert len(calls) == 1
        assert _git(bare, "for-each-ref", linked.PREFIX)
    with _as_machine(monkeypatch, cb, "home"):
        rows = w.parallel_shadow_sync([b], {b}, max_workers=2, link_config=cfg(b))
        assert all(r.ok for r in rows)
        assert len(calls) == 2
        received = b.parent / link.name
        assert (received / "new.py").read_text() == "continue"
        assert not (b / "new.py").exists()
        assert not _git(b, "status", "--porcelain")


def test_private_layout_never_publishes_to_public_source(tmp_path, monkeypatch):
    bare, a, b, ca, cb = _setup_two_machines(tmp_path)
    vault = tmp_path / "vault.git"
    _git(tmp_path, "init", "--bare", str(vault))
    link = a.parent / "proj-other"
    _git(a, "worktree", "add", "-b", "topic", str(link))
    formal = _git(bare, "show-ref")
    route = wip_store.Route(str(vault), source_id=16)
    monkeypatch.setattr(wip_store.Route, "matches_source", lambda self, repo: repo == a)
    linked.reconcile(a, cfg(a), route, [link])
    assert _git(bare, "show-ref") == formal
    assert _git(vault, "for-each-ref", route.ref(linked.PREFIX))


def test_duplicate_origin_advice_ignores_valid_links_but_not_clones(tmp_path):
    from codesync import git_ops
    _, a, b, _, _, link, _ = source(tmp_path)
    assert not git_ops.find_duplicate_origins([link, a])
    assert list(git_ops.find_duplicate_origins([link, a, b]).values())[0] == [a, b]
    _git(a, "pack-refs", "--all")
    assert linked._cached_layout(a / ".git")
    assert not linked._cached_layout(b / ".git")


def test_branch_in_use_in_primary_waits_but_does_not_block_sibling(tmp_path):
    from codesync import followups

    bare, a, b, ca, cb, link, route = source(tmp_path)
    more = a.parent / "proj-other"
    _git(a, "worktree", "add", "-b", "test/other", str(more))
    linked.reconcile(a, cfg(a), route, [more, link])
    _git(b, "switch", "-c", "topic/a")
    (b / "work").write_text("keep")
    dest = b.parent / link.name
    followups.clear()
    try:
        assert linked.reconcile(b, cfg(b), route, []) == [b.parent / more.name]
        assert [item.kind for item in followups.drain()] == ["linked-primary"]
        assert _git(b, "branch", "--show-current").strip() == "topic/a"
        assert not dest.exists() and (b / "work").read_text() == "keep"
        assert len(_git(b, "for-each-ref", linked.SEEN).splitlines()) == 1
        _git(b, "switch", "main")
        _git(b, "worktree", "add", str(dest), "topic/a")
        assert linked.reconcile(b, cfg(b), route, [dest, b.parent / more.name]) == []
        assert len(_git(b, "for-each-ref", linked.SEEN).splitlines()) == 2
        assert not followups.drain() and (b / "work").read_text() == "keep"
    finally:
        followups.clear()


def test_concurrent_registration_adopts_verified_remote_object(tmp_path, monkeypatch):
    bare, a, b, _, _ = _setup_two_machines(tmp_path)
    first, second = a.parent / "proj-other", b.parent / "proj-other"
    for p, folder in [(a, first), (b, second)]:
        _git(p, "worktree", "add", "-b", "topic", str(folder))
    (second / "untracked").write_text("keep")
    route = wip_store.Route(str(bare))
    original = wip_store.Route.create_refs
    attempted = []

    def publish(self, repo, entries):
        if repo == b:
            attempted.extend(entries.values())
            with monkeypatch.context() as dates:
                dates.setenv("GIT_AUTHOR_DATE", "2001-01-02T00:00:00Z")
                dates.setenv("GIT_COMMITTER_DATE", "2001-01-02T00:00:00Z")
                linked.reconcile(a, cfg(a), route, [first])
        return original(self, repo, entries)

    monkeypatch.setattr(wip_store.Route, "create_refs", publish)
    assert linked.reconcile(b, cfg(b), route, [second]) == []
    assert len(attempted) == 1
    remote = linked._refs(bare, linked.PREFIX)
    assert len(remote) == 1 and attempted[0] not in remote.values()
    assert linked._refs(b, linked.CACHE) == linked._refs(b, linked.SEEN) == remote
    assert (second / "untracked").read_text() == "keep"


@pytest.mark.parametrize("scenario", [
    "reply-lost", "missing", "partial", "different", "read-error", "unverified",
    "changed-prior", "bad-link", "changed-origin",
])
def test_no_replay_and_no_partial_acknowledgement(tmp_path, monkeypatch, scenario):
    bare, a, b, _, _ = _setup_two_machines(tmp_path)
    route = wip_store.Route(str(bare))
    folders = [a.parent / ("proj-" + name) for name in ("original", "new", "third")]
    for i, folder in enumerate(folders):
        _git(a, "worktree", "add", "-b", "feature/" + str(i), str(folder))
    linked.reconcile(a, cfg(a), route, folders[:1])
    prior = linked._refs(a, linked.SEEN)
    assert len(prior) == 1
    (folders[1] / "local").write_text("intact")
    original = wip_store.Route.create_refs
    pushed = []
    reads = []
    fetch = wip_store.Route.fetch
    matches = linked._matches

    def publish(self, repo, entries):
        pushed.append(1)
        if scenario == "unverified":
            raise wip_store.Unavailable("identity unknown")
        batch = dict(entries)
        if scenario == "partial":
            batch.pop(next(iter(batch)))
        if scenario == "different":
            key, oid = next(iter(batch.items()))
            old = linked.Entry.load(repo, oid)
            batch[key] = linked.Entry(old.project, old.primary, old.folder, "other", old.anchor).store(repo)
        if scenario != "missing":
            original(self, repo, batch)
        if scenario == "changed-prior":
            _git(bare, "update-ref", linked.PREFIX + next(iter(prior)), next(iter(batch.values())))
        raise wip_store.RegistrationUnconfirmed("unknown result")

    def refresh(self, repo, *refs):
        if pushed:
            reads.append(1)
            if scenario == "read-error":
                raise wip_store.Unavailable("read failed")
        return fetch(self, repo, *refs)

    monkeypatch.setattr(wip_store.Route, "fetch", refresh)
    monkeypatch.setattr(wip_store.Route, "create_refs", publish)
    if scenario == "bad-link":
        monkeypatch.setattr(linked, "_matches", lambda *args: not pushed and matches(*args))
    if scenario == "changed-origin":
        monkeypatch.setattr(wip_store.Route, "matches_source", lambda self, repo: not pushed)
    if scenario == "reply-lost":
        assert linked.reconcile(a, cfg(a), route, folders) == []
        assert len(linked._refs(a, linked.SEEN)) == 3
        assert linked._refs(a, linked.SEEN) == linked._refs(bare, linked.PREFIX)
    else:
        with pytest.raises((linked.Blocked, wip_store.Unavailable)):
            linked.reconcile(a, cfg(a), route, folders)
        assert linked._refs(a, linked.SEEN) == prior
    assert len(pushed) == 1
    assert len(reads) == (0 if scenario in {"unverified", "changed-origin"} else 1)
    assert (folders[1] / "local").read_text() == "intact"
    assert not _git(a, "status", "--porcelain")
