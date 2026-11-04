"""Chinese CLI help (v2.39.0): every command and argument documented in Chinese."""
from __future__ import annotations

import argparse
import re

import pytest

from codesync import cli
from codesync.cli_help import iter_subcommand_parsers, translate_error
from codesync.status import visual_width

CJK = re.compile(r"[一-鿿]")
# Deprecated no-op kept only for old scripts; the only argument allowed to hide.
HIDDEN_OK = {"--push"}
ENGLISH_TITLES = ("usage:", "options:", "positional arguments:", "optional arguments:")


@pytest.fixture
def parser():
    return cli._build_parser()


def _all_parsers(parser):
    yield "codesync", parser
    yield from iter_subcommand_parsers(parser)


def _subparsers_action(parser):
    return next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))


def test_every_argument_has_chinese_help(parser):
    for name, p in _all_parsers(parser):
        for action in p._actions:
            if isinstance(action, argparse._SubParsersAction):
                continue
            label = action.option_strings[0] if action.option_strings else action.dest
            if action.help == argparse.SUPPRESS:
                assert set(action.option_strings) & HIDDEN_OK, f"{name} {label} is hidden"
                continue
            assert action.help and CJK.search(action.help), f"{name} {label}: {action.help!r}"


def test_every_subcommand_has_chinese_summary_and_description(parser):
    def check(p, prefix):
        for action in p._actions:
            if not isinstance(action, argparse._SubParsersAction):
                continue
            for choice in action._choices_actions:
                assert CJK.search(choice.help or ""), f"{prefix} {choice.dest}"
            for name, child in action.choices.items():
                assert CJK.search(child.description or ""), f"{prefix} {name}"
                check(child, f"{prefix} {name}")
    check(parser, "codesync")


@pytest.mark.parametrize("columns", ["80", "120"])
def test_help_has_no_english_titles_and_fits_width(parser, monkeypatch, columns):
    monkeypatch.setenv("COLUMNS", columns)
    for name, p in _all_parsers(cli._build_parser()):
        text = p.format_help()
        for title in ENGLISH_TITLES:
            assert title not in text, f"{name}: {title}"
        assert "用法" in text
        for line in text.splitlines():
            assert visual_width(line) <= int(columns), f"{name}: {line!r}"


def test_top_level_lists_every_subcommand(parser):
    text = parser.format_help()
    for name in _subparsers_action(parser).choices:
        assert re.search(rf"^\s+{re.escape(name)}\s", text, re.M), name
    assert "help" in _subparsers_action(parser).choices
    assert "常用场景" in text and "codesync help all" in text


def test_sync_help_documents_first_clone_flags(parser):
    text = _subparsers_action(parser).choices["sync"].format_help()
    for needle in ("--allow-empty", "--rebaseline", "新机器", "--no-push", "--status"):
        assert needle in text
    assert "DB" not in text
    assert "--push " not in text.replace("--no-push", "")


def test_deprecated_push_flag_still_parses(parser):
    assert parser.parse_args(["sync", "--push"]).push is True


def test_main_help_exits_zero_in_chinese(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "用法" in out and "usage:" not in out


@pytest.mark.parametrize("argv", [["sync", "--bogus"], ["sync", "--workers"], ["rename"], ["nope"]])
def test_argument_errors_are_chinese(capsys, argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "错误" in err and "用法" in err
    assert "error:" not in err


def test_translate_error_falls_back_to_original():
    assert translate_error("something new from python 3.99") == "something new from python 3.99"
    assert translate_error("unrecognized arguments: --x") == "无法识别的参数：--x"
    assert translate_error("ambiguous option: --no could match --no-push, --no-publish") == (
        "选项有歧义：--no 可能是 --no-push, --no-publish"
    )


def test_invocations_are_ascii_so_help_columns_align(parser):
    # argparse pads by len(), not display width: a CJK metavar shifts the column.
    for name, p in _all_parsers(parser):
        formatter = p._get_formatter()
        for action in p._actions:
            if isinstance(action, argparse._SubParsersAction) or action.help == argparse.SUPPRESS:
                continue
            invocation = formatter._format_action_invocation(action)
            assert not CJK.search(invocation), f"{name}: {invocation}"


@pytest.mark.parametrize("argv", [["sync", "--wor", "3"], ["sync", "--no"], ["--upd"]])
def test_abbreviated_options_are_rejected(capsys, monkeypatch, argv):
    monkeypatch.setattr(cli, "_ensure_runtime_config", lambda args: pytest.fail("ran"))
    monkeypatch.setattr("codesync.updater.report_pending_update", lambda: None)
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
    assert "无法识别的参数" in capsys.readouterr().err


@pytest.fixture
def no_preflight(monkeypatch):
    monkeypatch.setattr(cli, "_ensure_runtime_config", lambda args: pytest.fail("preflight"))
    monkeypatch.setattr(cli, "_configure_ssh_if_needed", lambda args: pytest.fail("ssh"))
    monkeypatch.setattr("codesync.updater.report_pending_update", lambda: None)


def test_help_subcommand_matches_dash_help(no_preflight, capsys):
    assert cli.main(["help", "sync"]) == 0
    via_help = capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["sync", "--help"])
    assert via_help == capsys.readouterr().out


def test_help_without_topic_is_top_level(no_preflight, capsys):
    assert cli.main(["help"]) == 0
    assert "常用场景" in capsys.readouterr().out


def test_help_nested_and_all(no_preflight, capsys, parser):
    assert cli.main(["help", "trash", "purge"]) == 0
    assert "永久删除" in capsys.readouterr().out
    assert cli.main(["help", "all"]) == 0
    out = capsys.readouterr().out
    for name, _ in iter_subcommand_parsers(parser):
        if name != "help":
            assert f"codesync {name}\n" in out, name


def test_help_unknown_topic(no_preflight, capsys):
    assert cli.main(["help", "bogus"]) == 2
    assert "未知命令" in capsys.readouterr().err


def test_help_is_config_free(parser):
    assert cli._uses_code_roots(parser.parse_args(["help"])) is False
    assert cli._needs_ssh(parser.parse_args(["help", "sync"])) is False


def test_local_only_help_admits_it_still_pushes(parser):
    # --local-only leaves the GitHub repo un-renamed/un-archived, but
    # _push_before_trash still auto-commits and pushes first.
    text = _subparsers_action(parser).choices["delete"].format_help()
    flat = re.sub(r"\s+", "", text)
    assert "推送" in flat and "保持不动" not in flat
    assert "只动本地" not in parser.format_help()
