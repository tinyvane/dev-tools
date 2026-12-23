from __future__ import annotations

import json
import threading
import time

import pytest

from codesync import checkpoint, config, continuity as live, daemon, file_events, paths, shadow_wip as w, updater
from tests.test_shadow_wip import _git, _setup_two_machines


def wait_until(test, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.05)
    assert test()


def test_quiet_cap_retries_and_edits_during_transfer(tmp_path):
    q = live.Schedule(5, 30)
    q.mark(tmp_path, 0)
    assert not q.claim(4.99)
    repo, change = q.claim(5)
    q.mark(repo, 6)
    assert not q.claim(30)
    q.finish(repo, change, 31, retry=False)
    assert q.claim(31)[0] == repo
    q.finish(repo, change, 31, retry=False)
    for t in range(32, 62):
        q.mark(repo, t)
        assert not q.claim(t)
    path, change = q.claim(62)
    q.finish(path, change, 63, retry=True)
    assert not q.claim(64)
    q.expedite()
    path, change = q.claim(64)
    assert change.attempts == 1
    q.finish(path, change, 65, retry=True)
    assert not q.claim(68)
    assert q.claim(69)


def test_opt_in_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path)
    cfg = config.Config(code_roots=[str(tmp_path)], daemon=config.DaemonConfig())
    assert not live.active(cfg)
    cfg.daemon.continuous = True
    cfg.daemon.linked_worktrees = True
    assert not cfg.daemon.session_watch
    cfg.daemon.session_watch = True
    config.save(cfg)
    back = config.load()
    assert back.daemon == cfg.daemon and live.active(back)
    back.commit = config.CommitConfig(enabled=False)
    assert not live.active(back)
    cfgfile = paths.config_file()
    cfgfile.write_text(cfgfile.read_text().replace('continuous              = true', 'continuous = "false"'))
    assert not live.active(config.load())


def test_filter_does_not_miss_staged_only_events_or_watch_its_own_refs():
    assert file_events.useful(("a", ".git", "index"))
    assert file_events.useful(("a", ".git", "worktrees", "b", "index"))
    assert file_events.useful(("a", ".git", "refs", "heads", "nested", "topic"))
    assert not file_events.useful(("a", ".git", "refs", "codesync", "pending", "main"))
    assert not file_events.useful(("a", ".git"))
    assert not file_events.useful(("a", ".git", "worktrees", "b"))
    assert not file_events.useful(("a", ".git", "objects", "12", "3456"))
    assert not file_events.useful(("a", ".venv", "lib", "module.py"))


def test_real_native_events_create_and_atomic_replace(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    repo = root / "proj"
    repo.mkdir()
    events = []
    stop, ready = threading.Event(), threading.Event()
    t = threading.Thread(target=file_events.watch, args=(root, events.append, stop, ready), daemon=True)
    t.start()
    try:
        assert ready.wait(8)
        target = repo / "new" / "source.py"
        target.parent.mkdir()
        target.write_text("a")
        wait_until(lambda: any(p and p.name in ("new", "source.py") for p in events))
        events.clear()
        other = repo / "temp"
        other.write_text("b")
        other.replace(target)
        wait_until(lambda: target.resolve() in events)
    finally:
        stop.set()
        t.join(2)
        assert not t.is_alive()


def test_private_save_during_full_pass_then_power_edge(tmp_path, monkeypatch):
    bare, office, home, a, b = _setup_two_machines(tmp_path)
    monkeypatch.setattr(paths, "config_dir", lambda: a.parent)
    monkeypatch.setattr(updater, "enforce_up_to_date", lambda _: True)
    cfg = config.Config(code_roots=[str(office.parent)], daemon=config.DaemonConfig(
        continuous=True, quiet_seconds=1, checkpoint_seconds=5))
    config.save(cfg)
    cfg = config.load()
    session = daemon._WindowsSessionWatcher()
    live_service = live.Service(session)
    try:
        with daemon._background.enter(1) as held:
            assert held
            live_service.configure(cfg)
            assert live_service.watchers[office.parent].wait(10)
            (office / "edited.py").write_text("draft")
            ref = w.remote_wip_ref("main")
            def saved():
                snapshot = w.read_wip_commit(bare, ref)
                return snapshot and snapshot.worktree_tree == w.inspect_worktree(office).worktree_tree_oid
            wait_until(saved)
            assert daemon.is_sync_mutex_locked()
            (office / "edited.py").write_text("closing")
            session.power(True)
            wait_until(saved)
        wait_until(lambda: not daemon.is_sync_mutex_locked())
        def confirmed():
            row = json.loads(live._state_file().read_bytes())["projects"].get(office.name)
            return row and row["state"] == "saved"
        wait_until(confirmed)
        assert _git(office, "status", "--porcelain").strip() == "M edited.py"
        assert w.read_wip_commit(bare, ref).fingerprint == w.inspect_worktree(office).fingerprint
    finally:
        live_service.stop()
        for thread in live_service.threads:
            thread.join(2)


def test_linked_worktrees_inherit_primary_exclusion(tmp_path):
    _, office, _, _, _ = _setup_two_machines(tmp_path)
    p = office.parent / "topic"
    _git(office, "worktree", "add", "-b", "topic", str(p))
    cfg = config.Config(code_roots=[str(office.parent)])
    assert checkpoint.managed(cfg, p)
    cfg.commit = config.CommitConfig(skip=[office.name])
    assert not checkpoint.managed(cfg, p)
    assert not checkpoint.managed(cfg, office)


@pytest.mark.parametrize("name,ignored", [("ignored.log", True), ("tracked.log", False), ("edited.py", False)])
def test_ignore_churn_except_tracked_files(tmp_path, name, ignored):
    _, office, *_ = _setup_two_machines(tmp_path)
    (office / "tracked.log").write_text("visible")
    _git(office, "add", "tracked.log")
    (office / ".gitignore").write_text("*.log\n")
    assert live.all_ignored(office, {name}) == ignored


def test_remote_hints_select_only_existing_managed_primary_and_worktree(tmp_path, monkeypatch):
    _, p, *_ = _setup_two_machines(tmp_path)
    link = p.parent / "topic"
    _git(p, "worktree", "add", "-b", "topic", str(link))
    cfg = config.Config(code_roots=[str(p.parent)], daemon=config.DaemonConfig(continuous=True))
    service = live.Service(daemon._WindowsSessionWatcher())
    service.cfg = cfg
    service.sources = dict.fromkeys((p, link), ("me/project", "me/codesync-private-wip"))
    before = {"project": ("old", False), "codesync-private-wip": ("old", False), "else": ("old", False)}
    monkeypatch.setattr(live.git_ops, "origin_url", lambda _: "https://github.com/Me/Project.git")
    for name in ("project", "codesync-private-wip"):
        assert set(service.incoming("Me", before, {**before, name: ("new", False)})) == {p, link}
    assert service.incoming("Me", before, {**before, "new": ("new", False)}) is None
    assert service.incoming("Me", before, {**before, "project": ("new", True)}) is None
    assert service.incoming("Me", before, {**before, "else": ("new", False)}) is None
    monkeypatch.setattr(live.git_ops, "origin_url", lambda _: "https://github.com/Me/Other.git")
    assert service.incoming("Me", before, {**before, "project": ("new", False)}) is None


def test_receipt_status_rejects_stale_heartbeat_and_previous_pid(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path)
    assert not live.status(123)
    payload = dict(schema=1, pid=123, heartbeat=live.now(), running=True,
                   power=False, events=True, projects={"a": dict(state="retry"), "b": dict(state="conflict")})
    live._write(payload)
    assert "待保存 1，需核对 1" in live.status(123)
    assert "未核实" in live.status(123)
    assert "暂无" in live.status(456)
    live._write({**payload, "heartbeat":"2001-01-01T00:00:00+00:00"})
    assert "暂无" in live.status(123)


def test_no_auto_participation_with_nonreciprocal_gitdir(tmp_path):
    _, office, *_ = _setup_two_machines(tmp_path)
    p = office.parent / "topic"
    _git(office, "worktree", "add", "-b", "topic", str(p))
    cfg = config.Config(code_roots=[str(office.parent)])
    assert checkpoint.managed(cfg, p)
    misleading = office.parent / "alias"
    misleading.mkdir()
    (misleading / ".git").write_bytes((p / ".git").read_bytes())
    assert not checkpoint.managed(cfg, misleading)
    assert checkpoint.managed(cfg, p)


def test_signature_poll_falls_back_without_requeueing_native_events(tmp_path):
    _, p, *_ = _setup_two_machines(tmp_path)
    service = live.Service(daemon._WindowsSessionWatcher())
    service.cfg = config.Config(code_roots=[str(p.parent)])
    ready = service.watchers[p.parent] = threading.Event()
    ready.set()
    service.poll_change(p)
    assert not service.queue.waiting
    ready.clear()
    service.poll_change(p)
    assert p in service.queue.waiting
