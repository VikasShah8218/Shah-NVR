"""This server's machine code (docs/LICENSING_PLAN.md §2.3): what a machine-bound key is made for.

From the operating system's own install id, so reinstalling the NVR keeps it; reinstalling the OS changes it.
"""

from __future__ import annotations

import hashlib
import logging
import sys
import uuid
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger("central.license")


def _os_machine_id() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                return str(winreg.QueryValueEx(k, "MachineGuid")[0])
        except OSError:
            logger.warning("License: could not read MachineGuid; using the network card id")
    else:
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                text = Path(p).read_text().strip()
                if text:
                    return text
            except OSError:
                continue
    return f"mac:{uuid.getnode():012x}"


@lru_cache(maxsize=1)
def machine_bytes() -> bytes:
    """The 4 bytes a bound key carries."""
    return hashlib.sha256((_os_machine_id() + "|nvr").encode()).digest()[:4]


def code_of(raw: bytes) -> str:
    h = raw.hex().upper()
    return f"{h[:4]}-{h[4:]}"


def parse_code(code: str) -> bytes:
    h = "".join(ch for ch in code if ch.isalnum())
    if len(h) != 8:
        raise ValueError("A machine code looks like AB12-CD34")
    return bytes.fromhex(h)


def machine_code() -> str:
    return code_of(machine_bytes())
