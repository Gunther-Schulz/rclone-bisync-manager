"""Runs inside the client container of standstill.sh: python3 standstill.py KIND WHAT"""
import json
import os
import subprocess
import sys
import time

kind, what = sys.argv[1:]
BASE, L = "/t/base", "/t/base/job"
os.environ.update(HOME="/t/home", XDG_RUNTIME_DIR="/t/run", TZ="UTC")
for d in (L, "/t/home/.config/rclone", "/t/home/.config/rclone-bisync-manager", "/t/run"):
    os.makedirs(d)
# Writes down what the desktop would have shown, and when it was taken back.
with open("/usr/local/bin/notify-send", "w") as f:
    f.write("""#!/bin/bash
keep=; for a in "$@"; do [ "$a" = --wait ] && keep=1; done
echo "$(date +%T) ${*: -2:1}: ${*: -1}" >> /t/notify.log
[ $keep ] || exit 0
trap 'echo "$(date +%T) (taken back)" >> /t/notify.log; exit' INT
while :; do sleep 0.2; done
""")
secret = subprocess.run(["rclone", "obscure", "p"], text=True, capture_output=True).stdout.strip()
where = {"sftp": "host = other\nport = 2022", "webdav": "url = http://other:2022\nvendor = rclone",
         "s3": "provider = Rclone\nendpoint = http://other:2022\naccess_key_id = trialkey\nsecret_access_key = ppppppppp"}[kind]
login = "" if kind == "s3" else f"user = u\npass = {secret}\n"
with open("/t/home/.config/rclone/rclone.conf", "w") as f:
    f.write(f"[r]\ntype = {kind}\n{where}\n{login}")


def config(**options):
    with open("/t/home/.config/rclone-bisync-manager/config.yaml", "w") as f:
        json.dump({"local_base_path": BASE, "sync_jobs": {"job": {"local": "job", "rclone_remote": "r", "remote": "data", "schedule": "0 3 1 1 *"}},
                   "rclone_options": options}, f)


def rbm(*a):
    return subprocess.run(["rclone-bisync-manager", *a], text=True, capture_output=True)


def status():
    out = rbm("daemon", "status").stdout
    try:
        return json.loads(out[out.index("{"):])
    except ValueError:
        return {}


def rclone(*a):
    return subprocess.run(["rclone", *a], text=True, capture_output=True)


quiet = {"log_level": "NOTICE"} if "quiet" in what else {}
size, speed = (6, "150k") if "slow" not in what else (60, "100k")       # MiB
config()
for i in range(12):
    with open(f"{L}/f{i}", "w") as f:
        f.write(f"file {i}\n")
time.sleep(3)
first = rbm("sync", "job")
print("first", first.returncode, (first.stdout + first.stderr)[-1500:] if first.returncode else "", flush=True)
big = os.urandom(size * 2**20)
if "down" in what:
    with open("/t/big", "wb") as f:
        f.write(big)
    print("put", rclone("copyto", "/t/big", "r:data/big").returncode)
else:
    with open(f"{L}/big", "wb") as f:
        f.write(big)
config(bwlimit=speed, **quiet)
with open("/t/daemon.out", "w") as f:       # not a pipe: the daemon keeps it
    print("daemon", subprocess.call(["rclone-bisync-manager", "daemon", "start"], stdout=f, stderr=f), rbm("add-sync", "job").returncode, flush=True)
begun, seen, said = time.time(), None, ""
time.sleep(6)
print("MID", time.strftime("%T"), flush=True)
sys.path.insert(0, "/venv/lib/python3.15/site-packages")
while time.time() - begun < 1400:
    # Nobody looks for the first eight minutes, as with a closed window.
    if time.time() - begun > (480 if "unplugged" in what or "frozen" in what else 30):
        s = status()
        p = s.get("progress")
        if s and not s.get("currently_syncing"):
            break
        if "slow" in what and time.time() - begun > 720:
            break
        subprocess.run(["/venv/bin/python", "-c", """
import json, sys
from rclone_bisync_manager import tray_text
s = json.loads(sys.argv[1]); print("WINDOW", tray_text.jobs_of(s)[0].title, "|", tray_text.jobs_of(s)[0].text)""", json.dumps(s)])
        print("     ", {k: p.get(k) for k in ("still", "since", "silent", "answers")} if p else p, flush=True)
    time.sleep(20)
print("ENDED", time.strftime("%T"), "after", int(time.time() - begun), "s")
rbm("daemon", "stop")
notes = open("/t/notify.log").read() if os.path.exists("/t/notify.log") else ""
print("NOTES\n" + notes)
log = "/t/home/.local/state/rclone-bisync-manager/logs/rclone-bisync-manager.log"
print("LOG\n" + (open(log).read()[-6000:] if os.path.exists(log) else "none"))
told = notes.count("does not answer")
same = True
if "slow" not in what:
    while time.time() - begun < 580:        # the other side is back by then
        time.sleep(5)
    rbm("sync", "job")
    rclone("copyto", "r:data/big", "/t/back")
    same = all(os.path.exists(f) and open(f, "rb").read() == big for f in ("/t/back", f"{L}/big"))
print(f"RESULT {kind}-{what} told={told} same={same}", flush=True)
