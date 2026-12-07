"""What differs between POSIX systems and native Windows, kept in one place.

Each check reads sys.platform when it runs, so tests can exercise either branch.
"""
import os
import stat
import sys
import time

# Windows locks a byte range, and the lock is mandatory: other handles can't read the
# bytes it covers. Locking one byte far past the end of the file leaves the data readable.
WINDOWS_LOCK_OFFSET = 0x7FFFFFFE
WINDOWS_LOCK_RETRY = 0.05


def windows():
    return sys.platform == "win32"


def open_flags():
    """Flags added to every private os.open call.

    POSIX: don't follow a symlink and don't block on a FIFO. Windows has neither flag, and
    os.open there uses text mode unless asked for binary mode.
    """
    if windows():
        return getattr(os, "O_BINARY", 0)
    return os.O_NOFOLLOW | os.O_NONBLOCK


def is_link(info):
    """True for a symlink, and on Windows also for a junction or other reparse point."""
    attributes = getattr(info, "st_file_attributes", 0) or 0
    return stat.S_ISLNK(info.st_mode) or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def owned_privately(info):
    """POSIX: owned by this user and closed to everyone else.

    Windows reports no owner and only a read-only bit in st_mode. Access is decided by the
    ACL instead, and files under the user profile inherit one that admits only the user,
    SYSTEM and administrators, so there is nothing comparable to check here.
    """
    if windows():
        return True
    return info.st_uid == os.getuid() and not info.st_mode & 0o077


def lock(stream, *, shared=False, blocking=True):
    """Lock an open file until it is closed. Raises BlockingIOError when not blocking and busy.

    Windows has no shared lock for this, so a shared request takes the exclusive lock.
    """
    fd = stream if isinstance(stream, int) else stream.fileno()
    if not windows():
        import fcntl

        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(fd, mode | (0 if blocking else fcntl.LOCK_NB))
        return
    import msvcrt

    position = os.lseek(fd, 0, os.SEEK_CUR)
    os.lseek(fd, WINDOWS_LOCK_OFFSET, os.SEEK_SET)
    try:
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if not blocking:
                    raise BlockingIOError("The file is locked by another process.") from None
                time.sleep(WINDOWS_LOCK_RETRY)
    finally:
        os.lseek(fd, position, os.SEEK_SET)


def enable_virtual_terminal():
    """Let the Windows console interpret the escape sequences the renderer writes.

    Windows Terminal already does; the classic console host needs the mode switched on.
    """
    if not windows():
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_uint32()
            if handle and kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                # ENABLE_PROCESSED_OUTPUT | ENABLE_VIRTUAL_TERMINAL_PROCESSING
                kernel32.SetConsoleMode(handle, mode.value | 0x0001 | 0x0004)
    except (AttributeError, OSError):
        pass
