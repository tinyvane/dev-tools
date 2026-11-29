"""Tests for Dropbox-style SyncRepos semantics:
- Empty & non-empty directory zero-pollution auto-publish
- `.codesyncignore` exclusions
- Root-level loose files bidirectional mirror (`codesync-root-files`) + trash + conflict copy
- Explorer/Finder direct folder rename propagation & reused-repo-name archive safety
- Daemon deferred-deletion protection (`allow_archive=False`)
"""
from __future__ import annotations

from contextlib import contextmanager
import subprocess
from pathlib import Path

import pytest

from codesync import (
    config,
    followups,
    github_auto as ga,
    ignore_rules,
    paths,
    publish,
    rename,
    root_files,
    state,
)
from tests import test_github_auto as gh_tests
from tests.test_github_auto import _ac, _repo

gh_harness = gh_tests.harness


@pytest.fixture(autouse=True)
def _clean_followups(tmp_path: Path, monkeypatch):
    cfg_dir = tmp_path / ".isolated_codesync_cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "config_dir", lambda: cfg_dir)
    followups.clear()
    yield
    followups.clear()


def test_codesyncignore_filters_orphans_and_loose_files(tmp_path: Path):
    (tmp_path / ".codesyncignore").write_text(
        "# Ignore scratch folders and temp files\n"
        "scratch-*\n"
        "local-only/\n"
        "*.tmp\n",
        encoding="utf-8",
    )
    (tmp_path / "scratch-demo").mkdir()
    (tmp_path / "local-only").mkdir()
    (tmp_path / "empty-keep").mkdir()
    (tmp_path / "ignored.tmp").write_text("temp\n", encoding="utf-8")
    (tmp_path / "keep.md").write_text("notes\n", encoding="utf-8")

    rules = ignore_rules.read_root_ignore(tmp_path)
    assert rules.matches("scratch-demo")
    assert rules.matches("local-only")
    assert rules.matches("ignored.tmp")
    assert not rules.matches("empty-keep")
    assert not rules.matches(".codesyncignore")

    cands = publish.find_orphan_candidates([tmp_path], skip=set(), include_empty=True)
    assert [c.name for c in cands] == ["empty-keep"]
    assert cands[0].is_empty is True

    loose, oversized = root_files._eligible_root_files(tmp_path)
    assert oversized == []
    assert set(loose.keys()) == {".codesyncignore", "keep.md"}


def test_shadow_publish_empty_and_nonempty_dirs_inject_zero_files(tmp_path: Path, monkeypatch):
    code_root = tmp_path / "SyncRepos"
    remotes = tmp_path / "remotes"
    empty_dir = code_root / "empty-proj"
    empty_dir.mkdir(parents=True)
    nonempty_dir = code_root / "draft-proj"
    nonempty_dir.mkdir(parents=True)
    (nonempty_dir / "idea.txt").write_text("wip\n", encoding="utf-8")

    bare_empty = remotes / "bare-empty.git"
    bare_draft = remotes / "bare-draft.git"
    bare_empty.parent.mkdir(parents=True)
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_empty)], check=True, capture_output=True)
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_draft)], check=True, capture_output=True)

    monkeypatch.setattr(publish, "_gh_repo_exists", lambda owner, name: False)
    real_run = publish.proc.run

    def fake_proc_run(cmd, **kwargs):
        if cmd[:3] == ["gh", "repo", "create"]:
            full = cmd[3]
            name = full.split("/", 1)[1]
            repo_cwd = Path(kwargs["cwd"])
            target_bare = bare_empty if name == "empty-proj" else bare_draft
            subprocess.run(["git", "-C", str(repo_cwd), "remote", "add", "origin", str(target_bare)], check=True)
            subprocess.run(["git", "-C", str(repo_cwd), "push", "-u", "origin", "main"], check=True, capture_output=True)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(publish.proc, "run", fake_proc_run)

    cands = publish.find_orphan_candidates([code_root], skip=set(), include_empty=True)
    by_name = {c.name: c for c in cands}
    assert set(by_name) == {"empty-proj", "draft-proj"}

    ok1, _ = publish.publish_one(by_name["empty-proj"], "me", shadow_mode=True)
    assert ok1 is True
    # Zero user-visible files created inside empty-proj!
    assert [p.name for p in empty_dir.iterdir() if p.name != ".git"] == []

    ok2, _ = publish.publish_one(by_name["draft-proj"], "me", shadow_mode=True)
    assert ok2 is True
    # No unsolicited .gitignore injected; idea.txt remains an uncommitted draft for Shadow WIP!
    assert [p.name for p in nonempty_dir.iterdir() if p.name != ".git"] == ["idea.txt"]
    status = subprocess.run(
        ["git", "-C", str(nonempty_dir), "status", "--porcelain"],
        check=True, capture_output=True, encoding="utf-8",
    ).stdout
    assert "?? idea.txt" in status


def test_root_loose_files_bidirectional_sync_trash_and_conflict(tmp_path: Path, monkeypatch):
    bare = tmp_path / "codesync-root-files.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)

    root_a = tmp_path / "machine_a" / "SyncRepos"
    root_b = tmp_path / "machine_b" / "SyncRepos"
    root_a.mkdir(parents=True)
    root_b.mkdir(parents=True)

    cfg_a = tmp_path / "cfg_a" / "config.toml"
    cfg_b = tmp_path / "cfg_b" / "config.toml"

    @contextmanager
    def use_machine(cfg_path: Path, host: str):
        cfg_dir = cfg_path.parent
        cfg_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(paths, "config_dir", lambda: cfg_dir)
        monkeypatch.setattr(root_files.socket, "gethostname", lambda: host)
        yield

    cfg_obj_a = config.Config(
        code_roots=[str(root_a)],
        auto_clone=config.AutoCloneConfig(owner="me", target=str(root_a)),
    )
    cfg_obj_b = config.Config(
        code_roots=[str(root_b)],
        auto_clone=config.AutoCloneConfig(owner="me", target=str(root_b)),
    )
    monkeypatch.setattr(root_files.auth, "ensure_gh_authenticated", lambda: True)
    real_proc_run = root_files.proc.run

    def fake_gh_create(cmd, **kwargs):
        if cmd[:3] == ["gh", "repo", "create"]:
            ws_cwd = Path(kwargs["cwd"])
            subprocess.run(["git", "-C", str(ws_cwd), "remote", "add", "origin", str(bare)], check=True)
            subprocess.run(["git", "-C", str(ws_cwd), "push", "-u", "origin", "main"], check=True, capture_output=True)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_proc_run(cmd, **kwargs)

    monkeypatch.setattr(root_files.proc, "run", fake_gh_create)

    # 1. Machine A adds loose files at root (including .codesyncignore)
    (root_a / "todo.md").write_text("buy milk\n", encoding="utf-8")
    (root_a / ".codesyncignore").write_text("*.bak\n", encoding="utf-8")
    (root_a / "skip.bak").write_text("ignored\n", encoding="utf-8")

    with use_machine(cfg_a, "office-pc"):
        assert root_files.sync_root_loose_files(
            cfg_obj_a, do_pull=True, do_push=True,
        )

    # 2. Machine B syncs -> receives todo.md & .codesyncignore, NOT skip.bak
    with use_machine(cfg_b, "home-mac"):
        assert root_files.sync_root_loose_files(
            cfg_obj_b, do_pull=True, do_push=True, remote_ssh_url=str(bare),
        )
        assert (root_b / "todo.md").read_text(encoding="utf-8") == "buy milk\n"
        assert (root_b / ".codesyncignore").read_text(encoding="utf-8") == "*.bak\n"
        assert not (root_b / "skip.bak").exists()

        # 3. Machine B deletes todo.md and syncs
        (root_b / "todo.md").unlink()
        assert root_files.sync_root_loose_files(
            cfg_obj_b, do_pull=True, do_push=True, remote_ssh_url=str(bare),
        )

    # 4. Machine A syncs -> todo.md moved into .codesync-trash/root-files/ (not lost!)
    with use_machine(cfg_a, "office-pc"):
        assert root_files.sync_root_loose_files(
            cfg_obj_a, do_pull=True, do_push=True, remote_ssh_url=str(bare),
        )
        assert not (root_a / "todo.md").exists()
        trashed = list((root_a / ".codesync-trash" / "root-files").glob("*todo.md"))
        assert len(trashed) == 1
        assert trashed[0].read_text(encoding="utf-8") == "buy milk\n"

        # 5. Dual offline conflicting creation/modification -> conflict copy preserved!
        (root_a / "shared.txt").write_text("from-office\n", encoding="utf-8")
        assert root_files.sync_root_loose_files(
            cfg_obj_a, do_pull=True, do_push=True, remote_ssh_url=str(bare),
        )

    with use_machine(cfg_b, "home-mac"):
        (root_b / "shared.txt").write_text("from-home\n", encoding="utf-8")
        assert root_files.sync_root_loose_files(
            cfg_obj_b, do_pull=True, do_push=True, remote_ssh_url=str(bare),
        )
        # Both versions preserved on Machine B!
        conflict_copies = list(root_b.glob("shared.remote-*.txt"))
        assert len(conflict_copies) == 1
        assert conflict_copies[0].read_text(encoding="utf-8") == "from-office\n"
        assert (root_b / "shared.txt").read_text(encoding="utf-8") == "from-home\n"
        assert any(f.kind == "root-file-conflict" for f in followups.drain())


def test_explorer_rename_propagates_to_github_and_reused_name_not_archived(
    gh_harness, monkeypatch,
):
    tmp = gh_harness["tmp"]

    # User renamed folder `old-app` -> `new-app` directly in Explorer/Finder!
    renamed_dir = tmp / "new-app"
    renamed_dir.mkdir()
    (renamed_dir / ".git").mkdir()

    state.update_state(lambda st: st.update({
        "Known": ["old-app"],
        "Repositories": {
            "R_100": {
                "name": "old-app",
                "owner": "me",
                "path": str(tmp / "old-app"),
            },
        },
    }))
    gh_harness["gh"] = [_repo("old-app", repo_id="R_100")]

    def fake_local_scan(roots, owner, *, max_workers=1):
        # Origin URL still says `old-app` until explorer rename updates it to `new-app`
        if gh_renames:
            return {"new-app": renamed_dir}, False
        return {"old-app": renamed_dir}, False

    monkeypatch.setattr(ga, "_local_repos_by_owner", fake_local_scan)

    gh_renames: list[tuple[str, str]] = []
    monkeypatch.setattr(
        rename, "_gh_repo_rename",
        lambda owner, old, new: gh_renames.append((old, new)) or (True, ""),
    )
    monkeypatch.setattr(
        rename, "_gh_new_ssh_url",
        lambda owner, new: f"git@github.com:{owner}/{new}.git",
    )
    monkeypatch.setattr(rename, "_set_origin", lambda p, url: (True, ""))

    ga.run(_ac(tmp), [tmp], push=True, auto_migrate=True)
    assert gh_renames == [("old-app", "new-app")]
    st = state.load_state()
    assert "new-app" in st["Known"]
    assert "old-app" not in st["Known"]


def test_reused_repo_name_with_new_repo_id_is_cloned_not_archived(gh_harness, monkeypatch):
    tmp = gh_harness["tmp"]

    # Previously this machine knew `app` with old ID R_OLD (which was renamed/deleted elsewhere),
    # and now GitHub has a BRAND-NEW repo `app` with ID R_NEW!
    state.update_state(lambda st: st.update({
        "Known": ["app"],
        "Repositories": {
            "R_OLD": {
                "name": "app",
                "owner": "me",
                "path": str(tmp / "app"),
            },
        },
    }))
    gh_harness["gh"] = [_repo("app", repo_id="R_NEW")]

    ga.run(_ac(tmp), [tmp], push=True, auto_migrate=False)
    assert gh_harness["remote_trashed"] == []
    assert gh_harness["cloned"] == ["app"]


def test_daemon_allow_archive_false_defers_deletion_with_followup(gh_harness, monkeypatch):
    tmp = gh_harness["tmp"]

    # Keep two local repos present so bulk-missing guard doesn't abort
    for name in ("keep", "keep2"):
        d = tmp / name
        d.mkdir()
        (d / ".git").mkdir()
    gh_harness["local"] = ["keep", "keep2"]

    state.update_state(lambda st: st.update({
        "Known": ["gone", "keep", "keep2"],
        "Repositories": {
            "R_1": {"name": "gone", "owner": "me", "path": str(tmp / "gone")},
            "R_2": {"name": "keep", "owner": "me", "path": str(tmp / "keep")},
            "R_3": {"name": "keep2", "owner": "me", "path": str(tmp / "keep2")},
        },
    }))
    gh_harness["gh"] = [
        _repo("gone", repo_id="R_1"),
        _repo("keep", repo_id="R_2"),
        _repo("keep2", repo_id="R_3"),
    ]
    out_inv: dict = {}
    ga.run(
        _ac(tmp), [tmp], push=True, auto_migrate=False,
        allow_archive=False, remote_inventory_out=out_inv,
    )
    assert gh_harness["remote_trashed"] == []
    assert out_inv.get("missing_for_archive") == ["gone"]
