"""Chinese argparse help: parser/formatter classes and help-subcommand output.

Kept out of cli.py so the parser definitions stay readable. Deliberately does
not use gettext or patch ``argparse._``: both are process-global side effects
(they would also translate other argparse users in the same process, e.g.
pytest plugins) and the set of strings we need is tiny.
"""
from __future__ import annotations

import argparse
import re
import sys

from codesync.status import visual_width


def _wrap_by_width(text: str, width: int) -> list[str]:
    """Greedy wrap that counts East-Asian wide chars as 2 columns.

    argparse's textwrap counts characters, so a Chinese help line would be
    printed at up to twice the terminal width. Breaks at spaces when possible,
    otherwise between any two characters (CJK has no spaces to break on).
    """
    width = max(width, 10)
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        current = ""
        for word in words:
            candidate = f"{current} {word}" if current else word
            if visual_width(candidate) <= width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # Hard-split a token that is wider than a whole line.
            while visual_width(word) > width:
                cut = 0
                used = 0
                for index, char in enumerate(word):
                    cell = visual_width(char)
                    if used + cell > width:
                        cut = index
                        break
                    used += cell
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


class ZhHelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Raw descriptions/epilogs, Chinese usage prefix, display-width wrapping."""

    def add_usage(self, usage, actions, groups, prefix=None):
        if prefix is None:
            prefix = "用法: "
        return super().add_usage(usage, actions, groups, prefix)

    def _split_lines(self, text, width):
        text = self._whitespace_matcher.sub(" ", text).strip()
        return _wrap_by_width(text, width)


_ERROR_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^the following arguments are required: (.+)$"), "缺少必需参数：{0}"),
    (re.compile(r"^unrecognized arguments: (.+)$"), "无法识别的参数：{0}"),
    (re.compile(r"^ambiguous option: (\S+) could match (.+)$"), "选项有歧义：{0} 可能是 {1}"),
    (re.compile(r"^argument (.+?): invalid choice: (.+?) \(choose from (.+)\)$"),
     "参数 {0}：无效的选项 {1}（可选：{2}）"),
    (re.compile(r"^argument (.+?): expected one argument$"), "参数 {0}：需要提供一个值"),
    (re.compile(r"^argument (.+?): expected at least one argument$"), "参数 {0}：至少需要提供一个值"),
    (re.compile(r"^argument (.+?): invalid int value: (.+)$"), "参数 {0}：不是有效的整数 {1}"),
    (re.compile(r"^argument (.+?): ignored explicit argument (.+)$"), "参数 {0}：不接受取值 {1}"),
    (re.compile(r"^argument (.+?): (.+)$"), "参数 {0}：{1}"),
)


def translate_error(message: str) -> str:
    """Translate the handful of argparse error messages users actually hit.

    Unknown wording (future Python versions) falls back to the original text
    rather than failing.
    """
    for pattern, template in _ERROR_PATTERNS:
        match = pattern.match(message)
        if match:
            return template.format(*match.groups())
    return message


class ZhArgumentParser(argparse.ArgumentParser):
    """ArgumentParser with Chinese section titles, -h text and error output.

    ``add_subparsers`` creates child parsers with the parent's class, so every
    subcommand (including nested ``trash`` commands) inherits this.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", ZhHelpFormatter)
        # No prefix matching: `sync --wor 3` silently ran a real sync as
        # `--workers 3`. Subparsers are built with this class, so they inherit it.
        kwargs.setdefault("allow_abbrev", False)
        add_help = kwargs.pop("add_help", True)
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self._positionals.title = "位置参数"
        self._optionals.title = "选项"
        if add_help:
            self.add_argument("-h", "--help", action="help", help="显示此帮助并退出")

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(
            2,
            f"codesync: 错误: {translate_error(message)}\n"
            f"运行 `{self.prog} --help` 查看说明。\n",
        )


def iter_subcommand_parsers(parser: argparse.ArgumentParser):
    """Yield (name, parser) for every subcommand, depth-first, nested included."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            seen: set[int] = set()
            for name, child in action.choices.items():
                if id(child) in seen:
                    continue  # aliases share one parser object
                seen.add(id(child))
                yield name, child
                for nested_name, nested in iter_subcommand_parsers(child):
                    yield f"{name} {nested_name}", nested


def print_help_command(parser: argparse.ArgumentParser, topic: list[str]) -> int:
    """Implement `codesync help [命令 [子命令]|all]`. No config, no network."""
    if not topic:
        parser.print_help()
        return 0
    commands = dict(iter_subcommand_parsers(parser))
    if topic == ["all"]:
        parser.print_help()
        for name, child in commands.items():
            if name == "help":
                continue
            print()
            print("=" * 60)
            print(f"codesync {name}")
            print("=" * 60)
            child.print_help()
        return 0
    key = " ".join(topic)
    child = commands.get(key)
    if child is None:
        available = "、".join(n for n in commands if " " not in n)
        print(f"codesync: 错误: 未知命令 {key!r}；可用命令：{available}、all", file=sys.stderr)
        return 2
    child.print_help()
    return 0
