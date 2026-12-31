"""What kind of trouble a job is in, read from the manager's own words for it (sync.py). The tray chooses
the short title and the buttons by it. tests/test_reasons.py holds the words and the kinds together."""

import os
import re

CHOICE = "waits for your choice"
UNSEEN = "rclone's access check (check_access) did not pass"
SAME_DATE = "although size and date are the same"      # other content: rclone's resync stops at it, every time
KINDS = (
    ("same_date", SAME_DATE),
    ("choice", CHOICE),
    ("deletions", "more than one run may delete"),
    ("deletions", "than max_delete allows"),        # recorded by an older version
    ("lock", "rclone's lock says that a"),
    ("empty", "but this job had files there"),
    ("base", "(local_base_path) is not there"),
    ("marker", "Access check failed"),
    ("marker_unseen", UNSEEN),
    ("rules", "what it excludes would be synced too"),
    ("old_rclone", "is too old: version"),
    ("stopped", "You stopped this run"),
    ("all_changed", "Every file was changed"),
    ("record", "rclone's record of the last sync is damaged"),
    ("no_remote", "There is no cloud or server called"),
    ("full", "There is no space left"),
    ("login", "refuses the login"),
    ("password", "rclone's own config file is encrypted"),
    ("network", "cannot be reached"),
    ("server", "did not answer as it should"),
)
# These say why a run failed, not what to do about the job: a resync that is owed stays owed beside them.
PASSING = ("other", "stopped", "no_remote", "full", "login", "password", "network", "server")

# No later run mends these by itself.
BY_HAND = ("no_remote", "login", "password")

NO_NETWORK = (r"no such host|connection refused|network is unreachable|no route to host|name resolution|connection timed out|"
              r"i/o timeout|connection reset|connection lost|TLS handshake timeout|dial tcp|unexpected EOF|broken pipe|deadline exceeded|"
              r"timeout awaiting|Client\.Timeout|dial udp|network is down")

# What rclone and the servers say, in the order in which it counts.
_SAID = (
    ("no_remote", r"didn't find section in config file"),
    ("password", r"decrypt configuration|unable to decrypt|RCLONE_CONFIG_PASS|config(?:uration)? password"),
    ("remote_full", r"insufficient storage|quota ?exceeded|quotaExceeded|not enough (?:quota|space)|507 "),
    ("full", r"no space left on device|disk quota exceeded"),
    ("network", rf"couldn't fetch token: .*(?:{NO_NETWORK}|EOF)"),     # a login that ran out while the network was away is not a refused one
    ("server", r"couldn't fetch token: .*\b50[0-4]\b"),
    ("login", r"invalid_grant|couldn't fetch token|token (?:has )?expired|\b401 |error 401\b|invalid authentication credentials|unauthorized|unauthenticated|unable to authenticate|"
              r"invalidaccesskeyid|signaturedoesnotmatch|authentication ?failed|login incorrect|empty token found"),
    ("network", NO_NETWORK),
    ("server", r"\b50[0-4] |internal server error|service unavailable|bad gateway|too many requests|\b429 |retryable without --resync"),
)
_STAMP = re.compile(r"^(?:\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(?:\.\d+)? )?(?:(?:ERROR|CRITICAL|NOTICE|WARNING|INFO)\s*: )?")
_COLOR = re.compile(r"\x1b\[[0-9;]*m")


def plain_text(output):
    """rclone's words without its colour codes."""
    return _COLOR.sub("", output)


def _errors(output):
    lines = [_COLOR.sub("", line).strip() for line in (output or "").splitlines()]
    return [line for line in lines if re.search(r"(?:ERROR|CRITICAL)\s*: |: Failed to |^Failed to ", line)]


def first_error(output):
    """rclone's own words for what went wrong first; the last line only says that it gave up."""
    lines = _errors(output)
    if not lines:       # where rclone writes a log, only its notices can be a reason; "Copied (new)" is none
        said = [line.strip() for line in (output or "").splitlines() if line.strip()]
        lines = ([x for x in said if re.search(r"NOTICE\s*: ", x)] if any(re.search(r"(?:INFO|DEBUG|NOTICE)\s*: ", x) for x in said) else said)[-1:]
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
        if kind == "no_remote":
            name = re.search(r'section in config file \("?([^")]*)', line)
            return no_remote(name[1] if name else "") + f" {said}"
        if kind == "full":
            path = re.search(r"(/[^:]*): (?:no space left|disk quota)", line)
            return no_space(path[1] if path else None) + f" {said}"
        host = re.search(r"\blookup ([^\s:]+)(?: on \S+)?: no such host", line)
        return {
            "remote_full": "There is no space left on the other side.",
            "login": "The other side refuses the login: a name, password or permission is wrong or was changed, or the login has run out. "
                     "In a terminal it is corrected with: rclone config.",
            "password": "rclone's own config file is encrypted, and rclone was not given its password.",
            "network": "The other side cannot be reached. " + (
                f"Is the network away, or is its address \"{host[1]}\" wrong? In a terminal it is corrected with: rclone config." if host else "Is the network away?"),
            "server": "The other side did not answer as it should.",
        }[kind] + f" {said}"
    return None


def no_remote(name):
    from rclone_bisync_manager.config import get_config
    from rclone_bisync_manager import relogin
    options = getattr(getattr(get_config(), "_config", None), "rclone_options", None) or {}
    known = relogin.remotes(relogin.conf_path(options.get("config")))
    return (f"There is no cloud or server called \"{name}\" in rclone's settings. "
            + ("" if known is None else f"There {'is' if len(known) == 1 else 'are'}: {', '.join(known)}. " if known else "None is set up there yet. ")
            + "Correct rclone_remote in the config file" + (", or set it up in a terminal with: rclone config." if known is not None else "."))


def plain(message):
    """Without rclone's own words, where ours say the same: those are for the log."""
    return message if kind_of(message) == "other" else re.sub(r' rclone says: ".*"\.?', "", message or "", flags=re.S)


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
            "message": message, "type": error.get("sync_type"), "timestamp": error.get("timestamp"),
            **({"commands": str(error["commands"])} if error.get("commands") else {})}


def gone(message):
    """For kind `deletions`: (number, of how many, "local" or "remote" or None), or None if the message has no numbers."""
    found = re.search(r"(\d+) of (\d+)\)", message or "")
    side = next((side for side, words in (("local", "on this computer"), ("remote", "on the remote"))
                 if re.search(f"(?:gone|deleted) {words}", message or "")), None)
    return (int(found[1]), int(found[2]), side) if found else None


def local_side_is_empty(message, local_path):
    """For kind `empty`: is it the folder on this computer? Else it is the other side."""
    return message.startswith("No drive is mounted at ") or "The local folder is empty" in message or f"{local_path} is empty or missing" in message
