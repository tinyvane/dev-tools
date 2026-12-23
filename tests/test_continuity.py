"""Real Git tests for laptop hand-off during edits, network loss and recovery."""
from __future__ import annotations

import pytest

from codesync import shadow_wip as w, wip_store
from tests.test_shadow_wip import _as_machine, _git, _setup_two_machines


@pytest.mark.parametrize("during", ["file", "stage", "branch", "untracked", "lock", "ignored"])
def test_late_edits_are_never_overwritten_on_receipt(tmp_path, monkeypatch, during):
    bare, office, home, a, b = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("from office")
        (office / "new.py").write_text("from office")
        assert w.sync_repo_shadow(office).published_wip

    old = wip_store.Route.fetch
    lock = home / ".git" / "index.lock"

    def fetch(*args):
        old(*args)
        if during == "file":
            (home / "edited.py").write_text("from home")
        if during == "stage":
            (home / "edited.py").write_text("from home")
            _git(home, "add", "edited.py")
            (home / "edited.py").write_text("v0\n")
        if during == "branch":
            _git(home, "switch", "-c", "other")
        if during == "untracked":
            (home / "new.py").write_text("at home")
        if during == "lock":
            lock.write_text("editor")
        if during == "ignored":
            (home / ".git" / "info" / "exclude").write_text("new.py\n")
            (home / "new.py").write_text("private data")

    monkeypatch.setattr(wip_store.Route, "fetch", fetch)
    with _as_machine(monkeypatch, b, "home"):
        result = w.sync_repo_shadow(home, do_push=False)
        assert not result.ok and not result.hydrated
        assert not w.load_wip_state()["Entries"]
        assert (home / "edited.py").read_text() == ("from home" if during == "file" else "v0\n")
        assert _git(home, "show", ":edited.py") == ("from home" if during == "stage" else "v0\n")
        if during == "lock":
            assert lock.read_text() == "editor"
        if during == "untracked":
            assert (home / "new.py").read_text() == "at home"
        if during == "ignored":
            assert (home / "new.py").read_text() == "private data"


def test_reverting_to_an_old_published_version_is_an_edit(tmp_path, monkeypatch):
    bare, office, home, a, b = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("one")
        assert w.sync_repo_shadow(office).published_wip
    with _as_machine(monkeypatch, b, "home"):
        assert w.sync_repo_shadow(home).hydrated
        (home / "edited.py").write_text("two")
        assert w.sync_repo_shadow(home).published_wip
    with _as_machine(monkeypatch, a, "office"):
        assert w.sync_repo_shadow(office).hydrated
        (office / "edited.py").write_text("one")
        assert not w.is_repo_wip_synced(office)
    with _as_machine(monkeypatch, b, "home"):
        (home / "edited.py").write_text("three")
        assert w.sync_repo_shadow(home).published_wip
    with _as_machine(monkeypatch, a, "office"):
        assert w.sync_repo_shadow(office).conflict
        assert (office / "edited.py").read_text() == "one"


def test_failed_push_keeps_offline_snapshot_and_retries_idempotently(tmp_path, monkeypatch):
    from codesync import checkpoint as cp

    bare, office, home, a, b = _setup_two_machines(tmp_path)
    real = wip_store.Route.push

    def no_reply(*args, **kwargs):
        real(*args, **kwargs)
        raise wip_store.Unavailable("dropped ack")

    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("staged")
        _git(office, "add", "edited.py")
        (office / "edited.py").write_text("still editing")
        (office / "untracked.py").write_text("draft")
        staged = cp.capture(office)
        assert staged.snapshot and _git(office, "rev-parse", staged.pending_ref).strip() == staged.snapshot.oid
        monkeypatch.setattr(wip_store.Route, "push", no_reply)
        with pytest.raises(wip_store.Unavailable):
            cp.publish(staged, wip_store.Inventory())
        assert not w.load_wip_state()["Entries"]
        assert w.read_wip_commit(office, staged.pending_ref)
        again = cp.capture(office)
        assert again.snapshot == staged.snapshot
        assert cp.publish(again, wip_store.Inventory()) == ("saved", staged.snapshot.oid)
        assert not _git(office, "for-each-ref", staged.pending_ref)
        assert _git(bare, "rev-parse", "main") == _git(office, "rev-parse", "HEAD")
        monkeypatch.setattr(wip_store.Route, "push", real)
    with _as_machine(monkeypatch, b, "home"):
        out = w.sync_repo_shadow(home, safe_resume=True)
        assert out.hydrated and out.ok and out.draft == staged.snapshot.oid
        assert _git(home, "show", ":edited.py") == "staged"
        assert (home / "edited.py").read_text() == "still editing"
        assert (home / "untracked.py").read_text() == "draft"


def test_fast_path_does_not_publish_formal_branch_or_override_dual_edits(tmp_path, monkeypatch):
    from codesync import checkpoint as cp

    bare, office, home, a, b = _setup_two_machines(tmp_path)
    initial = _git(bare, "rev-parse", "main")
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("office")
        first = cp.capture(office)
        assert cp.publish(first, wip_store.Inventory())[0] == "saved"
    with _as_machine(monkeypatch, b, "home"):
        _git(home, "commit", "--allow-empty", "-m", "local-only")
        (home / "edited.py").write_text("home")
        second = cp.capture(home)
        assert cp.publish(second, wip_store.Inventory()) == ("conflict", "")
        assert not w.sync_repo_shadow(home, safe_resume=True).ok or (home / "edited.py").read_text() == "home"
        assert _git(bare, "rev-parse", "main") == initial
        assert _git(bare, "rev-parse", w.remote_wip_ref("main")).strip() == first.snapshot.oid
        assert _git(bare, "for-each-ref", "--format=%(objectname)", w.CONFLICT_WIP_PREFIX).strip() == second.snapshot.oid
        assert (home / "edited.py").read_text() == "home"


def test_scoped_resume_blocks_formal_divergence_and_busy_index(tmp_path, monkeypatch):
    bare, office, home, a, b = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("office")
        _git(office, "commit", "-am", "new-remote")
        _git(office, "push")
    with _as_machine(monkeypatch, b, "home"):
        (home / "edited.py").write_text("home")
        old = _git(home, "rev-parse", "HEAD")
        assert not w.sync_repo_shadow(home, safe_resume=True).ok
        assert _git(home, "rev-parse", "HEAD") == old
        assert not _git(home, "stash", "list")
        assert (home / "edited.py").read_text() == "home"
        (home / ".git" / "index.lock").touch()
        assert not w.sync_repo_shadow(home, safe_resume=True).ok


def test_scoped_resume_cli_is_receive_only_and_rejects_unmanaged_folder(tmp_path, monkeypatch, capsys):
    import json
    from codesync import cli, config, updater

    bare, office, home, a, b = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("confirmed private work")
        assert w.sync_repo_shadow(office).published_wip
    refs = _git(bare, "show-ref")
    with _as_machine(monkeypatch, b, "home"):
        monkeypatch.setattr(updater, "enforce_up_to_date", lambda cfg: True)
        monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: None)
        config.save(config.Config(code_roots=[str(home.parent)]))
        monkeypatch.chdir(home)
        capsys.readouterr()
        assert cli.main(["resume", "--json"]) == 0
        row = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert row["state"] == "saved" and row["received"] and row["dirty"]
        assert row["draft"] == _git(bare, "rev-parse", w.remote_wip_ref("main")).strip()
        assert (home / "edited.py").read_text() == "confirmed private work"
        assert cli.main(["resume", "--json"]) == 0
        (home / "edited.py").write_text("new local edit")
        assert cli.main(["resume", "--json"]) == 1
        assert (home / "edited.py").read_text() == "new local edit"
        assert refs == _git(bare, "show-ref")
        monkeypatch.chdir(office)
        assert cli.main(["resume", "--json"]) == 1
        assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {"state": "excluded"}


def test_remote_formal_commit_never_autostashes_unpublished_edits(tmp_path, monkeypatch):
    bare, office, home, a, b = _setup_two_machines(tmp_path)
    (office / "both.py").write_text("another file")
    _git(office, "commit", "-am", "remote")
    _git(office, "push")
    with _as_machine(monkeypatch, b, "home"):
        (home / "edited.py").write_text("staged")
        _git(home, "add", "edited.py")
        (home / "edited.py").write_text("local work")
        old = _git(home, "rev-parse", "HEAD")
        before = w.inspect_worktree(home)
        out = w.sync_repo_shadow(home)
        assert out.conflict
        assert _git(home, "rev-parse", "HEAD") == old
        assert w.inspect_worktree(home).fingerprint == before.fingerprint
        assert not _git(home, "stash", "list")
        assert _git(bare, "for-each-ref", w.CONFLICT_WIP_PREFIX)


def test_discard_retires_privately_and_does_not_resurrect_unchanged_draft(tmp_path, monkeypatch):
    bare, office, home, a, b = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("draft")
        published = w.sync_repo_shadow(office)
        assert published.published_wip
    with _as_machine(monkeypatch, b, "home"):
        assert w.sync_repo_shadow(home).hydrated
        _git(home, "checkout", "--", "edited.py")
        assert w.sync_repo_shadow(home).cleared_remote_wip
    with _as_machine(monkeypatch, a, "office"):
        assert not w.sync_repo_shadow(office, do_pull=False).published_wip
        out = w.sync_repo_shadow(office, safe_resume=True)
        assert out.ok and out.dissolved_stale_draft
        assert not _git(office, "status", "--porcelain")
        assert not _git(bare, "for-each-ref", w.REMOTE_WIP_PREFIX)
        assert published.draft in _git(bare, "for-each-ref", "refs/codesync/retired/")
        assert published.draft in _git(office, "for-each-ref", w.LOCAL_BACKUP_PREFIX)
        (office / "edited.py").write_text("fresh work")
        assert w.sync_repo_shadow(office).published_wip


def test_missing_private_ref_alone_is_never_permission_to_write_files(tmp_path, monkeypatch):
    bare, office, _, a, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("draft")
        out = w.sync_repo_shadow(office)
        ref = w.remote_wip_ref("main")
        _git(bare, "update-ref", "-d", ref, out.draft)
        again = w.sync_repo_shadow(office)
        assert not again.ok or again.conflict
        assert not _git(bare, "for-each-ref", ref)
        assert (office / "edited.py").read_text() == "draft"


def test_other_commit_does_not_retire_an_outstanding_draft(tmp_path, monkeypatch):
    bare, office, home, a, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("draft")
        out = w.sync_repo_shadow(office)
        _git(home, "commit", "--allow-empty", "-m", "external commit")
        _git(home, "push")
        old = w.inspect_worktree(office)
        result = w.sync_repo_shadow(office)
        assert not result.ok or result.conflict
        assert w.inspect_worktree(office).fingerprint == old.fingerprint
        assert _git(bare, "rev-parse", w.remote_wip_ref("main")).strip() == out.draft


def test_full_pass_recovers_a_lost_push_reply_without_a_second_conflict(tmp_path, monkeypatch):
    from codesync import checkpoint as cp
    bare, office, _, a, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("draft")
        item = cp.capture(office)
        remote = w.remote_wip_ref("main")
        _git(office, "push", "origin", item.snapshot.oid + ":" + remote)
        out = w.sync_repo_shadow(office)
        assert out.ok and not out.conflict and not out.published_wip
        assert out.draft == item.snapshot.oid
        assert w.is_repo_wip_synced(office)
        assert not _git(office, "for-each-ref", item.pending_ref)
        assert not _git(bare, "for-each-ref", w.CONFLICT_WIP_PREFIX)


def test_timed_incoming_receives_only_the_hinted_project_and_cannot_publish(tmp_path, monkeypatch):
    from codesync import config, continuity, daemon, updater

    bare, office, home, a, b = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        (office / "edited.py").write_text("arrived")
        assert w.sync_repo_shadow(office).published_wip
    refs = _git(bare, "show-ref")
    with _as_machine(monkeypatch, b, "home"):
        config.save(config.Config(
            code_roots=[str(home.parent)], daemon=config.DaemonConfig(continuous=True),
            auto_clone=config.AutoCloneConfig(owner="me", target=str(home.parent))))
        cfg = config.load()
        service = continuity.Service(daemon._WindowsSessionWatcher())
        service.running, service.cfg = True, cfg
        monkeypatch.setattr(continuity, "_service", service)
        monkeypatch.setattr(service, "incoming", lambda *args: [home])
        monkeypatch.setattr(updater, "enforce_up_to_date", lambda *args: True)
        monkeypatch.setattr(daemon, "probe_remote_inventory", lambda owner: {"p": ("now", False)})
        engine = daemon.DaemonEngine()
        engine.initialized = True
        engine.remote_cache = {"p": ("past", False)}
        engine._refresh_baselines(cfg)
        monkeypatch.setattr(engine, "_run_full_cycle", lambda *a, **kw: pytest.fail("must not sync all projects"))
        def tick(stamp):
            return engine._step_inner(cfg=cfg, mono=stamp, debounce_sec=180, remote_sec=300,
                                      wake_detected=False, force_full=False)
        assert tick(44) == 0
        assert (home / "edited.py").read_text() == "v0\n"
        assert tick(46) == 0
        assert (home / "edited.py").read_text() == "arrived"
        assert service.records[home]["state"] == "saved"
        assert engine.remote_cache["p"][0] == "now"
        assert refs == _git(bare, "show-ref")


def test_inspection_does_not_refresh_an_editors_real_index(tmp_path, monkeypatch):
    _, office, _, a, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        path = office / "both.py"
        path.write_text("staged\n")
        _git(office, "add", "both.py")
        path.write_text("unstaged and longer\n")
        # Force stale stat information on an otherwise unchanged path.
        unchanged = office / "edited.py"
        unchanged.touch()
        index = office / ".git" / "index"
        before = index.stat().st_mtime_ns, index.read_bytes()
        scan = w.inspect_worktree(office, report_issues=False)
        assert scan.ok and scan.index_tree_oid != scan.worktree_tree_oid
        assert (index.stat().st_mtime_ns, index.read_bytes()) == before
        assert not (index.parent / "index.lock").exists()


@pytest.mark.parametrize("tracked", [False, True])
def test_receiving_on_a_filesystem_without_execute_bits_keeps_private_modes(tmp_path, monkeypatch, tracked):
    import os

    bare, office, home, a, b = _setup_two_machines(tmp_path)
    name = "edited.py" if tracked else "portable helper.sh"
    _git(home, "config", "core.filemode", "false")
    with _as_machine(monkeypatch, a, "office"):
        # Construct a POSIX draft via a temporary Git index, even on Windows.
        import dataclasses

        (office / name).write_text("hello\n", encoding="utf-8")
        scan = w.inspect_worktree(office, report_issues=False)
        with monkeypatch.context() as env:
            env.setenv("GIT_INDEX_FILE", os.fspath(tmp_path / "private-index"))
            _git(office, "read-tree", scan.worktree_tree_oid)
            _git(office, "update-index", "--chmod=+x", "--", name)
            tree = _git(office, "write-tree").strip()
        snap = w.create_wip_commit(office, dataclasses.replace(scan, worktree_tree_oid=tree))
        assert snap
        ref = w.remote_wip_ref("main")
        _git(office, "push", "origin", snap.oid + ":" + ref)

    with _as_machine(monkeypatch, b, "home"):
        received = w.sync_repo_shadow(home, safe_resume=True)
        assert received.ok and received.hydrated, received.detail
        assert w.inspect_worktree(home).worktree_tree_oid == tree
        assert not w.sync_repo_shadow(home).published_wip
        assert _git(bare, "rev-parse", ref).strip() == snap.oid
        (home / name).write_text("next version\n", encoding="utf-8")
        assert w.sync_repo_shadow(home).published_wip
        assert _git(bare, "ls-tree", ref, "--", name).startswith("100755 ")
        assert _git(home, "diff", "--cached", "--name-only").strip() == ""
        (home / name).unlink()
        assert not _git(home, "ls-tree", w.inspect_worktree(home).worktree_tree_oid, "--", name)


def test_explicit_index_mode_change_wins_on_a_mode_blind_filesystem(tmp_path, monkeypatch):
    _, office, _, a, _ = _setup_two_machines(tmp_path)
    with _as_machine(monkeypatch, a, "office"):
        _git(office, "config", "core.filemode", "false")
        _git(office, "update-index", "--chmod=+x", "--", "edited.py")
        assert w.sync_repo_shadow(office).published_wip
        _git(office, "update-index", "--chmod=-x", "--", "edited.py")
        after = w.inspect_worktree(office)
        assert after.ok and after.is_clean
