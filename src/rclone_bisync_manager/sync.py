import logging
import copy
import json
import os
import re
import shlex
import subprocess
import tempfile
import traceback
from datetime import datetime
from rclone_bisync_manager.subprocess_executor import (
    check_access_marker,
    execute_rclone_command,
    rclone_problem,
    verify_required_tools,
)
from rclone_bisync_manager.config import crossing_filters, filter_variables, options_for
from rclone_bisync_manager import came_back, locks, runs, standstill, tray_link
from rclone_bisync_manager.env_helpers import in_force, rclone_env
from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.reasons import BY_HAND, cause, describe, first_error, kind_of, no_space, plain, plain_text
from rclone_bisync_manager.utils import note_changed_filters, rules_file_problem
from rclone_bisync_manager.logging_utils import log_message, log_error
from rclone_bisync_manager.deletions import Watch, coarse_times, had_files, has_files_now, listings_folder, same_listing_name
from rclone_bisync_manager.resync_backup import (
    NOT_FOR_COPY, copy_down, drop_unneeded, files_in, hidden_here, list_files, missing_from, on_both_sides, option_args,
    printable, save_hidden_local, settle, without_filters,
)
from rclone_bisync_manager.utils import ensure_local_directory
from rclone_bisync_manager.reasons import CHOICE, SAME_DATE, UNSEEN
from rclone_bisync_manager import resync_plan
from rclone_bisync_manager.sync_state_store import STATE_LOCK, get_sync_state_store


# Resync states that mean "this job has no usable bisync baseline yet".
#   NONE        - never resynced.
#   IN_PROGRESS - a resync started and never recorded a result (daemon was killed).
#   FAILED      - a resync ran and failed, e.g. rclone got SIGTERM on shutdown.
# FAILED used to be missing here, which stranded the job: it would skip the resync branch
# forever and run a bisync that could never succeed without a baseline.
RESYNC_PENDING_STATES = ("NONE", "IN_PROGRESS", "FAILED")

# rclone's "fatal error" exit. A bisync that aborts critically returns this -- but exit 7 alone
# does not say whether a resync is needed. With --resilient, rclone also exits 7 on a transient
# error (a dropped listing call) and says the next run may retry WITHOUT --resync. Which of the
# two it was is read from rclone's own output (resync_verdict), never assumed from the code.
RESYNC_REQUIRED_EXIT_CODES = (7,)
RESYNC_REQUIRED_MARKER = "Must run --resync to recover"
RESYNC_NOT_REQUIRED_MARKER = "retryable without --resync"
# Under --resilient rclone calls missing listings retryable too, but a bisync cannot create
# listings -- the retry can never succeed. Changing a job's `remote` or `local` produces exactly
# this: rclone names the listing files after both paths.
MISSING_LISTINGS_MARKER = "cannot find prior Path1 or Path2 listings"
# The same for a job that was empty at its last sync, and for a filters file changed since the last run.
MORE_RESYNC_MARKERS = ("empty prior Path", "filters file has changed")

# A retryable abort heals on the next run and stays quiet. One that recurs this many runs in a row
# is not healing, and is reported. Per daemon process: a restart starts the count again.
RETRYABLE_NOTIFY_AFTER = 3
RETRYABLE_STREAK = {}

# A resync is not a neutral repair: for every file that differs it keeps one side's version and
# overwrites the other. Plain --resync means --resync-mode path1, and path1 is the remote, so a
# local edit not yet uploaded is replaced by the remote's older copy. Unless the job configures
# otherwise, the newer file wins, and the local file it replaces is moved to a backup directory
# beside the job (inside local_base_path, outside every job's own path) instead of vanishing.
RESYNC_DEFAULT_MODE = "newer"
RESYNC_BACKUP_DIRNAME = ".rclone-bisync-backups"
# Where the replaced local files go while a resync runs. Found there at the start of the next one, they are from
# a run that was cut off before it could name them.
LOCAL_PENDING = "local-pending"
BY_DATE = ("newer", "older")        # the ways of --resync-mode that need file times


def resync_verdict(output):
    """What rclone said about recovering from an aborted bisync: 'required', 'retryable' or
    'unknown'. 'required' wins if both appear -- it is rclone's stronger statement."""
    text = output or ""
    if RESYNC_REQUIRED_MARKER in text or MISSING_LISTINGS_MARKER in text or any(
            m in text for m in MORE_RESYNC_MARKERS):
        return "required"
    if RESYNC_NOT_REQUIRED_MARKER in text:
        return "retryable"
    return "unknown"


def resync_reason(output):
    """Why rclone wants a resync, as a word for the window (tray_text.WHY)."""
    text = output or ""
    if MISSING_LISTINGS_MARKER in text:
        return "record"
    if "empty prior Path" in text:
        return "empty"
    return "filters" if "filters file has changed" in text else "broken"


def _begin_resync(key, context, store, remote_path, local_path):
    """The user's choice of the winner holds until the resync has come through, also when it is cut off and the next
    run does it again."""
    state = store.sync_state
    if context.force_resync:
        if state.resync_reasons.get(key) in (None, "first"):     # else the Log page tells why it was needed
            state.resync_reasons[key] = "asked"
        state.resync_choices.pop(key, None)
        if getattr(context, "resync_mode", None):
            state.resync_choices[key] = [context.resync_mode, remote_path, local_path]
    else:
        context.resync_mode = state.chosen(key, remote_path, local_path)
        if context.resync_mode:     # one of an older version came without its folders
            state.resync_choices[key] = [context.resync_mode, remote_path, local_path]
        if key not in state.sync_status and not state.resync_reasons.get(key):
            state.resync_reasons[key] = "first"
    recorder = getattr(context, "recorder", None)
    if recorder is not None:
        recorder.resync = {"why": state.resync_reasons.get(key), "mode": getattr(context, "resync_mode", None)
                           or _configured(context, "resync_mode") or RESYNC_DEFAULT_MODE, "kept": []}


def notify_user(title, body, job=None):
    """Desktop notification from the daemon. Scheduled runs have no tray action behind them, so
    without this a resync or an unexplained abort is visible only to someone reading the log."""
    import shutil
    import subprocess

    log_message(f"NOTIFY: {title} -- {body}", logging.WARNING)
    if tray_link.tell(title, body, job):
        return      # the window shows it, with a button that leads to the job
    if not shutil.which("notify-send"):
        log_error("notify-send not found; the notification above reached the log only.")
        return
    try:
        result = subprocess.run(["notify-send", "--app-name=rclone-bisync-manager",
                                 "--urgency=critical", title, body], timeout=10, check=False)
        if result.returncode != 0:
            # notify-send exits non-zero without a reachable session bus, e.g. a daemon started
            # outside the desktop session.
            log_error(f"notify-send failed (exit {result.returncode}); the notification above "
                      f"reached the log only.")
    except (OSError, subprocess.SubprocessError) as e:
        log_error(f"Could not deliver desktop notification: {e}")


# What the user was last told about a job that stands still, so a schedule of every few minutes does not
# repeat it each time. Cleared when the job runs again. Per process.
TOLD = {}
# Jobs whose present run has told the user something already.
SAID = set()
# Jobs that are tried again soon if the other side cannot be reached: that is told only when the last try fails too.
HOLD = set()
WITHHELD = {}       # job -> (title, body) of what was not told for that reason
# Jobs whose present run the user has stopped.
STOP_ASKED = set()


SHORT = {       # the title of a notification
    "deletions": "many files are gone", "lock": "an earlier run may still be at work", "empty": "a side is empty or away",
    "base": "the base folder is away", "choice": "choose which version stays", "same_date": "rename the files that differ", "all_changed": "every file was changed",
    "record": "needs a resync", "full": "a disk is full", "no_remote": "its cloud is not set up", "login": "the login is refused",
    "password": "rclone's config is encrypted", "network": "the other side cannot be reached", "server": "the other side has a problem",
    "marker": "the check file is missing", "marker_unseen": "the check for the file failed",
}


def tell_once(key, title, body):
    SAID.add(key)
    body = body.split(" The lock file is ")[0]      # the window needs the path, the user does not
    if _shutting_down():
        log_message(f"{title} -- {body}", logging.WARNING)      # stopped on request; the next run goes on
        return
    if key in HOLD and kind_of(body) in ("network", "server"):
        log_message(f"{title} -- {body} (not shown yet: it is tried again soon)", logging.WARNING)
        WITHHELD[key] = title, body
        return
    kind = kind_of(body)
    if title.endswith((": failed", ": waiting", ": the resync did not start")) and kind in SHORT:
        title = f"{key}: {SHORT[kind]}"
    if plain(body) != body:
        log_message(f"{title} -- {body}", logging.WARNING)
        body = plain(body)
    # Numbers aside: rclone's words hold times, ports and process ids that differ at every run.
    same = re.sub(r"\d+", "#", f"{title} {body}")
    if TOLD.get(key) == same:
        log_message(f"{title} -- {body}", logging.WARNING)
        return
    TOLD[key] = same
    notify_user(title, body.removeprefix(f"Access check failed for {key}. "), key)


def tell_withheld(key, soon):
    """After the run: `soon` says whether it is really tried again soon. A run that made a resync necessary is not."""
    HOLD.discard(key)
    title, body = WITHHELD.pop(key, (None, None))
    if title and not soon:
        owed = get_sync_state_store().sync_state.resync_reasons.get(key)
        tell_once(key, title, plain(body) + (" The job needs a resync now; the window shows what it does." if owed else ""))


def tell_failure(key, error):
    """The last resort for a run that ended in an exception nobody has explained to the user yet."""
    if key not in SAID and STOPPED not in str(error):      # they know
        tell_once(key, f"Sync of {key}: failed", in_words(error))


def in_words(error):
    """An exception for the user. A full disk is named: Python's words do not say which one."""
    if "No space left on device" not in str(error):
        return str(error)
    from rclone_bisync_manager.config import get_state_dir
    cache = get_sync_state_store().cache_dir
    return no_space(None, [p for p in (cache, get_state_dir(), tempfile.gettempdir()) if os.path.isdir(p)])


def without_window(key, reason):
    """The way in a terminal, for the log only: a notification must not hand out a command that lifts a limit."""
    job = shlex.quote(key)
    if kind_of(reason) == "same_date":
        log_message(f"Without the window: rename each of those files on one of the two sides, then `rclone-bisync-manager sync {job} --resync`.")
    elif kind_of(reason) == "deletions":
        log_message(f"Without the window: put the files back; or `rclone-bisync-manager sync {job} --resync` copies them back; or "
                    f"`rclone-bisync-manager sync {job} --force-bisync` deletes them on the other side too, WITHOUT any limit.")
    elif "Every file was changed" in (reason or "") or "record of the last sync is damaged" in (reason or ""):
        log_message(f"Without the window: `rclone-bisync-manager sync {job} --resync`.")


BY_RENAMING = ("Rename each of them on one of the two sides, then resync: both versions are on both sides then, and you keep the one you "
               "want. The log of rclone names them all.")


def _unseen(remote, local, name, text):
    """rclone's own check of the file of --check-access failed, though the look before the run saw it in both folders."""
    start = f"{UNSEEN}: "
    if not remote and not local:
        return (f"{start}it sees no file {name} on either side. Either a filter of this job leaves it out (exclude, include, "
                f"min_size, min_age or a filters file): then take the file out of that filter. Or the file is not there (any more).")
    if not remote or not local:
        return (f"{start}it sees {name} only {'on this computer' if local else 'on the remote'}. A filter of this job may "
                f"leave it out on the other side, by its size or age; or it is not there (any more).")
    others = sorted(set(re.findall(r"Access test failed: Path[12] file not found in Path[12]\S*\s+-\s+(.+)", text)))
    return (f"{start}it counts every file named {name}, also those in subfolders, and they are not the same on the two sides"
            f"{f' ({_some(others)})' if others else ''}. Put each of them in the same place on both sides, or rename "
            f"those that are not meant for the check.")


def explain(output):
    """What is the matter and what to do, for the aborts rclone reports with a misleading exit code
    (its "1" means a wrong option as well as these). None where rclone's words say nothing known."""
    text = plain_text(output or "")
    unseen = re.search(r"Access test failed: Path1 count (\d+), Path2 count (\d+) - (.+)", text)
    if unseen:
        then = (" rclone asks for a resync after this: the next run does it, and files that were deleted on one side since the "
                "last good sync come back." if "Must run --resync" in text else "")
        return _unseen(int(unseen[1]), int(unseen[2]), unseen[3].strip(), text) + then
    if "Checksum not equal in listing" in text:
        names = sorted(set(re.findall(r"Checksum not equal in listing\..*? - (.+)$", text, re.M)))
        return (f"{_n(names) if names else 'Files'} {'differs' if len(names) == 1 else 'differ'} between the two sides {SAME_DATE}"
                f"{f' ({_some(names)})' if names else ''}, so rclone cannot tell which version is newer, and stops at every try. "
                f"Those files were left as they are. {BY_RENAMING}")
    if "too many deletes" in text:
        found = re.search(r"too many deletes \(([^)]*)\)", text)
        side = re.search(r"too many deletes .*? on Path([12])", text)
        where = {"1": "on the remote", "2": "on this computer"}[side[1]] if side else "on one side"
        return (f"Many files are gone {where}{f' ({found[1]})' if found else ''}, more than one run may delete. "
                f"So nothing was deleted on the other side, and the job waits for you. The window shows the files "
                f"and asks what to do.")
    if "all files were changed" in text:
        side = re.search(r"all files were changed on Path([12])", text)
        where = {"1": "on the remote", "2": "on this computer"}[side[1]] if side else "on one side"
        return (f"Every file was changed {where} since the last sync, or got another date. rclone stops then, in case a wrong folder is "
                "there. Nothing was changed. The window shows the files and asks what to do.")
    if "mpty prior Path" in text and RESYNC_REQUIRED_MARKER not in text:
        return "rclone's record of the last sync is damaged: a run was cut off while it was written. The job needs a resync."
    if "lock file found" in text or "another bisync run" in text:
        path = locks.named_in(text)
        lock = locks.look(path) if path else locks.Lock(locks.UNKNOWN)
        where = f" The lock file is {path}." if path else ""
        if lock.state == locks.RUNNING:
            return (f"rclone's lock says that an earlier run of this job is still working (process {lock.pid}). It is left "
                    f"alone. The daemon runs this job when it has ended.{where}")
        until = f" The lock runs out by itself at {lock.until[:16].replace('T', ' ')}." if lock.until else ""
        return (f"rclone's lock says that an earlier run of this job was cut off or still works, and it cannot be told which. "
                f"Nothing was changed.{until} The window has a button that clears the lock.{where}")
    if "mpty current Path" in text:
        side = "remote" if "mpty current Path1" in text else "local"
        return (f"The {side} folder is empty, but this job had files there. Is a drive not mounted? "
                f"Nothing was changed.")
    if "error reading source root directory: directory not found" in text:       # only the remote: the local one is looked at before
        return "The remote folder is not there, but this job had files there. Is a drive not mounted? Nothing was changed."
    return cause(text)


NOTHING_YET = ("There is nothing to sync yet: the folder on the other side does not exist, and the one on this computer is empty. Put a file "
               "into it, then press Try again; the folder on the other side is made then.")


WAS_EMPTY = ("Both folders of this job were empty at its last sync, so rclone has no record to go by. Press Resync once; "
             "the next planned run does it too.")


def _was_empty(key, output, context):
    """Did rclone stop because there was nothing on either side at the last sync, and not over a damaged record?"""
    return "mpty prior Path" in (output or "") and (
        context.state_store or get_sync_state_store()).sync_state.had_files.get(key) is False


def _nothing_there(key, remote_path, local_path, context):
    """Are both sides empty now, looked at anew? What was written down of an earlier run is not believed here."""
    options = options_for('bisync', context, context.job)
    try:
        return not has_files(local_path) and not list_files(remote_path, options, lambda args: run_rclone_command(args, context))
    except SyncError as e:
        log_message(f"{key}: could not look whether the other side is empty: {e}")
        return False


def reason_of(output):
    """For a run that failed: what is the matter, or at least rclone's own words for it."""
    said = first_error(output)
    return explain(output) or ("rclone ended without giving a reason. Perhaps it was ended from outside." if said == "it gave no reason" else
                               f'rclone broke off. It says: "{said}"')


def _remote(context):
    return f"{context.job.rclone_remote}:{context.job.remote}"


def _shares_folder(key, context, state):
    """Has another job of the config with the same local folder (as the names of listings go) been synced?
    Then a listing that only looks like this job's is that one's."""
    return any(other in state.sync_status and _same_local(job, context.job)
               for other, job in _other_jobs(key).items())


def _other_jobs(key):
    from rclone_bisync_manager.config import get_config

    config = getattr(get_config(), "_config", None)
    return {k: job for k, job in (config.sync_jobs if config else {}).items() if k != key}


def _same_local(job, other):
    return same_listing_name(os.path.normpath(job.local), os.path.normpath(other.local))


def twin_job(key, context):
    """Another job whose listings rclone would write into the same files, though its folders are others: each
    run then compares with what the other job left there and takes that job's files for deleted ones."""
    def folders(job):
        return os.path.normpath(job.local), f"{job.rclone_remote}:{job.remote.strip('/')}"

    def place(job):
        return listings_folder(options_for('bisync', context, job))

    for other, job in _other_jobs(key).items():
        if (_same_local(job, context.job) and same_listing_name(folders(job)[1], folders(context.job)[1])
                and folders(job) != folders(context.job) and place(job) == place(context.job)):
            return other
    return None


def expects_files(key, context):
    """Has this job been synced before, with files in it? A bisync result is only ever recorded after a
    first resync that worked. What the state does not know (written by an older version, or lost) rclone's
    listing of the last run does; without one, a job that was synced counts as one with files. Where the caches
    were emptied only the Log page's history still knows that; it is a reason to ask, never one to go on."""
    state = (context.state_store or get_sync_state_store()).sync_state
    known = state.had_files.get(key)
    if known is None:
        known = had_files(_remote(context), os.path.join(context.local_base_path, context.job.local),
                          options_for('bisync', context, context.job), exact_only=_shares_folder(key, context, state))
    if known is None:
        known = key in state.sync_status or runs.had_good_run(
            key, os.path.join(context.local_base_path, context.job.local), _remote(context))
    return known


def remember_files(key, local_path, context):
    """Note whether the job has files now, as rclone sees them: excluded ones do not count."""
    known = has_files_now(local_path, options_for('bisync', context, context.job))
    store = context.state_store or get_sync_state_store()
    store.sync_state.had_files[key] = has_files(local_path) if known is None else known


def _must_have_files(key, side, context):
    """Is an empty side a drive that is away? Not where the user asked for a resync, knowing that it is empty."""
    if context.force_resync and (getattr(context, "may_be_empty", None) is None or side in context.may_be_empty):
        return False
    return expects_files(key, context)


def refuse_missing_side(key, path):
    """Stop before an empty or missing side is taken for the job's real folder. A resync would refill
    it, and once the real one is back its old files would count as the newest changes: they overwrite
    what changed meanwhile, and what is new on the other side is deleted."""
    msg = (f"{path} is empty or missing, but this job had files there. Is a drive not mounted? Nothing "
           f"was changed. Once the files are back, the job goes on at its next run. If the folder is meant to be "
           f"empty and should be filled from the other side: choose 'Fill it' in the window.")
    log_message(f"Without the window, to fill it: stop the daemon and run `rclone-bisync-manager sync {shlex.quote(key)} --resync`.")
    tell_once(key, f"Sync of {key}: waiting", msg)
    raise SyncError(msg)


def has_files(folder):
    return any(files for _root, _dirs, files in os.walk(folder))


def resolve_access_check(context):
    """Resolve whether this job wants rclone's --check-access, and under which filename.

    The RCLONE_TEST marker is only required when the user asks for --check-access.
    rclone defaults that off and so do we: requiring the marker unconditionally makes
    every first-time sync fail until the user hand-creates a file nothing told them
    about. Deletions stay guarded by bisync's --max-delete (50% by default).

    A YAML `null` value means "pass the bare flag", so absent is the only "off"
    besides an explicit `false`. rclone's variables count where the option does not say otherwise (in_force).

    On if the bisync or the resync of the job has it: a resync without it is followed by a bisync with it, and
    a job must not start without the file only because one of the two kinds of run does not ask for it.
    """
    from rclone_bisync_manager.config import get_config

    general = (context.rclone_options, context.bisync_options, context.resync_options)
    own = (context.job.rclone_options, context.job.bisync_options, context.job.resync_options)
    enabled = any(in_force({**general[0], **general[i], **own[0], **own[i]}, "check_access") is not False for i in (1, 2))
    named = in_force({**general[0], **general[1], **general[2], **own[0], **own[1], **own[2]}, "check_filename")
    return enabled, named if isinstance(named, str) and named else get_config().rclone_test_file_name


def check_marker(key, local_path, remote_path, name, context):
    """Stop before anything is created or compared where the file of --check-access is missing.

    A side that cannot be looked at, and a side that is empty or gone although the job had files there, are
    told as they are without check_access, with the same words and tries. No rclone run follows: one without
    --check-access, or one that finds the file gone just then, must not come after this look."""
    options = options_for('bisync', context, context.job)
    args = option_args({k: v for k, v in without_filters(options).items() if k not in NOT_FOR_COPY})
    hiding = filter_variables()
    env = {k: v for k, v in rclone_env().items() if k not in hiding}

    def look(command):
        try:
            return run_rclone_command(command, context, env)
        except SyncError as e:
            due = read_status(key, context=context).get("resync_status") in RESYNC_PENDING_STATES
            if STOPPED in str(e) and context.force_resync and not due:
                raise SyncError(f"{STOPPED} The resync you asked for is dropped: ask for it again if you still want it.")
            raise

    lacking = []
    for side, path in (("local", local_path), ("remote", remote_path)):
        state, said = check_access_marker(path, name, args, look)
        if state is None:
            continue
        if state == "unreadable":
            _as_the_run_that_was_due(key, context, local_path, remote_path)
            raise SyncError(cause(said) or f"{path} could not be looked at. {first_error(said)}")
        if state in ("empty", "no_folder") and _must_have_files(key, side, context):
            refuse_missing_side(key, path)
        lacking.append((side, path, state))
    if not lacking:
        return
    config = options.get("config") or os.environ.get("RCLONE_CONFIG")
    in_config = any(o.get("check_access", False) is not False for o in (options, options_for('resync', context, context.job)))
    message, commands = marker_message(key, lacking, local_path, remote_path, name, config, options, context, in_config)
    log_error(message + ("\nIn a terminal:\n" + commands if commands else ""))
    tell_once(key, f"Sync of {key}: failed", message + ("\nThe window and the log have the commands." if commands else ""))
    error = SyncError(message)
    error.commands = commands
    raise error


def _as_the_run_that_was_due(key, context, local_path, remote_path):
    """The other side is away before the run could begin. A resync that was due stays due, also one that was asked
    for, and its failure is recorded as one of a resync, so that it is tried again like one that rclone gave up."""
    if not (context.force_resync or read_status(key, context=context).get("resync_status") in RESYNC_PENDING_STATES):
        return
    if not context.dry_run:
        _begin_resync(key, context, context.state_store or get_sync_state_store(), remote_path, local_path)
        write_status(key, resync_status="FAILED", context=context)
    context.at_resync = True


def shell_word(text):
    """Quoted so that bash, zsh and fish read it alike: fish takes a backslash inside '...' for more than itself."""
    if shlex.quote(text) == text:
        return text
    return "'" + re.sub(r"['\\]", lambda m: "'\\" + m[0] + "'", text) + "'"


def storage_options():
    """The names of rclone's options that belong to one kind of storage, as rclone itself lists them; some of them
    say where on it the files are. Empty if rclone cannot be asked."""
    try:
        said = subprocess.run(["rclone", "config", "providers"], capture_output=True, text=True, timeout=30, env=rclone_env())
        return {f"{kind['Prefix']}_{option['Name']}" for kind in json.loads(said.stdout) if kind["Prefix"] != "local"
                for option in kind["Options"]}
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return set()


def marker_message(key, lacking, local_path, remote_path, name, config, options, context, in_config=True):
    """What is missing where, and the commands that make it: (message, commands)."""
    from rclone_bisync_manager.preview import missing_drive

    first, said, commands, in_the_way, emptied, remote_command = [], [], [], False, [], False
    for side, path, state in lacking:
        drive = missing_drive(path) if side == "local" else None
        if drive:       # what is made there now lands on the wrong disk
            first.append(f"No drive is mounted at {drive}, so {path} is not the real folder. Mount the drive and press Try again.")
        elif state in ("empty", "no_folder"):
            emptied.append(path)
        if state == "no_folder":
            said.append(f"The folder {path} is not there, so there is no file {name} in it.")
        elif state == "a_folder":
            said.append(f"{name} in {path} is a folder, and it has to be a file: rename or remove the folder first.")
            in_the_way = True
        else:
            said.append(f"There is no file {name} in {path}.")
        if side == "remote":
            remote_command = True
            gap = "" if path.endswith((":", "/")) else "/"
            option = f"--config {shell_word(str(config))} " if config else ""
            commands.append(f"rclone touch {option}{shell_word(path + gap + name)}")
        elif not drive:
            commands += [f"mkdir -p {shell_word(path)}", f"touch {shell_word(os.path.join(path, name))}"]
    if emptied:
        first.append(f"Does a drive or share belong at {' or at '.join(emptied)} that is not mounted now? Then mount it and "
                     f"press Try again, and make nothing there.")
    store = context.state_store or get_sync_state_store()
    synced = store.sync_state.get_job_state(key)["last_good"] is not None \
        and store.sync_state.folders.get(key) in (None, [remote_path, local_path])
    then = ("This job has synced before: if the file was there then, find out why it is gone before you put it back."
            if synced else
            "If both folders are the right ones, make what is missing and press Try again. Without this check: take "
            + ("check_access out of the config file." if in_config else
               "RCLONE_CHECK_ACCESS out of the environment this program is started in, and start it again."))
    moving = sorted(set(options) & storage_options()) if remote_command else []
    if moving and not in_the_way:
        then += (f"\nThe job has rclone options for its kind of storage ({', '.join(moving)}), which the command for "
                 f"{remote_path} leaves out. Where one of them says where the files are, add it to the command, or make "
                 f"the file in the cloud's own web page.")
    message = " ".join([f"Access check failed for {key}.", *first, *said]) + (
        f" {'The config' if in_config else 'The variable RCLONE_CHECK_ACCESS'} asks for that file in both folders before each "
        f"run{' (check_access)' if in_config else ''}, so that a drive that is away is noticed. Nothing was changed.\n{then}")
    return message, "" if in_the_way else "\n".join(commands)


def perform_sync_operations(key, context=None):
    """Run resync/bisync for one job. Requires context (from build_sync_context); force flags come from context.force_bisync/context.force_resync. Returns whether the job was synced; raises when it could not start or its resync failed. Caller should set config_obj._last_log_position = context.log_state.last_log_position after return."""
    SAID.discard(key)
    earlier = _recorded_error(context)
    recorder = runs.begin(key, context) if context is not None else None
    if context is not None:
        (context.state_store or get_sync_state_store()).remotes[os.path.join(context.local_base_path, context.job.local)] = _remote(context)
    good, watched = False, None
    note_run(key, context, begins=True)
    try:
        if recorder is not None:
            context.recorder = recorder
            watched = standstill.watch(recorder, f"{context.job.rclone_remote}:{context.job.remote}")
        good = _perform(key, context)
        return good
    except Exception as e:
        tell_failure(key, e)
        # rclone's own code and reason, where this run has recorded them, say more.
        now = _recorded_error(context)
        record_failure(key, context, None if now is not None and now is not earlier else in_words(e),
                       getattr(e, "commands", None))
        raise
    except KeyboardInterrupt:       # by hand in a terminal
        record_failure(key, context, STOPPED)
        raise
    finally:
        if watched is not None:
            watched.end()
        if good or not _shutting_down():
            note_run(key, context, begins=False)
        runs.end(recorder, "ok" if good else "stopped" if _shutting_down() else "failed",
                 None if good or context is None else describe(
                     _recorded_error(context), os.path.join(context.local_base_path, context.job.local)))


def note_run(key, context, begins):
    """Written down before a run begins and taken away at its real end, so that one that was cut off (by the end of the
    daemon, a power cut) is not taken for finished: the daemon does it again (daemon_functions.go_on_after_cut)."""
    if context is not None and context.dry_run:
        return
    store = (context.state_store if context is not None else None) or get_sync_state_store()
    try:
        with STATE_LOCK:
            if begins:
                store.sync_state.unfinished[key] = datetime.now().isoformat()
                store.sync_state.filters_before.pop(key, None)
            elif store.sync_state.unfinished.pop(key, None) is None:
                return
            store.save()
    except OSError as e:
        log_error(f"Could not write down that a run of {key} {'begins' if begins else 'has ended'}: {e}")


def _recorded_error(context):
    if context is None:
        return None
    errors = (context.state_store or get_sync_state_store()).sync_errors
    return errors.get(os.path.join(context.local_base_path, context.job.local))


def _shutting_down():
    import rclone_bisync_manager.daemon_state as daemon_module

    return daemon_module.daemon_state is not None and daemon_module.daemon_state.shutting_down


def record_failure(key, context, message, commands=None):
    """A run that never reached rclone leaves the last good result standing; show the failure instead."""
    if context is None or context.dry_run or _shutting_down():
        return
    store = context.state_store or get_sync_state_store()
    try:
        with STATE_LOCK:
            if key in store.sync_state.sync_status:
                store.sync_state.sync_status[key] = "FAILED"
            if message:
                store.update_sync_error(os.path.join(context.local_base_path, context.job.local),
                                        "Resync" if getattr(context, "at_resync", False) else "Sync", -1, message,
                                        *([commands] if commands else []))
            store.save()
    except OSError as e:
        log_error(f"Could not save the state of {key}: {e}")


def _perform(key, context):
    from rclone_bisync_manager.exceptions import ValidationError

    if context is None:
        raise ValidationError("perform_sync_operations requires context.")
    value, started = context.job, datetime.now()
    local_path = os.path.join(context.local_base_path, value.local)
    remote_path = f"{value.rclone_remote}:{value.remote}"

    if not os.path.isdir(context.local_base_path):
        raise SyncError(f"{context.local_base_path} (local_base_path) is not there. Is a drive not mounted? "
                        f"Nothing was changed. Once it is back, the job goes on at its next run.")

    problem = rclone_problem()
    if problem:
        raise SyncError(problem)

    problem = rules_file_problem(context.exclusion_rules_file)
    if problem:
        raise SyncError(f"{problem}. Nothing was synced, because what it excludes would be synced too; the job goes "
                        f"on at its next run once the file is back. If you need no rules, remove the line from the config.")

    twin = twin_job(key, context)
    if twin:
        raise SyncError(f"rclone cannot tell the jobs {key} and {twin} apart: the names of their folders differ only "
                        f"in characters it leaves out or replaces (braces and what is in them, blanks, : ? *), and "
                        f"each would take the other's files for deleted ones. So neither is synced. Rename a folder, or "
                        f"give one of the two jobs a `workdir` of its own in its rclone_options.")

    check_enabled, marker_file = resolve_access_check(context)
    if check_enabled:
        # Check before creating anything. If local_path is a mount point that failed to
        # mount, creating the directory first would paper over the very condition
        # --check-access exists to catch.
        check_marker(key, local_path, remote_path, marker_file, context)

    if context.force_resync:
        from rclone_bisync_manager.preview import missing_drive
        drive = missing_drive(local_path)
        if drive:       # it may have gone since the resync was asked for
            msg = (f"No drive is mounted at {drive}, so {local_path} is not the real folder, but this job had files "
                   f"there. Nothing was changed. Mount the drive, then ask for the resync again if it is still needed.")
            tell_once(key, f"{key}: the resync did not start", msg)
            raise SyncError(msg)
    if not os.path.isdir(local_path) and _must_have_files(key, "local", context):
        refuse_missing_side(key, local_path)
    ensure_local_directory(local_path)

    log_message(f"Performing sync operation for {key}. Force bisync: {context.force_bisync}, Force resync: {context.force_resync}, Dry run: {context.dry_run}")

    if context.state_store is None or context.state_store is get_sync_state_store():
        note_changed_filters(key)
    try:
        fingerprints = (context.state_store or get_sync_state_store()).sync_state.filter_fingerprints
        filters_at_start = fingerprints.get(key)

        def still_owed(result):
            """A run's resync result, unless the filters changed while it ran: that resync is still to come."""
            return result if fingerprints.get(key) == filters_at_start else "NONE"

        status = read_status(key, context=context)
        resync_status = status.get("resync_status", "NONE")
        log_message(f"Current resync status for {key}: {resync_status}")

        resync_result = status.get("resync_status", "NONE")
        bisync_result = status.get("sync_status", "NONE")

        if context.force_resync or resync_status in RESYNC_PENDING_STATES:
            log_message(f"Initiating resync for {key}. Force resync: {context.force_resync}, Resync status: {resync_status}")
            if not context.dry_run:
                _begin_resync(key, context, context.state_store or get_sync_state_store(), remote_path, local_path)
            elif not context.force_resync:
                context.resync_mode = (context.state_store or get_sync_state_store()).sync_state.chosen(
                    key, remote_path, local_path)
            context.at_resync = True
            write_status(key, resync_status="IN_PROGRESS", context=context)
            try:
                resync_result, _ = resync(key, remote_path, local_path, context)
            except SyncError:
                write_status(key, resync_status="FAILED", context=context)     # still owed
                raise
            with STATE_LOCK:
                if resync_result == "COMPLETED" and not context.dry_run:
                    done = (context.state_store or get_sync_state_store()).sync_state
                    done.resync_choices.pop(key, None)        # it was for this resync, not for one that is owed anew
                    if still_owed(resync_result) == "COMPLETED":
                        done.resync_reasons.pop(key, None)
                write_status(key, resync_status=still_owed(resync_result), context=context)

            if resync_result == "COMPLETED" and context.dry_run:
                # A dry resync leaves no listings, so a bisync after it can only abort ("must run --resync").
                log_message(f"Dry run for {key}: the first sync was only tried, nothing was changed.")
            elif resync_result == "COMPLETED":
                context.at_resync = False
                log_message(f"Resync completed for {key}, proceeding with bisync.")
                # Here too: rclone's bisync of an empty job fails, and must not count as "had files".
                remember_files(key, local_path, context)
                if (context.state_store or get_sync_state_store()).sync_state.had_files.get(key) is False:
                    log_message(f"{key}: both sides are empty, nothing to do yet.")
                    bisync_result = "COMPLETED"
                else:
                    bisync_result, _, _ = bisync(key, remote_path, local_path, context)
                write_status(key, sync_status=bisync_result, context=context)
            else:
                why = (context.state_store or get_sync_state_store()).sync_errors.get(local_path) if context.dry_run else None
                error_msg = (f"The dry run of {key} did not come through: {str((why or {}).get('message')).removeprefix('stopped. ')}" if why else
                             f"Resync failed for {key}. It will be retried on the next run.")
                log_error(error_msg)
                raise SyncError(error_msg)
        else:
            log_message(f"Proceeding with bisync for {key}. Force bisync: {context.force_bisync}")
            if getattr(context, "approved", None) is not None:
                check_approved(key, remote_path, local_path, context)
            bisync_result, bisync_code, bisync_output = bisync(key, remote_path, local_path, context)
            was_empty = bisync_result != "COMPLETED" and _was_empty(key, bisync_output, context)
            if was_empty and _nothing_there(key, remote_path, local_path, context):
                log_message(f"{key}: both sides are still empty, nothing to do yet.")
                bisync_result = "COMPLETED"
            write_status(key, sync_status=bisync_result, context=context)
            if bisync_result == "COMPLETED":
                (context.state_store or get_sync_state_store()).remove_sync_error(local_path)
                RETRYABLE_STREAK.pop(key, None)

            # Not by itself at once: a run that brought the first files and was cut off leaves the same record, and a
            # resync brings back what was deleted since. So it is told first, like every owed resync.
            reason = None if bisync_result == "COMPLETED" else WAS_EMPTY if was_empty else explain(bisync_output)
            before = (context.state_store or get_sync_state_store()).sync_state.folders.get(key)
            if bisync_code in RESYNC_REQUIRED_EXIT_CODES and before not in (None, [remote_path, local_path]) and bisync_result != "COMPLETED" \
                    and resync_verdict(bisync_output) == "required":
                reason = (f"The config names other folders for this job than at its last run: {local_path} and {remote_path}. If one of them is not written right, "
                          "correct it in the config file.")
            without_window(key, reason)
            if reason and "is still working" in reason:
                log_message(f"Sync of {key} waits: {reason}")
            elif bisync_result != "COMPLETED" and (reason or bisync_code not in RESYNC_REQUIRED_EXIT_CODES):
                tell_once(key, f"{key}: needs a resync" if was_empty else f"Sync of {key}: failed", reason or reason_of(bisync_output))

            if bisync_result != "COMPLETED" and bisync_code in RESYNC_REQUIRED_EXIT_CODES:
                verdict = resync_verdict(bisync_output)
                if verdict == "required":
                    # rclone's listings are gone or unusable. Without this the job would run the
                    # same doomed bisync on every future tick forever, since nothing else ever
                    # moves resync_status off COMPLETED.
                    RETRYABLE_STREAK.pop(key, None)
                    log_error(
                        f"Bisync for {key} aborted with exit {bisync_code}; rclone's listings "
                        f"are unusable. Scheduling a resync for the next run."
                    )
                    resync_result = "FAILED"
                    if not context.dry_run:
                        (context.state_store or get_sync_state_store()).sync_state.resync_reasons[key] = (
                            "broken" if resync_reason(bisync_output) == "empty" and not was_empty else resync_reason(bisync_output))
                    write_status(key, resync_status=resync_result, context=context)
                    if not reason and not context.dry_run:
                        from rclone_bisync_manager.tray_text import WHY
                        why = resync_reason(bisync_output)
                        tell_once(key, f"{key}: needs a resync", f"{reason_of(bisync_output) if why == 'broken' else WHY[why]} "
                                  "The job needs a resync now; the window shows what it does.")
                elif verdict == "retryable":
                    streak = RETRYABLE_STREAK.get(key, 0) + 1
                    RETRYABLE_STREAK[key] = streak
                    log_error(
                        f"Bisync for {key} aborted with exit {bisync_code}; rclone says the error "
                        f"is {RESYNC_NOT_REQUIRED_MARKER} ({streak} in a row). The next run "
                        f"retries the bisync."
                    )
                    if streak == RETRYABLE_NOTIFY_AFTER and key not in HOLD:
                        notify_user(
                            f"Sync of {key}: failed {streak} times in a row",
                            f"{reason or reason_of(bisync_output)} The next run tries again.", key)
                else:
                    msg = (
                        f"Bisync for {key} aborted with exit {bisync_code} and rclone's output "
                        f"says neither '{RESYNC_REQUIRED_MARKER}' nor "
                        f"'{RESYNC_NOT_REQUIRED_MARKER}'. Not resyncing automatically: check the "
                        f"rclone log, then run `rclone-bisync-manager sync {shlex.quote(key)} --resync` if needed."
                    )
                    log_error(msg)
                    notify_user(f"Sync of {key}: failed", f"{reason or reason_of(bisync_output)} Whether a resync helps, rclone does not "
                                f"say. In the window, More > Resync… shows what one would do.", key)

        if bisync_result == "COMPLETED":
            TOLD.pop(key, None)
            if not context.dry_run:
                report_two_versions(key)

        if context.dry_run:
            log_message(f"Dry run for {key}: results are not written to the sync state.")
            return "FAILED" not in (resync_result, bisync_result)

        store = context.state_store or get_sync_state_store()
        if bisync_result == "COMPLETED":
            remember_files(key, local_path, context)
        with STATE_LOCK:
            store.sync_state.update_job_state(key,
                                              sync_status=bisync_result,
                                              resync_status=still_owed(resync_result),
                                              last_sync=datetime.now())
            if bisync_result == "COMPLETED":
                store.sync_state.folders[key] = [remote_path, local_path]
                store.sync_state.good_starts[key] = started.isoformat()
            store.save()
        return bisync_result == "COMPLETED"
    except Exception as e:
        log_error(f"Sync failed for job '{key}': {e}\n{traceback.format_exc()}")
        raise SyncError(f"Sync failed for job '{key}': {str(e)}")


def check_approved(key, remote_path, local_path, context):
    """The user has said yes to certain deletions. Stop when more is missing now; else let just these pass:
    max_delete is set to their share, so rclone itself still stops a drive that goes away in this moment."""
    from rclone_bisync_manager.preview import Missing, both_sides

    options = options_for('bisync', context, context.job)
    now = Missing(key, remote_path, local_path, options,
                  *both_sides(remote_path, local_path, options, lambda args: run_rclone_command(args, context)))
    more = now.beyond(context.approved)
    if more:
        msg = (f"Nothing was deleted: {len(more)} more {'file is' if len(more) == 1 else 'files are'} missing now than when you were asked "
               f"({_some(more)}). That is more than one run may delete. Look at it again.")
        tell_once(key, f"Sync of {key}: waiting", msg)
        raise SyncError(msg)
    context.approved_percent = now.percent()
    log_message(f"{key}: the deletion of {_n(now.here)} missing here and {len(now.there)} missing on the "
                f"other side was approved; max_delete is {context.approved_percent} for this run.", logging.WARNING)


def bisync(key, remote_path, local_path, context):
    log_message(f"Bisync started for {local_path} at {datetime.now()}" +
                (" - Performing a dry run" if context.dry_run else "") +
                (f" - Force bisync {'enabled' if context.force_bisync else 'disabled'}"))

    rotate_rclone_log_if_large(context)
    # Record where rclone's log ends BEFORE the run, so afterwards we scan only this run's lines.
    context.log_state.last_log_position = get_log_file_position(context)
    run_start = context.log_state.last_log_position

    rclone_args = ['rclone', 'bisync', remote_path, local_path]
    rclone_args.extend(get_rclone_args('bisync', context))
    window = coarse_times(remote_path, local_path, options_for('bisync', context, context.job))
    if window:
        log_message(f"rclone's record of {key} holds the times of the files here less exactly than they are, as after a resync that took "
                    f"the version on the remote: --modify-window {window} for this run.")
        rclone_args.extend(['--modify-window', window])
    watch = None if context.dry_run else watch_deletions(local_path, context)

    result = run_rclone_command(rclone_args, context)
    output = run_output(result, context, run_start)

    check_for_hash_warnings(key, context)
    if result.returncode in (0, 9) and not context.dry_run:
        report_no_times(context.job_key, output, context)

    sync_result = handle_rclone_exit_code(
        result.returncode, local_path, "Bisync", store=context.state_store or get_sync_state_store(),
        reason=WAS_EMPTY if result.returncode and _was_empty(context.job_key, output, context) else reason_of(output),
    )
    log_message(f"Bisync status for {local_path}: {sync_result}")
    if watch and sync_result == "COMPLETED":
        report_deletions(context.job_key, watch, getattr(context, "approved", None) is not None)
    return sync_result, result.returncode, output


def watch_deletions(local_path, context):
    try:
        return Watch(local_path, options_for('bisync', context, context.job))
    except OSError as e:
        log_error(f"Deletions of this run are not counted: {e}")
        return None


def report_no_times(key, output, context):
    """The other side keeps no file times, and nothing else tells rclone that a file of the same size was changed. The run then ends
    well without it. Told once for each job; the window goes on saying it."""
    try:
        options = options_for('bisync', context, context.job)
        blind = "Modtime compare was requested but at least one remote does not support it" in output and (
            "have no hashes in common" in output or "checksum" not in options and "checksum" not in str(options.get("compare")))
        if not blind and ("quiet" in options or str(options.get("log_level") or "").upper() in ("WARNING", "ERROR", "CRITICAL", "EMERGENCY", "ALERT")):
            return      # rclone was told to say less
        if runs.no_times(key, blind):
            notify_user(f"{key}: some changes are not seen", f"{_remote(context).partition(':')[0]} keeps no times of files. A file that you change without a change of its size, "
                        "on either side, is therefore not synced, and the run still counts as good. The window says what you can do.", key)
    except OSError as e:
        log_error(f"It could not be noted that the remote of {key} keeps no file times: {e}")


def report_two_versions(key):
    """A file that was changed on both sides is gone under its own name, or the other version lies beside it. Seen from the run that is going on."""
    from rclone_bisync_manager.tray_runs import _pairs
    recorder = runs.CURRENT
    if recorder is None or recorder.key != key:
        return
    recorder.catch_up()
    pairs = _pairs({"changes": recorder.words.changes})
    if pairs:
        names = [" and ".join(sorted({name for name, _ in pair})) for pair in pairs]
        notify_user(f"{key}: {_n(pairs)} in two versions", f"Both sides had changed {'it' if len(pairs) == 1 else 'them'}, so both versions were kept: {_some(names)}. "
                    "Nothing is lost. The window says what to do.", key)


def report_deletions(key, watch, approved=False):
    """Say so when a run deleted many files; the log has every name."""
    try:
        found = watch.result()
    except OSError as e:
        log_error(f"Deletions of this run are not counted: {e}")
        return
    if not found:
        return
    parts = []
    for names, gone, side in ((found[0], "locally", "the remote"), (found[1], "on the remote", "this computer")):
        if names:
            log_message(f"Bisync of {key} deleted on {side}, because gone {gone}: " + ", ".join(names),
                        logging.WARNING)
            parts.append(f"{_n(names)} {'was' if len(names) == 1 else 'were'} gone {gone} and {'is' if len(names) == 1 else 'are'} now deleted on {side} too: {_some(names)}.")
    if approved:
        notify_user(f"{key}: deleted as you said", " ".join(parts))
        return
    notify_user(f"{key}: {len(found[0]) + len(found[1])} files deleted", " ".join(parts) + " The Log page names them all. This program keeps no "
                "copy; many clouds have a trash of their own. If this was not you, a drive may be only partly there: Pause all keeps further "
                "runs from deleting more.", key)


def run_output(result, context, start):
    """Everything rclone said during this run: its stderr (where it logs without --log-file) plus
    the lines it appended to its log file since `start`."""
    parts = [getattr(result, "stderr", None) or ""]
    path = getattr(context, "rclone_log_file_path", None)
    if path and os.path.exists(path) and os.path.getsize(path) > start:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            f.seek(start)
            parts.append(f.read())
    return "\n".join(parts)


def _configured_job_paths(context):
    """Local paths of every configured job; the resynced job's own when no config is loaded."""
    from rclone_bisync_manager.config import get_config

    try:
        c = get_config()
        return [os.path.join(str(c.local_base_path), job.local) for job in c.sync_jobs.values()]
    except Exception:
        return []


def _configured(context, name):
    """The value a resync option has in the config; None when not set."""
    return options_for('resync', context, context.job).get(name)


def _writable(folder):
    """Can the folder be made, or be written to when it is there?"""
    while not os.path.exists(folder):
        folder = os.path.dirname(folder)
    return os.access(folder, os.W_OK | os.X_OK)


def backup_folder(key, local_path, context, job_paths=None):
    """The job's folder for files a resync replaces: under local_base_path but outside every job's
    path. rclone refuses a backup dir inside the job it resyncs, and one inside any job's tree would
    be synced up as data. Where a job's path contains it (a job at the base path), the manager's state
    directory is used. None where that lies inside a job too."""
    from rclone_bisync_manager.config import get_state_dir

    paths = [os.path.realpath(p) for p in
             [local_path] + list(job_paths if job_paths is not None else _configured_job_paths(context))]
    for root in (os.path.join(str(context.local_base_path), RESYNC_BACKUP_DIRNAME),      # may not be writable
                 os.path.join(get_state_dir(), "backups")):
        backup = os.path.realpath(os.path.join(root, key))
        if _writable(backup) and not any(os.path.commonpath([backup, p]) == p for p in paths):
            return backup
    return None


def resync_safety_args(key, local_path, context, job_paths=None):
    """--resync-mode and --backup-dir2 for a resync, unless the job's options already set them."""
    args = []
    if _configured(context, "resync_mode") is None and not getattr(context, "resync_mode", None):
        args.extend(["--resync-mode", RESYNC_DEFAULT_MODE])
    if _configured(context, "backup_dir2") is None:
        backup = backup_folder(key, local_path, context, job_paths)
        if backup:
            args.extend(["--backup-dir2", os.path.join(backup, LOCAL_PENDING)])
    return args


def settle_local(key, local_path, context, final):
    """Give the replaced local files of a resync their final folder. Returns (that folder or None, their names)."""
    root = backup_folder(key, local_path, context)
    if not root:
        return None, []
    final = os.path.join(root, final)
    names = settle(os.path.join(root, LOCAL_PENDING), final, local_path)
    for rel in names:
        log_message(f"Resync of {key} replaced local file {printable(rel)}; previous version in {final}",
                    logging.WARNING)
    return final, names


def report_cut_off(key, local_path, context, stamp):
    """A resync that was stopped or killed could not say which local files it had replaced. Say it now. The
    remote's versions need no such step: the next resync that works names them."""
    final, names = settle_local(key, local_path, context, f"{stamp}-cut-off")
    if names:
        notify_user(f"Resync of {key}: an earlier one was cut off",
                    f"It had replaced {_n(names, 'local ')}; previous versions kept in {final}: {_some(names)}")


def _resync_reason_of(said, first, dry=False):
    if first and dry and "directory not found" in said:
        return ("A dry run cannot show this first sync: the folder on the other side does not exist yet. Make it there, or do the first sync for real, which "
                "makes it.")
    return NOTHING_YET if first and "error reading source root directory: directory not found" in said else reason_of(said)


def resync(key, remote_path, local_path, context):
    log_message(f"Resync called with force_resync: {context.force_resync}")

    log_message(f"Resync started for {local_path} at {datetime.now()}" +
                (" - Performing a dry run" if context.dry_run else ""))

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if not context.dry_run and backup_folder(key, local_path, context) is None and None in (
            _configured(context, "backup_dir1"), _configured(context, "backup_dir2")):
        msg = (f"Not started, nothing was changed: there is no place for the files it would replace, because "
               f"every folder for them lies inside a synced folder or cannot be written to. Set backup_dir1 (on the remote) and "
               f"backup_dir2 (local) in the resync_options of {key}, both outside the synced folders.")
        tell_once(key, f"{key}: the resync did not start", msg)
        raise SyncError(msg)
    dates = None
    # "The newer one" may have been chosen in the window while nobody could look whether the remote keeps file times.
    if not context.dry_run and (not context.force_resync or getattr(context, "resync_mode", None) in BY_DATE):
        dates = wait_for_a_choice(key, remote_path, local_path, context)
    safety = resync_safety_args(key, local_path, context)
    first, back, seen = not expects_files(key, context), None, {}
    if not context.dry_run:
        try:
            report_cut_off(key, local_path, context, stamp)
        except OSError as e:
            msg = f"Not started, nothing was changed: the backups of an earlier resync cannot be put away ({e})."
            tell_once(key, f"{key}: the resync did not start", msg)
            raise SyncError(msg)
        copies, hidden, local_backup = keep_versions(key, remote_path, local_path, context, stamp, seen)
        back = look_what_is_missing(key, remote_path, local_path, context, seen)
        if has_files(local_path) and (copies or _configured(context, "backup_dir1") is not None):
            first = False       # files on both sides: the whole cache may be lost, and deleted files come back
    rclone_args = ['rclone', 'bisync', remote_path, local_path, '--resync']
    rclone_args.extend(get_rclone_args('resync', context))
    rclone_args.extend(safety)
    log_message(f"Resync safety options for {key}: {' '.join(safety) or '(configured by the job)'}")

    log_start = get_log_file_position(context)
    result = run_rclone_command(rclone_args, context)
    said = run_output(result, context, log_start)
    sync_result = handle_rclone_exit_code(
        result.returncode, local_path, "Resync", store=context.state_store or get_sync_state_store(),
        reason=_resync_reason_of(said, first, context.dry_run),
    )
    log_message(f"Resync status for {local_path}: {sync_result}")
    if sync_result != "COMPLETED" and not context.dry_run:
        _note_other_side(context.state_store or get_sync_state_store(), local_path, remote_path)

    if not context.dry_run:
        drop_unneeded(hidden, local_path, local_backup)
        if sync_result == "COMPLETED":
            note_what_came_back(key, back, context, dates)
        report_resync(key, local_path, context, sync_result, copies, stamp,
                      _resync_reason_of(said, first), first)
    return sync_result, result.returncode


def _note_other_side(store, local_path, remote_path):
    """With which other side a resync failed: after a change of the job's folders what it said is void."""
    error = store.sync_errors.get(local_path)
    if error:
        error["remote"] = remote_path
        store._save_sync_errors()


def look_what_is_missing(key, remote_path, local_path, context, seen):
    """While rclone's record of the last good run is still there. The resync does not wait for it or fail by it."""
    try:
        return came_back.Look(key, remote_path, local_path, options_for('bisync', context, context.job), seen["here"], seen["there"],
                              (context.state_store or get_sync_state_store()).sync_state, context.force_resync)
    except Exception as e:
        log_error(f"Which files the resync of {key} brings back cannot be told: {e}")
        return None


def note_what_came_back(key, back, context, dates=None):
    recorder = getattr(context, "recorder", None)
    if recorder is None or not getattr(recorder, "resync", None):
        return
    try:
        found = back.result(lambda args: run_rclone_command(args, context), dates) if back else {"record": "error"}
    except Exception as e:
        log_error(f"Which files the resync of {key} brought back cannot be told: {e}")
        found = {"record": "error"}
    try:        # nothing in here makes a finished resync a failed run
        if back and found != {"record": "error"} and not back.hold(found, {k: recorder.resync.get(k) for k in ("why", "mode")}):
            recorder.unheld = True
        if found and not (context.force_resync and found["record"] == "error"):
            recorder.resync["back"] = found
            for group in found.get("groups") or ():
                log_message(f"Resync of {key} brought back what was missing on the {group['side']} side since {group['since']}: "
                            + ", ".join(printable(n[0]) for n in group["names"]))
    except Exception as e:
        log_error(f"Which files the resync of {key} brought back cannot be written down: {e}")


def cannot_look(key, error):
    msg = f"Not started, nothing was changed: {str(error).rstrip('.')}." + ("" if kind_of(str(error)) in BY_HAND else " The next run tries again.")
    tell_once(key, f"{key}: the resync did not start", msg)
    raise SyncError(msg)


def wait_for_a_choice(key, remote_path, local_path, context):
    """A resync nobody asked for does not start where files differ and the remote keeps no file times: rclone would let
    the remote's version win, newer or not. Raises then. Jobs whose remote keeps file times are not concerned. Returns whether it
    keeps them, None where that was not asked or not answered."""
    mode = getattr(context, "resync_mode", None) or _configured(context, "resync_mode") or RESYNC_DEFAULT_MODE
    if str(mode) not in BY_DATE:
        return      # the user has chosen a side, for this resync or in the config
    options = options_for('resync', context, context.job)
    context = copy.copy(context)
    context.recorder = None     # it would take the dry run for the resync itself

    def run(args):
        return run_rclone_command(args, context)

    dates = resync_plan.keeps_dates(remote_path, options, run)
    if dates:
        return dates
    try:
        here, there = list_files(local_path, options, run), list_files(remote_path, options, run)
    except SyncError as e:
        if _shutting_down():
            raise
        cannot_look(key, e)
    try:
        if not here or not there:
            return dates    # nothing can differ; whether a side is missing is looked at next
        plan = resync_plan.make(remote_path, local_path, options, here, there, run, RESYNC_DEFAULT_MODE)
        if plan["no_date"] != "times" or not plan["differ_count"]:
            return dates
        differ = f"{_n(plan['differ_count'])} {'differs' if plan['differ_count'] == 1 else 'differ'} on the two sides ({_some([d['name'] for d in plan['differ']])})"
    except SyncError as e:
        if dates is None or _shutting_down():
            if _shutting_down():
                raise
            return
        differ = f"files may differ on the two sides (which ones could not be looked up: {e})"
    msg = (f"Not started, nothing was changed: {differ}, and the remote keeps no file times, so nobody can tell which version is "
           f"newer. The resync {CHOICE}: choose the side in the window.")
    log_message(f"Without the window: set `resync_mode: path2` (this computer wins) or `path1` (the remote wins) in the resync_options of {key}.")
    tell_once(key, f"{key}: the resync did not start", msg)
    raise SyncError(msg)


def keep_versions(key, remote_path, local_path, context, stamp, seen=None):
    """Look at both sides, then save what the resync may replace and rclone will not back up: the
    remote's versions, and local files hidden by a filter. Raises when that cannot be done: then there
    is no resync. `seen` is given all names of both sides. Returns (folder of the remote's versions or None, saved hidden local files, their folder)."""
    # The copies are made by the filters of the config. A filter in a variable hides files from the lists and the copies here,
    # while the resync may still replace them.
    found = filter_variables()
    if found:
        raise SyncError(f"{', '.join(found)} {'is' if len(found) == 1 else 'are'} set in the environment. rclone leaves files out by that, "
                        "and a resync could then replace a file without keeping its old version. Take the variable out of the environment "
                        "of the daemon and put the setting into rclone_options in the config file")
    options = options_for('resync', context, context.job)

    def run(args):
        return run_rclone_command(args, context)

    try:
        remote_files = list_files(remote_path, options, run)
        local_files = list_files(local_path, options, run)
    except SyncError as e:
        cannot_look(key, e)
    if bool(remote_files) != bool(local_files) and _must_have_files(key, "local" if remote_files else "remote", context):
        refuse_missing_side(key, local_path if remote_files else remote_path)

    if seen is not None:
        seen.update(here=local_files, there=remote_files)
    root = backup_folder(key, local_path, context)
    names = [] if _configured(context, "backup_dir1") is not None else on_both_sides(remote_files, local_files)
    folder = os.path.join(root, "remote-pending") if root else None
    local_backup = _configured(context, "backup_dir2") or os.path.join(root, LOCAL_PENDING)
    try:
        if crossing_filters(options):
            everything = list_files(remote_path, without_filters(options), run)
            if seen is not None:
                seen["there"] = everything
            names += on_both_sides(missing_from(everything, remote_files), local_files)
        if names and not folder:
            raise SyncError("every local folder for them lies inside a synced folder or cannot be written to")
        copy_down(remote_path, local_path, names, options,
                  folder, os.path.join(root or "", f"{stamp}-remote-earlier"), run)
        hidden = save_hidden_local(hidden_here(remote_files, local_files, local_path), local_path, str(local_backup))
    except (SyncError, OSError) as e:
        msg = (f"Not started, nothing was changed: the versions it may replace have to be saved first, "
               f"and that failed ({e}). The next run tries again.")
        tell_once(key, f"{key}: the resync did not start", msg)
        raise SyncError(msg)
    return folder if names else None, hidden, str(local_backup)


def _n(names, what=""):
    n = names if isinstance(names, int) else len(names)
    return f"{n} {what}{'file' if n == 1 else 'files'}"


def _some(names):
    return ", ".join(map(printable, names[:5])) + (" ..." if len(names) > 5 else "")


NOTHING_MISSING = "No file was missing on either of them."


def _brought_back(context):
    """How many files a resync copied to the side that lacked them: new ones, and those that had been deleted."""
    try:
        return _copied_words(context)
    except Exception as e:      # the resync is done, whatever can be said about it
        log_error(f"What the resync copied cannot be put into words: {e}")
        return "What was on one side only was copied to the other. Which files, cannot be told here."


def _copied_words(context):
    from rclone_bisync_manager.tray_text import came_back as in_words

    recorder = getattr(context, "recorder", None)
    found = (getattr(recorder, "resync", None) or {}).get("back")
    counts = None       # None: rclone's words were not heard whole, so no number and no "none" comes from them
    if recorder is not None and recorder.shown is not False:
        recorder.catch_up()
        if not getattr(recorder, "broken", False):
            counts = recorder.words.counts
    kept = not (getattr(recorder, "unheld", False) or getattr(recorder, "broken", False))
    back = " ".join(in_words(found, f"{context.job.rclone_remote}:{context.job.remote}", kept=kept)) if found else ""
    plain = f"A resync copies what is on one side only to the other. {back}".rstrip()      # also where nothing was
    if counts is None:
        return plain
    here, there = counts.get("new local", 0), counts.get("new remote", 0)
    said = " and ".join(f"{n} file{'' if n == 1 else 's'} to {place}" for n, place in ((here, "this computer"), (there, "the other side")) if n)
    if not here and not there:
        if found and (found.get("count") or found["record"] == "error"):
            return plain
        return f"{NOTHING_MISSING} {back}" if found and found.get("maybe_count") else NOTHING_MISSING
    copied = f"What was on one side only was copied: {said}. "
    if back:
        return copied + back
    named = "The Log page names them. " if kept else ""
    return f"{copied}{named}If you had deleted or renamed one of them since the last sync, it is back under its old name."


def put_away_earlier(root):
    """What copy_down moved aside, of this resync and of those cut off before it could be told: renamed, so that it is
    told once. Returns the folders."""
    told = []
    for name in sorted(os.listdir(root)) if root and os.path.isdir(root) else ():
        folder = os.path.join(root, name)
        if name.endswith("-remote-earlier") and files_in(folder):
            final = folder[:-len("earlier")] + "cut-off"
            try:
                os.rename(folder, final)
            except OSError:
                final = folder
            told.append(final)
    return told


def report_resync(key, local_path, context, sync_result, copies, stamp, reason=None, first=False):
    """Tell the user which files a resync replaced, on both sides, and where the old versions are."""
    parts = [reason] if sync_result != "COMPLETED" else []
    own_folder = _configured(context, "backup_dir2")
    backup, replaced = (None, []) if own_folder is not None else settle_local(key, local_path, context, stamp)
    if replaced:
        parts.append(f"{_n(replaced, 'local ')} replaced; previous versions kept in {backup}: "
                     + _some(replaced))
    elif own_folder is not None:
        parts.append(f"Replaced local files, if any, were moved to {own_folder}.")

    if copies and sync_result == "COMPLETED":
        final = os.path.join(os.path.dirname(copies), f"{stamp}-remote")
        remote_replaced = settle(copies, final, local_path)
        for rel in remote_replaced:
            log_message(f"Resync of {key} replaced remote file {printable(rel)}; previous version in {final}",
                        logging.WARNING)
        if remote_replaced:
            parts.append(f"{_n(remote_replaced, 'remote ')} replaced; previous versions kept in "
                         f"{final}: " + _some(remote_replaced))
    elif copies and os.path.isdir(copies):
        parts.append(f"The remote's versions of files that differ are kept in {copies}.")
    elif _configured(context, "backup_dir1") is not None:
        parts.append(f"Replaced remote files, if any, were moved to {_configured(context, 'backup_dir1')}.")
    earlier = put_away_earlier(backup_folder(key, local_path, context)) if sync_result == "COMPLETED" else []
    for folder in earlier:
        parts.append(f"An earlier resync was cut off; versions of the remote that it had saved are in {folder}: "
                     + _some(files_in(folder)))
    title, body = f"{key}: both sides are the same again" if sync_result == "COMPLETED" else f"Resync of {key}: failed", " ".join(parts)
    recorder = getattr(context, "recorder", None)
    if recorder is not None and getattr(recorder, "resync", None):
        remote_kept = os.path.join(root_of_copies, f"{stamp}-remote") if (root_of_copies := os.path.dirname(copies or "")) else None
        recorder.resync["kept"] = [p for p in (backup if replaced else None, remote_kept, *earlier) if p and os.path.isdir(p)]
    if sync_result == "COMPLETED":
        brought = _brought_back(context)
        why = (getattr(recorder, "resync", None) or {}).get("why")
        first = first or why == "first" and brought == NOTHING_MISSING      # both sides were there already, and the same
        body = " ".join([f"The resync is done. {brought}", body or "No file was replaced."])
        if parts or context.force_resync or not first:
            notify_user(title, body)
        else:       # a first sync, which nobody has to be told of: with many jobs that is a flood
            log_message(f"The first sync of {key} is done: what was missing on either side is copied. No file was replaced.")
    else:
        tell_once(key, title, body)


def get_rclone_args(operation_type, context):
    args = []
    merged_options = options_for(operation_type, context, context.job)
    merged_options['dry_run'] = context.dry_run
    if operation_type == 'bisync':
        # rclone's documentation names it for runs in the background: a run that stops, for an empty folder or a lost
        # connection, then needs no resync, which would bring deleted files back. `resilient: false` switches it off.
        merged_options.setdefault('resilient', None)
        # And for a run that was cut off (computer switched off): the next one goes on from rclone's record of the run before.
        merged_options.setdefault('recover', None)
    if operation_type == 'resync' and getattr(context, "resync_mode", None):
        merged_options['resync_mode'] = context.resync_mode

    if context.force_bisync and operation_type == 'bisync':
        # --force does exactly one thing in bisync: bypass the --max-delete guard. Only add it
        # where it means something -- resync doesn't delete -- and never leave it implicit.
        log_message(
            f"Force requested for {context.job_key}: passing --force, which DISABLES rclone's "
            f"--max-delete safety check for this run. Deletions will not be capped.",
            logging.WARNING,
        )
        merged_options['force'] = True
    else:
        merged_options.pop('force', None)
        if operation_type == 'bisync' and getattr(context, 'approved_percent', None) is not None:
            merged_options['max_delete'] = context.approved_percent

    args.extend(option_args(merged_options))

    if context.redirect_rclone_log_output and context.rclone_log_file_path:
        # rclone's own log file, not the daemon's: see rclone_log_path(). rclone does not create the
        # folder: a one-off `sync` before the first daemon start failed with exit 1 for want of it.
        os.makedirs(os.path.dirname(context.rclone_log_file_path) or ".", exist_ok=True)
        args.extend(['--log-file', context.rclone_log_file_path])

    return args


def run_rclone_command(rclone_args, context, env=None):
    """Run rclone. A bisync that refuses because of the lock of a run that has ended for certain is started once more."""
    real = rclone_args[1:2] == ["bisync"] and "--dry-run" not in rclone_args
    start = get_log_file_position(context) if real else 0
    result = _run_rclone(rclone_args, context, env)
    if real and result.returncode not in (0, 9) and locks.clear_if_ended(context.job_key, run_output(result, context, start),
                                                                                rclone_args[2:4]):
        result = _run_rclone(rclone_args, context)
    return result


STOPPED = "You stopped this run. The job goes on at its next run."


def _run_rclone(rclone_args, context, env=None):
    if getattr(context, "job_key", None) in STOP_ASKED:
        raise SyncError(STOPPED)
    if _shutting_down():
        # A run is several rclone calls. Only the one under way is stopped at shutdown; do not start the next.
        SAID.add(context.job_key)
        raise SyncError("the daemon is shutting down")
    recorder = getattr(context, "recorder", None) if rclone_args[1:2] == ["bisync"] else None
    listening = {} if env is None else {"env": env}
    if recorder is not None:
        rclone_args = rclone_args + recorder.before(rclone_args)
        listening["listen"] = recorder.hear
    if rclone_args[1:2] == ["bisync"] and "--dry-run" not in rclone_args:
        listening["started"] = lambda pid: locks.note(context.job_key, pid, rclone_args)
    result = execute_rclone_command(
        **listening,
        rclone_args=rclone_args,
        cpulimit_percent=context.max_cpu_usage_percent,
        max_cpu_usage_percent=context.max_cpu_usage_percent,
        timeout=None,
    )
    if result.returncode not in (0, 9) and _shutting_down():
        SAID.add(context.job_key)
        raise SyncError("rclone was stopped because the daemon is shutting down")
    if result.returncode not in (0, 9) and getattr(context, "job_key", None) in STOP_ASKED:
        raise SyncError(STOPPED)
    # rclone colours names in what it says: taken out here, for all that read names or reasons from it.
    for stream in ("stdout", "stderr"):
        if isinstance(getattr(result, stream, None), str):
            setattr(result, stream, plain_text(getattr(result, stream)))
    said = (getattr(result, "stderr", None) or "").strip().splitlines()
    if result.returncode not in (0, 9) and said:
        # Without this only the exit code is told, and its reason is lost where no log file exists.
        log_error("rclone said: " + " | ".join(line.strip() for line in said[-3:]))
    return result


def handle_rclone_exit_code(result_code, local_path, sync_type, store=None, reason=None):
    """Return COMPLETED or FAILED; record/clear sync error in store. Uses get_sync_state_store() when store is None."""
    # rclone's documented exit codes (https://rclone.org/docs/#exit-code). 1 and 2 used to be
    # described as "non-critical, a rerun may be successful" and "critically aborted" -- neither
    # is what rclone means, so a bad option in the config reported itself as a transient error the
    # user was invited to retry, forever.
    messages = {
        0: "completed successfully",
        1: "stopped with an error; rclone's own words are in the log (a wrong option in the config is one cause).",
        2: "Error not otherwise categorised, please check the logs for more information.",
        3: "Directory not found, please check the logs for more information.",
        4: "File not found, please check the logs for more information.",
        5: "Temporary error. More retries might fix this issue.",
        6: "Less serious errors, please check the logs for more information.",
        7: "Fatal error (a retry will not help; bisync usually needs a resync to recover).",
        8: "Transfer limit exceeded, please check the logs for more information.",
        9: "successful but no files were transferred.",
        10: "Duration limit exceeded, please check the logs for more information."
    }
    message = messages.get(
        result_code,
        f"failed with an unknown error code {result_code}, please check the logs for more information.",
    )

    if reason and result_code not in (0, 9):
        message = f"stopped. {reason}"

    if store is None:
        store = get_sync_state_store()
    if result_code != 0 and result_code != 9:
        store.update_sync_error(local_path, sync_type, result_code, message)
    else:
        store.remove_sync_error(local_path)

    if result_code == 0 or result_code == 9:
        log_message(f"{sync_type} {message} for {local_path}.")
        return "COMPLETED"
    else:
        log_error(f"{sync_type} {message} for {local_path}.")
        return "FAILED"


def write_status(job_key, sync_status=None, resync_status=None, context=None):
    dry_run = context.dry_run if context is not None else False
    if dry_run:
        return
    store = (getattr(context, "state_store", None) if context is not None else None) or get_sync_state_store()
    if sync_status is not None:
        store.sync_state.sync_status[job_key] = sync_status
    if resync_status is not None:
        store.sync_state.resync_status[job_key] = resync_status
    store.sync_state.last_sync_times[job_key] = datetime.now()
    store.save()


def read_status(job_key, context=None):
    store = (getattr(context, "state_store", None) if context is not None else None) or get_sync_state_store()
    sync_status = store.sync_state.sync_status.get(job_key, "NONE")
    resync_status = store.sync_state.resync_status.get(job_key, "NONE")
    last_sync_time = store.sync_state.last_sync_times.get(job_key)
    return {
        "sync_status": sync_status,
        "resync_status": resync_status,
        "last_sync_time": last_sync_time
    }


def rotate_rclone_log_if_large(context, max_bytes=50 * 1024 * 1024):
    """Rotate rclone's log before a run if it has grown past max_bytes.

    rclone has no log rotation of its own, and it appends. Rotating here is safe because each sync
    starts a fresh rclone: between runs nobody holds the file open. Returns True if rotated, in
    which case the caller's saved byte offset is meaningless and must be reset.
    """
    path = context.rclone_log_file_path
    try:
        if not os.path.exists(path) or os.path.getsize(path) <= max_bytes:
            return False
        os.replace(path, path + ".1")
        log_message(f"Rotated rclone log (>{max_bytes // (1024 * 1024)} MB) to {path}.1")
        return True
    except OSError as e:
        log_error(f"Could not rotate rclone log {path}: {e}")
        return False


def get_log_file_position(context):
    """Byte offset into rclone's log to start scanning from after the next run."""
    log_file_path = context.rclone_log_file_path
    if log_file_path and os.path.exists(log_file_path):
        return os.path.getsize(log_file_path)
    return 0


def check_for_hash_warnings(key, context):
    """Scan the lines rclone appended during this run for hash warnings.

    Reads rclone's own log file. It used to read the DAEMON's log, whose rotation would shrink
    the file below the saved offset -- after which this scanned nothing at all, silently.
    """
    log_file_path = context.rclone_log_file_path
    if os.path.exists(log_file_path):
        current_position = os.path.getsize(log_file_path)
        if current_position > context.log_state.last_log_position:
            with open(log_file_path, 'r', encoding='utf-8', errors='replace') as log_file:
                log_file.seek(context.log_state.last_log_position)
                chunk_size = 4096
                warning_detected = False
                while True:
                    chunk = log_file.read(chunk_size)
                    if not chunk:
                        break
                    if "WARNING: hash unexpectedly blank despite Fs support" in chunk:
                        warning_detected = True
                        break

                if warning_detected:
                    warning_message = (
                        "The other side gave no checksum for some files, though it can (seen with Live Photos). "
                        "They were compared by size and date. The files are named in the log of rclone."
                    )
                    log_message(warning_message)
                    context.log_state.hash_warnings[key] = warning_message
                else:
                    context.log_state.hash_warnings[key] = None

        context.log_state.last_log_position = current_position
