"""Optional project-scoped presence for handoff clients.

No terminal text, command lines, environment, window titles, paths or process
identifiers are returned. A matching current directory is evidence of a
process, not of typing, an open GUI window, or unsaved editor buffers.
"""
from __future__ import annotations

import os
from pathlib import Path
import re

from codesync import checkpoint, config, workarea


def _agent(process) -> str | None:
    name = process.name().casefold().removesuffix(".exe")
    if name in ("codex", "claude"):
        return name
    # A native installation can run a versioned Claude binary on macOS.
    if re.fullmatch(r"\d+\.\d+\.\d+", name):
        executable = Path(process.exe())
        if executable.parent.name == "versions" and executable.parent.parent.name == "claude":
            return "claude"
    return None


def inspect(cfg: config.Config, backend=None) -> dict:
    if backend is None:
        try:
            import psutil as backend
        except (ImportError, OSError):
            return {"state": "unavailable"}
    roots = [(root, root.resolve(strict=True)) for root in cfg.code_roots_expanded]
    by_project: dict[str, set[str]] = {}
    partial = False
    user = os.getuid() if hasattr(os, "getuid") else None
    # Ignore unrelated system processes, including agent helpers and servers.
    for process in backend.process_iter():
        try:
            tool = _agent(process)
            if not tool:
                continue
            if user is not None and process.uids().real != user:
                continue
            if user is None and process.username().casefold() != backend.Process().username().casefold():
                continue
            raw = process.cwd()
            if not raw or not Path(raw).is_absolute():
                partial = True
                continue
            cwd = Path(raw).resolve(strict=True)
            if not process.is_running():
                continue
            for root, real in roots:
                if not cwd.is_relative_to(real) or cwd == real:
                    continue
                base, parts = workarea.split(root, cwd.relative_to(real).parts)
                name = parts[0]
                if (checkpoint.managed(cfg, base / name)
                        and sum(os.path.lexists(parent / name) for r, _ in roots
                                for parent in (r, r / workarea.AREA)) == 1):
                    by_project.setdefault(name, set()).add(tool)
        except backend.NoSuchProcess:
            continue
        except (backend.Error, OSError, RuntimeError, ValueError, AttributeError, NotImplementedError):
            partial = True
    return {"state": "partial" if partial else "ok",
            "projects": {name: sorted(tools) for name, tools in by_project.items()}}
