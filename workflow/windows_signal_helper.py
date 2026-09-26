from __future__ import annotations
import json, os, sys


def dispatch_ctrl_break(target_pid: int, group_id: int | None = None) -> dict:
    if os.name != "nt":
        return {"ok": False, "target_pid": target_pid, "group_id": group_id, "win32_error": "unsupported-platform"}
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AttachConsole.argtypes = [ctypes.c_uint32]; kernel32.AttachConsole.restype = ctypes.c_bool
    kernel32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, ctypes.c_bool]; kernel32.SetConsoleCtrlHandler.restype = ctypes.c_bool
    kernel32.GenerateConsoleCtrlEvent.argtypes = [ctypes.c_uint32, ctypes.c_uint32]; kernel32.GenerateConsoleCtrlEvent.restype = ctypes.c_bool
    kernel32.FreeConsole.argtypes = []; kernel32.FreeConsole.restype = ctypes.c_bool
    attached = False
    try:
        if not kernel32.AttachConsole(target_pid):
            err = ctypes.get_last_error()
            return {"ok": False, "target_pid": target_pid, "group_id": group_id, "win32_error": err}
        attached = True
        handler = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)(lambda _event: True)
        if not kernel32.SetConsoleCtrlHandler(handler, True):
            return {"ok": False, "target_pid": target_pid, "group_id": group_id, "win32_error": ctypes.get_last_error()}
        ok = bool(kernel32.GenerateConsoleCtrlEvent(1, group_id or target_pid))  # CTRL_BREAK_EVENT
        err = ctypes.get_last_error() if not ok else 0
        return {"ok": ok, "target_pid": target_pid, "group_id": group_id, "win32_error": err}
    finally:
        if attached:
            if not kernel32.FreeConsole():
                pass


def main(argv=None):
    argv = argv or sys.argv[1:]
    result = dispatch_ctrl_break(int(argv[0]), int(argv[1]) if len(argv) > 1 else None)
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
