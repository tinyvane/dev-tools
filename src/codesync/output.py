from __future__ import annotations

import os
import sys


def _enable_windows_vt() -> bool:
    """Enable ANSI escape processing in the Windows console. Windows Terminal
    interprets VT natively, but classic conhost (PowerShell 5.1 / cmd default
    on Win10) does NOT unless ENABLE_VIRTUAL_TERMINAL_PROCESSING is set — our
    color codes would print as `←[36m` garbage there. Returns True if ANSI can
    be used. No-op (True) on non-Windows."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        ok = True
        for std_handle in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            h = kernel32.GetStdHandle(std_handle)
            mode = ctypes.c_uint32()
            if not kernel32.GetConsoleMode(h, ctypes.byref(mode)):
                continue  # not a console (redirected) — isatty() gates that case
            if not kernel32.SetConsoleMode(h, mode.value | 0x0004):  # ..._VT_PROCESSING
                ok = False
        return ok
    except Exception:
        return False  # can't enable → emit plain text rather than escape garbage


def _stream_isatty(stream: object) -> bool:
    if stream is None:
        return False
    try:
        return bool(stream.isatty())  # type: ignore[attr-defined]
    except Exception:
        return False


_NO_COLOR = (bool(os.environ.get("NO_COLOR"))
             or not _stream_isatty(sys.stdout)
             or not _enable_windows_vt())

_COLORS = {
    "reset": "\x1b[0m",
    "bold": "\x1b[1m",
    "dim": "\x1b[2m",
    "red": "\x1b[31m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "blue": "\x1b[34m",
    "magenta": "\x1b[35m",
    "cyan": "\x1b[36m",
    "gray": "\x1b[90m",
}


def _wrap(text: str, color: str) -> str:
    if _NO_COLOR:
        return text
    return f"{_COLORS[color]}{text}{_COLORS['reset']}"


def _safe_print(text: str = "", *, err_stream: bool = False) -> None:
    target = sys.stderr if err_stream else sys.stdout
    if target is None:
        return
    try:
        print(text, file=target, flush=True)
    except OSError:
        pass


# flush=True everywhere: subprocess child writes directly to stdout/stderr and
# would otherwise appear *before* our buffered prints.
def section(msg: str) -> None:
    _safe_print()
    _safe_print(_wrap(f"▸ {msg}", "cyan"))


def info(msg: str) -> None:
    _safe_print(msg)


def detail(msg: str) -> None:
    _safe_print(_wrap(f"  {msg}", "gray"))


def good(msg: str) -> None:
    _safe_print(_wrap(f"  {msg}", "green"))


def warn(msg: str) -> None:
    _safe_print(_wrap(f"  ⚠ {msg}", "yellow"))


def err(msg: str) -> None:
    _safe_print(_wrap(f"  ✗ {msg}", "red"), err_stream=True)


def hilite(msg: str, color: str = "cyan") -> str:
    return _wrap(msg, color)
