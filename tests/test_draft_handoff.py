"""A laptop may sleep after Git push, before the private draft is archived."""
from __future__ import annotations

import pytest

from codesync import checkpoint as cp, config, shadow_wip as w, sync, wip_store
from tests.test_config_preflight import _patch_config_path
from tests.test_shadow_wip import _as_machine, _git, _setup_two_machines
from tests.test_sync import _stub_sync_pipeline


def _pushed(tmp_path, monkeypatch, state="unstaged"):
    bare, source, target, a, b = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "source"):
        if state == "partial":
            (source / "edited.py").write_text("different in the index")
            _git(source, "add", "edited.py")
        (source / "edited.py").write_text("included")
        (source / "created.py").write_text("from source")
        (source / "remove_me.txt").unlink()
        if state == "staged":
            _git(source, "add", "-A")
        status, oid = cp.publish(cp.capture(source), wip_store.Inventory())
        assert status == "saved"
    if state != "unseen":
        with _as_machine(monkeypatch, b, "target"):
            assert w.sync_repo_shadow(target, safe_resume=True).hydrated
    with _as_machine(monkeypatch, a, "source"):
        _git(source, "add", "-A")
        if state == "extra":
            (source / "created.py").write_text("different")
            _git(source, "add", "created.py")
        _git(source, "commit", "-m", "published")
        _git(source, "push")
        head = _git(source, "rev-parse", "HEAD").strip()
        assert _git(bare, "rev-parse", w.remote_wip_ref("main")).strip() == oid
    return bare, source, target, a, b, oid, head


@pytest.mark.parametrize("state", ["unstaged", "staged"])
def test_committed_draft_can_resume_before_source_retires_it(tmp_path, monkeypatch, state):
    bare, source, target, a, b, oid, head = _pushed(tmp_path, monkeypatch, state)
    ref = w.remote_wip_ref("main")
    with _as_machine(monkeypatch, b, "target"):
        for _ in range(2):
            result = w.sync_repo_shadow(target, safe_resume=True)
            assert result.ok and not result.conflict and not result.cleared_remote_wip
            assert result.inspection.is_clean and result.inspection.head_oid == head
            assert not _git(target, "status", "--porcelain")
            assert _git(bare, "rev-parse", ref).strip() == oid
            assert not _git(bare, "for-each-ref", "refs/codesync/retired/")
            assert (target / "created.py").read_text() == "from source"
            assert not (target / "remove_me.txt").exists()
        assert oid in _git(target, "for-each-ref", w.LOCAL_BACKUP_PREFIX)
        (target / "edited.py").write_text("next")
        status, child = cp.publish(cp.capture(target), wip_store.Inventory())
        assert status == "saved" and child != oid
        _git(bare, "merge-base", "--is-ancestor", oid, child)
        assert _git(bare, "rev-parse", "main").strip() == head
    with _as_machine(monkeypatch, a, "source"):
        result = w.sync_repo_shadow(source, safe_resume=True)
        assert result.ok and result.hydrated and result.draft == child
        assert (source / "edited.py").read_text() == "next"


def test_regular_sync_can_archive_an_exact_published_draft(tmp_path, monkeypatch):
    bare, _, target, _, b, oid, head = _pushed(tmp_path, monkeypatch)
    with _as_machine(monkeypatch, b, "target"):
        out = w.sync_repo_shadow(target)
        assert out.ok and out.cleared_remote_wip and out.dissolved_stale_draft
        assert not _git(bare, "for-each-ref", w.REMOTE_WIP_PREFIX)
        assert _git(bare, "rev-parse", "refs/codesync/retired/" + oid).strip() == oid
        assert _git(target, "rev-parse", "HEAD").strip() == head
        assert not _git(target, "status", "--porcelain")


@pytest.mark.parametrize("state", ["partial", "extra", "unseen", "edited", "stage", "ignored", "busy"])
def test_receiving_a_commit_never_discards_independent_work(tmp_path, monkeypatch, state):
    bare, _, target, _, b, oid, _ = _pushed(tmp_path, monkeypatch, state)
    with _as_machine(monkeypatch, b, "target"):
        if state in ("edited", "stage"):
            (target / "edited.py").write_text("next task")
            if state == "stage":
                _git(target, "add", "edited.py")
                (target / "edited.py").write_text("included")
        if state == "ignored":
            (target / ".git/info/exclude").write_text("created.py\n")
        if state == "busy":
            (target / ".git/index.lock").write_text("active")
        files = {p.name: p.read_bytes() for p in target.iterdir() if p.is_file()}
        before = _git(target, "ls-files", "--stage")
        head = _git(target, "rev-parse", "HEAD")
        result = w.sync_repo_shadow(target, safe_resume=True)
        assert result.conflict or not result.ok
        assert _git(target, "rev-parse", "HEAD") == head
        assert before == _git(target, "ls-files", "--stage")
        assert files == {p.name: p.read_bytes() for p in target.iterdir() if p.is_file()}
        assert _git(bare, "rev-parse", w.remote_wip_ref("main")).strip() == oid
        assert not _git(bare, "for-each-ref", "refs/codesync/retired/")


def test_manual_commit_project_can_explicitly_exchange_private_drafts(monkeypatch, tmp_path):
    f = _patch_config_path(monkeypatch, tmp_path)
    f.parent.mkdir(parents=True)
    f.write_text('[commit]\nskip = ["proj", "manual"]\nprivate_drafts = ["proj"]\n')
    cfg = config.load()
    assert cfg.commit.skip == ["proj", "manual"] and cfg.commit.shadow_skip == {"manual"}
    config.save(cfg)
    assert config.load().commit == cfg.commit
    bare, old, new, a, b = _setup_two_machines(tmp_path)
    original = _git(bare, "rev-parse", "main")
    with _as_machine(monkeypatch, a, "old"):
        cfg.code_roots = [str(old.parent)]
        (old / "todo.md").write_text("unfinished")
        assert cp.managed(cfg, old)
        assert cp.publish(cp.capture(old), wip_store.Inventory())[0] == "saved"
    with _as_machine(monkeypatch, b, "new"):
        cfg.code_roots = [str(new.parent)]
        out = w.parallel_shadow_sync([new], {new}, max_workers=1, skip_names=cfg.commit.shadow_skip)
        assert out[0].hydrated and (new / "todo.md").read_text() == "unfinished"
        assert _git(bare, "rev-parse", "main") == original
        cfg.commit.mode = "commit"
        assert not cp.managed(cfg, new) and cfg.commit.skip == ["proj", "manual"]


@pytest.mark.parametrize("raw", ['"dev-tools"', '[1]', '["other"]', '[""]', '["dev-tools", "dev-tools"]'])
def test_invalid_private_draft_exception_does_not_expand_scope(monkeypatch, tmp_path, raw):
    f = _patch_config_path(monkeypatch, tmp_path)
    f.parent.mkdir(parents=True)
    f.write_text('[commit]\nprivate_drafts = ' + raw + "\n")
    with pytest.raises(ValueError, match="private_drafts"):
        config.load()


def test_force_commit_still_obeys_full_exclusion_list(monkeypatch, tmp_path):
    cfg = config.Config(commit=config.CommitConfig(skip=["repo", "other"], private_drafts=["repo"]),
                        submodules=config.SubmodulesConfig(recurse=False))
    seen = []
    go = _stub_sync_pipeline(monkeypatch, tmp_path, cfg, [])
    monkeypatch.setattr(go, "auto_commit_dirty", lambda repos, names, **kw: seen.append(("commit", names)) or [])
    monkeypatch.setattr(w, "parallel_shadow_sync",
                        lambda repos, pushable, **kw: seen.append(("draft", kw["skip_names"])) or [])
    assert sync.run_sync(no_publish=True) == 0
    assert sync.run_sync(no_publish=True, force_commit=True) == 0
    assert seen == [("draft", {"other"}), ("commit", {"repo", "other"})]


@pytest.mark.parametrize("race", ["tracking", "draft", "origin", "new_file"])
def test_recheck_before_fast_forward(tmp_path, monkeypatch, race):
    bare, _, target, _, b, oid, _ = _pushed(tmp_path, monkeypatch)
    old = w.published_exactly

    def advance(repo, draft, tip):
        assert old(repo, draft, tip)
        if race == "tracking":
            _git(repo, "update-ref", "refs/remotes/origin/main", draft.base_head)
        elif race == "draft":
            _git(repo, "update-ref", "-d", w.local_remote_wip_ref("main"), draft.oid)
        elif race == "origin":
            _git(repo, "remote", "set-url", "origin", str(tmp_path / "other.git"))
        else:
            (repo / "latest.py").write_text("local")
        return True

    with _as_machine(monkeypatch, b, "target"):
        monkeypatch.setattr(w, "published_exactly", advance)
        head = _git(target, "rev-parse", "HEAD")
        before = _git(target, "ls-files", "--stage")
        assert not w.sync_repo_shadow(target, safe_resume=True).ok
        assert _git(target, "rev-parse", "HEAD") == head
        assert before == _git(target, "ls-files", "--stage")
        assert (target / "created.py").read_text() == "from source"
        if race == "new_file":
            assert (target / "latest.py").read_text() == "local"
        assert _git(bare, "rev-parse", w.remote_wip_ref("main")).strip() == oid


@pytest.mark.parametrize("case", ["not-pushed", "new-head", "lookup-failed", "origin-changed"])
def test_draft_does_not_supersede_a_stale_remote_base(tmp_path, monkeypatch, case):
    from codesync import proc
    bare, source, _, a, _, oid, head = _pushed(tmp_path, monkeypatch)
    snap = w.read_wip_commit(source, oid)
    if case == "not-pushed":
        _git(bare, "update-ref", "refs/heads/main", snap.base_head, head)
    if case == "new-head":
        _git(source, "commit", "--allow-empty", "-m", "newer")
        _git(source, "push")
    original = proc.run

    def run(cmd, *args, **kwargs):
        if "ls-remote" in cmd and "refs/heads/main" in cmd:
            if case == "lookup-failed":
                return original(["git", "rev-parse", "--verify", "refs/invalid"], *args, **kwargs)
            if case == "origin-changed":
                _git(source, "remote", "set-url", "origin", str(tmp_path / "other.git"))
        return original(cmd, *args, **kwargs)

    with _as_machine(monkeypatch, a, "source"):
        (source / "edited.py").write_text("more changes")
        item = cp.capture(source)
        monkeypatch.setattr(proc, "run", run)
        if case in ("lookup-failed", "origin-changed"):
            with pytest.raises(cp.Deferred):
                cp.publish(item, wip_store.Inventory())
        else:
            assert cp.publish(item, wip_store.Inventory())[0] == "conflict"
        assert _git(bare, "rev-parse", w.remote_wip_ref("main")).strip() == oid
        assert (source / "edited.py").read_text() == "more changes"
        assert _git(source, "rev-parse", item.pending_ref).strip() == item.snapshot.oid


def test_commit_exclusions_follow_a_linked_worktree(tmp_path, monkeypatch):
    from codesync import git_ops
    _, source, _, a, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "source"):
        link = source.parent / "proj-dev"
        _git(source, "worktree", "add", "-b", "dev", str(link))
        (link / "notes.md").write_text("private")
        rev = _git(link, "rev-parse", "HEAD")
        assert git_ops.auto_commit_dirty([link], {"proj"}) == []
        assert git_ops.auto_commit_dirty([link], {"PROJ"}) == []
        assert _git(link, "rev-parse", "HEAD") == rev
        assert not _git(link, "diff", "--cached", "--name-only")
        cfg = config.Config(code_roots=[str(source.parent)], commit=config.CommitConfig(skip=["proj"]))
        assert not cp.managed(cfg, link)
        cfg.commit.private_drafts = ["proj"]
        assert cp.managed(cfg, link) and cfg.commit.skip == ["proj"]


def test_cli_distinguishes_published_commit_from_draft(tmp_path, monkeypatch):
    from codesync import resume, updater
    bare, _, target, _, b, oid, head = _pushed(tmp_path, monkeypatch)
    with _as_machine(monkeypatch, b, "target"):
        cfg = config.Config(code_roots=[str(target.parent)])
        monkeypatch.setattr(config, "load", lambda: cfg)
        monkeypatch.setattr(updater, "enforce_up_to_date", lambda *a: True)
        result = resume.receive(cfg, target)
        assert result["state"] == "clean" and not result["received"] and result["advanced"]
        assert result["head"] == head and _git(bare, "rev-parse", w.remote_wip_ref("main")).strip() == oid
        assert not resume.receive(cfg, target)["advanced"]
