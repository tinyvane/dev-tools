"""The console relay must never assume that an SSH exit is a successful flush."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from codesync import cli, config, daemon, flush_request as relay, paths, shadow_wip


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(paths, "config_dir", lambda: folder)
    return folder


@pytest.fixture
def live():
    with daemon.DaemonSingleInstanceLock() as acquired:
        assert acquired
        engine = daemon.DaemonEngine()
        engine.manual_flush = relay.Inbox()
        engine._persist_state()
        yield engine


def submit(inbox):
    marker = relay._path(inbox.ticket)
    marker.touch(exist_ok=False)
    return marker


@pytest.mark.parametrize("rc,state", [(0, "ok"), (1, "failed"), (False, "failed"), (None, "failed")])
def test_matching_response_only_once(live, rc, state):
    inbox = live.manual_flush
    old = inbox.ticket
    marker = submit(inbox)
    seen = []

    def work():
        seen.append(daemon.load_daemon_state()["manual_flush"]["running"])
        assert relay.request() == "busy"
        return rc

    assert relay.request() == "busy"
    inbox.serve(live._persist_state, work, busy=False)
    inbox.serve(live._persist_state, work, busy=False)
    assert seen == [True]
    assert inbox.previous == old != inbox.ticket
    assert inbox.result == state
    assert not marker.exists()


@pytest.mark.parametrize("reason", ["expired", "future", "nonempty", "directory", "busy", "exception", "cancel"])
def test_malformed_or_cancelled_requests_never_run(live, reason):
    inbox = live.manual_flush
    marker = submit(inbox)
    if reason in {"expired", "future"}:
        stamp = time.time() + (300 if reason == "future" else -300)
        os.utime(marker, (stamp, stamp))
    elif reason == "nonempty":
        marker.write_bytes(b"arbitrary input")
    elif reason == "directory":
        marker.unlink()
        marker.mkdir()
    invoked = []

    def work():
        invoked.append(True)
        raise RuntimeError("private text")

    def persist():
        if reason == "cancel" and inbox.running:
            marker.unlink()
        live._persist_state()

    inbox.serve(persist, work, busy=reason == "busy")
    assert invoked == ([True] if reason == "exception" else [])
    assert inbox.result == ("busy" if reason == "busy" else "failed" if reason in {"exception", "cancel"} else "expired")
    assert "private text" not in paths.daemon_state_file().read_text(encoding="utf8")
    if reason == "nonempty":
        assert marker.read_bytes() == b"arbitrary input"


@pytest.mark.skipif(sys.platform == "win32", reason="unprivileged Windows symlinks are optional")
def test_symbolic_link_marker_is_never_followed(live, tmp_path):
    target = tmp_path / "other"
    target.touch()
    marker = relay._path(live.manual_flush.ticket)
    marker.symlink_to(target)
    live.manual_flush.serve(live._persist_state, lambda: pytest.fail("followed link"), busy=False)
    assert live.manual_flush.result == "expired"
    assert marker.is_symlink() and target.exists()


@pytest.mark.parametrize("ticket", ["../elsewhere", "/absolute", 1, "1" * 33, None])
def test_ticket_is_not_a_filename(live, ticket, capsys):
    live.manual_flush.ticket = ticket
    live._persist_state()
    assert cli.main(["daemon", "request-flush"]) == 1
    assert json.loads(capsys.readouterr().out) == {"flush": "unavailable"}


def test_relay_has_no_network_or_config_bootstrap_when_offline(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("relay tried to configure the network or run git")

    monkeypatch.setattr(cli, "_ensure_runtime_config", unexpected)
    monkeypatch.setattr(cli, "_configure_ssh_if_needed", unexpected)
    monkeypatch.setattr(daemon, "flush_daemon", unexpected)
    monkeypatch.setattr("codesync.updater.report_pending_update", unexpected)
    assert cli.main(["daemon", "request-flush"]) == 1
    assert capsys.readouterr().out.strip() == '{"flush":"unavailable"}'


@pytest.mark.parametrize("change", ["restart", "previous", "unknown", "timeout", "claim_timeout"])
def test_unconfirmed_response_is_not_success(live, monkeypatch, change):
    inbox = live.manual_flush
    token = inbox.ticket
    inbox.previous, inbox.result = "e" * 32, "ok"
    live._persist_state()
    if change == "timeout":
        monkeypatch.setattr(relay, "_WAIT", 0)
    elif change == "claim_timeout":
        monkeypatch.setattr(relay, "_FRESH", -1)

    def tick(delay):
        if change == "restart":
            live.manual_flush = relay.Inbox()
        elif change in ("previous", "unknown"):
            inbox.ticket = "f" * 32
            if change == "unknown":
                inbox.previous, inbox.result = token, "unknown"
        live._persist_state()

    monkeypatch.setattr(relay.time, "sleep", tick)
    assert relay.request() == "unconfirmed"
    assert not relay._path(token).exists()


def test_no_fallback_to_another_login_when_busy(live):
    live.active_sync = "background"
    live._persist_state()
    assert relay.request() == "busy"
    assert not live.manual_flush.pending()


def test_lock_covers_reading_the_ticket_and_waiting_for_result(home, live):
    with daemon.DaemonSingleInstanceLock(home / "request-flush.lock") as acquired:
        assert acquired
        assert relay.request() == "busy"
        assert not live.manual_flush.pending()


def test_delayed_client_cannot_claim_an_earlier_success(live, monkeypatch):
    stale = daemon.load_daemon_state()
    submit(live.manual_flush)
    live.manual_flush.serve(live._persist_state, lambda: 0, busy=False)
    new = daemon.load_daemon_state()
    monkeypatch.setattr(daemon, "is_daemon_running", lambda: (True, os.getpid()))
    reads = iter([stale, new])
    monkeypatch.setattr(daemon, "load_daemon_state", lambda: next(reads))
    assert relay.request() == "unconfirmed"


def test_daemon_wakes_for_request_without_waiting_for_full_poll(home, monkeypatch):
    from codesync import continuity

    ready = threading.Event()
    called = []
    cfg = config.Config(code_roots=[str(home)], daemon=config.DaemonConfig(poll_seconds=60))
    monkeypatch.setattr(config, "load", lambda: cfg)
    monkeypatch.setattr(daemon.signal, "signal", lambda *a: None)
    monkeypatch.setenv("CODESYNC_HEADLESS", "1")
    monkeypatch.setattr(daemon._WindowsSessionWatcher, "start", lambda self: False)
    monkeypatch.setattr(daemon._WindowsSessionWatcher, "stop", lambda self: None)
    monkeypatch.setattr(continuity.Service, "configure", lambda self, cfg: None)
    monkeypatch.setattr(daemon.DaemonEngine, "step", lambda self, **k: ready.set())
    monkeypatch.setattr(daemon, "flush_daemon", lambda **k: called.append(k) or 0)
    monkeypatch.setattr(relay, "_WAIT", 6)
    worker = threading.Thread(target=daemon.run_daemon, daemon=True)
    worker.start()
    try:
        assert ready.wait(6)
        assert relay.request() == "ok"
        assert called == [{"quiet": True, "managed_only": True}]
    finally:
        daemon._daemon_stop_file().touch()
        worker.join(6)
    assert not worker.is_alive()


@pytest.mark.parametrize("rc", [0, 1])
def test_real_client_waits_for_a_separate_server_process(home, live, rc):
    code = """from pathlib import Path
import sys
from codesync import paths,cli
paths.config_dir=lambda:Path(sys.argv[1])
raise SystemExit(cli.main(['daemon','request-flush']))
"""
    env = dict(os.environ, PYTHONPATH=str(Path(daemon.__file__).resolve().parents[1]))
    with subprocess.Popen([sys.executable, "-c", code, str(home)], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env, cwd=home) as client:
        try:
            end = time.monotonic() + 12
            while not live.manual_flush.pending() and time.monotonic() < end and client.poll() is None:
                time.sleep(.025)
            assert live.manual_flush.pending()
            live.manual_flush.serve(live._persist_state, lambda: rc, busy=False)
            out, err = client.communicate(timeout=6)
            assert client.returncode == rc, err
            assert json.loads(out) == {"flush": "failed" if rc else "ok"}
        finally:
            if client.poll() is None:
                client.kill()
                client.wait(timeout=6)


@pytest.mark.parametrize("case", ["missing", "disabled", "commit", "outdated", "none", "failed",
                                  "oversized", "conflict", "yielded", "missing_result", "wrong_repo",
                                  "no_origin", "excluded", "unreadable", "ok"])
def test_delegated_flush_protects_the_existing_guards(tmp_path, monkeypatch, case):
    repo = tmp_path / "demo"
    repo.mkdir()
    cfg = config.Config(
        code_roots=[str(tmp_path / "absent" if case == "missing" else tmp_path)],
        auto_clone=config.AutoCloneConfig(owner="owner", target=str(tmp_path)),
        publish=config.PublishConfig(), submodules=config.SubmodulesConfig(recurse=False),
        commit=config.CommitConfig(enabled=case != "disabled", mode="commit" if case == "commit" else "shadow",
                                   skip=["demo"] if case == "excluded" else []),
    )
    monkeypatch.setattr(config, "load", lambda: cfg)
    monkeypatch.setattr("codesync.updater.enforce_up_to_date", lambda uc: case != "outdated")
    monkeypatch.setattr(daemon.git_transport, "configure_ssh_command",
                        lambda **kw: SimpleNamespace(mux=SimpleNamespace(enabled=False)))
    monkeypatch.setattr(daemon.git_transport, "close_github_master", lambda *args: None)
    monkeypatch.setattr(daemon.git_ops, "find_repos", lambda *args: [] if case == "none" else [repo])
    monkeypatch.setattr(daemon.git_ops, "origin_url", lambda _: "" if case == "no_origin" else "remote")
    monkeypatch.setattr(daemon.proc, "run", lambda *a, **k: SimpleNamespace(
        returncode=int(case == "unreadable"), stdout=" M changed"))

    def unexpected(*args, **kwargs):
        pytest.fail("unexpected publication, loose files or auto-commit")

    monkeypatch.setattr(daemon.publish, "publish_orphans", unexpected)
    monkeypatch.setattr(daemon.root_files, "sync_root_loose_files", unexpected)
    monkeypatch.setattr(daemon.git_ops, "auto_commit_dirty", unexpected)
    calls = []

    def send(repos, push_set, **options):
        calls.append(repos)
        assert options["do_push"] and not options["do_pull"]
        if case == "missing_result":
            return []
        return [shadow_wip.ShadowRepoOutcome(repo=tmp_path if case == "wrong_repo" else repo,
                                             ok=case != "failed", conflict=case == "conflict",
                                             yielded=case == "yielded", oversized_count=int(case == "oversized"))]

    monkeypatch.setattr(shadow_wip, "parallel_shadow_sync", send)
    assert daemon.flush_daemon(quiet=True, managed_only=True) == (0 if case == "ok" else 1)
    blocked = {"missing", "disabled", "commit", "outdated", "none", "excluded", "unreadable", "no_origin"}
    assert calls == ([] if case in blocked else [[repo]])
