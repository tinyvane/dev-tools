"""Parse `.codesyncignore` inside `code_roots` for Dropbox-style exclusions.

Each non-empty, non-comment line in `<code_root>/.codesyncignore` names a
top-level project directory or root-level loose file (exact name or `fnmatch`
pattern such as `tmp-*` or `*.bak`) that codesync should leave alone.
"""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from pathlib import Path

CODESYNC_IGNORE_FILENAME = ".codesyncignore"


@dataclass(frozen=True)
class RootIgnoreRules:
    patterns: tuple[str, ...] = ()

    def matches(self, name: str) -> bool:
        if not name or not self.patterns:
            return False
        folded = name.casefold()
        for pat in self.patterns:
            clean = pat.rstrip("/")
            if not clean:
                continue
            if clean.casefold() == folded:
                return True
            if fnmatch.fnmatchcase(folded, clean.casefold()):
                return True
        return False


def read_root_ignore(root: Path) -> RootIgnoreRules:
    """Read `<root>/.codesyncignore` safely without following symlinks."""
    ignore_file = root / CODESYNC_IGNORE_FILENAME
    try:
        if ignore_file.is_symlink() or not ignore_file.is_file():
            return RootIgnoreRules()
        text = ignore_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return RootIgnoreRules()

    patterns: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Only top-level names/globs are meaningful at code_root level.
        normalized = line.replace("\\", "/").strip("/")
        if not normalized or "/" in normalized or normalized in {".", ".."}:
            continue
        if normalized not in patterns:
            patterns.append(normalized)
    return RootIgnoreRules(tuple(patterns))


def combined_ignored_names(
    roots: list[Path], configured_skip: set[str] | list[str] | tuple[str, ...] = (),
) -> tuple[set[str], list[RootIgnoreRules]]:
    """Return literal skip names plus per-root pattern matchers."""
    skip = {str(x) for x in configured_skip if str(x)}
    rules = [read_root_ignore(root) for root in roots if root.is_dir()]
    for rule in rules:
        for pat in rule.patterns:
            clean = pat.rstrip("/")
            if clean and not any(ch in clean for ch in "*?[]"):
                skip.add(clean)
    return skip, rules


def is_ignored_in_roots(
    name: str,
    roots: list[Path],
    configured_skip: set[str] | list[str] | tuple[str, ...] = (),
) -> bool:
    folded = name.casefold()
    if any(str(s).casefold() == folded for s in configured_skip):
        return True
    return any(read_root_ignore(root).matches(name) for root in roots if root.is_dir())
