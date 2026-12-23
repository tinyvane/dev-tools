"""End-to-end Git integration tests for Shadow WIP (`src/codesync/shadow_wip.py`)."""
from __future__ import annotations

from contextlib import contextmanager
import subprocess
from pathlib import Path

import pytest

from codesync import followups, paths, shadow_wip, status as status_mod


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return res.stdout


def _setup_two_machines(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    """Create a bare origin + two cloned machines (`office`, `home`) at C0."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)

    office = tmp_path / "office" / "proj"
    office.parent.mkdir(parents=True)
    subprocess.run(["git", "clone", str(bare), str(office)], check=True, capture_output=True)
    for key, val in (("user.email", "u@test.local"), ("user.name", "tester")):
        _git(office, "config", key, val)

    (office / "staged.py").write_text("v0\n", encoding="utf-8")
    (office / "edited.py").write_text("v0\n", encoding="utf-8")
    (office / "both.py").write_text("v0\n", encoding="utf-8")
    (office / "remove_me.txt").write_text("bye\n", encoding="utf-8")
    _git(office, "add", "-A")
    _git(office, "commit", "-m", "C0 initial")
    _git(office, "push", "-u", "origin", "main")

    home = tmp_path / "home" / "proj"
    home.parent.mkdir(parents=True)
    subprocess.run(["git", "clone", str(bare), str(home)], check=True, capture_output=True)
    for key, val in (("user.email", "u@test.local"), ("user.name", "tester")):
        _git(home, "config", key, val)

    office_cfg = tmp_path / "cfg_office" / "config.toml"
    home_cfg = tmp_path / "cfg_home" / "config.toml"
    return bare, office, home, office_cfg, home_cfg


@contextmanager
def _as_machine(monkeypatch, cfg_file: Path, hostname: str):
    cfg_dir = cfg_file.parent
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "config_dir", lambda: cfg_dir)
    monkeypatch.setattr(shadow_wip.socket, "gethostname", lambda: hostname)
    yield


@pytest.fixture(autouse=True)
def _reset_followups():
    followups.clear()
    yield
    followups.clear()


def test_shadow_wip_preserves_staged_unstaged_untracked_and_empty_dirs_without_commit(
    tmp_path: Path, monkeypatch,
):
    _bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)
    c0 = _git(office, "rev-parse", "HEAD").strip()

    # Office PC: craft every git status shape + an empty subdir
    (office / "staged.py").write_text("staged-v1\n", encoding="utf-8")
    _git(office, "add", "staged.py")

    (office / "edited.py").write_text("unstaged-v1\n", encoding="utf-8")

    (office / "both.py").write_text("both-staged\n", encoding="utf-8")
    _git(office, "add", "both.py")
    (office / "both.py").write_text("both-worktree\n", encoding="utf-8")

    _git(office, "rm", "-q", "remove_me.txt")
    (office / "notes.md").write_text("draft notes\n", encoding="utf-8")
    (office / "docs" / "empty-sub").mkdir(parents=True)

    office_porcelain = _git(office, "status", "--porcelain=v1", "-uall")

    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        out1 = shadow_wip.sync_repo_shadow(office, do_pull=True, do_push=True)
        assert out1.ok and out1.published_wip
        assert _git(office, "rev-parse", "HEAD").strip() == c0
        assert shadow_wip.is_repo_wip_synced(office)
        st = status_mod.compute_status(office)
        assert st.dirty is True
        row = status_mod._render_row(st, wip_synced=True)
        assert "wip-synced" in row

    # Home Mac mini: syncs and receives exact working tree, index, and empty subdir
    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        out2 = shadow_wip.sync_repo_shadow(home, do_pull=True, do_push=True)
        assert out2.ok and out2.hydrated and not out2.published_wip
        assert _git(home, "rev-parse", "HEAD").strip() == c0
        assert _git(home, "status", "--porcelain=v1", "-uall") == office_porcelain
        assert (home / "both.py").read_text(encoding="utf-8") == "both-worktree\n"
        assert (home / "docs" / "empty-sub").is_dir()
        assert not (home / "remove_me.txt").exists()
        assert shadow_wip.is_repo_wip_synced(home)


def test_tuesday_morning_continued_draft_and_formal_commit_dissolve_cleanly(
    tmp_path: Path, monkeypatch,
):
    bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)
    c0 = _git(office, "rev-parse", "HEAD").strip()

    # Step 1: Office PC leaves draft E1
    (office / "edited.py").write_text("draft-E1\n", encoding="utf-8")
    (office / "temp_draft.txt").write_text("temporary\n", encoding="utf-8")
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        assert shadow_wip.sync_repo_shadow(office).published_wip

    # Step 2: Home Mac hydrates E1, refines to E2 (deletes temp_draft.txt, edits edited.py)
    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        assert shadow_wip.sync_repo_shadow(home).hydrated
        (home / "edited.py").write_text("draft-E2\n", encoding="utf-8")
        (home / "temp_draft.txt").unlink()
        assert shadow_wip.sync_repo_shadow(home).published_wip

    # Step 3: Office PC (still holding E1) syncs -> seamlessly advances to E2, no conflict!
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        out_e2 = shadow_wip.sync_repo_shadow(office)
        assert out_e2.ok and not out_e2.conflict and out_e2.hydrated
        assert (office / "edited.py").read_text(encoding="utf-8") == "draft-E2\n"
        assert not (office / "temp_draft.txt").exists()
        assert _git(office, "rev-parse", "HEAD").strip() == c0

    # Step 4: Home Mac finishes feature and makes a real formal commit C1!
    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        _git(home, "add", "-A")
        _git(home, "commit", "-m", "feat: complete feature cleanly")
        c1 = _git(home, "rev-parse", "HEAD").strip()
        assert c1 != c0
        out_c1 = shadow_wip.sync_repo_shadow(home)
        assert out_c1.ok and out_c1.cleared_remote_wip
        # Remote WIP ref must be gone on bare origin
        refs = _git(bare, "for-each-ref", "refs/codesync/wip/").strip()
        assert refs == ""

    # Step 5: Office PC (still dirty with E2 at C0) syncs -> dissolves E2, fast-forwards to C1!
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        out_ff = shadow_wip.sync_repo_shadow(office)
        assert out_ff.ok and not out_ff.conflict and out_ff.dissolved_stale_draft
        assert _git(office, "rev-parse", "HEAD").strip() == c1
        assert _git(office, "status", "--porcelain").strip() == ""
        assert (office / "edited.py").read_text(encoding="utf-8") == "draft-E2\n"
        # Local safety backup ref was preserved
        backups = _git(office, "for-each-ref", "refs/codesync/local-backup/").strip()
        assert backups != ""


def test_deliberate_discard_deletes_remote_wip_instead_of_resurrecting(
    tmp_path: Path, monkeypatch,
):
    bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)

    (office / "edited.py").write_text("bad experiment\n", encoding="utf-8")
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        assert shadow_wip.sync_repo_shadow(office).published_wip

    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        assert shadow_wip.sync_repo_shadow(home).hydrated
        # User intentionally discards the experiment on Home Mac
        _git(home, "checkout", "--", "edited.py")
        out = shadow_wip.sync_repo_shadow(home)
        assert out.ok and out.cleared_remote_wip
        assert _git(bare, "for-each-ref", "refs/codesync/wip/").strip() == ""


def test_dual_offline_edits_preserve_both_without_overwriting(
    tmp_path: Path, monkeypatch,
):
    bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)

    (office / "edited.py").write_text("office-offline\n", encoding="utf-8")
    (home / "edited.py").write_text("home-offline\n", encoding="utf-8")

    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        assert shadow_wip.sync_repo_shadow(office).published_wip

    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        out = shadow_wip.sync_repo_shadow(home)
        assert out.ok and out.conflict
        # Home's file was NEVER overwritten
        assert (home / "edited.py").read_text(encoding="utf-8") == "home-offline\n"
        # Conflict ref pushed safely to origin
        conflict_refs = _git(bare, "for-each-ref", "refs/codesync/wip-conflict/").strip()
        assert "home-mac" in conflict_refs
        items = followups.drain()
        assert any(f.kind == "wip-conflict" for f in items)


def test_default_excludes_without_gitignore_and_oversize_and_skip_wip(
    tmp_path: Path, monkeypatch,
):
    _bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)

    # Commit a tracked `.env.production` to verify tracked files still sync even without .gitignore!
    (office / ".env.production").write_text("API=v1\n", encoding="utf-8")
    _git(office, "add", ".env.production")
    _git(office, "commit", "-m", "track env.production")
    _git(office, "push", "origin", "main")
    _git(home, "pull", "--ff-only")

    assert not (office / ".gitignore").exists()
    # Untracked secret & artifact vs safe template & tracked edit & oversize file
    (office / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (office / ".env.example").write_text("SECRET=placeholder\n", encoding="utf-8")
    (office / ".env.production").write_text("API=v2-draft\n", encoding="utf-8")
    (office / "node_modules" / "pkg").mkdir(parents=True)
    (office / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1\n", encoding="utf-8")
    (office / "huge.bin").write_bytes(b"x" * 2048)

    monkeypatch.setattr(shadow_wip, "SHADOW_MAX_BLOB_BYTES", 1024)

    # First verify skip_wip=True leaves WIP untouched
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        skipped_out = shadow_wip.sync_repo_shadow(office, skip_wip=True)
        assert skipped_out.ok and not skipped_out.published_wip

        # Now run real Shadow WIP capture
        pub_out = shadow_wip.sync_repo_shadow(office)
        assert pub_out.ok and pub_out.published_wip and pub_out.oversized_count == 1
        assert not (office / ".gitignore").exists()
        items = followups.drain()
        assert any(f.kind == "oversized-wip" for f in items)

    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        hyd_out = shadow_wip.sync_repo_shadow(home)
        assert hyd_out.ok and hyd_out.hydrated
        assert (home / ".env.example").read_text(encoding="utf-8") == "SECRET=placeholder\n"
        assert (home / ".env.production").read_text(encoding="utf-8") == "API=v2-draft\n"
        assert not (home / ".env").exists()
        assert not (home / "node_modules").exists()
        assert not (home / "huge.bin").exists()


def test_find_empty_subdirs_prunes_wholly_ignored_trees(tmp_path, monkeypatch):
    import os as _os
    import subprocess as _sp
    from codesync import shadow_wip as sw

    repo = tmp_path / "proj"
    (repo / "src" / "emptyA").mkdir(parents=True)
    (repo / "src" / "a.txt").write_text("x\n", encoding="utf-8")
    (repo / ".runtime" / "lib" / "emptyB").mkdir(parents=True)
    (repo / ".runtime" / "lib" / "f.py").write_text("x\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".runtime/\n", encoding="utf-8")
    _sp.run(["git", "init", "-q", str(repo)], check=True)

    walked: list[str] = []
    real_walk = _os.walk

    def spy_walk(top, *a, **kw):
        for dirpath, dirnames, filenames in real_walk(top, *a, **kw):
            walked.append(Path(dirpath).relative_to(repo).as_posix())
            yield dirpath, dirnames, filenames

    monkeypatch.setattr(sw.os, "walk", spy_walk)
    result = sw._find_empty_subdirs(repo, None)

    assert "src/emptyA" in result
    assert not any(r.startswith(".runtime") for r in result)
    assert not any(w.startswith(".runtime") for w in walked)


def test_empty_dir_only_worktree_is_clean_and_never_published(tmp_path: Path, monkeypatch):
    bare, office, _home, office_cfg, _home_cfg = _setup_two_machines(tmp_path)

    (office / "assets" / "images").mkdir(parents=True)
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        insp = shadow_wip.inspect_worktree(office, report_issues=False)
        assert insp.empty_dirs == ("assets/images",)
        assert insp.is_clean
        out = shadow_wip.sync_repo_shadow(office)
        assert out.ok and not out.published_wip and not out.conflict
    assert _git(bare, "for-each-ref", "refs/codesync/").strip() == ""
    assert (office / "assets" / "images").is_dir()


def test_local_empty_dir_does_not_block_remote_draft_or_raise_conflict(
    tmp_path: Path, monkeypatch,
):
    """Regression: a stray empty dir used to be an 'unsynced local edit' -> wip-conflict."""
    bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)

    (office / "edited.py").write_text("office-draft\n", encoding="utf-8")
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        assert shadow_wip.sync_repo_shadow(office).published_wip

    (home / "theme" / "assets" / "images").mkdir(parents=True)
    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        out = shadow_wip.sync_repo_shadow(home)
        assert out.ok and out.hydrated and not out.conflict
        assert (home / "edited.py").read_text(encoding="utf-8") == "office-draft\n"
        assert (home / "theme" / "assets" / "images").is_dir()
    assert _git(bare, "for-each-ref", "refs/codesync/wip-conflict/").strip() == ""


def test_legacy_empty_dir_only_remote_snapshot_is_retired_not_hydrated(
    tmp_path: Path, monkeypatch,
):
    bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)

    # Forge what <= v2.40.6 published for an empty-dir-only worktree.
    (office / "pyEverything3-temp").mkdir()
    with _as_machine(monkeypatch, office_cfg, "office-pc"):
        insp = shadow_wip.inspect_worktree(office, report_issues=False)
        snap = shadow_wip.create_wip_commit(office, insp)
        assert snap is not None
        _git(office, "push", "-q", "origin", f"+{snap.oid}:{shadow_wip.remote_wip_ref('main')}")
    assert _git(bare, "for-each-ref", "refs/codesync/wip/").strip() != ""

    with _as_machine(monkeypatch, home_cfg, "home-mac"):
        out = shadow_wip.sync_repo_shadow(home)
        assert out.ok and not out.hydrated and not out.conflict and out.cleared_remote_wip
        assert not (home / "pyEverything3-temp").exists()
    assert _git(bare, "for-each-ref", "refs/codesync/wip/").strip() == ""


@pytest.mark.parametrize("flush", [False, True])
def test_public_draft_uses_only_separate_store(tmp_path, monkeypatch, flush):
    from codesync import wip_store

    bare, office, home, office_cfg, home_cfg = _setup_two_machines(tmp_path)
    vault = tmp_path / "private.git"
    _git(bare, "init", "--bare", str(vault))
    route = wip_store.Route(str(vault), source_id=82)
    monkeypatch.setattr(wip_store.Inventory, "resolve", lambda self, url: route)
    ref = route.ref(shadow_wip.remote_wip_ref("main"))
    original = _git(bare, "show-ref")
    (office / "edited.py").write_text("secret draft\n")
    with _as_machine(monkeypatch, office_cfg, "office"):
        assert shadow_wip.sync_repo_shadow(office, do_pull=not flush).published_wip
    oid = _git(vault, "rev-parse", ref).strip()
    assert _git(vault, "show", oid + ":edited.py").strip() == "secret draft"
    with _as_machine(monkeypatch, home_cfg, "home"):
        assert shadow_wip.sync_repo_shadow(home).hydrated
        (home / "edited.py").write_text("updated draft\n")
        assert shadow_wip.sync_repo_shadow(home).published_wip
    newer = _git(vault, "rev-parse", ref).strip()
    with _as_machine(monkeypatch, office_cfg, "office"):
        assert not shadow_wip.sync_repo_shadow(office, do_pull=False).published_wip
        assert _git(vault, "rev-parse", ref).strip() == newer
        (office / "edited.py").write_text("offline\n")
        out = shadow_wip.sync_repo_shadow(office, do_pull=not flush)
        assert out.ok and out.conflict
        assert _git(vault, "for-each-ref", "refs/codesync/private/82/wip-conflict")
    with pytest.raises(wip_store.Unavailable):
        route.push(office, shadow_wip.remote_wip_ref("main"), "", expected=oid)
    assert _git(vault, "rev-parse", ref).strip() == newer
    with _as_machine(monkeypatch, home_cfg, "home"):
        _git(home, "checkout", "--", "edited.py")
        assert shadow_wip.sync_repo_shadow(home).cleared_remote_wip
    assert not _git(vault, "for-each-ref", ref)
    assert _git(bare, "show-ref") == original


def test_private_fetch_failure_blocks_flush_and_pull(tmp_path, monkeypatch):
    from codesync import wip_store

    bare, office, _, cfg, _ = _setup_two_machines(tmp_path)
    (office / "edited.py").write_text("draft\n")
    route = wip_store.Route(str(bare), source_id=22)
    monkeypatch.setattr(wip_store.Inventory, "resolve", lambda self, url: route)

    def unavailable(*args):
        raise wip_store.Unavailable("offline")

    monkeypatch.setattr(wip_store.Route, "fetch", unavailable)
    with _as_machine(monkeypatch, cfg, "machine"):
        for pull in (True, False):
            out = shadow_wip.sync_repo_shadow(office, do_pull=pull)
            assert not out.ok and not out.published_wip
            assert (office / "edited.py").read_text() == "draft\n"
    assert not _git(bare, "for-each-ref", "refs/codesync/")


@pytest.mark.parametrize(("key", "value"), [
    ("remote.origin.mirror", "true"),
    ("remote.origin.push", "refs/codesync/*:refs/codesync/*"),
])
def test_formal_push_cannot_mirror_private_refs(tmp_path, monkeypatch, key, value):
    bare, office, _, cfg, _ = _setup_two_machines(tmp_path)
    _git(office, "config", key, value)
    _git(office, "update-ref", "refs/codesync/local-backup/test", "HEAD")
    _git(office, "commit", "-m", "formal", "--allow-empty")
    with _as_machine(monkeypatch, cfg, "machine"):
        assert not shadow_wip.sync_repo_shadow(office).ok
    assert not _git(bare, "for-each-ref", "refs/codesync/")
