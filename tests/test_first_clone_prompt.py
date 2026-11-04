"""New-machine first-clone prompt in the runtime preflight (v2.39.0)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from codesync import auth, cli, config, paths


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """Isolated config + state paths, an empty root, auto_clone pointing at it."""
    config_dir = tmp_path / ".config" / "codesync"
    config_dir.mkdir(parents=True)
    config_file = config_dir / "config.toml"
    state_file = config_dir / "known-repos.json"
    monkeypatch.setattr(paths, "config_dir", lambda: config_dir)
    monkeypatch.setattr(paths, "ensure_config_dir", lambda: config_dir)
    monkeypatch.setattr(paths, "config_file", lambda: config_file)
    monkeypatch.setattr(paths, "known_repos_file", lambda: state_file)
    monkeypatch.setattr(auth, "gh_available", lambda: True)
    monkeypatch.setattr(cli, "_can_prompt", lambda: True)
    monkeypatch.setattr("codesync.updater.report_pending_update", lambda: None)

    root = tmp_path / "SyncRepos"
    root.mkdir()

    def write(cfg: config.Config | None = None) -> bytes:
        cfg = cfg or config.Config(
            code_roots=[str(root)],
            auto_clone=config.AutoCloneConfig(owner="tinyvane", target=str(root)),
        )
        config_file.write_text(config._to_toml(cfg), encoding="utf-8")
        return config_file.read_bytes()

    def stale_known(names, *, under=root):
        state_file.write_text(json.dumps({
            "Known": list(names),
            "Repositories": {
                f"RID-{n}": {"name": n, "path": str(under / n), "owner": "tinyvane"}
                for n in names
            },
        }), encoding="utf-8")

    return {
        "root": root, "config_file": config_file, "state_file": state_file,
        "write": write, "stale_known": stale_known, "tmp": tmp_path,
    }


def _answers(monkeypatch, *values):
    prompts: list[str] = []
    queue = list(values)

    def fake_input(prompt=""):
        prompts.append(prompt)
        if not queue:
            raise AssertionError(f"unexpected prompt: {prompt}")
        value = queue.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


def _args(*argv):
    return cli._build_parser().parse_args(list(argv))


@pytest.mark.parametrize("answer", ["y", "yes", "是", "Y"])
def test_explicit_yes_allows_first_clone(machine, monkeypatch, capsys, answer):
    original = machine["write"]()
    prompts = _answers(monkeypatch, answer)
    args = _args("sync")
    assert cli._ensure_runtime_config(args) is True
    assert args.allow_empty is True
    assert args.rebaseline is False  # no state file → first_run, nothing to rebuild
    assert len(prompts) == 1
    assert "tinyvane" in prompts[0] and str(machine["root"]) in prompts[0]
    assert "[y/N]" in prompts[0]
    out = capsys.readouterr().out
    assert "新机器首次同步" in out
    assert "当前已配置的同步路径不可用" not in out
    assert machine["config_file"].read_bytes() == original


def test_stale_known_yes_also_rebaselines(machine, monkeypatch, capsys):
    machine["write"]()
    machine["stale_known"](["a", "b", "c"])
    _answers(monkeypatch, "y")
    args = _args("sync")
    assert cli._ensure_runtime_config(args) is True
    assert args.allow_empty is True
    assert args.rebaseline is True
    out = capsys.readouterr().out
    assert "本机曾记录 3 个仓库" in out
    assert "重建本机仓库清单" in out
    assert "其中 3 个以前就在上述目录下" in out


def test_stale_known_elsewhere_does_not_claim_same_directory(machine, monkeypatch, capsys):
    machine["write"]()
    machine["stale_known"](["a"], under=machine["tmp"] / "other-drive")
    _answers(monkeypatch, "y")
    assert cli._ensure_runtime_config(_args("sync")) is True
    out = capsys.readouterr().out
    assert "本机曾记录 1 个仓库" in out
    assert "以前就在上述目录下" not in out


@pytest.mark.parametrize("decline", ["", "n", "no", "rebaseline", EOFError()])
def test_anything_but_yes_falls_back_to_repair(machine, monkeypatch, capsys, decline):
    original = machine["write"]()
    # Second answer declines the existing code_roots repair prompt.
    prompts = _answers(monkeypatch, decline, "n")
    args = _args("sync")
    assert cli._ensure_runtime_config(args) is False
    assert args.allow_empty is False and args.rebaseline is False
    assert len(prompts) == 2
    assert "克隆" in prompts[0]
    assert "code_roots" in prompts[1]
    out = capsys.readouterr().out
    assert "未克隆" in out
    assert "codesync sync --allow-empty" in out
    assert machine["config_file"].read_bytes() == original


def _assert_no_offer(monkeypatch, args, capsys, expected_hint):
    prompts = _answers(monkeypatch, "n")
    assert cli._ensure_runtime_config(args) is False
    assert len(prompts) == 1 and "code_roots" in prompts[0]
    if expected_hint:
        assert expected_hint in capsys.readouterr().out


def test_no_offer_without_auto_clone(machine, monkeypatch, capsys):
    machine["write"](config.Config(code_roots=[str(machine["root"])]))
    _assert_no_offer(monkeypatch, _args("sync"), capsys, "codesync init")


def test_no_offer_when_target_outside_roots(machine, monkeypatch, capsys):
    machine["write"](config.Config(
        code_roots=[str(machine["root"])],
        auto_clone=config.AutoCloneConfig(owner="tinyvane", target=str(machine["tmp"] / "x")),
    ))
    _assert_no_offer(monkeypatch, _args("sync"), capsys, "不在 code_roots 中")


def test_target_matching_is_case_and_separator_insensitive_on_windows(machine, monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows path normalization")
    machine["write"](config.Config(
        code_roots=[str(machine["root"])],
        auto_clone=config.AutoCloneConfig(
            owner="tinyvane", target=str(machine["root"]).upper().replace("\\", "/") + "/",
        ),
    ))
    _answers(monkeypatch, "y")
    assert cli._ensure_runtime_config(_args("sync")) is True


def test_no_offer_without_gh(machine, monkeypatch, capsys):
    machine["write"]()
    monkeypatch.setattr(auth, "gh_available", lambda: False)
    _assert_no_offer(monkeypatch, _args("sync"), capsys, "gh")


def test_no_offer_with_corrupt_state(machine, monkeypatch, capsys):
    machine["write"]()
    machine["state_file"].write_text("{not json", encoding="utf-8")
    _assert_no_offer(monkeypatch, _args("sync"), capsys, "无法读取本机仓库状态")


def test_no_offer_for_status(machine, monkeypatch, capsys):
    machine["write"]()
    _assert_no_offer(monkeypatch, _args("sync", "--status"), capsys, None)


def test_no_offer_when_root_missing(machine, monkeypatch, capsys):
    machine["write"]()
    machine["root"].rmdir()
    _assert_no_offer(monkeypatch, _args("sync"), capsys, "目录不存在")


def test_no_offer_when_any_root_has_projects(machine, monkeypatch):
    other = machine["tmp"] / "other"
    (other / "repo" / ".git").mkdir(parents=True)
    machine["write"](config.Config(
        code_roots=[str(machine["root"]), str(other)],
        auto_clone=config.AutoCloneConfig(owner="tinyvane", target=str(machine["root"])),
    ))
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("no prompt expected"))
    assert cli._ensure_runtime_config(_args("sync")) is True


@pytest.mark.parametrize("command", ["pull", "push"])
def test_pull_push_never_offer_clone_and_point_to_sync(machine, monkeypatch, capsys, command):
    machine["write"]()
    prompts = _answers(monkeypatch, "n")
    assert cli._ensure_runtime_config(_args(command)) is False
    assert len(prompts) == 1 and "code_roots" in prompts[0]
    out = capsys.readouterr().out
    assert "不会从 GitHub 克隆" in out
    assert "codesync sync" in out


@pytest.mark.parametrize("command", ["pull", "push"])
def test_pull_push_noninteractive_hint(machine, monkeypatch, capsys, command):
    machine["write"]()
    monkeypatch.setattr(cli, "_can_prompt", lambda: False)
    monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: pytest.fail("network"))
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("no prompt"))
    assert cli.main([command]) == 2
    assert "不会从 GitHub 克隆" in capsys.readouterr().out


def test_noninteractive_sync_unchanged_and_hints(machine, monkeypatch, capsys):
    original = machine["write"]()
    machine["stale_known"](["a"])
    monkeypatch.setattr(cli, "_can_prompt", lambda: False)
    monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: pytest.fail("network"))
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("no prompt"))
    assert cli.main(["sync"]) == 2
    out = capsys.readouterr().out
    assert "codesync sync --allow-empty" in out
    assert "codesync sync --rebaseline" in out
    assert "看起来是新机器" in out
    assert machine["config_file"].read_bytes() == original


def test_end_to_end_yes_passes_rebaseline_to_run_sync(machine, monkeypatch):
    machine["write"]()
    machine["stale_known"](["a", "b"])
    _answers(monkeypatch, "是")
    calls: list[dict] = []
    monkeypatch.setattr("codesync.sync.run_sync", lambda **kw: calls.append(kw) or 0)
    monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: None)
    assert cli.main(["sync"]) == 0
    assert calls and calls[-1]["rebaseline"] is True and calls[-1]["interactive"] is True


def test_first_run_wizard_then_clone_prompt_in_same_call(machine, monkeypatch, capsys):
    target = machine["tmp"] / "home" / "SyncRepos"
    assert not machine["config_file"].exists()

    def fake_wizard():
        target.mkdir(parents=True)
        machine["write"](config.Config(
            code_roots=[str(target)],
            auto_clone=config.AutoCloneConfig(owner="tinyvane", target=str(target)),
        ))
        return True

    monkeypatch.setattr("codesync.wizard.run_first_run_wizard", fake_wizard)
    prompts = _answers(monkeypatch, "y")
    args = _args("sync")
    assert cli._ensure_runtime_config(args) is True
    assert args.allow_empty is True
    assert len(prompts) == 1 and str(target) in prompts[0]


def test_wizard_wording_mentions_first_clone_confirmation():
    source = Path(cli.__file__).with_name("wizard.py").read_text(encoding="utf-8")
    assert "继续跑 sync" not in source
    assert "接下来会请你确认" not in source  # not true for init / pull / non-interactive
    assert "之后在交互终端运行 codesync sync 时" in source


def test_ctrl_c_at_clone_prompt_cancels_without_repair(machine, monkeypatch, capsys):
    original = machine["write"]()
    prompts = _answers(monkeypatch, KeyboardInterrupt())
    args = _args("sync")
    with pytest.raises(cli._PreflightCancelled):
        cli._ensure_runtime_config(args)
    assert len(prompts) == 1 and "克隆" in prompts[0]
    assert args.allow_empty is False and args.rebaseline is False
    out = capsys.readouterr().out
    assert "已取消" in out
    assert "当前已配置的同步路径不可用" not in out
    assert machine["config_file"].read_bytes() == original


def test_stale_known_counts_only_known_repos_under_roots(machine, monkeypatch, capsys):
    machine["write"]()
    machine["stale_known"](["a", "b"])
    data = json.loads(machine["state_file"].read_text(encoding="utf-8"))
    # A record outside Known and one under another root must not be counted.
    data["Repositories"]["RID-x"] = {"name": "x", "path": str(machine["root"] / "x")}
    data["Repositories"]["RID-b2"] = {"name": "b", "path": str(machine["root"] / "b")}
    machine["state_file"].write_text(json.dumps(data), encoding="utf-8")
    _answers(monkeypatch, "y")
    assert cli._ensure_runtime_config(_args("sync")) is True
    assert "其中 2 个以前就在上述目录下" in capsys.readouterr().out


def test_no_publish_with_unpublished_dirs_is_not_a_new_machine(machine, monkeypatch, capsys):
    machine["write"]()
    (machine["root"] / "notes").mkdir()
    (machine["root"] / "notes" / "todo.txt").write_text("x", encoding="utf-8")
    _assert_no_offer(monkeypatch, _args("sync", "--no-publish"), capsys, "不像新机器")


def test_no_publish_on_truly_empty_root_still_offers(machine, monkeypatch):
    machine["write"]()
    _answers(monkeypatch, "y")
    args = _args("sync", "--no-publish")
    assert cli._ensure_runtime_config(args) is True
    assert args.allow_empty is True


def test_same_path_relative_and_missing(tmp_path, monkeypatch):
    (tmp_path / "root").mkdir()
    monkeypatch.chdir(tmp_path)
    assert cli._same_path("root", tmp_path / "root")
    assert cli._same_path(tmp_path / "root" / ".." / "root", tmp_path / "root")
    assert cli._same_path("missing", tmp_path / "missing")
    assert not cli._same_path(tmp_path / "root", tmp_path / "other")


def test_same_path_follows_symlinks(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert cli._same_path(link, real)


def test_ctrl_c_at_clone_prompt_exits_130(machine, monkeypatch):
    machine["write"]()
    _answers(monkeypatch, KeyboardInterrupt())
    monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: pytest.fail("network"))
    assert cli.main(["sync"]) == 130


def test_no_publish_recheck_error_is_not_treated_as_empty(machine, monkeypatch, capsys):
    machine["write"]()
    real = config.project_root_problems

    def flaky(cfg, *, include_unpublished):
        if include_unpublished:
            return [config.CodeRootProblem(str(machine["root"]), machine["root"],
                                           "项目目录无法检查: boom")]
        return real(cfg, include_unpublished=include_unpublished)

    monkeypatch.setattr(config, "project_root_problems", flaky)
    _assert_no_offer(monkeypatch, _args("sync", "--no-publish"), capsys, "复查同步目录时出错")
