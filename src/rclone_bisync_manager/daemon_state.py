"""Daemon runtime state (lifecycle, queue, lock). Separate from config (loaded YAML, persistence)."""

from datetime import datetime
from queue import Queue
from threading import Lock

# Set by daemon_main() when daemon starts; None when not running as daemon.
daemon_state = None


class DaemonRuntimeState:
    """Holds daemon-only runtime: loop flags, sync queue, lock fd, config-load state. Not config or persistence."""

    def __init__(self):
        self.running = True
        self.started = datetime.now()
        self.schedules = {}         # of each job as the daemon was started, else as it was first seen
        self.shutting_down = False
        self.shutdown_complete = False
        self.sync_queue = Queue()
        self.queued_paths = set()
        # Those of them that the schedule has queued, not a person: a pause takes them back.
        self.automatic = set()
        self.pause = None       # see pause.py
        # job_key -> what the user was shown would be deleted (preview.Missing): the last look, and the
        # one that a waiting run was approved with. Both under sync_lock.
        self.previews = {}
        self.approved = {}
        # job_key -> (id, the sides that were empty when the user was asked, None: not known): the last look;
        # and those sides for a waiting resync. A side that is empty later on is a drive that went away.
        self.looks = {}
        self.looking = set()
        self.may_be_empty = {}
        self.retries = {}           # job_key -> (how many runs in a row could not reach the other side, when it is tried again or None)
        self.locks_tried = {}       # job_key -> the lock after which it was started once more
        self.resync_modes = {}      # job_key -> which side a waiting resync lets win, where the user chose
        self.sync_lock = Lock()
        self.currently_syncing = None
        self.current_sync_start_time = None
        self.args = None
        self.lock_fd = None
        # Config-load state (moved from Config): set by daemon on load success/failure
        self.in_limbo = True
        self.config_invalid = False
        self.config_error_message = None
        # The file was changed and has an error, so the settings from before still run: {error, changes}
        self.config_refused = None
        self.reload_again = False   # the config is fine, but could not be put to work (a full disk)
