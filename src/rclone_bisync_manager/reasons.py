"""What kind of trouble a job is in, read from the manager's own words for it (sync.py). The tray chooses
the short title and the buttons by it. tests/test_reasons.py holds the words and the kinds together."""

KINDS = (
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


def local_side_is_empty(message, local_path):
    """For kind `empty`: is it the folder on this computer? Else it is the other side."""
    return "The local folder is empty" in message or f"{local_path} is empty or missing" in message
