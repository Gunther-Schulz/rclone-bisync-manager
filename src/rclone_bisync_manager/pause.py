"""The pause: no job starts by itself until a time, or until somebody resumes. Kept in a file of its own, so that it
outlives the daemon. Which jobs were due meanwhile is told by their planned times in the sync state."""

import json
import os
from datetime import datetime

from rclone_bisync_manager.config import get_state_dir
from rclone_bisync_manager.logging_utils import log_error


def _file():
    return os.path.join(get_state_dir(), "pause.json")


def load():
    """{"since": datetime, "until": datetime or None}, or None. What cannot be read is no pause: rather a sync too
    many than none for good."""
    try:
        with open(_file(), encoding="utf-8") as f:
            kept = json.load(f)
        return {"since": datetime.fromisoformat(kept["since"]),
                "until": datetime.fromisoformat(kept["until"]) if kept["until"] else None}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        log_error(f"The pause cannot be read and is dropped: {e}")
        return None


def save(pause):
    """Raises OSError."""
    path = _file()
    if pause is None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(as_text(pause), f)
    os.replace(path + ".part", path)


def as_text(pause):
    return pause and {k: v.isoformat() if v else None for k, v in pause.items()}


def is_over(pause, now=None):
    return bool(pause and pause["until"] and pause["until"] <= (now or datetime.now()))
