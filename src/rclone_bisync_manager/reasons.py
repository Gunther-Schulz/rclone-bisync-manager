"""What kind of trouble a job is in, read from the manager's own words for it (sync.py). The tray chooses
the short title and the buttons by it. tests/test_reasons.py holds the words and the kinds together."""

import re

CHOICE = "waits for your choice"
KINDS = (
    ("choice", CHOICE),
    ("deletions", "than max_delete allows"),
    ("lock", "rclone's lock says that another run"),
    ("empty", "but this job had files there"),
    ("base", "(local_base_path) is not there"),
    ("marker", "Access check failed"),
    ("rules", "what it excludes would be synced too"),
    ("old_rclone", "is too old: version"),
)


def kind_of(message):
    return next((kind for kind, words in KINDS if words in (message or "")), "other")


def describe(error, local):
    """A recorded error (sync_errors) for the window: {kind, side, message, timestamp}, or None."""
    if not isinstance(error, dict):
        return None
    message = str(error.get("message") or "")
    return {"kind": kind_of(message), "side": "local" if local_side_is_empty(message, local) else "remote",
            "message": message, "type": error.get("sync_type"), "timestamp": error.get("timestamp")}


def gone(message):
    """For kind `deletions`: (number, of how many, "local" or "remote" or None), or None if the message has no numbers."""
    found = re.search(r"(\d+) of (\d+)\)", message or "")
    side = "local" if "deleted on this computer" in (message or "") else "remote" if "deleted on the remote" in (
        message or "") else None
    return (int(found[1]), int(found[2]), side) if found else None


def local_side_is_empty(message, local_path):
    """For kind `empty`: is it the folder on this computer? Else it is the other side."""
    return message.startswith("No drive is mounted at ") or "The local folder is empty" in message or f"{local_path} is empty or missing" in message
