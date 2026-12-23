"""Sleep and wake hints for the background queue, without changing power policy."""
from __future__ import annotations

import ctypes as ct
import sys
from threading import Event
from collections.abc import Callable


def listen(signal: Callable[[bool], None], stop: Event, ready: Event) -> None:
    if sys.platform == "linux":
        _logind(signal, stop, ready)
    elif sys.platform == "darwin":
        _iokit(signal, stop, ready)


def _logind(signal, stop, ready):
    # Only subscribe to the typed login1 power signal. No system configuration,
    # sleep inhibitor, helper process or elevated session is required.
    lib = ct.CDLL("libsystemd.so.0")
    ptr = ct.c_void_p
    bus = ptr()
    handler = ct.CFUNCTYPE(ct.c_int, ptr, ptr, ptr)
    lib.sd_bus_open_system.argtypes = [ct.POINTER(ptr)]
    lib.sd_bus_match_signal.argtypes = [ptr, ptr, ct.c_char_p, ct.c_char_p, ct.c_char_p,
                                          ct.c_char_p, handler, ptr]
    lib.sd_bus_message_read_basic.argtypes = [ptr, ct.c_char, ptr]
    lib.sd_bus_process.argtypes = [ptr, ptr]
    lib.sd_bus_wait.argtypes = [ptr, ct.c_uint64]
    lib.sd_bus_flush_close_unref.argtypes = [ptr]
    lib.sd_bus_flush_close_unref.restype = ptr

    @handler
    def callback(message, user, error):
        sleeping = ct.c_int()
        if lib.sd_bus_message_read_basic(message, b"b", ct.byref(sleeping)) > 0:
            signal(bool(sleeping.value))
        return 0

    if lib.sd_bus_open_system(ct.byref(bus)) < 0:
        raise OSError("system bus unavailable")
    try:
        if lib.sd_bus_match_signal(bus, None, b"org.freedesktop.login1",
                                   b"/org/freedesktop/login1", b"org.freedesktop.login1.Manager",
                                   b"PrepareForSleep", callback, None) < 0:
            raise OSError("login1 unavailable")
        ready.set()
        while not stop.is_set():
            count = lib.sd_bus_process(bus, None)
            if count < 0 or (count == 0 and lib.sd_bus_wait(bus, 500000) < 0):
                raise OSError("system bus disconnected")
    finally:
        lib.sd_bus_flush_close_unref(bus)


def _iokit(signal, stop, ready):
    io = ct.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, port = ct.c_void_p, ct.c_uint32
    callback = ct.CFUNCTYPE(None, ptr, port, port, ptr)
    mode = ptr.in_dll(cf, "kCFRunLoopDefaultMode")
    cf.CFRunLoopGetCurrent.restype = ptr
    cf.CFRunLoopRunInMode.argtypes = [ptr, ct.c_double, ct.c_bool]
    cf.CFRunLoopAddSource.argtypes = [ptr, ptr, ptr]
    cf.CFRunLoopRemoveSource.argtypes = [ptr, ptr, ptr]
    io.IORegisterForSystemPower.argtypes = [ptr, ct.POINTER(ptr), callback, ct.POINTER(port)]
    io.IORegisterForSystemPower.restype = port
    io.IOAllowPowerChange.argtypes = [port, ct.c_long]
    io.IONotificationPortGetRunLoopSource.argtypes = [ptr]
    io.IONotificationPortGetRunLoopSource.restype = ptr
    io.IODeregisterForSystemPower.argtypes = [ct.POINTER(port)]
    io.IOServiceClose.argtypes = [port]
    io.IONotificationPortDestroy.argtypes = [ptr]

    @callback
    def receive(ref, service, message, argument):
        if message in (0xE0000270, 0xE0000280):  # CanSystemSleep, SystemWillSleep
            try:
                if message == 0xE0000280:
                    signal(True)
            finally:
                io.IOAllowPowerChange(connection, argument or 0)
        elif message == 0xE0000300:  # SystemHasPoweredOn
            signal(False)

    notifier, token = ptr(), port()
    connection = io.IORegisterForSystemPower(None, ct.byref(notifier), receive, ct.byref(token))
    if not connection:
        raise OSError("power events unavailable")
    loop = cf.CFRunLoopGetCurrent()
    source = io.IONotificationPortGetRunLoopSource(notifier)
    try:
        if not source:
            raise OSError("power event source unavailable")
        cf.CFRunLoopAddSource(loop, source, mode)
        ready.set()
        while not stop.is_set():
            cf.CFRunLoopRunInMode(mode, 0.5, False)
    finally:
        if source:
            cf.CFRunLoopRemoveSource(loop, source, mode)
        io.IODeregisterForSystemPower(ct.byref(token))
        io.IOServiceClose(connection)
        io.IONotificationPortDestroy(notifier)
