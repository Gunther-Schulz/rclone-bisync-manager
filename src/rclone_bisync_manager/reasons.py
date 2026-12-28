"""What kind of trouble a job is in, read from the manager's own words for it (sync.py). The tray chooses
the short title and the buttons by it. tests/test_reasons.py holds the words and the kinds together."""

import os
import re

CHOICE = "waits for your choice"
KINDS = (
    ("choice", CHOICE),
    ("deletions", "than max_delete allows"),
    ("lock", "rclone's lock says that a"),
    ("empty", "but this job had files there"),
    ("base", "(local_base_path) is not there"),
    ("marker", "Access check failed"),
    ("rules", "what it excludes would be synced too"),
    ("old_rclone", "is too old: version"),
    ("stopped", "You stopped this run"),
    ("all_changed", "Every file was changed"),
    ("record", "rclone's record of the last sync is damaged"),
    ("full", "There is no space left"),
    ("login", "refuses the login"),
    ("password", "rclone's own config file is encrypted"),
    ("network", "cannot be reached"),
    ("server", "did not answer as it should"),
)
# These say why a run failed, not what to do about the job: a resync that is owed stays owed beside them.
PASSING = ("other", "stopped", "full", "login", "password", "network", "server")

# What rclone and the servers say, in the order in which it counts.
_SAID = (
    ("password", r"decrypt configuration|unable to decrypt|RCLONE_CONFIG_PASS|config(?:uration)? password"),
    ("remote_full", r"insufficient storage|quota ?exceeded|quotaExceeded|not enough (?:quota|space)|507 "),
    ("full", r"no space left on device|disk quota exceeded"),
    ("login", r"invalid_grant|couldn't fetch token|token (?:has )?expired|\b401 |error 401\b|invalid authentication credentials|unauthorized|unauthenticated|unable to authenticate|"
              r"invalidaccesskeyid|signaturedoesnotmatch|authentication ?failed|login incorrect|empty token found"),
    ("network", r"no such host|connection refused|network is unreachable|no route to host|name resolution|connection timed out|"
                r"i/o timeout|connection reset|connection lost|TLS handshake timeout|dial tcp|unexpected EOF|broken pipe"),
    ("server", r"\b50[0-4] |internal server error|service unavailable|bad gateway|too many requests|\b429 |retryable without --resync"),
)
_STAMP = re.compile(r"^(?:\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(?:\.\d+)? )?(?:(?:ERROR|CRITICAL|NOTICE|WARNING|INFO)\s*: )?")
_COLOR = re.compile(r"\x1b\[[0-9;]*m")


def _errors(output):
    lines = [_COLOR.sub("", line).strip() for line in (output or "").splitlines()]
    return [line for line in lines if re.search(r"(?:ERROR|CRITICAL)\s*: |: Failed to |^Failed to ", line)]


def first_error(output):
    """rclone's own words for what went wrong first; the last line only says that it gave up."""
    lines = _errors(output) or [line.strip() for line in (output or "").splitlines() if line.strip()][-1:]
    said = _STAMP.sub("", lines[0]).strip().lstrip(": ") if lines else ""
    said = re.sub(r'(https?://[^\s?"]+)\?[^\s"]*', r"\1", said)       # what follows the ? of an address tells the user nothing
    return (said if len(said) < 300 else said[:300] + " …") or "it gave no reason"


def cause(output):
    """Why rclone could not work, in words for the user, or None if its words say nothing known."""
    lines = _errors(output)
    for kind, words in _SAID:
        line = next((line for line in lines if re.search(words, line, re.IGNORECASE)), None)
        if line is None:
            continue
        said = f'rclone says: "{first_error(line)}"'
        if kind == "full":
            path = re.search(r"(/[^:]*): (?:no space left|disk quota)", line)
            return no_space(path[1] if path else None) + f" {said}"
        return {
            "remote_full": "There is no space left on the other side.",
            "login": "The other side refuses the login: a password or a permission was changed, or the login has run out.",
            "password": "rclone's own config file is encrypted, and rclone was not given its password.",
            "network": "The other side cannot be reached. Is the network away?",
            "server": "The other side did not answer as it should. The next run tries again.",
        }[kind] + f" {said}"
    return None


def no_space(path=None, places=()):
    """Names the disk: that of `path`, else the fullest of the `places`."""
    if path is None:
        def free(place):
            try:
                s = os.statvfs(place)
                return s.f_bavail * s.f_frsize
            except OSError:
                return float("inf")
        path = min(places, key=free, default=None)
    if path is None:
        return "There is no space left on a disk."
    from rclone_bisync_manager.preview import mounted_at
    disk = mounted_at(path)
    return (f"There is no space left on {'the system disk' if disk == '/' else f'the disk mounted at {disk}'} "
            f"(needed for {os.path.dirname(path) if not os.path.isdir(path) else path}). The jobs go on by themselves once there is.")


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
