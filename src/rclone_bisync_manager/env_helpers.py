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


def switched_on(value) -> bool:
    return str(value).strip().lower() not in ("false", "f", "0", "no", "off", "")


def in_force(options, name):
    """What rclone goes by for one of its settings: the job's option, else rclone's variable, which counts where the option is
    left out or set to false (no flag is passed then). Everything that protects files by such a setting asks here."""
    value = options.get(name, False)
    if value is not False:
        return True if value is None else value
    said = os.environ.get(f"RCLONE_{name.upper()}", "")
    return said if switched_on(said) else False


def withheld():
    """rclone's variables that would undo a guard of a sync, {name: what they do}. No rclone of a sync gets them."""
    env, found = os.environ, {}
    for name in ("RCLONE_RESYNC", "RCLONE_RESYNC_MODE"):
        if name in env:
            found[name] = "makes every run a resync, which undoes what was changed or deleted since the last one"
    if "RCLONE_DELETE_EXCLUDED" in env:
        found["RCLONE_DELETE_EXCLUDED"] = "deletes files on both sides, past max_delete"
    if "RCLONE_COMPARE_DEST" in env:
        found["RCLONE_COMPARE_DEST"] = "makes rclone delete a new file that lies in that folder too. Such files may wait for that already: resync each job once before its next run"
    if "RCLONE_FORCE" in env:
        found["RCLONE_FORCE"] = "switches max_delete off"
    if env.get("RCLONE_CHECK_SYNC", "").strip().lower() == "only":
        found["RCLONE_CHECK_SYNC"] = "lets rclone compare only and sync nothing"
    return found


def rclone_env():
    return {k: v for k, v in os.environ.items() if k not in withheld()}
