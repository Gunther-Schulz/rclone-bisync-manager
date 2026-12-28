"""The first config file, for somebody who has none. Its one job is switched off, so nothing is synced by it."""

import os

TEXT = """\
# The settings of rclone-bisync-manager. Change the example below, then press "Reload config" in the window.
#
# What you need first: a "remote" of rclone, that is your cloud or server under a short name. It is set up once with
# the command  rclone config  (https://rclone.org/docs/ shows it for each cloud).

# Each job syncs one folder inside this one.
local_base_path: {home}

sync_jobs:
  example:
    active: false                # change to true once the lines below are yours
    local: Documents/example     # the folder on this computer, inside local_base_path
    rclone_remote: mycloud       # the name of the remote
    remote: example              # the folder there
    schedule: "0 * * * *"        # every hour; "30 7 * * *" is every day at 7:30

# The first run of a job copies what is missing on either side to the other and deletes nothing.
# All other settings, each explained: https://github.com/Gunther-Schulz/rclone-bisync-manager#configuration
"""


def create(path):
    """Writes the file. Raises FileExistsError where there is one: a config is never replaced."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    import json
    with open(path, "x", encoding="utf-8") as f:
        f.write(TEXT.replace("{home}", json.dumps(os.path.expanduser("~"), ensure_ascii=False)))
