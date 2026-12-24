"""Unit & integration tests for the cross-platform zero-sense daemon (`daemon.py`)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from codesync import cli, config as cfg_mod, daemon, followups, paths


@pytest.fixture(autouse=True)
def _isolated_cfg(tmp_path: Path, monkeypatch):
    cfg_dir = tmp_path / "codesync_cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "config_dir", lambda: cfg_dir)
    followups.clear()
    yield cfg_dir / "config.toml"
    followups.clear()


def test_single_instance_lock_prevents_second_holder(tmp_path: Path):
    lock_file = tmp_path / "daemon.lock"
    first = daemon.DaemonSingleInstanceLock(lock_file)
    second = daemon.DaemonSingleInstanceLock(lock_file)
    assert first.acquire() is True
    try:
        running, _pid = daemon.is_daemon_running(lock_file)
        assert running is True
        assert second.acquire() is False
    finally:
        first.release()

    running_after, _ = daemon.is_daemon_running(lock_file)
    assert running_after is False
    assert second.acquire() is True
    second.release()


def test_repo_and_root_signature_scanners(tmp_path: Path):
    root = tmp_path / "SyncRepos"
    repo = root / "alpha"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (repo / "main.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "node_modules" / "pkg").mkdir(parents=True)

    sig1 = daemon.scan_repo_signature(repo)
    # Changes inside node_modules are ignored
    (repo / "node_modules" / "pkg" / "index.js").write_text("ignored\n", encoding="utf-8")
    assert daemon.scan_repo_signature(repo) == sig1

    # Creating an empty directory or editing a source file changes signature
    (repo / "empty_dir").mkdir()
    sig2 = daemon.scan_repo_signature(repo)
    assert sig2 != sig1

    # Root loose file changes root signature
    rs1 = daemon.scan_root_signature([root], set())
    (root / "notes.txt").write_text("hello\n", encoding="utf-8")
    rs2 = daemon.scan_root_signature([root], set())
    assert rs2 != rs1


def test_daemon_engine_debounce_index_lock_and_wake_jump(tmp_path: Path, monkeypatch):
    root = tmp_path / "SyncRepos"
    repo = root / "proj"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / ".git" / "packed-refs").write_text("# pack-refs\n", encoding="utf-8")
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")

    fake_cfg = cfg_mod.Config(
        code_roots=[str(root)],
        auto_clone=cfg_mod.AutoCloneConfig(owner="me", target=str(root)),
        commit=cfg_mod.CommitConfig(skip=[], mode="shadow"),
        submodules=cfg_mod.SubmodulesConfig(recurse=False),
        daemon=cfg_mod.DaemonConfig(
            poll_seconds=15,
            debounce_seconds=40,
            remote_interval_seconds=600,
            notifications=False,
        ),
    )
    monkeypatch.setattr(cfg_mod, "load", lambda: fake_cfg)
    monkeypatch.setattr("codesync.updater.enforce_up_to_date", lambda *a, **k: True)

    full_syncs: list[str] = []
    settled_syncs: list[list[str]] = []

    monkeypatch.setattr(
        daemon.sync_mod, "run_sync",
        lambda **kw: full_syncs.append("full") or 0,
    )
    monkeypatch.setattr(
        daemon, "probe_remote_inventory",
        lambda owner: {"proj": ("2026-11-29T00:00:00Z", False)},
    )
    monkeypatch.setattr(
        daemon.shadow_wip, "parallel_shadow_sync",
        lambda repos, push_set, **kw:
            settled_syncs.append([r.name for r in repos]) or [],
    )

    eng = daemon.DaemonEngine()

    # Tick 0: initial startup alignment runs full sync
    assert eng.step(now_mono=100.0, now_wall=1000.0) == 0
    assert len(full_syncs) == 1

    # Tick 1 (t=115): user edits `a.txt` -> enters debounce, no sync yet
    (repo / "a.txt").write_text("v2-editing\n", encoding="utf-8")
    assert eng.step(now_mono=115.0, now_wall=1015.0) == 0
    assert settled_syncs == []
    assert daemon.load_daemon_state()["pending_repos"] == ["proj"]

    # Tick 2 (t=130, only +15s < 40s debounce): still waiting
    assert eng.step(now_mono=130.0, now_wall=1030.0) == 0
    assert settled_syncs == []

    # Tick 3 (t=160, +45s >= 40s), BUT `.git/index.lock` exists -> deferred safely!
    lock_file = repo / ".git" / "index.lock"
    lock_file.write_text("locked", encoding="utf-8")
    assert eng.step(now_mono=160.0, now_wall=1060.0) == 0
    assert settled_syncs == []

    # Tick 4 (t=175): lock removed -> settled repo sync runs!
    lock_file.unlink()
    assert eng.step(now_mono=175.0, now_wall=1075.0) == 0
    assert settled_syncs == [["proj"]]
    assert daemon.load_daemon_state()["pending_repos"] == []

    # Tick 5: system sleeps for 2 hours (wall jumps +7200s while mono barely moved) -> wake sync!
    assert eng.step(now_mono=190.0, now_wall=8275.0) == 0
    assert len(full_syncs) == 2


@pytest.mark.parametrize("platform_name", ["win32", "darwin", "linux"])
def test_daemon_install_uninstall_status_across_platforms(
    tmp_path: Path, monkeypatch, platform_name: str,
):
    monkeypatch.setattr(daemon.sys, "platform", platform_name)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    calls: list[list[str]] = []
    win_reg: dict[str, str] = {}

    monkeypatch.setattr(
        daemon, "_set_windows_run_autostart",
        lambda cmd: win_reg.__setitem__("CodesyncDaemon", cmd),
    )
    monkeypatch.setattr(
        daemon, "_remove_windows_run_autostart",
        lambda: win_reg.pop("CodesyncDaemon", None),
    )
    monkeypatch.setattr(
        daemon, "_query_windows_run_autostart",
        lambda: win_reg.get("CodesyncDaemon"),
    )
    if platform_name == "win32":
        monkeypatch.setattr(daemon, "_signal_daemon_stop", lambda timeout_sec=5.0: True)
        monkeypatch.setattr(daemon, "is_daemon_running", lambda lock_path=None: (True, 4321))

    def fake_proc_run(cmd, **kwargs):
        calls.append([str(c) for c in cmd])
        # Simulate standard non-elevated Windows UAC denying schtasks!
        if platform_name == "win32" and cmd and str(cmd[0]).lower() == "schtasks":
            return subprocess.CompletedProcess(cmd, 5, "", "ERROR: Access is denied.\n")
        return subprocess.CompletedProcess(cmd, 0, "OK\n", "")

    monkeypatch.setattr(daemon.proc, "run", fake_proc_run)

    assert daemon.install_daemon() == 0
    if platform_name == "win32":
        assert "CodesyncDaemon" in win_reg
    assert daemon.status_daemon() == 0
    assert daemon.uninstall_daemon() == 0
    if platform_name == "win32":
        assert "CodesyncDaemon" not in win_reg

    flat = [" ".join(c) for c in calls]
    if platform_name == "win32":
        assert any("Start-Process" in c for c in flat)
        assert not any("schtasks /Create /F /SC ONLOGON" in c for c in flat)
    elif platform_name == "darwin":
        assert any("launchctl load" in c for c in flat)
        assert any("launchctl unload" in c for c in flat)
    else:
        assert any("systemctl --user enable --now" in c for c in flat)
        assert any("systemctl --user disable --now" in c for c in flat)


def test_cli_daemon_status_and_uninstall_skip_network_and_preflight(monkeypatch):
    monkeypatch.setattr(cli, "_ensure_runtime_config", lambda args: True)
    monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: None)
    monkeypatch.setattr("codesync.updater.report_pending_update", lambda: None)
    monkeypatch.setattr(daemon, "status_daemon", lambda: 0)
    monkeypatch.setattr(daemon, "uninstall_daemon", lambda: 0)

    assert cli.main(["daemon", "status"]) == 0
    assert cli.main(["daemon", "uninstall"]) == 0
    assert paths.daemon_log_file().name == "daemon.log"


def test_flush_daemon_publishes_syncs_root_files_and_uploads_dirty_wip(
    tmp_path: Path, monkeypatch,
):
    root = tmp_path / "SyncRepos"
    repo = root / "dirty_proj"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / ".git" / "packed-refs").write_text("# pack-refs\n", encoding="utf-8")
    (repo / "work.py").write_text("print(1)\n", encoding="utf-8")

    fake_cfg = cfg_mod.Config(
        code_roots=[str(root)],
        auto_clone=cfg_mod.AutoCloneConfig(owner="me", target=str(root)),
        publish=cfg_mod.PublishConfig(),
        commit=cfg_mod.CommitConfig(skip=[], mode="shadow"),
        submodules=cfg_mod.SubmodulesConfig(recurse=False),
    )
    monkeypatch.setattr(cfg_mod, "load", lambda: fake_cfg)
    monkeypatch.setattr("codesync.updater.enforce_up_to_date", lambda *a, **k: True)

    events: list[str] = []
    monkeypatch.setattr(
        daemon.publish, "publish_orphans",
        lambda cfg, *, quiet_confirm=False, **kw: events.append(f"publish:{quiet_confirm}") or 0,
    )
    monkeypatch.setattr(
        daemon.root_files, "sync_root_loose_files",
        lambda cfg, **kw: events.append("root_files") or True,
    )
    monkeypatch.setattr(
        daemon.shadow_wip, "parallel_shadow_sync",
        lambda repos, push_set, **kw: events.append(f"shadow:{[r.name for r in repos]}") or [],
    )

    assert daemon.flush_daemon() == 0
    assert events == ["publish:True", "root_files", "shadow:['dirty_proj']"]


def test_session_lock_triggers_immediate_flush_without_debounce_and_unlock_syncs(
    tmp_path: Path, monkeypatch,
):
    root = tmp_path / "SyncRepos"
    repo = root / "proj"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / ".git" / "packed-refs").write_text("# pack-refs\n", encoding="utf-8")
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")

    fake_cfg = cfg_mod.Config(
        code_roots=[str(root)],
        auto_clone=cfg_mod.AutoCloneConfig(owner="me", target=str(root)),
        commit=cfg_mod.CommitConfig(skip=[], mode="shadow"),
        submodules=cfg_mod.SubmodulesConfig(recurse=False),
        daemon=cfg_mod.DaemonConfig(debounce_seconds=180, notifications=False),
    )
    monkeypatch.setattr(cfg_mod, "load", lambda: fake_cfg)

    events: list[str] = []
    monkeypatch.setattr(daemon.sync_mod, "run_sync", lambda **kw: events.append("full") or 0)
    monkeypatch.setattr(daemon, "flush_daemon", lambda *, quiet=False: events.append(f"flush:{quiet}") or 0)
    monkeypatch.setattr(daemon, "probe_remote_inventory", lambda owner: {"proj": ("t1", False)})

    eng = daemon.DaemonEngine()
    assert eng.step(now_mono=10.0, now_wall=100.0) == 0
    assert events == ["full"]

    # Edit file, wait only 2 seconds (< 180s debounce), then lock screen!
    (repo / "a.txt").write_text("v2\n", encoding="utf-8")
    assert eng.step(now_mono=11.0, now_wall=101.0) == 0
    assert daemon.load_daemon_state()["pending_repos"] == ["proj"]

    assert eng.step(now_mono=12.0, now_wall=102.0, session_locked=True) == 0
    assert events[-1] == "flush:True"
    assert daemon.load_daemon_state()["pending_repos"] == []

    # Unlocking screen immediately triggers remote calibration!
    assert eng.step(now_mono=20.0, now_wall=110.0, session_unlocked=True) == 0
    assert events[-1] == "full"


def test_unmounted_external_drive_waits_quietly_and_syncs_upon_mount(
    tmp_path: Path, monkeypatch,
):
    cfg_file = paths.config_file()
    external_root = tmp_path / "ExternalDriveH" / "SyncRepos"
    cfg = cfg_mod.Config(
        code_roots=[str(external_root)],
        auto_clone=cfg_mod.AutoCloneConfig(owner="me", target=str(external_root)),
    )
    cfg_file.write_text(cfg_mod._to_toml(cfg), encoding="utf-8")
    monkeypatch.setattr(paths, "config_file", lambda: cfg_file)

    # 1. CLI preflight allows daemon install/run/flush while external drive is unplugged!
    for sub in ("install", "run", "flush"):
        parsed = cli._build_parser().parse_args(["daemon", sub])
        assert cli._ensure_runtime_config(parsed) is True

    # 2. DaemonEngine waits quietly without log spam while unplugged, then auto-syncs on mount!
    full_syncs: list[str] = []
    monkeypatch.setattr(daemon.sync_mod, "run_sync", lambda **kw: full_syncs.append("full") or 0)
    monkeypatch.setattr(daemon, "probe_remote_inventory", lambda owner: {})

    eng = daemon.DaemonEngine()
    assert eng.step(now_mono=1.0, now_wall=100.0) == 0
    assert eng.step(now_mono=16.0, now_wall=115.0) == 0
    assert full_syncs == []
    assert daemon.load_daemon_state()["last_result"] == "waiting"
    log_lines = paths.daemon_log_file().read_text(encoding="utf-8").splitlines()
    assert sum("等待代码目录就绪" in ln for ln in log_lines) == 1

    # Plug in external drive!
    external_root.mkdir(parents=True)
    assert eng.step(now_mono=31.0, now_wall=130.0) == 0
    assert full_syncs == ["full"]
    assert daemon.load_daemon_state()["last_result"] == "ok"


def test_output_handles_windowless_pythonw_none_streams(monkeypatch):
    import importlib
    from codesync import output as out_mod

    monkeypatch.setattr(out_mod.sys, "stdout", None)
    monkeypatch.setattr(out_mod.sys, "stderr", None)
    assert out_mod._stream_isatty(None) is False
    out_mod.section("headless")
    out_mod.info("ok")
    out_mod.detail("ok")
    out_mod.good("ok")
    out_mod.warn("ok")
    out_mod.err("ok")
    # Re-importing output while sys.stdout is None must not raise AttributeError!
    importlib.reload(out_mod)


def test_daemon_persists_pid_and_active_sync_before_first_full_sync_finishes(
    tmp_path: Path, monkeypatch, capsys,
):
    root = tmp_path / "SyncRepos"
    repo = root / "proj"
    (repo / ".git").mkdir(parents=True)
    fake_cfg = cfg_mod.Config(
        code_roots=[str(root)],
        auto_clone=cfg_mod.AutoCloneConfig(owner="me", target=str(root)),
        submodules=cfg_mod.SubmodulesConfig(recurse=False),
        daemon=cfg_mod.DaemonConfig(notifications=False),
    )
    monkeypatch.setattr(cfg_mod, "load", lambda: fake_cfg)
    monkeypatch.setattr(daemon, "probe_remote_inventory", lambda owner: {})
    monkeypatch.setattr(daemon, "is_daemon_running", lambda lock_path=None: (True, os.getpid()))

    observed_during_sync: dict = {}

    def fake_bg_sync(**kw):
        observed_during_sync.update(daemon.load_daemon_state())
        daemon.status_daemon()
        return 0

    monkeypatch.setattr(daemon.sync_mod, "run_sync", fake_bg_sync)
    eng = daemon.DaemonEngine()
    assert eng.step(now_mono=1.0, now_wall=100.0) == 0

    assert observed_during_sync["pid"] == os.getpid()
    assert observed_during_sync["active_sync"] == "守护进程启动首轮对齐"
    out = capsys.readouterr().out
    assert f"PID {os.getpid()}" in out
    assert "正在同步 —— 守护进程启动首轮对齐" in out
    assert "尚无守护进程运行记录" not in out
    assert daemon.load_daemon_state()["active_sync"] is None


def test_foreground_sync_preempts_background_daemon_and_avoids_duplicate_resync(
    tmp_path: Path, monkeypatch, capsys,
):
    import threading
    import time
    from codesync import shadow_wip, sync as sync_mod

    root = tmp_path / "SyncRepos"
    repos: list[Path] = []
    for i in range(6):
        r = root / f"repo-{i}"
        (r / ".git").mkdir(parents=True)
        repos.append(r)

    fake_cfg = cfg_mod.Config(
        code_roots=[str(root)],
        auto_clone=cfg_mod.AutoCloneConfig(owner="me", target=str(root)),
        submodules=cfg_mod.SubmodulesConfig(recurse=False),
        daemon=cfg_mod.DaemonConfig(notifications=False),
    )
    monkeypatch.setattr(cfg_mod, "load", lambda: fake_cfg)
    monkeypatch.setattr(daemon, "probe_remote_inventory", lambda owner: {})
    monkeypatch.setattr(daemon, "is_daemon_running", lambda lock_path=None: (True, os.getpid()))

    first_started = threading.Event()
    bg_processed: list[str] = []
    fg_ran: list[str] = []

    def fake_sync_repo_shadow(repo: Path, **_kw):
        bg_processed.append(repo.name)
        first_started.set()
        time.sleep(0.25)
        return shadow_wip.ShadowRepoOutcome(repo=repo, ok=True)

    monkeypatch.setattr(shadow_wip, "sync_repo_shadow", fake_sync_repo_shadow)

    def fake_run_sync(*, daemon_mode: bool = False, **_kw) -> int:
        if daemon_mode:
            outcomes = shadow_wip.parallel_shadow_sync(
                repos, set(repos), max_workers=1,
            )
            if any(o.yielded for o in outcomes) or daemon.should_abort_background_sync():
                return daemon.DAEMON_YIELDED_RC
            return 0
        fg_ran.append("foreground")
        return 0

    monkeypatch.setattr(sync_mod, "_run_sync", fake_run_sync)

    eng = daemon.DaemonEngine()
    bg_thread = threading.Thread(target=lambda: eng.step(now_mono=1.0, now_wall=100.0))
    bg_thread.start()
    assert first_started.wait(timeout=3.0)

    rc = sync_mod.run_sync()
    bg_thread.join(timeout=3.0)

    assert rc == 0
    assert fg_ran == ["foreground"]
    # Background aborted remaining queued repos instead of running all 6!
    assert len(bg_processed) < len(repos)
    out = capsys.readouterr().out
    assert "正在通知后台让出同步锁并接管" in out
    assert "已接管同步锁" in out

    # Next daemon tick sees foreground completion and aligns baselines without re-running full sync!
    bg_full_reruns: list[str] = []
    monkeypatch.setattr(daemon.sync_mod, "run_sync", lambda **kw: bg_full_reruns.append("rerun") or 0)
    assert eng.step(now_mono=16.0, now_wall=115.0) == 0
    assert bg_full_reruns == []
    assert daemon.load_daemon_state()["last_detail"] == "前台同步已完成，已对齐本地基线"


def test_foreground_sync_lock_timeout_fails_closed(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "is_daemon_running", lambda lock_path=None: (True, 99999))
    with daemon.daemon_sync_mutex(timeout_sec=1.0) as held:
        assert held is True
        with daemon.acquire_foreground_sync_lock(timeout_sec=0.5) as fg_locked:
            assert fg_locked is False
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "等待后台守护进程释放同步锁超时" in combined
    assert not daemon._daemon_yield_file().exists()


def test_blocked_code_root_keeps_daemon_responsive_then_recovers(tmp_path: Path, monkeypatch):
    import threading

    root = tmp_path / "SyncRepos"
    root.mkdir()
    fake_cfg = cfg_mod.Config(
        code_roots=[str(root)],
        auto_clone=cfg_mod.AutoCloneConfig(owner="me", target=str(root)),
        daemon=cfg_mod.DaemonConfig(poll_seconds=15, notifications=False),
    )
    monkeypatch.setattr(cfg_mod, "load", lambda: fake_cfg)
    monkeypatch.setattr("codesync.updater.enforce_up_to_date", lambda *a, **k: True)
    monkeypatch.setattr(daemon, "ROOT_PROBE_TIMEOUT_SEC", 0.01)
    notes: list[str] = []
    monkeypatch.setattr(daemon, "send_desktop_notification", lambda t, m: notes.append(t) or True)
    full_syncs: list[str] = []
    monkeypatch.setattr(daemon.sync_mod, "run_sync", lambda **kw: full_syncs.append("full") or 0)
    monkeypatch.setattr(daemon, "probe_remote_inventory", lambda owner: {})

    hung = threading.Event()  # never set: simulates opendir blocked on a TCC prompt
    probes: list[threading.Event] = []
    monkeypatch.setattr(daemon, "_start_root_access_probe", lambda roots: probes.append(hung) or hung)

    eng = daemon.DaemonEngine()
    assert eng.step(now_mono=100.0, now_wall=1000.0) == 0
    assert eng.step(now_mono=115.0, now_wall=1015.0) == 0
    state = daemon.load_daemon_state()
    assert state["last_result"] == "waiting"
    assert "代码目录无响应" in state["last_detail"]
    assert full_syncs == []
    assert len(notes) == 1          # notified once, not every tick
    assert len(probes) == 1         # a still-blocked probe is not re-spawned

    hung.set()                      # user clicked "Allow"
    monkeypatch.setattr(daemon, "_start_root_access_probe", lambda roots: _set_event())
    assert eng.step(now_mono=130.0, now_wall=1030.0) == 0
    assert full_syncs == ["full"]


def _set_event():
    import threading
    ev = threading.Event()
    ev.set()
    return ev


def test_failed_shadow_flush_reports_failure(tmp_path, monkeypatch):
    root = tmp_path / "root"
    repo = root / "app"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "file").write_text("pending")
    cfg = cfg_mod.Config(code_roots=[str(root)], commit=cfg_mod.CommitConfig(mode="shadow"))
    monkeypatch.setattr(cfg_mod, "load", lambda: cfg)
    monkeypatch.setattr("codesync.updater.enforce_up_to_date", lambda *a, **k: True)
    monkeypatch.setattr(daemon.shadow_wip, "parallel_shadow_sync", lambda *a, **k: [
        daemon.shadow_wip.ShadowRepoOutcome(repo=repo, ok=False, detail="offline")
    ])
    assert daemon.flush_daemon() == 1


@pytest.mark.parametrize("stage", ["marker", "discovery", "sync"])
def test_inaccessible_checkout_retries_without_exiting_or_pruning(tmp_path, monkeypatch, stage):
    root = tmp_path / "root"
    project = root / "work"
    marker = project / ".git"
    marker.mkdir(parents=True)
    (marker / "HEAD").write_text("ref: refs/heads/main\n")
    (project / "edit").write_text("keep")
    cfg = cfg_mod.Config(
        code_roots=[str(root)], daemon=cfg_mod.DaemonConfig(notifications=False),
        submodules=cfg_mod.SubmodulesConfig(recurse=False),
    )
    monkeypatch.setattr(cfg_mod, "load", lambda: cfg)
    monkeypatch.setattr(daemon, "_probe_screen_locked", lambda: None)
    calls = []
    monkeypatch.setattr(daemon.sync_mod, "run_sync", lambda **kw: calls.append(True) or 0)
    engine = daemon.DaemonEngine()
    assert engine.step() == 0
    baseline = engine.repo_baselines.copy()
    key, = baseline
    engine.repo_last_change[key] = 1.0

    def denied(*a, **kw):
        raise PermissionError("secret-path")

    with monkeypatch.context() as m:
        if stage == "marker":
            original = Path.stat

            def probe(path, *a, **kw):
                if path == marker:
                    return denied()
                return original(path, *a, **kw)

            m.setattr(Path, "stat", probe)
        elif stage == "discovery":
            m.setattr(daemon.git_ops, "find_repos", denied)
        else:
            m.setattr(daemon.sync_mod, "run_sync", denied)
        assert engine.step(force_full=stage == "sync") == 2
        state = daemon.load_daemon_state()
        assert state["last_result"] == "error" and state["active_sync"] is None
        assert "PermissionError" in state["last_detail"] and "secret-path" not in state["last_detail"]
        assert state["pending_repos"] == ["work"] and engine.repo_baselines == baseline
        assert calls == [True] and not daemon.is_sync_mutex_locked()
    with daemon.daemon_sync_mutex(1) as acquired:
        assert acquired and engine.step() == 0 and calls == [True]
    assert engine.step() == 0 and calls == [True, True]
    assert daemon.load_daemon_state()["last_result"] == "ok"
    assert (project / "edit").read_text() == "keep"


def test_foreground_completion_cannot_postpone_live_receipt_sweep(tmp_path, monkeypatch):
    from codesync import continuity
    root = tmp_path / "Sources"
    root.mkdir()
    cfg = cfg_mod.Config(code_roots=[str(root)],
                         daemon=cfg_mod.DaemonConfig(continuous=True, linked_worktrees=True))
    clock = [1.0]
    monkeypatch.setattr(daemon, "_read_foreground_sync_wall", lambda: clock[0])
    monkeypatch.setattr(continuity, "current", lambda _: object())
    eng = daemon.DaemonEngine()
    eng.initialized = eng.initial_sync_completed = True
    eng.last_full_sync_mono = eng.last_remote_check_mono = 100
    eng.last_full_sync_at = "initial"
    full = []
    monkeypatch.setattr(eng, "_run_full_cycle", lambda cfg, reason, now: full.append(now) or 0)

    def tick(now):
        assert eng._step_inner(cfg=cfg, mono=now, debounce_sec=5, remote_sec=300,
                               wake_detected=False, force_full=False) == 0

    for moment in (1800, 2600, 3350, 3680):
        clock[0] += 1
        tick(moment)
    assert eng.last_full_sync_mono == 100 and eng.last_full_sync_at == "initial"
    assert not full
    tick(100 + daemon.FULL_SYNC_BACKSTOP_SEC)
    assert full == [100 + daemon.FULL_SYNC_BACKSTOP_SEC]
