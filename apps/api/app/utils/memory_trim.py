"""Return freed glibc heap pages to the OS so idle holes do not sit in RAM or swap."""

import ctypes
import platform


def return_freed_memory() -> bool:
    """Hand back freed interior heap pages on glibc; return True when malloc_trim released memory."""
    if platform.libc_ver()[0] != "glibc":
        return False
    # pragma: no mutate start — 0 or 1 byte left at the top, and None or "" for this process, are the same call
    return bool(ctypes.CDLL(None).malloc_trim(0))
    # pragma: no mutate end
