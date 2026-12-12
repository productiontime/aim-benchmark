"""Cross-platform advisory locks and safe process checks."""
import os
import time

if os.name == "nt":
    import ctypes
    import errno
    import msvcrt
    from ctypes import wintypes

    LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4

    def flock(file, operation):
        position = file.tell()
        file.seek(0)
        try:
            while True:
                mode = msvcrt.LK_UNLCK if operation == LOCK_UN else msvcrt.LK_NBLCK
                try:
                    msvcrt.locking(file.fileno(), mode, 1)
                    return
                except OSError as error:
                    if error.errno != errno.EACCES or operation == LOCK_UN:
                        raise
                    if operation & LOCK_NB:
                        raise BlockingIOError(errno.EAGAIN, "File is locked") from error
                    time.sleep(0.1)
        finally:
            file.seek(position)

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel.WaitForSingleObject.restype = wintypes.DWORD
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    def process_alive(pid):
        if not 0 < pid <= 0xFFFFFFFF:
            return False
        # SYNCHRONIZE is enough to inspect the process without changing it.
        handle = _kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER
        try:
            return _kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            _kernel.CloseHandle(handle)
else:
    from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, flock

    def process_alive(pid):
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
