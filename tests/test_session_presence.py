from __future__ import annotations

import os
from types import SimpleNamespace

from codesync import config, sessions


class Missing(Exception):
    pass


class Denied(Exception):
    pass


class App:
    def __init__(self, name, folder, *, binary="tool", active=True, owner="current"):
        self._name, self._folder, self._binary = name, folder, binary
        self._active, self.owner = active, owner

    def name(self):
        return self._name

    def exe(self):
        return str(self._binary)

    def cwd(self):
        if isinstance(self._folder, Exception):
            raise self._folder
        return str(self._folder)

    def uids(self):
        return SimpleNamespace(real=os.getuid() + int(self.owner != "current"))

    def username(self):
        return self.owner

    def is_running(self):
        return self._active


def backend(*apps):
    return SimpleNamespace(process_iter=lambda: apps, Error=Denied, NoSuchProcess=Missing,
                           Process=lambda: App("codesync", ""))


def test_only_open_managed_cli_tools_are_reported_without_paths(tmp_path):
    cfg = config.Config(code_roots=[str(tmp_path)])
    p = tmp_path / "pro"
    (p / ".git").mkdir(parents=True)
    (p / "sub").mkdir()
    (tmp_path / "dev-tools" / ".git").mkdir(parents=True)
    apps = backend(
        App("Codex.exe", p), App("codex", p / "sub"),
        App("2.1.35", p, binary=tmp_path / "claude" / "versions" / "2.1.35"),
        App("node", p), App("codex", tmp_path / "dev-tools"), App("claude", tmp_path.parent),
    )
    assert sessions.inspect(cfg, apps) == {"state": "ok", "projects": {"pro": ["claude", "codex"]}}


def test_presence_respects_ownership_exits_and_incomplete_evidence(tmp_path):
    cfg = config.Config(code_roots=[str(tmp_path)])
    p = tmp_path / "pro"
    (p / ".git").mkdir(parents=True)
    apps = [
        App("codex", p, active=False), App("claude", p, owner="other"),
        App("codex-code-mode-host.exe", p), App("2.1.35", p, binary=tmp_path / "versions" / "2.1.35"),
        App("claude", Missing()),
    ]
    assert sessions.inspect(cfg, backend(*apps)) == {"state": "ok", "projects": {}}
    assert sessions.inspect(cfg, backend(*apps, App("claude", Denied()), App("codex", ""))) == {
        "state": "partial", "projects": {},
    }
