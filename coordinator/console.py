"""The lock on actions only a person may take: sign-off, send-back and the restricted side's own command (D47, D58).

isatty() alone is not enough on Windows: it is true for the null device, so a program started with no input at all would
pass. A real console also answers GetConsoleMode. The person then types the case ID, which a script with no console can't.
"""
from __future__ import annotations

import os
import sys

from coordinator.state import DeskError


def person_present(stream=None) -> bool:
    stream = sys.stdin if stream is None else stream
    try:
        if stream is None or not stream.isatty():
            return False
        if os.name != "nt":
            return True
        import ctypes
        import msvcrt
        mode = ctypes.c_uint32()
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (OSError, ValueError, AttributeError):
        return False


def require_person(action: str, case_id: str) -> None:
    """Refuse before anything is read when nobody is there."""
    if not person_present():
        raise DeskError(f"{action} needs a person at an interactive terminal")
    if input(f"Type {case_id} to confirm {action}: ").strip() != case_id:
        raise DeskError(f"{action} not confirmed; nothing was changed")
