"""Optional OS file events. Events are hints; Git remains the source of truth.

No network calls in callbacks. On overflow, root changes or a missing API,
request a full reconciliation and keep the ordinary signature poll alive.
"""
from __future__ import annotations

import ctypes as ct
from collections.abc import Callable
import os
from pathlib import Path
import select
import struct
import sys
from threading import Event

from codesync import workarea

Notify = Callable[[Path | None], None]
_SKIP_DIRS = frozenset({
    "node_modules", ".venv", "venv", "__pycache__", ".next", ".tox", ".gradle",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".codesync-trash",
})


def useful(parts: tuple[str, ...]) -> bool:
    if parts and parts[0] == workarea.AREA:
        if len(parts) < 2 or not workarea.branch(parts[1]):
            return False
        parts = parts[1:]
    if not parts or parts[0].startswith("."):
        return False
    if ".git" in parts:
        # A repo's HEAD and index are real changes. Git object creation,
        # remote tracking updates, logs and index.lock noise must not loop.
        offset = parts.index(".git")
        tail = parts[offset + 1:]
        if tail[:1] == ("worktrees",):
            tail = tail[2:]
        # Windows reports a directory timestamp on each private fetch.
        # A new checkout also creates HEAD or a gitdir backlink.
        return (tail in (("index",), ("HEAD",), ("gitdir",))
                or tail[:2] == ("refs", "heads") and not tail[-1].endswith(".lock"))
    return not any(part in _SKIP_DIRS for part in parts[:-1])


def _linux(root: Path, notify: Notify, stop: Event, ready: Event) -> None:
    libc = ct.CDLL(None, use_errno=True)
    libc.inotify_init1.argtypes = [ct.c_int]
    libc.inotify_add_watch.argtypes = [ct.c_int, ct.c_char_p, ct.c_uint32]
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0:
        raise OSError(ct.get_errno(), "inotify")
    watches: dict[int, Path] = {}
    # CLOSE_WRITE | ATTRIB | MOVED_FROM/TO | CREATE | DELETE | DELETE_SELF
    # | MOVE_SELF | MODIFY | ONLYDIR | DONT_FOLLOW
    mask = 0x00000FCE | 0x03000000

    def add(directory: Path) -> None:
        pending = [directory]
        while pending and not stop.is_set():
            base = pending.pop()
            rel = base.relative_to(root).parts
            if rel and rel[0] == workarea.AREA:
                if len(rel) >= 2 and not workarea.branch(rel[1]):
                    continue
            elif rel and rel[0].startswith("."):
                continue
            if rel and base.name in _SKIP_DIRS:
                continue
            if ".git" in rel:
                tail = rel[rel.index(".git") + 1:]
                if tail and not (tail in (("refs",), ("worktrees",)) or
                                 tail[:2] == ("refs", "heads") or
                                 tail[0] == "worktrees" and len(tail) == 2):
                    continue
            wid = libc.inotify_add_watch(fd, os.fsencode(base), mask)
            if wid < 0:
                err = ct.get_errno()
                if base != root and err in (2, 20, 40):  # directory moved during scan
                    continue
                raise OSError(err, "inotify_add_watch")
            watches[wid] = base
            try:
                with os.scandir(base) as entries:
                    pending.extend(Path(e.path) for e in entries if e.is_dir(follow_symlinks=False))
            except FileNotFoundError:
                continue

    try:
        add(root)
        ready.set()
        while not stop.is_set():
            if not select.select([fd], [], [], 0.5)[0]:
                continue
            block = os.read(fd, 256 * 1024)
            offset = 0
            while offset < len(block):
                wid, flags, _, size = struct.unpack_from("iIII", block, offset)
                offset += 16
                name = os.fsdecode(block[offset:offset + size].split(b"\0", 1)[0])
                offset += size
                if flags & 0x4000:  # IN_Q_OVERFLOW, including new directories
                    notify(None)
                    add(root)
                    continue
                if flags & 0x8000:
                    watches.pop(wid, None)
                    continue
                base = watches.get(wid)
                if not base:
                    continue
                if base == root and flags & 0xC00:
                    raise OSError("watch root moved")
                path = base / name
                if flags & 0x40000000 and flags & 0x180:
                    add(path)
                if useful(path.relative_to(root).parts):
                    notify(path)
    finally:
        os.close(fd)


def _windows(root: Path, notify: Notify, stop: Event, ready: Event) -> None:
    from ctypes import wintypes as wt

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
    create.restype = wt.HANDLE
    read = kernel.ReadDirectoryChangesW
    read.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, wt.BOOL, wt.DWORD,
                     ct.POINTER(wt.DWORD), wt.LPVOID, wt.LPVOID]
    class Overlapped(ct.Structure):
        _fields_ = [("internal", ct.c_size_t), ("high", ct.c_size_t), ("offset", wt.DWORD),
                    ("offset_high", wt.DWORD), ("event", wt.HANDLE)]

    kernel.CloseHandle.argtypes = [wt.HANDLE]
    kernel.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    kernel.CreateEventW.restype = wt.HANDLE
    kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel.WaitForSingleObject.restype = wt.DWORD
    kernel.GetOverlappedResult.argtypes = [wt.HANDLE, wt.LPVOID, ct.POINTER(wt.DWORD), wt.BOOL]
    kernel.CancelIoEx.argtypes = [wt.HANDLE, wt.LPVOID]
    # FILE_LIST_DIRECTORY, shared, OPEN_EXISTING, BACKUP_SEMANTICS | OVERLAPPED.
    handle = create(str(root), 1, 7, None, 3, 0x42000000, None)
    if handle in (None, wt.HANDLE(-1).value):
        raise ct.WinError(ct.get_last_error())
    event = kernel.CreateEventW(None, True, False, None)
    try:
        if not event:
            raise ct.WinError(ct.get_last_error())
        buffer = ct.create_string_buffer(65536)
        size = wt.DWORD()
        while not stop.is_set():
            pending = Overlapped(event=event)
            if not read(handle, buffer, len(buffer), True, 0x1F, None, ct.byref(pending), None):
                raise ct.WinError(ct.get_last_error())
            ready.set()
            while True:
                result = kernel.WaitForSingleObject(event, 250)
                if result == 0:
                    break
                if result != 258 or stop.is_set():
                    # Keep both buffers alive until the cancelled I/O completes.
                    kernel.CancelIoEx(handle, ct.byref(pending))
                    kernel.GetOverlappedResult(handle, ct.byref(pending), ct.byref(size), True)
                    if stop.is_set():
                        return
                    raise OSError("directory event wait failed")
            if not kernel.GetOverlappedResult(handle, ct.byref(pending), ct.byref(size), False):
                raise ct.WinError(ct.get_last_error())
            if size.value == 0:
                notify(None)
                continue
            offset = 0
            while offset < size.value:
                delta, _, length = struct.unpack_from("<III", buffer, offset)
                name = buffer[offset + 12:offset + 12 + length].decode("utf-16-le")
                path = root / name
                if useful(path.relative_to(root).parts):
                    notify(path)
                if not delta:
                    break
                offset += delta
    finally:
        if event:
            kernel.CloseHandle(event)
        kernel.CloseHandle(handle)


def _macos(root: Path, notify: Notify, stop: Event, ready: Event) -> None:
    cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    api = ct.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    ptr, u32, u64 = ct.c_void_p, ct.c_uint32, ct.c_uint64
    mode = ptr.in_dll(cf, "kCFRunLoopDefaultMode")
    cf.CFStringCreateWithCString.argtypes = [ptr, ct.c_char_p, u32]
    cf.CFStringCreateWithCString.restype = ptr
    cf.CFArrayCreate.argtypes = [ptr, ptr, ct.c_long, ptr]
    cf.CFArrayCreate.restype = ptr
    cf.CFRelease.argtypes = [ptr]
    cf.CFRunLoopGetCurrent.restype = ptr
    cf.CFRunLoopRunInMode.argtypes = [ptr, ct.c_double, ct.c_bool]
    callback = ct.CFUNCTYPE(None, ptr, ptr, ct.c_size_t, ct.POINTER(ct.c_char_p),
                            ct.POINTER(u32), ct.POINTER(u64))

    @callback
    def receive(stream, context, count, names, flags, ids):
        try:
            for idx in range(count):
                if flags[idx] & 0x27:  # must scan subdirs, dropped or root changed
                    notify(None)
                    continue
                path = Path(os.fsdecode(names[idx]))
                if path.is_relative_to(root) and useful(path.relative_to(root).parts):
                    notify(path)
        except (OSError, ValueError, TypeError):
            notify(None)

    api.FSEventStreamCreate.argtypes = [ptr, callback, ptr, ptr, u64, ct.c_double, u32]
    api.FSEventStreamCreate.restype = ptr
    api.FSEventStreamScheduleWithRunLoop.argtypes = [ptr, ptr, ptr]
    for name in ("Start", "Stop", "Invalidate", "Release"):
        getattr(api, "FSEventStream" + name).argtypes = [ptr]
    api.FSEventStreamStart.restype = ct.c_bool
    string = cf.CFStringCreateWithCString(None, os.fsencode(root), 0x08000100)
    if not string:
        raise OSError("FSEvents path")
    array = cf.CFArrayCreate(None, (ptr * 1)(string), 1, None)
    stream = None
    started = False
    try:
        # SinceNow, NoDefer | WatchRoot | FileEvents. Include own-process changes
        # so Git activity and a new worktree can be verified.
        if not array:
            raise OSError("FSEvents array")
        stream = api.FSEventStreamCreate(None, receive, None, array, u64(-1), 0.25, 0x16)
        if not stream:
            raise OSError("FSEvents stream")
        api.FSEventStreamScheduleWithRunLoop(stream, cf.CFRunLoopGetCurrent(), mode)
        started = api.FSEventStreamStart(stream)
        if not started:
            raise OSError("FSEvents start")
        ready.set()
        while not stop.is_set():
            cf.CFRunLoopRunInMode(mode, 0.5, False)
    finally:
        if stream:
            if started:
                api.FSEventStreamStop(stream)
            api.FSEventStreamInvalidate(stream)
            api.FSEventStreamRelease(stream)
        if array:
            cf.CFRelease(array)
        cf.CFRelease(string)


def watch(root: Path, notify: Notify, stop: Event, ready: Event) -> None:
    impl = {"win32": _windows, "darwin": _macos, "linux": _linux}.get(sys.platform)
    if impl is None:
        raise OSError("platform lacks a native event backend")
    impl(root.resolve(strict=True), notify, stop, ready)
