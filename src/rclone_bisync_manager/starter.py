"""The first config file, for somebody who has none. Its one job is switched off, so nothing is synced by it."""

import os

TEXT = """\
# The settings of rclone-bisync-manager. Make the example below your first folder, save, then press "Reload config" in the window.
#
# What you need first: a "remote" of rclone, that is your cloud or server under a short name. In a terminal:
#   rclone listremotes     shows the names you have, each with a colon at its end
#   rclone config          sets up a new one (https://rclone.org/docs/ shows it for each cloud)

# The folder on this computer that all folders to sync lie in. At first it is your home folder.
local_base_path: {home}

# One block for each folder that is to be synced.
sync_jobs:
  example:                       # a name of your choice, as the window will show it
    active: false                # false = switched off, true = it is synced
    local: Documents/example     # the folder on this computer, seen from local_base_path: {base}/Documents/example
    rclone_remote: mycloud       # the name of the remote, without the colon
    remote: example              # the folder in that cloud, seen from its top; for a deeper one: Office/Letters
    schedule: "0 * * * *"        # when to sync, see below
#
# To add another folder: copy a whole block, from its name down to "schedule:", paste it below the last one, and give it
# another name. Keep the spaces at the start of each line as they are, and use no tabs. Two jobs must not have the
# same folder, nor one a folder inside the other's.
#
# At least one of the two folders has to be there already, with a file in it. The other one is made if it is missing.
#
# Schedules to copy (minute, hour, day, month, weekday):
#   "*/15 * * * *"      every 15 minutes
#   "0 * * * *"         every hour
#   "0 */2 * * *"       every 2 hours
#   "30 7 * * *"        every day at 7:30
#   "0 8,18 * * *"      every day at 8:00 and 18:00
#   "0 18 * * 1-5"      Monday to Friday at 18:00
# Without the line "schedule:" the job runs only when you press "Sync now".
#
# Then: save this file, and press "Reload config" in the window. The job appears there. Press "Sync now" in its box, or
# wait for its time. Jobs run by themselves only while the program runs: "Start at login" on the page Program sees to that.
# If something in this file is wrong, the window says what, and syncs nothing by the new settings.
#
# The first run copies what is missing on either side to the other and deletes nothing. If a file is on both sides in two
# versions, the newer one stays and a copy of the other is kept on this computer. From the second run on, a file that you
# delete on one side is deleted on the other side too, and this program keeps no copy of it.

# ---- From here on nothing has to be changed. ----

# After a start of the computer: catch up on a sync that was missed.
run_missed_jobs: true
# rclone's own messages in a file of their own.
redirect_rclone_log_output: true

rclone_options:
  max_delete: 5                  # if more than 5 % of the files are gone on one side, stop and ask
  max_lock: 15m                  # after a crash the job goes on by itself, at the latest after 15 minutes
  retries_sleep: 30s             # a file that is just being saved gets 30 seconds, then rclone tries again
  create_empty_src_dirs: null    # empty folders are synced too
  exclude:                       # files with these names are NOT synced. A change here makes every job resync.
    - "~$*"                      # open documents of Word and Excel
    - ".~lock.*#"                # and of LibreOffice
    - "*.partial"                # downloads that were cut off
    - "*.tmp"
    - "._*"                      # leftovers of a Mac
    - ".DS_Store"

bisync_options:
  conflict_resolve: newer        # changed on both sides: the newer one keeps the name, the other is kept beside it
  track_renames: null            # a moved file is moved on the other side too, not sent again (where the cloud can)

# All other settings, each explained: https://github.com/Gunther-Schulz/rclone-bisync-manager#configuration
"""


def create(path):
    """Writes the file. Raises FileExistsError where there is one: a config is never replaced."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    import json
    with open(path, "x", encoding="utf-8") as f:
        home = os.path.expanduser("~")
        f.write(TEXT.replace("{base}", home.rstrip("/")).replace("{home}", json.dumps(home, ensure_ascii=False)))
