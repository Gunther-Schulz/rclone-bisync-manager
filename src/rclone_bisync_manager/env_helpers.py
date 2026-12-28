"""Helpers for environment-based paths. Single source of truth for 'empty = unset' behavior."""

import os
import zlib


def env_dir(key: str, fallback: str) -> str:
    """Return env value if set and non-empty (stripped), else fallback.

    Treats missing, empty string, and whitespace-only as unset (XDG-style).
    Non-string env values are treated as unset.
    """
    v = os.environ.get(key)
    if v is None or not isinstance(v, str) or not v.strip():
        return fallback
    return v.strip()


def installed_code():
    """Tells one installed state of the program from another, also where the version number is the same."""
    import glob
    found = 0
    for path in sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "*.py"))):
        try:
            s = os.stat(path)
            found = zlib.crc32(f"{os.path.basename(path)} {s.st_mtime_ns} {s.st_size}".encode(), found)
        except OSError:
            pass
    return found


RUNNING_CODE = installed_code()     # of this process, for good
