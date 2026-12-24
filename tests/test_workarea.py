"""Two independent repositories and real linked worktrees, no network."""
import json
from pathlib import Path

import pytest

from codesync import (
    checkpoint, cli, config, file_events, linked, resume, shadow_wip as w,
    updater, wip_store, workarea, workspace,
)
from tests.test_linked import cfg
from tests.test_shadow_wip import _as_machine, _git, _setup_two_machines


def make(primary):
    created = workspace._create(cfg(primary), primary)
    assert created["state"] == "ready"
    folder = Path(created["directory"])
    assert folder.parent == primary.parent / workarea.AREA
    assert workarea.discover(cfg(primary)) == [folder]
    assert not (primary.parent / folder.name).exists()
    return folder


def test_private_workspace_two_clones_wip_then_commit(tmp_path, monkeypatch):
    bare, a, b, ca, cb = _setup_two_machines(tmp_path)
    initial = _git(bare, "for-each-ref", "refs/heads/")
    with _as_machine(monkeypatch, ca, "office"):
        folder = make(a)
        (folder / "both.py").write_text("staged\n")
        _git(folder, "add", "both.py")
        (folder / "both.py").write_text("more\n")
        (folder / "new.py").write_text("pending\n")
        state, draft = checkpoint.publish(checkpoint.capture(folder), wip_store.Inventory())
        assert state == "saved" and draft
        assert w.sync_repo_shadow(folder).ok
        assert not _git(a, "status", "--porcelain")
    with _as_machine(monkeypatch, cb, "home"):
        rows = w.parallel_shadow_sync([b], {b}, max_workers=2, link_config=cfg(b))
        assert all(r.ok for r in rows)
        dest, = workarea.discover(cfg(b))
        assert dest.name == folder.name and resume.locate(cfg(b), dest) == dest
        assert _git(dest, "show", ":both.py") == "staged\n"
        assert (dest / "both.py").read_text() == "more\n"
        assert (dest / "new.py").read_text() == "pending\n"
        assert not (b / "new.py").exists()
        assert _git(b, "branch", "--show-current").strip() == "main"
    with _as_machine(monkeypatch, ca, "office"):
        _git(folder, "add", "-A")
        _git(folder, "commit", "-m", "private change")
        assert w.sync_repo_shadow(folder).ok
        head = _git(folder, "rev-parse", "HEAD")
    with _as_machine(monkeypatch, cb, "home"):
        row = w.sync_repo_shadow(dest, do_push=False, safe_resume=True)
        assert row.ok, row.detail
        assert _git(dest, "rev-parse", "HEAD") == head
        assert not _git(dest, "status", "--porcelain")
        assert _git(bare, "for-each-ref", "refs/heads/") == initial
        assert _git(bare, "for-each-ref", "--format=%(objectname)", workarea.TIPS) == head


def test_workspace_cli_preflight(tmp_path, monkeypatch, capsys):
    _, a, _, ca, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, ca, "office"):
        monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: None)
        monkeypatch.setattr(updater, "enforce_up_to_date", lambda cfg: True)
        config.save(cfg(a))
        monkeypatch.chdir(a)
        capsys.readouterr()
        assert cli.main(["workspace", "create", "--json"]) == 0
        data = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert data["state"] == "ready" and data["project"] == a.name
        assert Path(data["directory"]).is_dir()
        assert not _git(a, "status", "--porcelain")
        assert workspace.create(config.load(), Path(data["directory"]))["state"] == "excluded"
        monkeypatch.setattr(updater, "enforce_up_to_date", lambda cfg: False)
        assert workspace.create(config.load(), a)["state"] == "unavailable"
        assert len(workarea.discover(cfg(a))) == 1


@pytest.mark.parametrize("why", ["occupied", "link", "dirty", "disabled", "changed", "switched", "lock"])
def test_create_refuses_unsafe_source_or_area(tmp_path, why):
    bare, a, _, _, _ = _setup_two_machines(tmp_path)
    options = cfg(a)
    occupied = a.parent / workarea.AREA
    if why == "occupied":
        occupied.mkdir()
        (occupied / "keep").write_text("preserve")
    if why == "link":
        try:
            occupied.symlink_to(tmp_path, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks unavailable")
    if why == "dirty":
        (a / "new.py").write_text("edit")
    if why == "disabled":
        options.daemon.linked_worktrees = False
    if why == "changed":
        _git(a, "commit", "--allow-empty", "-m", "not pushed")
    if why == "switched":
        _git(a, "switch", "-c", "other")
    if why == "lock":
        (a / ".git" / "index.lock").touch()
    if why in ("occupied", "link"):
        with pytest.raises(ValueError):
            workspace._create(options, a)
    else:
        assert workspace._create(options, a)["state"] != "ready"
    assert not workarea.discover(options)
    assert not _git(bare, "for-each-ref", "refs/codesync/")
    if why == "occupied":
        assert (occupied / "keep").read_text() == "preserve"
    if why == "dirty":
        assert (a / "new.py").read_text() == "edit"


def test_visibility_and_events_are_scoped(tmp_path):
    _, a, _, _, _ = _setup_two_machines(tmp_path)
    p = make(a)
    assert file_events.useful((workarea.AREA, p.name, "src", "thing.py"))
    assert not file_events.useful((workarea.AREA, p.name, ".git", "index.lock"))
    assert not file_events.useful((workarea.AREA, "unrelated", "thing.py"))
    assert not file_events.useful((".other", "src"))
    ordinary = p.parent / "unrelated"
    _git(a, "worktree", "add", "-b", "normal", str(ordinary))
    assert not checkpoint.managed(cfg(a), ordinary)
    assert workarea.discover(cfg(a)) == [p]
    _git(p, "switch", "-c", "different")
    assert not checkpoint.managed(cfg(a), p)
    assert not w.sync_repo_shadow(p).ok


def test_mismatched_registration_never_creates_paths(tmp_path):
    bare, a, b, _, _ = _setup_two_machines(tmp_path)
    route = wip_store.Route(str(bare))
    for folder, branch in [("named", "topic"), ("csw-" + "a"*32, "other")]:
        bad = linked.Entry(linked._scope(route), b.name, folder, branch,
                           _git(a, "rev-parse", "HEAD").strip(), "managed-v1")
        with pytest.raises(linked.Blocked):
            bad.validate(b, route, cfg(b))
    assert not (b.parent / workarea.AREA).exists()


@pytest.mark.parametrize("prefix", [linked.PREFIX, workarea.TIPS])
def test_missing_tip_or_registration_cannot_fall_back_to_formal_push(tmp_path, prefix):
    bare, a, b, _, _ = _setup_two_machines(tmp_path)
    folder = make(a)
    ref = _git(bare, "for-each-ref", "--format=%(refname)", prefix).strip()
    _git(bare, "update-ref", "-d", ref)
    (folder / "edited.py").write_text("keep")
    result = w.sync_repo_shadow(folder)
    assert not result.ok and not _git(bare, "for-each-ref", "refs/heads/codesync/")
    assert (folder / "edited.py").read_text() == "keep"
    if prefix == workarea.TIPS:
        with pytest.raises(wip_store.Unavailable):
            workspace._refresh(cfg(b), b)
        assert not (b.parent / workarea.AREA).exists()


def test_scoped_refresh_gets_unseen_work_but_never_changes_existing_files(tmp_path, monkeypatch):
    bare, a, b, ca, cb = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, ca, "laptop"):
        link = make(a)
        (link / "new.py").write_text("before closing the lid")
        state, draft = checkpoint.publish(checkpoint.capture(link), wip_store.Inventory())
        assert state == "saved"
    saved = _git(bare, "show-ref")
    with _as_machine(monkeypatch, cb, "desktop"):
        seen = workspace._refresh(cfg(b), b)
        assert seen["state"] == "ready" and seen["verified"][b.name]["state"] == "clean"
        assert list(seen["created"]) == [link.name]
        assert seen["created"][link.name]["draft"] == draft
        assert {item["draft"] for item in seen["hints"]} == {"", draft}
        dest, = workarea.discover(cfg(b))
        assert (dest / "new.py").read_text() == "before closing the lid"
        (dest / "new.py").write_text("desktop edit")
        (b / "both.py").write_text("other work")
        seen = workspace._refresh(cfg(b), b)
        assert seen["state"] == "ready" and not seen["created"] and not seen["verified"]
        assert (dest / "new.py").read_text() == "desktop edit"
        assert (b / "both.py").read_text() == "other work"
        assert saved == _git(bare, "show-ref")


def test_private_tip_divergence_keeps_both_commits_and_existing_draft(tmp_path, monkeypatch):
    bare, a, b, ca, cb = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, ca, "laptop"):
        first = make(a)
    with _as_machine(monkeypatch, cb, "desktop"):
        assert workspace._refresh(cfg(b), b)["state"] == "ready"
        second, = workarea.discover(cfg(b))
        _git(second, "commit", "--allow-empty", "-m", "B")
    with _as_machine(monkeypatch, ca, "laptop"):
        _git(first, "commit", "--allow-empty", "-m", "A")
        (first / "new.txt").write_text("draft")
        assert w.sync_repo_shadow(first).ok
        after = _git(bare, "show-ref")
    with _as_machine(monkeypatch, cb, "desktop"):
        (second / "new.txt").write_text("other draft")
        head = _git(second, "rev-parse", "HEAD")
        result = w.sync_repo_shadow(second)
        assert result.conflict or not result.ok
        assert _git(second, "rev-parse", "HEAD") == head
        assert (second / "new.txt").read_text() == "other draft"
        assert set(after.splitlines()) <= set(_git(bare, "show-ref").splitlines())
        assert not _git(bare, "for-each-ref", "refs/heads/codesync/")


def test_shared_layout_checks_worktree_chain_even_with_packed_refs(tmp_path, monkeypatch):
    bare, a, b, ca, cb = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, ca, "office"):
        link = make(a)
        _git(a, "pack-refs", "--all", "--prune")
        assert w.sync_repo_shadow(link, safe_resume=True).ok
        _git(a, "worktree", "remove", str(link))
        assert workspace._refresh(cfg(a), a)["state"] == "review"
        assert not link.exists()
    with _as_machine(monkeypatch, cb, "home"):
        alias = b.parent / link.name
        alias.mkdir()
        (alias / "keep").write_text("unrelated")
        with pytest.raises(linked.Blocked):
            workspace._refresh(cfg(b), b)
        assert (alias / "keep").read_text() == "unrelated"
        assert not workarea.discover(cfg(b))


def test_public_origin_and_separate_private_storage(tmp_path, monkeypatch):
    formal, a, b, ca, cb = _setup_two_machines(tmp_path)
    before = _git(formal, "show-ref")
    vault = tmp_path / "vault.git"
    _git(a, "init", "--bare", str(vault))
    route = wip_store.Route(str(vault), source_id=16)
    monkeypatch.setattr(wip_store.Inventory, "resolve", lambda self, url: route)
    monkeypatch.setattr(wip_store.Route, "matches_source",
                        lambda self, repo: _git(repo, "remote", "get-url", "origin").strip() == str(formal))
    with _as_machine(monkeypatch, ca, "office"):
        folder = make(a)
        (folder / "private.py").write_text("private working copy")
        _git(folder, "add", "private.py")
        _git(folder, "commit", "-m", "private checkpoint")
        (folder / "private.py").write_text("more local work")
        assert checkpoint.publish(checkpoint.capture(folder), wip_store.Inventory())[0] == "saved"
        assert w.sync_repo_shadow(folder).ok
        assert w.sync_repo_shadow(a).ok
    with _as_machine(monkeypatch, cb, "home"):
        result = workspace._refresh(cfg(b), b)
        assert result["state"] == "ready"
        child, = workarea.discover(cfg(b))
        assert (child / "private.py").read_text() == "more local work"
        assert _git(child, "show", "HEAD:private.py") == "private working copy"
        assert _git(b, "status", "--porcelain") == ""
    assert _git(formal, "show-ref") == before
    refs = _git(vault, "for-each-ref", "--format=%(refname)").splitlines()
    assert len(refs) == 3
    assert all(r.startswith("refs/codesync/private/16/") for r in refs)
    assert {r.split("/")[4] for r in refs} == {"linked-v1", "work-v1", "wip"}


def test_moved_private_branch_cannot_be_published(tmp_path):
    from codesync import git_ops
    formal, a, _, _, _ = _setup_two_machines(tmp_path)
    old = make(a)
    moved = a.parent / "moved"
    _git(a, "worktree", "move", str(old), str(moved))
    _git(moved, "commit", "--allow-empty", "-m", "private")
    branch = _git(moved, "branch", "--show-current").strip()
    assert workarea.private_branch(branch)
    assert not w.sync_repo_shadow(moved).ok
    assert not git_ops._run_one(moved, "push").ok
    with pytest.raises(linked.Blocked):
        linked.Entry(linked._scope(wip_store.Route(str(formal))), a.name, moved.name,
                     branch, _git(moved, "rev-parse", "HEAD").strip()).validate(
                         a, wip_store.Route(str(formal)), cfg(a))
    for ref in ("refs/heads/*:refs/heads/*", "refs/heads/" + branch + ":refs/heads/feature"):
        _git(a, "config", "remote.origin.push", ref)
        with pytest.raises(wip_store.Unavailable):
            wip_store.guard_formal_push(a)
    assert _git(formal, "for-each-ref", "--format=%(refname)", "refs/heads/").strip() == "refs/heads/main"


def separate_store(tmp_path, monkeypatch):
    formal, a, b, ca, cb = _setup_two_machines(tmp_path)
    vault = tmp_path / "private-session.git"
    _git(a, "init", "--bare", str(vault))
    route = wip_store.Route(str(vault), source_id=34)
    monkeypatch.setattr(wip_store.Inventory, "resolve", lambda self, url: route)
    monkeypatch.setattr(wip_store.Route, "matches_source",
                        lambda self, p: _git(p, "remote", "get-url", "origin").strip() == str(formal))
    return formal, a, b, ca, cb, vault, route


def ref_value(bare, prefix):
    return _git(bare, "for-each-ref", "--format=%(objectname)", prefix).strip()


def save_private(p, mode, state):
    if mode == "event":
        result, _ = checkpoint.publish(checkpoint.capture(p), wip_store.Inventory())
        assert result == state
    else:
        outcome = w.sync_repo_shadow(p, do_pull=mode == "full")
        assert outcome.ok and outcome.conflict == (state == "conflict"), outcome.detail


@pytest.mark.parametrize("mode", ["event", "full", "flush"])
@pytest.mark.parametrize("dirty", [False, True])
def test_private_divergence_backs_up_both_without_switching(tmp_path, monkeypatch, mode, dirty):
    formal, a, b, ca, cb, vault, route = separate_store(tmp_path, monkeypatch)
    untouched = _git(formal, "show-ref")
    with _as_machine(monkeypatch, ca, "laptop"):
        first = make(a)
    with _as_machine(monkeypatch, cb, "desktop"):
        assert workspace._refresh(cfg(b), b)["state"] == "ready"
        second, = workarea.discover(cfg(b))
        (second / "both.py").write_text("desktop\n")
        _git(second, "commit", "-am", "desktop")
        keep = _git(second, "rev-parse", "HEAD").strip()
    with _as_machine(monkeypatch, ca, "laptop"):
        (first / "both.py").write_text("laptop\n")
        _git(first, "commit", "-am", "laptop")
        save_private(first, "event", "clean")
        current = _git(first, "rev-parse", "HEAD").strip()
    with _as_machine(monkeypatch, cb, "desktop"):
        if dirty:
            (second / "both.py").write_text("staged\n")
            _git(second, "add", "both.py")
            (second / "both.py").write_text("edits\n")
        before = _git(vault, "show-ref")
        assert not w.sync_repo_shadow(second, safe_resume=True).hydrated
        assert _git(vault, "show-ref") == before
        save_private(second, mode, "conflict")
        assert _git(second, "rev-parse", "HEAD").strip() == keep
        assert ref_value(vault, route.ref(workarea.TIPS)) == current
        assert keep in _git(vault, "rev-list", "--all").splitlines()
        # Git for Windows must still be able to create <ref>.lock under
        # a long private store path. Keep the same budget as a layout key.
        namespace = w.CONFLICT_WIP_PREFIX if dirty else "refs/codesync/work-conflict/"
        prefix = route.ref(namespace)
        name, = _git(vault, "for-each-ref", "--format=%(refname)", prefix).splitlines()
        assert len(name.removeprefix(prefix)) <= 64
        if dirty:
            saved = w.read_wip_commit(vault, ref_value(vault, prefix))
            assert saved and saved.base_head == keep
            assert saved.branch == workarea.branch(second.name) and saved.machine
            assert _git(vault, "show", saved.index_tree + ":both.py").strip() == "staged"
            assert _git(vault, "show", saved.worktree_tree + ":both.py").strip() == "edits"
            assert (second / "both.py").read_text() == "edits\n"
        else:
            assert ref_value(vault, prefix) == keep
            save_private(second, mode, "conflict")
            assert ref_value(vault, prefix) == keep
        assert not ref_value(vault, route.ref(w.REMOTE_WIP_PREFIX))
        assert _git(formal, "show-ref") == untouched


@pytest.mark.parametrize("mode", ["event", "full", "flush"])
@pytest.mark.parametrize("partial", [False, True])
def test_private_commit_carries_remaining_work_in_one_push(tmp_path, monkeypatch, mode, partial):
    formal, a, b, ca, cb, vault, route = separate_store(tmp_path, monkeypatch)
    untouched = _git(formal, "show-ref")
    with _as_machine(monkeypatch, ca, "laptop"):
        p = make(a)
        (p / "staged.py").write_text("feature\n")
        if partial:
            (p / "both.py").write_text("staged\n")
            _git(p, "add", "both.py")
            (p / "both.py").write_text("pending\n")
            (p / "new.py").write_text("new\n")
        save_private(p, "event", "saved")
        previous = ref_value(vault, route.ref(w.REMOTE_WIP_PREFIX))
        _git(p, "commit", "-m", "feature", "--", "staged.py")
        new = _git(p, "rev-parse", "HEAD").strip()
        pushes = []
        orig = wip_store.proc.run

        def capture(args, **kwargs):
            if "push" in args:
                pushes.append(args)
            return orig(args, **kwargs)

        monkeypatch.setattr(wip_store.proc, "run", capture)
        save_private(p, mode, "saved" if partial else "clean")
        assert len(pushes) == 1 and "--atomic" in pushes[0]
        assert ref_value(vault, route.ref(workarea.TIPS)) == new
        active = ref_value(vault, route.ref(w.REMOTE_WIP_PREFIX))
        if partial:
            assert w.read_wip_commit(vault, active).base_head == new
            assert previous in _git(vault, "rev-list", active).splitlines()
        else:
            assert not active and ref_value(vault, route.retirement(previous)) == previous
    with _as_machine(monkeypatch, cb, "desktop"):
        assert workspace._refresh(cfg(b), b)["state"] == "ready"
        child, = workarea.discover(cfg(b))
        assert _git(child, "rev-parse", "HEAD").strip() == new
        if partial:
            assert _git(child, "show", ":both.py").strip() == "staged"
            assert (child / "both.py").read_text() == "pending\n"
            assert (child / "new.py").read_text() == "new\n"
        else:
            assert not _git(child, "status", "--porcelain")
        assert _git(formal, "show-ref") == untouched


@pytest.mark.parametrize("racing", ["tip", "draft"])
def test_private_changed_lease_rejects_entire_pair(tmp_path, monkeypatch, racing):
    formal, a, _, ca, _, vault, route = separate_store(tmp_path, monkeypatch)
    with _as_machine(monkeypatch, ca, "laptop"):
        original = _git(formal, "show-ref")
        p = make(a)
        (p / "edited.py").write_text("local\n")
        (p / "new.py").write_text("pending\n")
        save_private(p, "event", "saved")
        old = ref_value(vault, route.ref(w.REMOTE_WIP_PREFIX))
        head = ref_value(vault, route.ref(workarea.TIPS))
        _git(p, "commit", "-m", "commit", "--", "edited.py")
        branch = _git(p, "branch", "--show-current").strip()
        wip = route.ref(w.remote_wip_ref(branch))
        tip = _git(vault, "for-each-ref", "--format=%(refname)", route.ref(workarea.TIPS)).strip()
        write = wip_store.Route.push

        def race(self, *args, **kwargs):
            if racing == "tip":
                _git(vault, "update-ref", tip, old, head)
            else:
                _git(vault, "update-ref", "-d", wip, old)
            write(self, *args, **kwargs)

        monkeypatch.setattr(wip_store.Route, "push", race)
        with pytest.raises(wip_store.Unavailable):
            save_private(p, "event", "saved")
        assert ref_value(vault, tip) == (old if racing == "tip" else head)
        assert ref_value(vault, wip) == (old if racing == "tip" else "")
        assert _git(formal, "show-ref") == original
        assert _git(p, "rev-parse", checkpoint.pending_ref(branch)).strip()
        assert (p / "new.py").read_text() == "pending\n"


@pytest.mark.parametrize("local_edit", [False, True])
def test_resume_after_partial_commit_with_existing_draft(tmp_path, monkeypatch, local_edit):
    formal, a, b, ca, cb, vault, _ = separate_store(tmp_path, monkeypatch)
    initial = _git(formal, "show-ref")
    with _as_machine(monkeypatch, ca, "source"):
        src = make(a)
        (src / "edited.py").write_text("first\n")
        (src / "both.py").write_text("old index\n")
        _git(src, "add", "both.py")
        (src / "both.py").write_text("old text\n")
        save_private(src, "event", "saved")
    with _as_machine(monkeypatch, cb, "destination"):
        assert workspace._refresh(cfg(b), b)["state"] == "ready"
        dst, = workarea.discover(cfg(b))
        original = _git(dst, "rev-parse", "HEAD")
        assert _git(dst, "show", ":both.py").strip() == "old index"
        assert (dst / "both.py").read_text() == "old text\n"
        if local_edit:
            (dst / "both.py").write_text("independent\n")
    with _as_machine(monkeypatch, ca, "source"):
        _git(src, "commit", "-m", "first", "--", "edited.py")
        (src / "both.py").write_text("new index\n")
        _git(src, "add", "both.py")
        (src / "both.py").write_text("new text\n")
        (src / "extra.py").write_text("new file\n")
        save_private(src, "event", "saved")
        head = _git(src, "rev-parse", "HEAD")
    with _as_machine(monkeypatch, cb, "destination"):
        before = _git(vault, "show-ref")
        assert workspace._refresh(cfg(b), b)["state"] == "ready"
        assert _git(dst, "rev-parse", "HEAD") == original
        r = w.sync_repo_shadow(dst, safe_resume=True)
        if local_edit:
            assert r.conflict or not r.ok
            assert _git(dst, "rev-parse", "HEAD") == original
            assert _git(dst, "show", ":both.py").strip() == "old index"
            assert (dst / "both.py").read_text() == "independent\n"
            assert not (dst / "extra.py").exists()
        else:
            assert r.ok and r.hydrated and not r.conflict, r.detail
            assert _git(dst, "rev-parse", "HEAD") == head
            assert _git(dst, "show", ":both.py").strip() == "new index"
            assert (dst / "both.py").read_text() == "new text\n"
            assert (dst / "extra.py").read_text() == "new file\n"
        assert _git(vault, "show-ref") == before
        assert _git(formal, "show-ref") == initial


@pytest.mark.parametrize("mode", ["shadow", "ordinary"])
def test_matching_push_cannot_send_private_commits_via_primary(tmp_path, monkeypatch, mode):
    from codesync import git_ops
    formal, a, _, ca, _, vault, route = separate_store(tmp_path, monkeypatch)
    with _as_machine(monkeypatch, ca, "source"):
        p = make(a)
        branch = _git(p, "branch", "--show-current").strip()
        original = _git(a, "rev-parse", "HEAD").strip()
        # A name collision can appear after the private workspace was created.
        _git(formal, "update-ref", "refs/heads/" + branch, original)
        _git(p, "commit", "--allow-empty", "-m", "private")
        private = _git(p, "rev-parse", "HEAD").strip()
        save_private(p, "event", "clean")
        assert ref_value(vault, route.ref(workarea.TIPS)) == private
        _git(a, "config", "push.default", "matching")
        _git(a, "commit", "--allow-empty", "-m", "ordinary")
        if mode == "shadow":
            w.sync_repo_shadow(a)
        else:
            git_ops._run_one(a, "push")
        assert _git(formal, "rev-parse", "refs/heads/" + branch).strip() == original
        assert private not in _git(formal, "rev-list", "--all").splitlines()


@pytest.mark.parametrize("state", ["clean", "saved", "pending", "conflict"])
def test_scoped_receipt_recheck_after_idle_period(tmp_path, monkeypatch, state):
    from codesync import continuity
    _, a, _, ca, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, ca, "source"):
        p = make(a)
        if state != "clean":
            (p / "new.py").write_text("draft\n")
            save_private(p, "event", "saved")
        rows = {}
        for target in (a, p):
            seen = w.sync_repo_shadow(target, safe_resume=True)
            assert seen.ok and seen.inspection
            rows[target.name] = continuity.observation(
                state if target == p else "clean", seen.inspection, seen.draft, seen.project_key, seen.source_key,
            )
            rows[target.name]["at"] = "2001-01-01T00:00:00+00:00"
        continuity._write({"projects": rows})
        proof = workspace._refresh(cfg(a), a)
        assert proof["state"] == "ready" and a.name in proof["verified"]
        if state in ("clean", "saved"):
            assert proof["verified"][p.name]["state"] == state
        else:
            assert p.name not in proof["verified"]
        (p / "new.py").write_text("independent local work\n")
        assert p.name not in workspace._refresh(cfg(a), a)["verified"]
        assert (p / "new.py").read_text() == "independent local work\n"
        # Foreground proof cannot renew the daemon's old published receipt.
        assert json.loads(continuity._state_file().read_bytes())["projects"] == rows


def test_existing_empty_directory_does_not_hide_verified_draft(tmp_path, monkeypatch):
    _, a, b, ca, cb = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, ca, "source"):
        p = make(a)
    with _as_machine(monkeypatch, cb, "destination"):
        assert workspace._refresh(cfg(b), b)["state"] == "ready"
        child, = workarea.discover(cfg(b))
        (child / "local-empty").mkdir()
    with _as_machine(monkeypatch, ca, "source"):
        (p / "local.py").write_text("private\n")
        save_private(p, "event", "saved")
    with _as_machine(monkeypatch, cb, "destination"):
        result = w.sync_repo_shadow(child, safe_resume=True)
        assert result.hydrated and result.ok and w.is_repo_wip_synced(child)
        assert (child / "local-empty").is_dir()
        assert w.read_wip_commit(child, result.draft).fingerprint != result.inspection.fingerprint
        proof = workspace._refresh(cfg(b), b)
        assert proof["verified"][child.name]["draft"] == result.draft
        (child / "local.py").write_text("independent\n")
        assert child.name not in workspace._refresh(cfg(b), b)["verified"]


@pytest.mark.parametrize("after", ["unchanged", "commit", "edit", "source", "error"])
def test_workspace_foreground_lock_retries_without_forging_receipts(tmp_path, monkeypatch, after):
    """A file notification can race the foreground workspace command on Windows."""
    from contextlib import nullcontext

    from codesync import continuity, daemon

    _, a, _, ca, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, ca, "source"):
        service = continuity.Service(daemon._WindowsSessionWatcher())
        service.cfg = cfg(a)
        service.running = True
        monkeypatch.setattr(config, "load", lambda: service.cfg)
        monkeypatch.setattr(daemon, "log_daemon", lambda *args: None)
        monkeypatch.setattr(updater, "enforce_up_to_date", lambda _: True)
        service.observed(w.sync_repo_shadow(a, safe_resume=True))
        assert service.records[a]["state"] == "clean"
        service.records[a]["at"] = "2001-01-01T00:00:00+00:00"
        original = service.records[a].copy()
        service.mark(a)

        # Drive the real queue and worker exactly once without sleeping.
        finish = service.queue.finish

        def finish_one(*args, **kwargs):
            finish(*args, **kwargs)
            service.stop_event.set()

        monkeypatch.setattr(service.queue, "finish", finish_one)

        def attempt(owned):
            service.stop_event.clear()
            service.queue.expedite()
            monkeypatch.setattr(daemon._background, "enter", lambda timeout: nullcontext(owned))
            service._worker()
            service._persist()
            return json.loads(continuity._state_file().read_bytes())["projects"][a.name]

        for _ in range(2):
            row = attempt(False)
            assert row["state"] == "retry" and "identity" not in row and "head" not in row
        if after == "unchanged":
            assert attempt(True) == original
            assert not service.queue.waiting
        elif after == "error":
            def failed(*args):
                raise checkpoint.Deferred("cannot inspect")

            monkeypatch.setattr(checkpoint, "capture", failed)
            assert attempt(True)["state"] == "retry"
            assert service.records[a]["state"] == "retry"
        elif after == "edit":
            (a / "edited.py").write_text("unsaved work")
            fresh = attempt(True)
            assert fresh["state"] == "saved" and fresh["draft"] and fresh["tree"] != original["tree"]
            assert (a / "edited.py").read_text() == "unsaved work"
        else:
            if after == "commit":
                _git(a, "commit", "--allow-empty", "-m", "independent head")
            else:
                _git(a, "remote", "set-url", "origin", str(tmp_path / "different.git"))
            assert attempt(True)["state"] == "observed"
