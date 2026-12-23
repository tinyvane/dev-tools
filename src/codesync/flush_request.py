"""A fixed local request to flush managed drafts with the running daemon.

The client may create one empty marker in its own CodeSync directory. No
parameters, executable names, credentials or user-selected paths cross this
boundary. The marker is exclusive and tied to one turn of one daemon process.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
from typing import Callable

from codesync import paths


_FRESH = 12.0
_WAIT = 115.0
_RESULTS = ("ok", "busy", "expired", "failed")


def _path(ticket: str) -> Path:
    if not isinstance(ticket, str) or not re.fullmatch("[0-9a-f]{32}", ticket):
        raise ValueError("invalid flush ticket")
    return paths.config_dir() / (".flush-" + ticket + ".request")


def _empty_file(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_size == 0
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _discard(marker: Path) -> None:
    try:
        if _empty_file(marker.lstat()):
            marker.unlink()
    except OSError:
        pass


class Inbox:
    def __init__(self):
        self.ticket = secrets.token_hex(16)
        self.previous = ""
        self.result = ""
        self.running = False

    def snapshot(self) -> dict:
        return dict(ticket=self.ticket, running=self.running, previous=self.previous, result=self.result)

    def pending(self) -> bool:
        try:
            _path(self.ticket).lstat()
            return True
        except OSError:
            return False

    def serve(self, persist: Callable[[], None], flush: Callable[[], int], *, busy: bool) -> None:
        marker = _path(self.ticket)
        try:
            info = marker.lstat()
        except OSError:
            return
        result = "failed"
        try:
            if not _empty_file(info) or not -1 <= time.time() - info.st_mtime <= _FRESH:
                result = "expired"
            elif busy:
                result = "busy"
            else:
                self.running = True
                persist()
                # A caller may have timed out while we were publishing the acknowledgement.
                current = marker.lstat()
                if (os.path.samestat(info, current) and _empty_file(current)
                        and -1 <= time.time() - current.st_mtime <= _FRESH):
                    rc = flush()
                    result = "ok" if type(rc) is int and rc == 0 else "failed"
        except Exception:
            # A failed optional request must not stop continuous saving or
            # include potentially sensitive command output in the response.
            result = "failed"
        finally:
            self.running = False
            self.previous, self.result = self.ticket, result
            self.ticket = secrets.token_hex(16)
            _discard(marker)
            persist()


def request() -> str:
    from codesync import daemon

    # Serialize readers too. A caller paused between the state read and the
    # exclusive create must never reuse a second caller's completed turn.
    with daemon.DaemonSingleInstanceLock(paths.config_dir() / "request-flush.lock") as acquired:
        return _request_locked() if acquired else "busy"


def _request_locked() -> str:
    from codesync import daemon

    live, pid = daemon.is_daemon_running()
    state = daemon.load_daemon_state()
    channel = state.get("manual_flush")
    if (not live or type(pid) is not int or pid <= 0 or state.get("pid") != pid
            or not isinstance(channel, dict) or daemon._daemon_stop_file().exists()):
        return "unavailable"
    if channel.get("running") is not False or state.get("active_sync") or daemon.is_sync_mutex_locked():
        return "busy"
    ticket = channel.get("ticket")
    marker = _path(ticket)
    if channel.get("previous") == ticket:
        return "unavailable"
    try:
        marker.open("xb").close()
    except FileExistsError:
        return "busy"
    start = time.monotonic()
    try:
        while time.monotonic() - start < _WAIT:
            state = daemon.load_daemon_state()
            current = state.get("manual_flush")
            if state.get("pid") != pid or not isinstance(current, dict):
                break
            if current.get("previous") == ticket and current.get("ticket") != ticket:
                _path(current.get("ticket"))
                # A second client could have read this same ticket, stalled,
                # then created its marker after the first request finished.
                # Only a consumed marker can own the matching result.
                try:
                    marker.lstat()
                except FileNotFoundError:
                    pass
                else:
                    return "unconfirmed"
                result = current.get("result")
                return result if result in _RESULTS else "unconfirmed"
            if current.get("ticket") != ticket:
                break
            if current.get("running") is not True and time.monotonic() - start > _FRESH:
                break
            time.sleep(0.2)
    finally:
        _discard(marker)
    return "unconfirmed"


def run() -> int:
    try:
        result = request()
    except (OSError, ValueError):
        result = "unavailable"
    print(json.dumps({"flush": result}, separators=(",", ":")))
    return 0 if result == "ok" else 1
