"""Asks Windows not to go to sleep by itself while compute is on. Does nothing elsewhere.

It cannot stop a sleep that a person, a closed lid or an update starts. The request belongs to
the calling thread and ends with it, so always call it from the main one.
"""

import sys

_CONTINUOUS, _SYSTEM_REQUIRED = 0x80000000, 0x00000001


class KeepAwake:
    def __init__(self):
        self.on = False

    def set(self, on: bool) -> None:
        if on == self.on:
            return
        self.on = on
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(
                ctypes.c_uint(_CONTINUOUS | (_SYSTEM_REQUIRED if on else 0)))
