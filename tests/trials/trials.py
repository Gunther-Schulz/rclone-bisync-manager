"""The cases of CASES.md. Runs inside the container only (see run.sh): python3 trials.py CASE SETTING"""
import gzip
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

ROOT = "/t"
OLD = time.time() - 10 * 86400
CASES = {}

EXAMPLE = {
    "redirect_rclone_log_output": True,
    "rclone_options": {"recover": None, "resilient": None, "max_delete": 20, "log_level": "INFO",
                       "max_lock": "2m", "retries": 3, "low_level_retries": 10,
                       "compare": "size,modtime,checksum", "create_empty_src_dirs": None,
                       "exclude": ["*.tmp", "*.log"]},
    "bisync_options": {"conflict_resolve": "newer", "conflict_loser": "num",
                       "conflict_suffix": "rc-conflict", "track_renames": None},
    "resync_options": {"error_on_no_transfer": None},
}


def case(f):
    CASES[f.__name__.replace("_", "-")] = f
    return f


class World:
    def __init__(self, setting):
        self.setting = setting
        self.base, self.remote_root = f"{ROOT}/base", f"{ROOT}/remote"
        self.local, self.remote = f"{self.base}/job", f"{self.remote_root}/data"
        self.away = f"{ROOT}/away"
        self.job = {"local": "job", "rclone_remote": "r", "remote": "data", "schedule": "0 3 1 1 *"}
        opts = json.loads(json.dumps(EXAMPLE)) if setting == "example" else {}
        if setting == "backup1":     # a repair on trial: the remote side of a resync gets a backup folder too
            opts = {"resync_options": {"backup_dir1": "r:.rclone-bisync-backups/job"}}
        self.cfg = {"local_base_path": self.base, "sync_jobs": {"job": self.job},
                    "rclone_options": {}, "bisync_options": {}, "resync_options": {}, **opts}
        self.rclone_conf = f"[r]\ntype = alias\nremote = {self.remote_root}\n"
        self.env = {**os.environ, "HOME": f"{ROOT}/home", "XDG_RUNTIME_DIR": f"{ROOT}/run",
                    "XDG_CONFIG_HOME": f"{ROOT}/home/.config", "XDG_CACHE_HOME": f"{ROOT}/home/.cache",
                    "XDG_STATE_HOME": f"{ROOT}/home/.local/state"}
        for d in (self.local, self.remote, self.env["HOME"], self.env["XDG_RUNTIME_DIR"]):
            os.makedirs(d)
        self.wanted, self.failed, self.printed, self.servers = {}, [], "", []

    # -- files
    def put(self, side, name, text, hours, size=0):
        """Write a version; `hours` orders the versions in time. Returns its exact bytes."""
        data = (text + "\n").encode() + b"x" * size
        path = os.path.join(side, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        os.utime(path, (OLD + hours * 3600,) * 2)
        return data

    def want(self, label, data):
        self.wanted[label] = data

    def both_changed(self, name="f01", older="remote"):
        r, l = (100, 200) if older == "remote" else (200, 100)
        self.want(f"{name} as changed on the remote", self.put(self.remote, name, f"{name} remote edit", r))
        self.want(f"{name} as changed locally", self.put(self.local, name, f"{name} local edit!", l))

    def names(self, side):
        return sorted(os.path.relpath(os.path.join(r, n), side) for r, _d, fs in os.walk(side) for n in fs)

    def expect(self, ok, text):
        print(("ok      " if ok else "FAILED  ") + text)
        if not ok:
            self.failed.append(text)

    # -- program
    def config(self):
        p = self.env["XDG_CONFIG_HOME"]
        os.makedirs(f"{p}/rclone-bisync-manager", exist_ok=True)
        os.makedirs(f"{p}/rclone", exist_ok=True)
        with open(f"{p}/rclone/rclone.conf", "w") as f:
            f.write(self.rclone_conf)
        with open(f"{p}/rclone-bisync-manager/config.yaml", "w") as f:
            json.dump(self.cfg, f, indent=1, ensure_ascii=False)      # JSON is YAML

    def cli(self, *args, wait=True, env=None):
        self.config()
        print("$ rclone-bisync-manager", *args)
        p = subprocess.Popen(["rclone-bisync-manager", *args], env=env or self.env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if not wait:
            return p
        return self.finish(p)

    def finish(self, p):
        out = p.communicate(timeout=400)[0]
        p.said = out
        self.printed += out
        print("  exit", p.returncode, "|", self.state())
        for line in out.splitlines():
            if line.startswith(("ERROR", "WARNING", "Error")):
                print("    " + line[:700])
        return p

    def sync(self, *args):
        return self.cli("sync", "job", *args)

    def state(self):
        try:
            with open(f"{self.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_state.json") as f:
                s = json.load(f)
            return {"sync": s["sync_status"].get("job"), "resync": s["resync_status"].get("job")}
        except (OSError, ValueError) as e:
            return {"unreadable": type(e).__name__}

    def seed(self, n=10):
        """n files, synced once: the state every later step starts from."""
        for i in range(1, n + 1):
            self.put(self.remote, f"f{i:02}", f"f{i:02} first", i)
        self.put(self.remote, "sub/deep/x01", "x01 the same on both sides", 1)     # a subfolder without a difference
        self.sync()
        assert self.names(self.local) == self.names(self.remote) and len(self.names(self.local)) >= n, "seed failed"
        assert self.state()["resync"] == "COMPLETED", "seed not COMPLETED"

    def slow(self, on=True):
        self.cfg["rclone_options"].pop("bwlimit", None)
        if on:
            self.cfg["rclone_options"]["bwlimit"] = "300k"

    def daemon(self, env=None):
        # Output to a file: the daemon keeps the pipe open for as long as it lives.
        self.config()
        print("$ rclone-bisync-manager daemon start")
        with open(f"{ROOT}/daemon.out", "a") as f:
            rc = subprocess.call(["rclone-bisync-manager", "daemon", "start"], env=env or self.env, stdout=f, stderr=f)
        for _ in range(20):
            if self.status(env):
                return rc
            time.sleep(0.5)
        raise AssertionError("daemon did not come up")

    def status(self, env=None):
        out = subprocess.run(["rclone-bisync-manager", "daemon", "status"], env=env or self.env,
                             text=True, capture_output=True).stdout
        return json.loads(out[out.index("{"):]) if "{" in out else None

    def ask(self, env=None, wait=True):
        self.config()
        print("$ rclone-bisync-manager add-sync job")
        subprocess.run(["rclone-bisync-manager", "add-sync", "job"], env=env or self.env, capture_output=True)
        if wait:
            self.idle(env)

    def idle(self, env=None):
        time.sleep(2)
        for _ in range(300):
            s = self.status(env)
            if s is None or (not s.get("currently_syncing") and not s.get("queued_paths")):
                break
            time.sleep(1)
        print("  daemon idle |", self.state())

    def until_idle_and_synced(self):
        """Asks again where rclone's lock of the run that was stopped is still in the way."""
        for i in range(4):
            self.ask()
            if self.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}:
                return
            time.sleep(1 if i < 1 else 60)

    def stop(self, env=None):
        print("$ rclone-bisync-manager daemon stop")
        subprocess.run(["rclone-bisync-manager", "daemon", "stop"], env=env or self.env, capture_output=True)
        for _ in range(120):
            if not self.daemons():
                return
            time.sleep(0.5)
        raise AssertionError("daemon did not stop")

    def daemons(self):
        return [p for p in self.procs("rclone-bisync-manager") if "start" in p[1]]

    def procs(self, word):
        found = []
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/cmdline") as f:
                    cmd = f.read().split("\0")
                with open(f"/proc/{pid}/stat") as f:
                    zombie = f.read().rsplit(")", 1)[1].split()[0] == "Z"
            except OSError:
                continue
            if not zombie and any(word in c for c in cmd[:2]):
                found.append((int(pid), cmd))
        return found

    def wait_transfer(self):
        """Until rclone is in the middle of writing the big file."""
        for _ in range(200):
            for side in (self.local, self.remote):
                if any(n.startswith("big") and n.endswith(".partial") for n in self.names(side)):
                    time.sleep(1)
                    print("  (transfer is running)")
                    return
            time.sleep(0.1)
        raise AssertionError("no transfer seen")

    def power_cut(self):
        for pid, cmd in self.procs("rclone"):
            if "serve" not in cmd:
                os.kill(pid, signal.SIGKILL)
        time.sleep(1)
        print("  (killed)")

    def until_synced(self, tries=4):
        for i in range(tries):
            # Not the exit code: `sync` exits 0 after a failed bisync (seen in the first run).
            if self.sync().returncode == 0 and self.state().get("sync") == "COMPLETED":
                return True
            if self.setting == "example" and i == 1:
                print("  (waiting for max_lock to run out)")
                time.sleep(125)
        return False

    def serve(self, kind, *args):
        cmd = ["rclone", "serve", kind, self.remote_root, "--addr", "127.0.0.1:2022",
               "--user", "u", "--pass", "p", *args]
        self.servers.append(subprocess.Popen(cmd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        time.sleep(2)
        secret = subprocess.run(["rclone", "obscure", "p"], text=True, capture_output=True).stdout.strip()
        where = "host = 127.0.0.1\nport = 2022" if kind == "sftp" else "url = http://127.0.0.1:2022\nvendor = other"
        self.rclone_conf = f"[r]\ntype = {kind}\n{where}\nuser = u\npass = {secret}\n"

    def server_dies(self):
        self.servers.pop().kill()
        print("  (server away)")

    # -- verdict
    def read(self, path):
        try:
            with open(path, errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def verdict(self, name):
        found = {}
        for r, _d, fs in os.walk("/"):
            if r.startswith(("/proc", "/sys", "/usr", "/venv", "/dev")):
                _d[:] = []
                continue
            for n in fs:
                p = os.path.join(r, n)
                if os.path.isfile(p) and os.access(p, os.R_OK) and os.path.getsize(p) < 20e6:
                    with open(p, "rb") as f:
                        found.setdefault(f.read(), []).append(p)
        shown = self.read(f"{ROOT}/notify.log") + self.printed
        logs = f"{self.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs"
        log = "".join(self.read(os.path.join(logs, n)) for n in (os.listdir(logs) if os.path.isdir(logs) else []))
        result = "KEPT"
        warned = "crosses such a limit" in shown + log
        for label, data in self.wanted.items():
            where = found.get(data, [])
            print(("kept    " if where else "LOST    ") + label, where)
            if not where:
                f = label.split()[0]
                word = re.compile(rf"(?<![\w.]){re.escape(f)}(?![\w])")
                how = "told" if word.search(shown) else "warned in advance" if warned else "log only" if word.search(log) else "silent"
                result = f"LOST ({how}): {label}" if result == "KEPT" else f"{result}; ({how}) {label}"
            elif all("rclone-bisync-backups" in p or "/backups/" in p for p in where):
                self.expect(re.search(rf"(?<![\w.]){re.escape(label.split()[0])}(?![\w])", shown),
                            f"the user is told where {label} is")
        if self.failed:
            result = ("CHECK: " if result == "KEPT" else result + " | also: ") + "; ".join(self.failed)
        print("--- local:", self.names(self.local))
        print("--- remote:", self.names(self.remote))
        print("--- shown on the desktop:\n" + self.read(f"{ROOT}/notify.log"))
        print("--- log:\n" + log[-20000:])
        print(f"RESULT {name:24} {self.setting:8} {result}")


@case
def conflict(w):
    w.seed(); w.both_changed(); w.sync()
    w.put(w.local, "f02", "f02 later", 300); w.sync()
    w.expect(b"f02 later" in open(f"{w.remote}/f02", "rb").read(), "the job syncs on")


@case
def edit_vs_delete(w):
    w.seed()
    w.want("f01 changed on the remote", w.put(w.remote, "f01", "f01 remote edit", 100)); os.remove(f"{w.local}/f01")
    w.want("f02 changed locally", w.put(w.local, "f02", "f02 local edit", 100)); os.remove(f"{w.remote}/f02")
    w.sync()


@case
def mass_delete(w):
    w.seed()
    for i in range(1, 8):
        w.want(f"f{i:02} on the remote", open(f"{w.remote}/f{i:02}", "rb").read())
        os.remove(f"{w.local}/f{i:02}")
    first = w.sync()
    w.expect(len(w.names(w.remote)) == 11, "the remote keeps everything")
    w.expect(first.returncode != 0 or w.read(f"{ROOT}/notify.log").count("\n") > 1, "the user is told")
    w.expect("--force-bisync` deletes them" in first.said, "the log has the way in a terminal")
    w.sync()
    w.expect(len(w.names(w.local)) == 4, "the deleted files do not come back unasked")


def first(w, r, l):
    for i in range(1, 6):
        w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
    w.want("same as on the remote", w.put(w.remote, "same", "remote version", r))
    w.want("same as it was locally", w.put(w.local, "same", "local version, longer", l))
    w.want("mine only local", w.put(w.local, "mine", "only local", 5))
    w.sync()


@case
def first_remote_older(w):
    first(w, 100, 200)


@case
def first_local_older(w):
    first(w, 200, 100)


@case
def first_same_time(w):
    first(w, 100, 100)


@case
def first_base_job(w):
    w.job["local"] = "."
    w.local = w.base
    os.rmdir(f"{w.base}/job")
    first(w, 200, 100)


@case
def home_job(w):
    w.job["local"] = "."
    os.rmdir(f"{w.base}/job")
    w.base = w.local = w.cfg["local_base_path"] = w.env["HOME"]
    first(w, 200, 100)
    w.expect("backup_dir1" in w.read(f"{ROOT}/notify.log"), "refused, and told what to set")


@case
def filter_added(w):
    w.put(w.remote, "note.txt2", "note", 1); w.seed(); w.both_changed()
    w.job["rclone_options"] = {"exclude": ["*.txt2"]}
    w.sync(); w.sync()
    w.expect("note.txt2" in w.names(w.local) and "note.txt2" in w.names(w.remote), "excluded files stay on both sides")


@case
def filter_removed(w):
    w.job["rclone_options"] = {"exclude": ["*.txt2"]}
    w.seed(); w.both_changed("note.txt2")
    del w.job["rclone_options"]
    w.sync(); w.sync()


@case
def filter_hides_one(w):
    for n in ("lbig.dat", "rbig.dat"):
        w.put(w.remote, n, n + " first", 1, 500_000)
    w.seed()
    w.want("lbig.dat grown locally", w.put(w.local, "lbig.dat", "grown", 100, 2_000_000))
    w.want("rbig.dat grown on the remote", w.put(w.remote, "rbig.dat", "grown there", 100, 2_000_000))
    w.job["rclone_options"] = {"max_size": "1M"}
    w.sync()
    w.expect(w.state()["resync"] == "COMPLETED", "the resync ran")


@case
def filter_hides_in_bisync(w):
    w.job["rclone_options"] = {"max_size": "1M"}
    w.put(w.remote, "lbig.dat", "lbig first", 1, 500_000)
    w.seed()
    w.want("lbig.dat grown locally", w.put(w.local, "lbig.dat", "grown", 200, 2_000_000))
    w.want("lbig.dat changed on the remote", w.put(w.remote, "lbig.dat", "changed there", 100, 600_000))
    w.sync(); w.sync()


@case
def half_drive(w):
    w.seed()
    for i in range(1, 5):
        w.want(f"f{i:02} on the remote", open(f"{w.remote}/f{i:02}", "rb").read())
        os.remove(f"{w.local}/f{i:02}")
    w.sync(); w.sync()
    w.expect(w.setting == "example" or "files deleted" in w.read(f"{ROOT}/notify.log"), "the deletion is told")


@case
def ordinary_work(w):
    w.seed()
    os.remove(f"{w.local}/f01"); os.mkdir(f"{w.local}/moved")
    for i in range(5, 8):
        os.rename(f"{w.local}/f{i:02}", f"{w.local}/moved/f{i:02}")
    w.sync()
    w.expect("moved/f05" in w.names(w.remote) or w.setting == "example", "the moved files arrive")
    w.expect("files deleted" not in w.read(f"{ROOT}/notify.log"), "no notice for one deletion and a moved folder")


@case
def filters_file(w):
    w.cfg["exclusion_rules_file"] = f"{ROOT}/filters"
    with open(f"{ROOT}/filters", "w") as f:
        f.write("- *.bak\n")
    w.seed(); w.daemon(); w.both_changed()
    with open(f"{ROOT}/filters", "a") as f:
        f.write("- *.old\n")
    w.ask(); w.ask(); w.ask(); w.ask()
    w.expect(w.state()["sync"] == "COMPLETED", "the job syncs again within four runs")
    w.stop()


@case
def filter_reload_midrun(w):
    w.put(w.remote, "grows.dat", "grows", 1, 500_000)
    w.seed(); w.slow(); w.daemon()
    w.put(w.local, "big.dat", "big", 100, 3_000_000)
    w.ask(wait=False); w.wait_transfer()
    w.want("grows.dat grown locally", w.put(w.local, "grows.dat", "grown", 200, 2_000_000))
    w.job["rclone_options"] = {"max_size": "1M"}
    w.config()
    subprocess.run(["rclone-bisync-manager", "daemon", "reload"], env=w.env, capture_output=True)
    print("  after the reload |", w.state())
    w.idle()
    w.expect(w.state()["resync"] != "COMPLETED", "the owed resync is still noted after the running sync ended")
    w.slow(False); w.ask(); w.stop()
    w.expect("grows.dat" in w.names(w.remote), "the remote still has a copy of grows.dat")


@case
def manual_resync(w):
    w.seed(); w.both_changed(); w.sync("--resync", "job")


@case
def remote_root(w):
    w.remote = w.remote_root
    w.job["remote"] = ""
    w.serve("sftp"); w.seed(); w.both_changed()
    w.server_dies(); w.serve("sftp")      # it remembers files and would not see the change made behind it
    w.sync("--resync", "job")
    w.expect(w.names(w.local) == w.names(w.remote) and w.state()["resync"] == "COMPLETED", "the resync ran")


@case
def stop_resync(w):
    w.seed(); w.both_changed(); w.slow()
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 12_000_000))
    w.job["rclone_options"] = {"exclude": ["*.other"]}
    w.daemon(); w.ask(wait=False); w.wait_transfer(); w.stop()
    print("  f01 on the remote now:", w.read(f"{w.remote}/f01").strip(), "|", w.state())
    w.want("f04 changed on the remote after that", w.put(w.remote, "f04", "f04 later", 300))
    w.slow(False); w.daemon(); w.ask(); w.ask(); w.stop()
    w.expect("big.dat" in w.names(w.remote), "the job syncs again")


@case
def backup_no_room(w):
    os.rmdir(w.local); os.mkdir("/small/job"); w.base = w.cfg["local_base_path"] = "/small"; w.local = "/small/job"
    w.seed()
    w.want("f01 as changed on the remote", w.put(w.remote, "f01", "f01 remote edit", 100, 4_000_000))
    w.want("f01 as changed locally", w.put(w.local, "f01", "f01 local edit!", 200, 4_000_000))
    a = w.sync("--resync", "job"); b = w.sync()
    w.expect(a.returncode and b.returncode and "f01" in w.names(w.remote), "refused both times")
    w.expect(w.read(f"{ROOT}/notify.log").count("\n") > 1, "the user is told")


@case
def stop_bisync(w):
    w.seed(); w.slow(); w.daemon()
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 12_000_000))
    w.ask(wait=False); w.wait_transfer(); w.stop()
    w.both_changed(); w.slow(False); w.daemon(); w.ask(); w.ask(); w.stop()
    w.expect("big.dat" in w.names(w.remote), "the job syncs again")


@case
def kill_bisync(w):
    w.seed(); w.slow()
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 3_000_000))
    w.cli("sync", "job", wait=False); w.wait_transfer(); w.power_cut()
    w.both_changed(); w.slow(False)
    w.expect(w.until_synced() or ".lck" in w.read(f"{ROOT}/notify.log"),
             "the job syncs again within four runs, or the user is told about the lock")


@case
def kill_first(w):
    for i in range(1, 6):
        w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
        w.put(w.local, f"f{i:02}", f"f{i:02} first", i)
    w.want("big.dat", w.put(w.remote, "big.dat", "big", 50, 3_000_000)); w.slow()
    w.cli("sync", "job", wait=False); w.wait_transfer(); w.power_cut()
    w.both_changed(); w.slow(False)
    w.expect(w.until_synced() or ".lck" in w.read(f"{ROOT}/notify.log"),
             "the job syncs again within four runs, or the user is told about the lock")


def cut_in_transfer(w):
    w.seed(); w.slow(); w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 3_000_000)); os.remove(f"{w.local}/f05"); os.remove(f"{w.remote}/f06")


def locks_there(w):
    return [n for n in w.names(f"{w.env['XDG_CACHE_HOME']}/rclone/bisync") if n.endswith(".lck")]


@case
def lock_of_a_dead_run(w):
    """Everything is killed in mid-transfer; the next run clears the lock itself, at once, and nothing deleted comes back."""
    cut_in_transfer(w); w.cli("sync", "job", wait=False); w.wait_transfer(); w.power_cut()
    w.expect(len(locks_there(w)) == 1, "TRIAL: a lock is left"); w.both_changed(); w.slow(False); w.sync()
    w.expect(w.state()["sync"] == "COMPLETED" and not locks_there(w), "the first run after it syncs")
    w.expect("Its lock was cleared" in w.printed + w.read(f"{w.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs/rclone-bisync-manager.log"), "the log says so")
    w.expect(not {"f05", "f06"} & set(w.names(w.local) + w.names(w.remote)), "deleted files stay deleted")


@case
def lock_of_a_live_run(w):
    """Only the daemon is killed; its rclone goes on. The next daemon leaves it alone and runs the job afterwards by itself."""
    cut_in_transfer(w); w.daemon(); w.ask(wait=False); w.wait_transfer()
    for pid, _ in w.daemons(): os.kill(pid, signal.SIGKILL)
    bisyncs = lambda: [p for p, c in w.procs("rclone") if c[1:2] == ["bisync"]]
    first = bisyncs(); w.daemon(); w.ask(wait=False); time.sleep(3)
    error = w.status()["sync_jobs"]["job"]["error"] or {}
    if bisyncs() == first:
        w.expect((error.get("lock") or {}).get("state") == "running", f"it says that the earlier run works: {error.get('lock')}")
    w.slow(False); w.config()
    for _ in range(60):
        time.sleep(1)
        if w.state()["sync"] == "COMPLETED" and not bisyncs(): break
    w.idle(); w.expect(w.state()["sync"] == "COMPLETED" and w.names(w.local) == w.names(w.remote), "synced without being asked again"); w.stop()


@case
def lock_of_nobody_knows_whom(w):
    """A lock that the manager's rclone did not write is never cleared by itself, only when the user says so."""
    w.seed(); w.both_changed()
    base = f"{w.env['XDG_CACHE_HOME']}/rclone/bisync/"; name = base + next(n for n in w.names(base) if n.endswith(".path1.lst"))[:-10]
    with open(name + ".lck", "w") as f:
        json.dump({"Session": name, "PID": "77777", "TimeRenewed": "2026-01-01T00:00:00Z", "TimeExpires": "2226-01-01T00:00:00Z"}, f)
    w.daemon(); w.ask(); w.ask(); time.sleep(12)
    lock = (w.status()["sync_jobs"]["job"]["error"] or {}).get("lock") or {}
    w.expect(lock.get("state") == "unknown" and locks_there(w), "it is left"); w.expect(w.state()["sync"] == "FAILED", "and nothing synced")
    w.expect(tray(w, "request_run('job', unlock='another')")["status"] == "error" and locks_there(w), "a lock the user did not see is left")
    w.expect(tray(w, f"request_run('job', unlock={lock.get('id')!r})")["status"] == "success", "cleared on the user's word"); w.idle()
    w.expect(w.state()["sync"] == "COMPLETED", "and synced"); w.stop()


def unmounted(w, side, other):
    os.rename(side, w.away); os.mkdir(side)
    w.sync(); w.sync()
    w.want("f01 changed meanwhile", w.put(other, "f01", "f01 changed meanwhile", 100))
    w.want("fresh01 made meanwhile", w.put(other, "fresh01", "new file", 100))
    w.sync()
    print("  in the empty folder now:", w.names(side))
    w.expect(not [n for n in w.names(side) if n != "RCLONE_TEST"], "nothing is written into the empty folder unasked")
    shutil.rmtree(side); os.rename(w.away, side)
    print("  (mounted again)")
    w.sync(); w.sync()
    w.expect("fresh01" in w.names(other), "fresh01 is not deleted")


@case
def local_unmounted(w):
    w.seed(); unmounted(w, w.local, w.remote)


@case
def remote_unmounted(w):
    w.seed(); unmounted(w, w.remote, w.local)


@case
def unmounted_owed(w):
    w.seed()
    w.job["rclone_options"] = {"exclude": ["*.other"]}      # any filter change: a resync is owed
    unmounted(w, w.local, w.remote)


@case
def empty_on_purpose(w):
    w.seed(); shutil.rmtree(w.local); os.mkdir(w.local)
    w.sync(); w.sync()
    w.sync("--resync", "job")
    w.expect(len(w.names(w.local)) == 11, "filled again when asked for")


@case
def empty_job(w):
    w.sync(); w.sync()
    w.want("f01", w.put(w.remote, "f01", "f01", 5))
    w.sync(); w.sync()
    w.expect(w.names(w.local) == ["f01"], "the first file arrives")


def caches_gone(w):
    """The person empties ~/.cache: rclone's listings and the program's own state are gone. The history of the Log page is not in there."""
    shutil.rmtree(w.env["XDG_CACHE_HOME"]); print("  (caches gone)")


@case
def caches_gone_local_away(w):
    """The job then looks like a new one; the empty folder below the mount point must not be filled. With the window."""
    w.seed(); caches_gone(w); here = w.names(w.local); os.rename(w.local, w.away); os.mkdir(w.local)
    w.want("f01 changed on the remote", w.put(w.remote, "f01", "f01 remote edit", 100)); w.want("fresh01 new on the remote", w.put(w.remote, "fresh01", "fresh", 101))
    w.daemon(); w.ask(); w.ask()
    w.expect(not w.names(w.local), "nothing is written below the mount point")
    title, text, actions = card(w); print(title, "|", text, "|", actions)
    w.expect("this job had files" in w.read(f"{ROOT}/notify.log") or "not mounted" in w.read(f"{ROOT}/notify.log"), "told")
    w.expect("fill" in actions, "it can be filled if that is meant")
    os.rmdir(w.local); os.rename(w.away, w.local); w.ask(); w.ask()
    w.expect(w.names(w.local) == sorted(here + ["fresh01"]) and "remote edit" in w.read(f"{w.local}/f01"), "it goes on by itself, with what changed meanwhile"); w.stop()


@case
def caches_gone_remote_away(w):
    w.seed(); caches_gone(w); os.rename(w.remote, w.away); os.mkdir(w.remote)
    w.want("f01 changed locally", w.put(w.local, "f01", "f01 local edit", 100)); w.want("fresh01 new", w.put(w.local, "fresh01", "fresh", 101))
    a = w.sync(); w.sync(); w.expect(a.returncode and not w.names(w.remote), "waits")
    os.rmdir(w.remote); os.rename(w.away, w.remote); w.sync(); w.sync(); w.expect("fresh01" in w.names(w.remote) and "local edit" in w.read(f"{w.remote}/f01"), "goes on")


@case
def caches_gone_filled_when_asked(w):
    w.seed(); caches_gone(w); shutil.rmtree(w.local); os.mkdir(w.local); w.sync(); w.sync()
    w.expect(not w.names(w.local), "waits"); w.sync("--resync", "job"); w.sync()
    w.expect(len(w.names(w.local)) == 11 and w.state().get("sync") == "COMPLETED", "filled when asked for, and goes on")


@case
def caches_gone_goes_on(w):
    """Nobody is stopped for nothing: two full sides, a job that never had files, a new job after a dry run, a new folder for an old job."""
    w.seed(); caches_gone(w); a = w.sync(); w.expect(not a.returncode, "two full sides go on")
    e = {**w.job, "local": "e", "remote": "e"}; os.makedirs(f"{w.base}/e"); os.makedirs(f"{w.remote_root}/e"); w.cfg["sync_jobs"]["e"] = e
    for _ in range(3): w.cli("sync", "e")
    caches_gone(w); w.cli("sync", "e"); w.put(f"{w.remote_root}/e", "x1", "x1", 5); w.cli("sync", "e"); w.cli("sync", "e")
    w.expect(w.names(f"{w.base}/e") == ["x1"], "the first file of an empty job arrives")
    os.makedirs(f"{w.remote_root}/d"); w.put(f"{w.remote_root}/d", "d1", "d1", 5); w.cfg["sync_jobs"]["d"] = {**w.job, "local": "d", "remote": "d", "dry_run": True}
    w.cli("sync", "d"); w.cli("sync", "d"); w.cfg["sync_jobs"]["d"]["dry_run"] = False; w.cli("sync", "d"); w.expect(w.names(f"{w.base}/d") == ["d1"], "a new job after a dry run")
    w.cfg["sync_jobs"]["d"]["local"] = "d2"; caches_gone(w); w.cli("sync", "d"); w.expect(w.names(f"{w.base}/d2") == ["d1"], "a new folder is filled")


def _cut(w, cut):
    """A run is cut off in the middle; the daemon does it again by itself and nobody is told "in sync" meanwhile."""
    w.seed(); w.job.setdefault("rclone_options", {}).update(bwlimit="1M", transfers=1); w.daemon(); time.sleep(1)
    names = [w.put(w.local, f"n{i}", f"n{i}", 500, 5_000_000) and f"n{i}" for i in range(9)]
    tray(w, "request_run('job')"); time.sleep(6); cut(); time.sleep(1)
    w.expect(not set(names) <= set(w.names(w.remote)), "it was cut off in the middle")
    w.job["rclone_options"]["bwlimit"] = "0"; w.daemon(); seen = []
    for _ in range(40):
        title = card(w)[0]; done = set(names) <= set(w.names(w.remote)); seen.append((title, done))     # in this order: the run may end between
        if done and title.startswith("In sync") or title == "Needs a resync": break
        time.sleep(1)
    # By the moment of the cut rclone's record is whole or set aside; `recover`, which is on by itself, goes on from there.
    print("  ended as:", *seen[-1])
    w.expect(seen[-1][1] and seen[-1][0].startswith("In sync"), "it goes on by itself and comes to its end")
    w.expect(not any(t.startswith("In sync") and not d for t, d in seen), "never in sync while files are missing")
    w.stop()


@case
def cut_off_by_stop(w):
    _cut(w, w.stop)


@case
def cut_off_by_power(w):
    _cut(w, lambda: os.system("pkill -9 -f rclone-bisync-manage[r]; pkill -9 -x rclone"))


@case
def nothing_yet(w):
    """A new job: an empty folder here, none on the other side. It says what to do, and goes on once a file is there."""
    w.job["remote"] = "notyet"; os.makedirs(w.local, exist_ok=True); w.sync()
    w.expect("nothing to sync yet" in w.read(f"{ROOT}/notify.log"), "says that there is nothing yet")
    w.put(w.local, "n1", "n1", 5); w.sync(); w.sync()
    w.expect(w.names(f"{w.remote_root}/notyet") == ["n1"], "goes on with the first file")


@case
def remote_folder_away(w):
    """The folder on the other side is away at a run: told at once, and nothing is deleted here."""
    w.seed(); shutil.move(w.remote, f"{ROOT}/aside"); w.sync()
    w.expect("had files there" in w.read(f"{ROOT}/notify.log"), "told at the first run"); w.sync()
    shutil.move(f"{ROOT}/aside", w.remote); w.sync(); w.sync()


@case
def other_folders(w):
    """The config names other folders for a job that was in sync."""
    w.seed(); w.daemon(); tray(w, "request_run('job')"); w.idle(); w.job.update(local="new", remote="new"); w.config()
    w.cli("daemon", "reload"); time.sleep(3); w.expect(card(w)[0] == "Not synced yet with these folders", "not in sync"); w.stop()


def _emptied(w, side):
    """A folder is empty at a run (a drive that is away), files change on both sides meanwhile, and it comes back without one file: that
    deletion holds, and nothing else is lost."""
    other = w.remote if side == w.local else w.local
    w.seed(); w.sync(); names = w.names(side); gone = "f05"
    shutil.copytree(side, f"{ROOT}/aside")
    for n in os.listdir(side): shutil.rmtree(f"{side}/{n}") if os.path.isdir(f"{side}/{n}") else os.remove(f"{side}/{n}")
    w.expect(w.sync().returncode, "the job stops")
    w.expect(w.names(other) == names, "nothing is deleted on the other side")
    w.want("new there", w.put(other, "new1", "new there", 60)); w.want("changed there", w.put(other, "f02", "changed there", 61))
    os.remove(f"{ROOT}/aside/{gone}")
    w.want("changed here", w.put(f"{ROOT}/aside", "f03", "changed here", 5)); w.want("new here", w.put(f"{ROOT}/aside", "new2", "new here", 62))
    shutil.copytree(f"{ROOT}/aside", side, dirs_exist_ok=True); w.sync(); w.sync()
    return gone not in w.names(w.local) + w.names(w.remote)


@case
def emptied_here(w):
    w.expect(_emptied(w, w.local), "the deletion holds on both sides")


@case
def emptied_there(w):
    w.expect(_emptied(w, w.remote), "the deletion holds on both sides")


@case
def emptied_not_resilient(w):
    """Switched off in the config: a resync follows, the deleted file comes back, nothing is lost."""
    w.job.setdefault("bisync_options", {})["resilient"] = False
    w.expect(not _emptied(w, w.local), "a resync, as asked for by the config")


@case
def emptied_on_purpose(w):
    """What the README says to do when a folder was emptied on purpose; the window offers no deletion that would be refused."""
    w.seed(); w.sync(); w.daemon()
    for n in w.names(w.local): os.remove(f"{w.local}/{n}")
    shutil.rmtree(f"{w.local}/sub"); tray(w, "request_run('job')"); w.idle(); w.expect("delete" not in card(w)[2], "no deletion offered")
    w.expect(tray(w, "request_preview('job')")["all_gone"], "the question knows it too")
    for n in w.names(w.remote): os.remove(f"{w.remote}/{n}")
    w.want("new", w.put(w.local, "new", "new", 70)); p = tray(w, "request_preview('job', resync=True)")
    tray(w, f"request_run('job', resync=True, looked='{p['look']}')"); w.idle(); w.stop()
    w.expect(w.names(w.local) == w.names(w.remote) == ["new"], "goes on with the first new file")


@case
def told_as_it_was(w):
    """What the window and the notifications say of conflicts, odd names, dry runs, a job with nothing in it, and a config with a mistake."""
    def go(): tray(w, "request_run('job')"); time.sleep(2); w.idle(); return card(w)
    def conf(change):
        path = w.env["HOME"] + "/.config/rclone-bisync-manager/config.yaml"; text = open(path).read(); open(path, "w").write(change(text))
        subprocess.run(["rclone-bisync-manager", "daemon", "reload"], env=w.env, stdout=subprocess.DEVNULL); time.sleep(2); card(w); time.sleep(2); return text, card(w)
    def told(): return w.read(f"{ROOT}/notify.log")
    for side in (w.local, w.remote): os.makedirs(side, exist_ok=True)
    w.daemon(); go(); w.expect(go()[0].startswith("In sync") and not told(), "both folders empty: nothing to say")
    for i in range(10): w.want(f"f{i:02}", w.put(w.local, f"f{i:02}", f"f{i:02} original", i))
    c = go(); w.expect("resync" in c[0].lower() and "were empty" in told() + c[1] and not w.names(w.remote), "the first files: says why it needs a resync once")
    w.expect(go()[0].startswith("In sync") and w.names(w.local) == w.names(w.remote) and len(w.names(w.local)) == 10, "the first files are carried over")
    for n in ("f01", "f02", "f03", "f04"): w.wanted.pop(n)
    for n in ("f01", "f02", "f03", "f04"): w.both_changed(n)
    w.expect("two versions" in go()[0] and "deleted" not in told(), "conflicts are no deletions")
    for n in ("- liste", "- einkauf"): w.want(n, w.put(w.local, n, n, 60))
    go(); runs = "".join(gzip.open(os.path.join(d, n), "rt").read() for d, _, names in os.walk(w.env["HOME"] + "/.local/state") for n in names if n.endswith(".run"))
    w.expect("- liste" in runs and "- einkauf" in runs, "names that begin with a dash are in the list of runs")
    text, _ = conf(lambda t: t.replace('"sync_jobs": {', '"sync_jobs": {"job": {"local": "x", "rclone_remote": "r", "remote": "x"},', 1))
    w.expect("a second time" in told(), "a doubled job is told"); conf(lambda _: text)
    _, c = conf(lambda t: t.replace('"sync_jobs": {', '"exclusion_rules_file": "/t/none", "sync_jobs": {', 1)); w.expect("exclusion file" in c[0] and "No job is synced" in told(), "a missing rules file is told at the reload")
    conf(lambda _: text); _, c = conf(lambda t: t.replace('"sync_jobs": {', '"dry_run": true, "sync_jobs": {', 1))
    before = w.names(w.remote); w.put(w.local, "dry", "x", 60); w.expect(c[0].startswith("Dry run") and go()[0].startswith("Dry run") and w.names(w.remote) == before, "a dry run is called that")
    conf(lambda _: text); w.expect(go()[0].startswith("In sync") and "dry" in w.names(w.remote), "and for real again"); w.stop()


@case
def exclude_file_changed(w):
    """More patterns in the file that exclude_from names, while the daemon runs and nothing is reloaded: no file is taken for a deleted one."""
    ex = f"{w.base}/ex.txt"; open(ex, "w").write("*.bak\n"); w.cfg["rclone_options"]["exclude_from"] = ex
    w.seed(); w.sync(); w.daemon(); w.ask(); open(ex, "a").write("f0[1-4]\n"); w.ask(); w.ask(); told = w.read(f"{ROOT}/notify.log")
    w.expect("gone" not in told and "deleted on" not in told and card(w)[0].startswith("In sync"), "nothing is told as deleted")
    w.expect(all("f01" in w.names(s) for s in (w.local, w.remote)), "both keep the files"); w.stop()


@case
def waiting_when_stopped(w):
    """A run that was asked for and waits when the daemon is stopped is done after the next start; a resync is not."""
    other = f"{w.remote_root}/two"; w.cfg["sync_jobs"]["two"] = {**w.job, "local": "two", "remote": "two"}; w.seed(); w.sync("two"); w.cli("sync", "two")
    w.daemon(); w.slow(); w.config(); w.cli("daemon", "reload"); w.put(w.remote, "big", "big", 50, 9_000_000)
    w.ask(wait=False); w.wait_transfer(); w.put(f"{w.base}/two", "asked", "x", 60); tray(w, "request_run('two')"); w.stop(); w.expect("asked" not in w.names(other), "TRIAL: it had not run")
    w.slow(False); w.daemon(); time.sleep(3); w.idle(); w.expect("asked" in w.names(other), "it is done after the start"); w.stop()


@case
def dry_run_by_hand(w):
    """-d changes nothing: with sync, with a daemon started so, also after a reload; add-sync refuses it."""
    w.seed(); w.sync(); os.remove(f"{w.local}/f05"); w.put(w.local, "new", "n", 60); before = w.names(w.local), w.names(w.remote)
    def cli(*a): return subprocess.run(["rclone-bisync-manager", *a], env=w.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    def same(): return (w.names(w.local), w.names(w.remote)) == before
    for a in (("job", "-d"), ("-d",), ("job", "-d", "--resync"), ("job", "-d", "--force-bisync")): w.expect(cli("sync", *a) == 0 and same(), "sync " + " ".join(a))
    w.daemon(); w.expect(cli("add-sync", "job", "-d") == 2, "refused"); time.sleep(3); w.expect(same(), "and nothing done"); w.stop()
    cli("daemon", "start", "-d"); time.sleep(3)
    for what in ("a daemon started with -d", "also after a reload"):
        w.expect(cli("add-sync", "job") == 0, "taken"); time.sleep(3); w.expect(same(), what); print(card(w)); cli("daemon", "reload"); time.sleep(2)
    w.stop()


@case
def local_missing(w):
    w.seed(); shutil.rmtree(w.local)
    a = w.sync(); b = w.sync()
    w.expect(len(w.names(w.remote)) == 11, "remote untouched")
    w.expect(a.returncode != 0 or b.returncode != 0, "the user is told")
    w.expect(not os.path.exists(w.local) or not w.names(w.local), "no new folder is filled unasked")
    os.makedirs(w.local, exist_ok=True)


@case
def unmounted_check_access(w):
    w.cfg["rclone_options"]["check_access"] = None
    for s in (w.local, w.remote):
        w.put(s, "RCLONE_TEST", "", 1)
    w.seed(); unmounted(w, w.local, w.remote)


def disk_full(w, small, other):
    """`small` lives on a disk of 6 MB."""
    w.seed()
    w.want("f01 changed", w.put(other, "f01", "f01 changed", 100))
    w.want("big.dat", w.put(other, "big.dat", "big", 100, 3_000_000))
    w.want("f02 changed on the full side", w.put(small, "f02", "f02 changed there", 100))
    room = os.statvfs("/small"); fill = room.f_bavail * room.f_frsize
    with open("/small/filler", "wb") as f:
        f.write(b"\0" * (fill - 8192))
    p = w.sync()
    w.expect(p.returncode != 0 or w.read(f"{ROOT}/notify.log").count("\n") > 1, "the user is told")
    os.remove("/small/filler")
    w.sync(); w.sync()
    w.expect("big.dat" in w.names(small), "the job syncs again")


@case
def disk_full_local(w):
    os.rmdir(w.local); os.mkdir("/small/job"); w.base = w.cfg["local_base_path"] = "/small"; w.local = "/small/job"
    disk_full(w, w.local, w.remote)


@case
def disk_full_remote(w):
    w.remote_root = "/small/remote"; w.remote = "/small/remote/data"; os.makedirs(w.remote)
    w.rclone_conf = "[r]\ntype = alias\nremote = /small/remote\n"
    disk_full(w, w.remote, w.local)


@case
def disk_full_state(w):
    w.env["XDG_CACHE_HOME"] = "/small/cache"
    w.seed(); w.both_changed()
    fd = os.open("/small/filler", os.O_CREAT | os.O_WRONLY)
    try:
        while True:
            os.write(fd, b"\0" * 4096)
    except OSError:
        os.close(fd)
    w.sync()
    os.remove("/small/filler")
    w.sync(); w.sync()


def card(w):
    """What the window shows of the job: (title, text, actions)."""
    return tray(w, "(lambda s: [(j.title, j.text, [a[0] for a in j.actions]) for j in __import__('rclone_bisync_manager.tray_text', fromlist=['x'])"
                   ".jobs_of(s)][0])(__import__('rclone_bisync_manager.daemon_client', fromlist=['x']).request_status())")


@case
def window_state_disk_full(w):
    """The disk of cache and state is full: no job can run, and the window must not say that all is well."""
    w.env["XDG_CACHE_HOME"], w.env["XDG_STATE_HOME"] = "/small/cache", "/small/state"
    w.seed(); w.daemon(); w.ask(); fd = os.open("/small/filler", os.O_CREAT | os.O_WRONLY)
    try:
        while True: os.write(fd, b"\0" * 4096)
    except OSError: os.close(fd)
    w.want("n1", w.put(w.remote, "n1", "new", 60)); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("disk is full" in title and "/small" in text, "the window names the full disk")
    w.expect("/small" in w.read(f"{ROOT}/notify.log"), "and the notification does")
    os.remove("/small/filler"); w.ask(); w.expect(card(w)[0].startswith("In sync") and "n1" in w.names(w.local), "well again by itself"); w.stop()


@case
def window_all_changed(w):
    """Every file of one side changed: the window leads to the resync, which ends it."""
    w.seed(); w.daemon(); w.ask()
    for n in w.names(w.remote): w.want(n, w.put(w.remote, n, n + " all changed", 100))
    w.ask(); w.ask(); title, text, actions = card(w); print(title, "|", text)
    if w.setting == "example":
        w.expect(title.startswith("In sync") and w.names(w.local) == w.names(w.remote), "nothing to tell: it compares checksums"); w.stop(); return
    w.expect("every file was changed" in title and actions[0] == "resync", "told, with the way out")
    w.expect("force" not in w.read(f"{ROOT}/notify.log"), "no command in the notification")
    w.expect(tray(w, "request_run('job', resync=True, mode='newer')")["status"] == "success", "asked for"); w.idle()
    w.expect(card(w)[0].startswith("In sync") and w.names(w.local) == w.names(w.remote), "well again"); w.stop()


@case
def window_too_many_gone(w):
    """The notification hands out no command that lifts the limit for all deletions."""
    w.seed(); w.daemon(); w.ask()
    for i in range(1, 9): os.remove(f"{w.local}/f{i:02}")
    w.ask(); said = w.read(f"{ROOT}/notify.log")
    w.expect("many files are gone" in said and "max_delete" not in said and "--force" not in said and "--resync" not in said, "told without a command")
    w.expect(card(w)[2] == ["restore", "delete", "run"], "the window asks"); w.stop()


@case
def window_server_away(w):
    """The reason stands in the window: at an ordinary run, and at a resync that is needed and cannot run."""
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1, "contimeout": "3s", "timeout": "5s"})
    w.serve("sftp", "--dir-cache-time", "1s"); w.seed(); w.daemon(); w.ask(); w.server_dies(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("cannot be reached" in title and "connection refused" not in text and "connection refused" in w.read(f"{w.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs/rclone-bisync-manager.log"), "the reason is there, rclone's words are in the log")
    for n in w.names(f"{w.env['XDG_CACHE_HOME']}/rclone/bisync"): os.remove(f"{w.env['XDG_CACHE_HOME']}/rclone/bisync/{n}")
    w.serve("sftp", "--dir-cache-time", "1s"); w.ask(); w.server_dies(); w.ask(); title, text, actions = card(w); print(title, "|", text)
    w.expect("cannot be reached" in title and "was tried" in text and "run" in actions, "the resync that failed is told")
    w.serve("sftp", "--dir-cache-time", "1s"); w.ask(); w.expect(card(w)[0].startswith("In sync"), "well again by itself"); w.stop()


@case
def window_login_refused(w):
    """A wrong password is called one."""
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1})
    w.serve("webdav"); w.seed(); w.daemon(); w.ask(); good = w.rclone_conf
    w.rclone_conf = good.replace("user = u", "user = nobody"); w.config(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("login is refused" in title and "401" not in text and "401" in w.read(f"{w.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs/rclone-bisync-manager.log"), "told in our words, rclone's are in the log")
    w.rclone_conf = good; w.config(); w.ask(); w.expect(card(w)[0].startswith("In sync"), "well again"); w.stop()


def program(name, *changes):
    """Change a value in the program of this container, to make a wait shorter."""
    import glob
    path = glob.glob(f"/venv/lib/python3*/site-packages/rclone_bisync_manager/{name}")[0]
    with open(path) as f: text = f.read()
    for old, new in changes:
        assert old in text, old
        text = text.replace(old, new)
    with open(path, "w") as f: f.write(text)


@case
def tried_again(w):
    """The server is away and comes back: the job runs by itself long before its next planned time, and nobody is bothered."""
    program("daemon_functions.py", ("(5, 15, 60)", "(.3, .3, .3)"))
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1, "contimeout": "3s", "timeout": "5s"})
    w.serve("sftp", "--dir-cache-time", "1s"); w.seed(); w.daemon(); w.ask(); w.server_dies()
    w.want("n1", w.put(w.local, "n1", "new", 60)); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("tried again at" in text and not w.read(f"{ROOT}/notify.log").strip(), "said in the window, no notification yet")
    w.serve("sftp", "--dir-cache-time", "1s"); time.sleep(30); w.idle(); time.sleep(3)
    w.expect("n1" in w.names(w.remote) and card(w)[0].startswith("In sync"), "synced without being asked"); w.server_dies(); w.ask()
    for _ in range(4): time.sleep(20); w.idle()
    w.expect(w.read(f"{ROOT}/notify.log").count("job: the other side cannot be reached") == 1, "told once, after the last try"); w.stop()


@case
def server_goes_in_the_middle(w):
    """The server goes away during a run and a resync is owed after it, which waits for its planned time: that is told, once."""
    w.serve("sftp"); w.seed(); w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1, "contimeout": "3s", "timeout": "5s"}); w.sync()
    w.job.setdefault("rclone_options", {}).update({"bwlimit": "1M", "transfers": 1}); w.daemon()
    for i in range(4): w.want(f"n{i}", w.put(w.local, f"n{i}", "n", 60, 5_000_000))
    tray(w, "request_run('job')"); time.sleep(4); w.server_dies(); time.sleep(8); w.idle(); title, text, _ = card(w); print(title, "|", text)
    told = w.read(f"{ROOT}/notify.log").count("job: the other side"); w.expect(told == (0 if "tried again at" in text else 1), "told, unless it is tried again soon")
    w.job["rclone_options"]["bwlimit"] = "0"; w.serve("sftp"); w.stop(); w.sync("--resync", "job")


@case
def tried_again_after_restart(w):
    """The program is restarted while a job waits for its next try: the try is not lost."""
    program("daemon_functions.py", ("(5, 15, 60)", "(.6, .6, .6)"))
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1, "contimeout": "3s", "timeout": "5s"})
    w.serve("sftp", "--dir-cache-time", "1s"); w.seed(); w.daemon(); w.ask(); w.server_dies()
    w.want("n1", w.put(w.local, "n1", "new", 60)); w.ask(); w.stop(); w.serve("sftp", "--dir-cache-time", "1s"); w.daemon()
    title, text, _ = card(w); print(title, "|", text); w.expect("tried again at" in text or title.startswith("In sync"), "still planned")
    time.sleep(40); w.idle(); w.expect("n1" in w.names(w.remote) and card(w)[0].startswith("In sync"), "synced without being asked"); w.stop()


@case
def cloud_not_set_up(w):
    """A name in the config that rclone does not know: said, with the names there are, and no promise that the next run helps."""
    w.job["rclone_remote"] = "mycloud"; w.daemon(); w.ask(); title, text, actions = card(w); print(title, "|", text)
    w.expect('called "mycloud"' in text and "There is: r" in text.replace("There are: ", "There is: ") and "next run tries" not in text, "named")
    w.expect(actions[0] == "config", "leads to the config file"); w.stop()


@case
def says_as_of_when(w):
    """In sync is said of the last run, and what that run deleted stands beside it."""
    w.seed(); w.daemon(); w.ask(); [os.remove(f"{w.local}/f0{i}") for i in (1, 2)]; w.ask(); time.sleep(2); w.status(); time.sleep(1)
    title, text, _ = card(w); print(title, "|", text)
    w.expect("In sync as of" in title and "2 files were deleted on r:" in text and "f01" in text, "told"); w.stop()


@case
def fill_names_the_files(w):
    """The folder here is gone: the question names what comes, without rclone's own words."""
    w.seed(); w.daemon(); w.ask(); shutil.rmtree(w.local); w.ask()
    q = tray(w, "(lambda p: (lambda q: [q.text, q.names])(__import__('rclone_bisync_manager.tray_text', fromlist=['x']).resync_question('job', p, 'fill')))(request_preview('job', resync=True))")
    print(q); w.expect("Failed to" not in q[0] and "copied to this computer" in q[0] and q[1] and q[1][0][2] == 11, "named")
    w.stop()


@case
def stop_one_run(w):
    """A server that is silent: the user ends this run, the other job goes on, no file is lost."""
    w.cfg["sync_jobs"]["other"] = {**w.job, "local": "other", "remote": "other"}; os.makedirs(f"{w.base}/other"); os.makedirs(f"{w.remote_root}/other")
    w.put(f"{w.base}/other", "o1", "other", 1); w.seed(); w.slow(); w.daemon()
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 12_000_000)); w.both_changed(); w.ask(wait=False); w.wait_transfer()
    w.cli("add-sync", "other"); w.expect(tray(w, "__import__('rclone_bisync_manager.daemon_client', fromlist=['x']).request_stop_run('job')")["status"] == "success", "taken")
    for _ in range(40):
        time.sleep(1)
        if "o1" in w.names(f"{w.remote_root}/other"): break
    w.expect("o1" in w.names(f"{w.remote_root}/other"), "the other job ran"); title, text, _ = card(w); print(title, "|", text)
    w.expect("You stopped" in text or title == "Needs a resync", "the window says so"); w.expect(not w.read(f"{ROOT}/notify.log").strip(), "no notification")
    w.slow(False); w.config(); w.ask(); w.ask(); w.expect(w.names(w.local) == w.names(w.remote), "synced again"); w.stop()


@case
def broken_reload(w):
    """A changed config with an error: the jobs go on with the settings from before, and are taken over once it is repaired."""
    w.seed(); w.daemon(); w.ask(); good = dict(w.job); w.job["schedule"] = "0 99 * * *"
    w.cli("daemon", "reload"); w.want("n1", w.put(w.remote, "n1", "new", 60)); s = w.status(); print(s.get("config_refused"))
    w.expect(not s.get("in_limbo") and "99" in str(s.get("config_refused")), "kept, and named"); w.ask(); w.expect("n1" in w.names(w.local), "the job runs")
    w.expect("still run" in w.read(f"{ROOT}/notify.log"), "told"); w.job.update(good); w.job["remote"] = "data"; w.config(); time.sleep(8)
    w.expect(not w.status().get("config_refused"), "repaired: read by itself"); w.stop()


LOGIN_SERVER = '''import http.server, json, os, urllib.parse as u
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s, *a): pass
    def do_GET(s):
        q = u.parse_qs(u.urlparse(s.path).query)
        s.send_response(302); s.send_header("Location", q["redirect_uri"][0] + "?" + u.urlencode({"state": q["state"][0], "code": "c"})); s.end_headers()
    def do_POST(s):
        asked = s.rfile.read(int(s.headers["Content-Length"])).decode(); good = "authorization_code" in asked or "NEWR" in asked
        b = json.dumps({"access_token": "NEW", "token_type": "Bearer", "refresh_token": "NEWR", "expires_in": 3600} if good else {"error": "invalid_grant"}).encode()
        s.send_response(200 if good else 400); s.send_header("Content-Type", "application/json"); s.send_header("Content-Length", str(len(b))); s.end_headers(); s.wfile.write(b)
http.server.HTTPServer(("127.0.0.1", 8099), H).serve_forever()
'''


@case
def log_in_again(w):
    """The login to a cloud has run out. A made-up login server and a made-up browser; the cloud itself cannot be reached from here."""
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1}); w.seed(); w.daemon(); w.ask(); plain = w.rclone_conf
    with open("/usr/local/bin/xdg-open", "w") as f: f.write('#!/bin/sh\nexec python3 -c "import urllib.request, sys; urllib.request.urlopen(sys.argv[1])" "$1"\n')
    os.chmod("/usr/local/bin/xdg-open", 0o755); server = subprocess.Popen(["python3", "-c", LOGIN_SERVER]); time.sleep(1)
    w.rclone_conf = ("[r]\ntype = drive\nclient_id = a\nclient_secret = b\nteam_drive = T1\nauth_url = http://127.0.0.1:8099/auth\ntoken_url = http://127.0.0.1:8099/token\n"
                     'token = {"access_token":"old","token_type":"Bearer","refresh_token":"r","expiry":"2020-01-01T00:00:00Z"}\n')
    w.config(); w.ask(); w.ask(); time.sleep(2); w.status(); time.sleep(2); title, text, actions = card(w); print(title, "|", text, "|", actions)
    w.expect("login is refused" in title and actions[0] == "login", "the button is there")
    code = ("import json; from rclone_bisync_manager import relogin, tray_text; from rclone_bisync_manager.daemon_client import request_status; "
            "q = tray_text.login_question('job', request_status()); print(json.dumps([q.request, relogin.login(q.request['conf'], q.request['remote'], 60)]))")
    out = subprocess.run(["/venv/bin/python3", "-c", code], env=w.env, capture_output=True, text=True); print(out.stdout, out.stderr)
    asked, (good, said) = json.loads(out.stdout); w.expect(good, "logged in"); now = w.read(asked["conf"])
    w.expect('"NEW"' in now and "team_drive = T1" in now and '"old"' not in now, "only the token is new")
    subprocess.run(["rclone-bisync-manager", "add-sync", "job"], env=w.env, capture_output=True); w.idle(); title, text, actions = card(w); print(title, "|", text)
    w.expect("login" not in title and "login" not in actions, "the login is no longer the trouble"); server.kill(); w.rclone_conf = plain; w.config()
    w.want("n1", w.put(w.local, "n1", "new", 60)); w.ask(); w.ask(); w.expect("n1" in w.names(w.remote), "synced"); w.stop()


@case
def two_syncs(w):
    w.seed(); w.slow(); w.both_changed()
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 2_000_000))
    a = w.cli("sync", "job", wait=False); b = w.cli("sync", "job", wait=False)
    w.finish(a); w.finish(b)
    w.expect(sorted((a.returncode, b.returncode)) == [0, 1], "one runs, the other is refused")
    w.slow(False); w.sync()


@case
def sync_then_daemon(w):
    w.seed(); w.slow(); w.both_changed()
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 5_000_000))
    a = w.cli("sync", "job", wait=False); w.wait_transfer()
    w.daemon(); w.ask()
    w.expect(w.state()["resync"] == "COMPLETED", "the collision does not order a resync")
    w.finish(a)
    w.both_changed("f03"); w.slow(False); w.ask(); w.ask(); w.stop()


@case
def two_daemon_starts(w):
    w.seed(); w.config()
    seen = []
    for _ in range(10):
        ps = [subprocess.Popen(["rclone-bisync-manager", "daemon", "start"], env=w.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(2)]
        for p in ps:
            p.wait()
        time.sleep(3)
        seen.append(len(w.daemons()))
        for pid, _cmd in w.daemons():
            os.kill(pid, signal.SIGKILL)
        time.sleep(0.5)
    w.expect(seen == [1] * 10, f"exactly one daemon each time (seen: {seen})")


def window_starts(w, env, command=None):
    """What the window does to start the daemon, with a short time limit; it stays past the limit, then ends."""
    code = ("import time; from rclone_bisync_manager import tray_watch as t; t.START_TIMEOUT = 5\n"
            + (f"t.daemon_command = lambda: {command!r}\n" if command else "")
            + "print('  window: start says', repr(t.DaemonWatch().start())); time.sleep(4)")
    print(subprocess.run(["/venv/bin/python3", "-c", code], env=env, capture_output=True, text=True).stdout.rstrip())


@case
def start_in_session(w):
    """Started from the desktop, from a terminal, or at login: systemd's variables are there, but they mean the desktop."""
    w.seed(); w.config()
    for more in ({"INVOCATION_ID": "a" * 32, "SYSTEMD_EXEC_PID": "1"}, {"INVOCATION_ID": "a" * 32}):
        env = {**{k: v for k, v in w.env.items() if k != "SYSTEMD_EXEC_PID"}, **more}
        print("==", " ".join(more), "from the window"); window_starts(w, env)
        w.expect(len(w.daemons()) == 1 and w.status(), "it outlives the time limit and the window"); w.ask()
        w.expect(w.state()["sync"] == "COMPLETED", "it syncs")
        if w.daemons(): w.stop()
        print("==", " ".join(more), "from a terminal")
        with open(f"{ROOT}/daemon.out", "a") as f:
            p = subprocess.Popen(["rclone-bisync-manager", "daemon", "start"], env=env, stdout=f, stderr=f)
            try: code = p.wait(20)
            except subprocess.TimeoutExpired: code = "stays in the terminal"; p.terminate(); p.wait()
        w.expect(code == 0, f"the command ends: {code}"); time.sleep(3)
        if w.daemons(): w.stop()
    print("== a daemon that stays in the foreground, from the window")
    with open("/usr/local/bin/fore", "w") as f: f.write('#!/bin/sh\nexport INVOCATION_ID=a SYSTEMD_EXEC_PID=$$\nexec rclone-bisync-manager "$@"\n')
    os.chmod("/usr/local/bin/fore", 0o755); window_starts(w, w.env, "/usr/local/bin/fore")
    w.expect(len(w.daemons()) == 1 and w.status(), "the window does not kill it")
    if w.daemons(): w.stop()


@case
def two_runtime_dirs(w):
    w.seed(); w.slow(); w.both_changed()
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 3_000_000))
    other = {k: v for k, v in w.env.items() if k != "XDG_RUNTIME_DIR"}
    w.daemon(); w.daemon(other)
    print("  daemons:", len(w.daemons()))
    w.expect(len(w.daemons()) == 1, "the second daemon is refused")
    w.ask(wait=False); w.wait_transfer(); w.ask(other); w.idle()
    w.both_changed("f03"); w.slow(False)
    w.ask(other); w.ask(other); w.ask()


@case
def net_drop(w):
    w.serve("sftp"); w.seed(); w.server_dies()
    w.cfg["rclone_options"]["low_level_retries"] = 1; w.cfg["rclone_options"]["retries"] = 1
    w.sync(); w.both_changed(); w.serve("sftp"); w.sync(); w.sync()


@case
def net_drop_midrun(w):
    w.serve("sftp"); w.seed(); w.slow()
    w.cfg["rclone_options"]["low_level_retries"] = 1; w.cfg["rclone_options"]["retries"] = 1
    w.want("big.dat", w.put(w.local, "big.dat", "big", 50, 3_000_000))
    a = w.cli("sync", "job", wait=False); w.wait_transfer(); w.server_dies(); w.finish(a)
    w.both_changed(); w.slow(False); w.serve("sftp"); w.sync(); w.sync()


@case
def no_modtimes(w):
    w.serve("webdav"); w.seed()
    w.want("f01 changed locally", w.put(w.local, "f01", "f01 changed locally", 100))
    w.sync("--resync", "job")


@case
def state_broken(w):
    w.seed(); w.both_changed()
    p = f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_state.json"
    text = open(p).read()
    open(p, "w").write(text[:len(text) // 2])
    w.sync()


@case
def state_lost_away(w):
    w.seed()
    os.remove(f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_state.json")
    unmounted(w, w.local, w.remote)


def tray(w, call):
    """What the tray does: a call of the daemon's client. Returns the answer."""
    code = f"import json; from rclone_bisync_manager.daemon_client import request_preview, request_run; print(json.dumps({call}))"
    out = subprocess.run(["/venv/bin/python3", "-c", code], env=w.env, capture_output=True, text=True)
    print("  tray:", call[:90], "->", (out.stdout + out.stderr)[:600].strip())
    return json.loads(out.stdout)


def deleted_too_many(w):
    """7 files (one of them all there is in a folder) deleted here, one changed; the run has stopped for it."""
    w.seed()
    gone = [f"f{i:02}" for i in range(1, 7)] + ["sub/deep/x01"]
    for n in gone:
        os.remove(f"{w.local}/{n}")
    os.removedirs(f"{w.local}/sub/deep")
    w.want("f08 as changed locally", w.put(w.local, "f08", "f08 local edit!", 200))
    w.daemon()
    w.ask()
    w.expect(set(gone) <= set(w.names(w.remote)), "nothing is deleted unasked")
    e = w.status()["sync_jobs"]["job"]["error"]
    w.expect(e and e["kind"] == "deletions", "the status says why")
    return gone, tray(w, "request_preview('job')")


@case
def approved_deletions(w):
    gone, p = deleted_too_many(w)
    w.expect(sorted(p["here"]) == sorted(gone) and p["there_count"] == 0 and p["total"] == 11, "shows the 7 files")
    tray(w, f"request_run('job', approved='{p['id']}')")
    w.idle()
    w.expect(len(w.names(w.remote)) == 4 and w.names(w.remote) == w.names(w.local), "just these are deleted")
    w.expect(w.state()["sync"] == "COMPLETED", "the job goes on")
    told = w.read(f"{ROOT}/notify.log")
    w.expect("deleted as you said" in told and "If this was not you" not in told, "no alarm about it")
    w.stop()


@case
def approved_then_more(w):
    _, p = deleted_too_many(w)
    os.remove(f"{w.local}/f09")
    tray(w, f"request_run('job', approved='{p['id']}')")
    w.idle()
    w.expect(len(w.names(w.remote)) == 11, "nothing is deleted when more is missing than was shown")
    w.expect("f09" in w.read(f"{ROOT}/notify.log"), "the user is told which")
    w.stop()


@case
def deleted_brought_back(w):
    gone, _ = deleted_too_many(w)
    w.want("f08 as it was on the remote", open(f"{w.remote}/f08", "rb").read())
    tray(w, "request_run('job', resync=True)")
    w.idle()
    w.expect(set(gone) <= set(w.names(w.local)) and len(w.names(w.remote)) == 11, "the 7 files are back")
    w.expect("local edit!" in w.read(f"{w.local}/f08") and "local edit!" in w.read(f"{w.remote}/f08"), "the changed one stays")
    w.stop()


@case
def resync_after_force(w):
    """Force waits in the queue, then the user asks for a resync: no forced run may happen."""
    w.cfg["sync_jobs"]["other"] = {**w.job, "local": "other", "remote": "other"}
    os.makedirs(f"{w.remote_root}/other")
    gone, _ = deleted_too_many(w)
    w.put(w.remote_root + "/other", "big.dat", "big", 50, 3_000_000)
    w.stop(); w.slow(); w.daemon()
    print(" ", tray(w, "[request_run('other'), request_run('job', force_bisync=True), request_run('job', resync=True)]"))
    w.idle()
    w.expect(len(w.names(w.remote)) == 11 and set(gone) <= set(w.names(w.local)), "resynced, nothing deleted")
    w.stop()


@case
def drive_gone_after_yes(w):
    """The local folder is emptied between the yes and the run."""
    _, p = deleted_too_many(w)
    for n in w.names(w.local):
        os.remove(f"{w.local}/{n}")
    w.wanted.clear()
    tray(w, f"request_run('job', approved='{p['id']}')")
    w.idle()
    w.expect(len(w.names(w.remote)) == 11, "nothing is deleted")
    w.stop()


@case
def drive_gone_after_resync_yes(w):
    """The local folder is emptied between the question about a resync and the run."""
    _, p = deleted_too_many(w)
    for n in w.names(w.local):
        os.remove(f"{w.local}/{n}")
    w.wanted.clear()
    tray(w, f"request_run('job', resync=True, looked='{p['look']}')")
    w.idle()
    w.expect(not w.names(w.local) and len(w.names(w.remote)) == 11, "nothing is written into the empty folder")
    e = w.status()["sync_jobs"]["job"]["error"]
    w.expect(e and e["kind"] == "empty" and e["side"] == "local", "the status says why")
    p = tray(w, "request_preview('job')")
    tray(w, f"request_run('job', resync=True, looked='{p['look']}')")
    w.idle()
    w.expect(len(w.names(w.local)) == 11, "asked again, with the folder known to be empty, it is filled")
    w.stop()


@case
def approved_then_same_name_in_capitals(w):
    for n in ("Readme", "readme"):
        w.put(w.local, n, n, 1)
    os.makedirs(w.remote, exist_ok=True)
    _, p = deleted_too_many(w)
    os.remove(f"{w.local}/readme")
    p = tray(w, "request_preview('job')")
    os.remove(f"{w.local}/Readme")
    w.wanted.clear()
    tray(w, f"request_run('job', approved='{p['id']}')")
    w.idle()
    w.expect({"Readme", "readme"} <= set(w.names(w.remote)), "a file that was not shown is not deleted")
    w.stop()


@case
def record_lost(w):
    """rclone's cache is gone: what was deleted since comes back, and the user is told of the resync."""
    w.seed()
    w.expect("job: both sides are the same again" not in w.read(f"{ROOT}/notify.log"), "a first sync is not told")
    os.remove(f"{w.local}/f01")
    shutil.rmtree(f"{w.env['XDG_CACHE_HOME']}/rclone")
    w.sync()        # finds that out
    w.sync()
    w.expect("f01" in w.names(w.local), "it comes back")
    w.expect(w.read(f"{ROOT}/notify.log").count("job: both sides are the same again") == 1, "the resync is told")
    os.remove(f"{w.local}/f02")
    shutil.rmtree(w.env['XDG_CACHE_HOME'])
    w.sync()
    w.expect("f02" in w.names(w.local), "it comes back")
    w.expect(w.read(f"{ROOT}/notify.log").count("job: both sides are the same again") == 2, "also with the program's own record lost")


def kept_runs(w):
    code = ("import json,sys\nfrom rclone_bisync_manager import runs\n"
            "print(json.dumps([runs.read(p) for p in runs.files(runs.folder('job'))]))")
    p = subprocess.run(["/venv/bin/python3", "-c", code], env=w.env, text=True, capture_output=True)
    return json.loads(p.stdout or "[]")


@case
def runs_are_recorded(w):
    """What the window says a run did is what the files say."""
    w.seed()
    first = kept_runs(w)[-1]
    w.expect(first["kind"] == "resync" and sorted(c[2] for c in first["changes"]) == w.names(w.local)
             and {tuple(c[:2]) for c in first["changes"]} == {("new", "local")}, "the first sync, file by file")
    w.sync()
    w.sync()
    w.put(w.local, "ü new (1): Copied (new)", "x", 300)
    w.put(w.remote, "f02", "f02 changed on the remote", 300)
    os.remove(f"{w.local}/f03")
    w.both_changed("f04")
    w.wanted.clear()
    w.sync()
    quiet, run = kept_runs(w)[-2:]
    w.expect(quiet["result"] == "quiet" and quiet["times"] == 2, "runs without a change are counted")
    got = {tuple(c) for c in run["changes"]}
    print("  ", got)
    w.expect({("new", "remote", "ü new (1): Copied (new)"), ("replaced", "local", "f02"), ("deleted", "remote", "f03")} <= got,
             "copied, replaced, deleted")
    w.expect(any(c[2].startswith("f04") for c in got), "the conflict")
    w.expect({c[2] for c in got} <= set(w.names(w.local)) | {"f03"}, "and nothing that is not there")
    for n in w.names(w.local)[:9]:
        os.remove(f"{w.local}/{n}")
    w.sync()
    w.sync()
    run = kept_runs(w)[-1]
    w.expect(run["result"] == "failed" and run["times"] == 2 and run["error"]["kind"] == "deletions", "the failure, counted")


@case
def paused_over_a_restart(w):
    """Two jobs due every minute; paused, the daemon restarted meanwhile, resumed: each runs once, nothing before."""
    w.job["schedule"] = "* * * * *"
    w.cfg["sync_jobs"]["other"] = {**w.job, "local": "other", "remote": "other"}
    for side in (f"{w.base}/other", f"{w.remote_root}/other"):
        w.put(side, "o1", "o1", 1)
    w.seed()
    w.cli("sync", "other")

    def ran():
        log = f"{w.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs/rclone-bisync-manager.log"
        return {k: w.read(log).count(f"Performing sync operation for {k}.") for k in ("job", "other")}

    def second(n):
        time.sleep((n - time.time()) % 60)
    second(20)
    w.daemon()
    w.cli("daemon", "pause")
    before = ran()
    w.want("new", w.put(w.local, "new", "made during the pause", 300))
    second(5)
    w.expect(ran() == before and "new" not in w.names(w.remote), "due, and nothing starts")
    w.stop()
    w.daemon()
    second(15)
    w.expect(w.status()["paused"]["until"] is None, "the pause outlives the daemon")
    second(5)
    w.expect(ran() == before, "due again after the restart, and nothing starts")
    w.ask()
    w.expect(ran()["job"] == before["job"] + 1 and "new" in w.names(w.remote), "what is asked for runs")
    before = ran()
    second(20)
    w.cli("daemon", "resume")
    w.idle()
    time.sleep(5)
    w.expect(ran() == {k: n + 1 for k, n in before.items()}, f"each job runs once afterwards: {before} {ran()}")
    second(5)
    w.idle()
    w.expect(all(ran()[k] == before[k] + 2 for k in before), "and then by its schedule")
    w.cli("daemon", "pause", "--hours", "0.003")
    w.expect(w.status()["paused"]["until"], "until a time")
    time.sleep(13)
    w.expect(w.status()["paused"] is None, "ends by itself")
    w.stop()


def told_and_done(w, mode):
    """Both sides changed in every way; what the question names, for this choice, is what the resync does."""
    w.put(w.local, "f01", "f01 newer here", 300); w.put(w.remote, "f01", "f01 older there!", 200)
    w.put(w.local, "f02", "f02 older here", 200); w.put(w.remote, "f02", "f02 newer there!", 300)
    w.put(w.local, "new here", "new here", 300); w.put(w.remote, "new there", "new there", 300)
    os.remove(f"{w.local}/f03"); os.remove(f"{w.remote}/f04"); os.rename(f"{w.local}/f05", f"{w.local}/f05 renamed")
    for side, where in ((w.local, "locally"), (w.remote, "on the remote")):
        for n in ("f01", "f02"):
            w.want(f"{n} {where}", open(f"{side}/{n}", "rb").read())
    before = {side: {n: open(f"{side}/{n}").read() for n in w.names(side)} for side in (w.local, w.remote)}
    time.sleep(2)       # until the WebDAV server has seen it too
    w.daemon()
    p = tray(w, "request_preview('job', resync=True)")
    plan = p.get("plan")
    w.expect(plan, f"there is a plan ({p.get('plan_problem')})")
    w.expect({side: {n: open(f"{side}/{n}").read() for n in w.names(side)} for side in (w.local, w.remote)} == before, "looking changes nothing")
    more = f", mode='{mode}'" if mode else ""
    tray(w, f"request_run('job', resync=True, looked='{p['look']}'{more})")
    w.idle()
    loses = {d["name"]: {"path1": "local", "path2": "remote"}.get(mode, d["loses"]) for d in plan["differ"]}
    w.expect(set(loses) == {"f01", "f02"}, f"names those that differ: {loses}")
    for n, side in loses.items():
        stays = before[w.remote if side == "local" else w.local][n]
        w.expect(open(f"{w.local}/{n}").read() == open(f"{w.remote}/{n}").read() == stays, f"{n}: the version that was named stays")
    for side, names in ((w.local, plan["to_local"]), (w.remote, plan["to_remote"])):
        w.expect(set(names) == set(w.names(side)) - set(before[side]), f"names what is copied: {names}")
    w.expect(w.status()["sync_jobs"]["job"]["resync_reason"] is None and w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "done")
    w.stop()
    return plan


@case
def resync_told_newer(w):
    w.seed(); told_and_done(w, None)


@case
def resync_told_here(w):
    w.seed(); told_and_done(w, "path2")


@case
def resync_told_there(w):
    w.seed(); told_and_done(w, "path1")


@case
def resync_told_without_dates(w):
    """WebDAV without file times: rclone takes the other side whatever is asked for, and the question says so."""
    w.cfg["rclone_options"].update(compare="size,checksum", download_hash=None)
    w.serve("webdav", "--dir-cache-time", "1s"); w.seed()
    plan = told_and_done(w, None)
    w.expect(plan["mode"] == "path1" and plan["no_date"], "says that there are no dates")


@case
def resync_told_without_dates_here(w):
    w.cfg["rclone_options"].update(compare="size,checksum", download_hash=None)
    w.serve("webdav", "--dir-cache-time", "1s"); w.seed(); told_and_done(w, "path2")


@case
def resync_same_size_here(w):
    """Told apart by their content only (download_hash): the remote's version that loses is kept too."""
    w.cfg["rclone_options"].update(compare="size,checksum", download_hash=None)
    w.serve("webdav", "--dir-cache-time", "1s"); w.seed()
    w.want("f01 here", w.put(w.local, "f01", "f01 this one", 300)); w.want("f01 there", w.put(w.remote, "f01", "f01 that one", 200))
    time.sleep(2); w.daemon()
    p = tray(w, "request_preview('job', resync=True)")
    w.expect([d["name"] for d in p["plan"]["differ"]] == ["f01"], "named")
    tray(w, "request_run('job', resync=True, mode='path2')"); w.idle()
    w.expect(open(f"{w.remote}/f01").read() == "f01 this one\n", "the chosen side stays")
    kept = [n for _, _, names in os.walk(f"{w.base}/.rclone-bisync-backups/job") for n in names]
    w.expect(kept == ["f01"], f"and only what was replaced is kept: {kept}")
    w.stop()


@case
def resync_same_size_ignore_times(w):
    w.cfg["resync_options"] = {**w.cfg.get("resync_options", {}), "ignore_times": None}
    w.seed()
    a, b = w.put(w.local, "f01", "f01 this one", 300), w.put(w.remote, "f01", "f01 that one", 300)
    w.want("f01 here", a); w.want("f01 there", b)
    w.daemon(); tray(w, "request_run('job', resync=True, mode='path2')"); w.idle(); w.stop()
    print("remote now:", open(f"{w.remote}/f01").read())


@case
def resync_choice_filters_change(w):
    """The filters change while a resync with a chosen side runs: the choice is not for the resync owed by that."""
    w.seed(); w.put(w.local, "big.dat", "big", 50, 9_000_000)
    w.slow(); w.daemon(); tray(w, "request_run('job', resync=True, mode='path1')"); w.wait_transfer()
    w.cfg["rclone_options"]["exclude"] = ["*.other"]; w.config(); subprocess.run(["rclone-bisync-manager", "daemon", "reload"], env=w.env, capture_output=True)
    w.slow(False); w.idle()
    w.want("f01 newer here", w.put(w.local, "f01", "f01 newer here!!", 400))
    w.ask(); w.idle()
    w.expect(open(f"{w.remote}/f01").read() == "f01 newer here!!\n", "the newer one stays, not the side chosen before")
    w.stop()


def without_dates(w):
    w.cfg["rclone_options"].update(compare="size,checksum", download_hash=None)
    w.serve("webdav", "--dir-cache-time", "1s"); w.seed()
    w.want("f01 here", w.put(w.local, "f01", "f01 newer here", 300)); w.want("f01 there", w.put(w.remote, "f01", "f01 older there!", 200))
    time.sleep(2)


@case
def no_dates_waits(w):
    """No file times on the remote and the record is gone: the resync waits, two runs long, then does what is chosen."""
    without_dates(w); shutil.rmtree(f"{w.env['XDG_CACHE_HOME']}/rclone")
    before = [{n: open(f"{side}/{n}").read() for n in w.names(side)} for side in (w.local, w.remote)]
    w.daemon()
    for _ in range(3):
        w.ask()
    w.expect(before == [{n: open(f"{side}/{n}").read() for n in w.names(side)} for side in (w.local, w.remote)], "nothing is changed")
    job = w.status()["sync_jobs"]["job"]
    w.expect(job["error"]["kind"] == "choice" and job["resync_reason"] == "record", f"it waits and says why: {job['error']}")
    p = tray(w, "request_preview('job', resync=True)")
    tray(w, f"request_run('job', resync=True, mode='path2', looked='{p['look']}')"); w.idle()
    w.expect(open(f"{w.remote}/f01").read() == open(f"{w.local}/f01").read() == "f01 newer here\n", "the chosen side stays")
    w.put(w.local, "f02", "f02 a later change", 400); w.ask()
    w.expect(open(f"{w.remote}/f02").read() == "f02 a later change\n" and not w.status()["sync_jobs"]["job"]["error"], "and the job goes on")
    w.stop()


@case
def no_dates_newer_chosen_blind(w):
    """The server is away while the user is asked, so "the newer one" is offered and chosen. It still waits."""
    without_dates(w); shutil.rmtree(f"{w.env['XDG_CACHE_HOME']}/rclone")
    conf = w.rclone_conf; w.rclone_conf = conf.replace("2022", "2023")
    w.daemon(); tray(w, "request_run('job', resync=True, mode='newer')"); w.idle()
    w.rclone_conf = conf; w.config(); w.ask(); w.ask()
    tray(w, "request_run('job', resync=True, mode='newer')"); w.idle()
    w.expect(open(f"{w.local}/f01").read() == "f01 newer here\n" and open(f"{w.remote}/f01").read() == "f01 older there!\n", "nothing is changed")
    w.expect(w.status()["sync_jobs"]["job"]["error"]["kind"] == "choice", "it waits"); w.stop()


@case
def no_dates_nothing_differs(w):
    """The same, but no file differs: no reason to wait."""
    without_dates(w); shutil.rmtree(f"{w.env['XDG_CACHE_HOME']}/rclone")
    w.put(w.remote, "f01", "f01 newer here", 200); w.put(w.local, "new", "new here", 300); time.sleep(2)
    w.wanted.clear(); w.daemon(); w.ask(); w.ask()
    w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"} and "new" in w.names(w.remote), "it runs by itself")
    w.stop()


@case
def no_dates_side_in_config(w):
    without_dates(w); shutil.rmtree(f"{w.env['XDG_CACHE_HOME']}/rclone")
    w.cfg["resync_options"]["resync_mode"] = "path2"
    w.daemon(); w.ask(); w.ask()
    w.expect(open(f"{w.remote}/f01").read() == "f01 newer here\n", "the side set in the config stays")
    w.stop()


@case
def no_dates_first(w):
    """A new job, both sides filled, versions differ: waits as well; asked for on the command line it runs."""
    w.cfg["rclone_options"].update(compare="size,checksum", download_hash=None)
    w.want("f01 here", w.put(w.local, "f01", "f01 newer here", 300)); w.want("f01 there", w.put(w.remote, "f01", "f01 older there!", 200))
    w.serve("webdav", "--dir-cache-time", "1s"); w.sync()
    w.expect(open(f"{w.local}/f01").read() == "f01 newer here\n" and open(f"{w.remote}/f01").read() == "f01 older there!\n", "it waits")
    w.sync("--resync", "job")
    w.expect(open(f"{w.local}/f01").read() == "f01 older there!\n", "asked for, the remote's stays")


@case
def dates_do_not_wait(w):
    """A remote with file times: a resync that is owed runs by itself, as ever."""
    w.serve("sftp"); w.seed(); w.both_changed(); shutil.rmtree(f"{w.env['XDG_CACHE_HOME']}/rclone")
    w.server_dies(); w.serve("sftp"); w.daemon(); w.ask(); w.ask()
    w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "done without a question")
    w.stop()


@case
def resync_choice_cut_off(w):
    """The side the user chose wins also when the resync is stopped and the next run does it again."""
    w.seed()
    w.want("f01 here", w.put(w.local, "f01", "f01 older here", 200)); w.want("f01 there", w.put(w.remote, "f01", "f01 newer there!", 300))
    w.put(w.local, "big.dat", "big", 50, 9_000_000)
    w.slow(); w.daemon()
    tray(w, "request_run('job', resync=True, mode='path2')")
    w.wait_transfer(); w.stop(); w.slow(False); w.daemon()
    why = w.status()["sync_jobs"]["job"]["resync_reason"]
    w.expect(why == "asked", f"the window knows why one is owed: {why}")
    w.until_idle_and_synced()
    w.expect(open(f"{w.remote}/f01").read() == open(f"{w.local}/f01").read() == "f01 older here\n", "the chosen side stays")
    w.stop()


OLD_NAME = os.fsdecode(b"Pl\xe4ne/gr\xfcn.txt")       # as an old program wrote it: no UTF-8


@case
def hidden_odd_name(w):
    """max_size hides the local file from rclone, and its name is no UTF-8: the resync writes over it."""
    w.cfg["rclone_options"]["max_size"] = "1k"; w.seed()
    w.want("n.txt here, over the limit", w.put(w.local, OLD_NAME, "big one here", 100, 3000))
    w.want("n.txt there", w.put(w.remote, OLD_NAME, "small one there", 200)); w.sync("--resync", "job")
    print("here now:", os.path.getsize(f"{w.local}/{OLD_NAME}"), [ascii(n) for n in w.names(w.base) if "backups" in n])
    w.expect("Pl" in w.read(f"{ROOT}/notify.log"), "the user is told")


@case
def odd_name_twins(w):
    """Names that differ in the odd byte only look the same in rclone's list: hidden, shown, and on the remote."""
    name = lambda b: os.fsdecode(b"B" + b + b"r.txt")
    w.cfg["rclone_options"]["max_size"] = "1k"; w.seed()
    w.want("r.txt hidden here", w.put(w.local, name(b"\xe4"), "big one here", 100, 3000)); w.put(w.local, name(b"\xfc"), "shown here", 100)
    w.want("r.txt third", w.put(w.local, name(b"\xf6"), "big third", 100, 3000))
    w.put(w.remote, name(b"\xe4"), "small one there", 200); w.put(w.remote, name(b"\xdf"), "another there", 200)
    w.sync("--resync", "job"); w.sync()
    w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "and goes on")


@case
def choice_other_folder(w):
    """A side was chosen, the resync failed, the job points elsewhere now: the choice is not for that folder."""
    w.seed(); w.put(w.local, "f01", "f01 older here", 200); w.put(w.remote, "f01", "f01 newer there!", 300)
    good = dict(w.cfg["resync_options"]); w.cfg["resync_options"] = {**good, "max_transfer": "1B", "cutoff_mode": "hard"}
    w.daemon(); tray(w, "request_run('job', resync=True, mode='path2')"); w.idle()
    w.expect(w.state()["resync"] == "FAILED", "the chosen resync failed"); w.stop()
    w.cfg["resync_options"] = good; w.job["remote"] = "other"; other = f"{w.remote_root}/other"
    w.want("f01 in the other folder", w.put(other, "f01", "f01 in the other folder, newest", 400)); w.want("f01 here", b"f01 older here\n")
    w.sync(); w.sync()
    w.expect(open(f"{other}/f01").read() == "f01 in the other folder, newest\n", "the newer one stays there")


@case
def odd_name_cut_off(w):
    """download_hash, a name that is no UTF-8, and a crash after the upload: the retry says where the old version is."""
    w.cfg["rclone_options"].update(compare="size,checksum", download_hash=None)
    w.cfg["resync_options"]["resync_mode"] = "path2"; w.seed()
    for side in (w.local, w.remote):        # uploaded already
        w.put(side, OLD_NAME, "the version here", 100)
    w.want("n.txt there, replaced", w.put(f"{w.base}/.rclone-bisync-backups/job/remote-pending", OLD_NAME, "THERE, replaced", 300))
    p = f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_state.json"; s = json.load(open(p))
    s["resync_status"]["job"] = "IN_PROGRESS"; json.dump(s, open(p, "w"))
    w.sync()
    w.expect("remote-cut-off" in w.read(f"{ROOT}/notify.log"), "the user is told where it is")


@case
def dry_run_option(w):
    w.cfg["rclone_options"]["dry_run"] = True
    w.put(w.remote, "f01", "f01", 1)
    w.sync()
    w.expect(not w.names(w.local), "nothing is changed")


class Far:
    """The other side as rclone shows it: for storages whose files cannot be looked at from outside (crypt), or not as
    they are for the job (S3)."""

    def __init__(self, w, kind):
        self.w, self.kind = w, kind
        secret = subprocess.run(["rclone", "obscure", "p"], text=True, capture_output=True).stdout.strip()
        s3 = ("type = s3\nprovider = Rclone\nendpoint = http://127.0.0.1:2022\naccess_key_id = accesskey1234567\nsecret_access_key = secretkey12345678\n")
        dav = f"type = webdav\nurl = http://127.0.0.1:2022\nvendor = other\nuser = u\npass = {secret}\n"
        crypt = f"type = crypt\npassword = {secret}\nremote = "
        w.rclone_conf = {"s3": f"[r]\n{s3}", "crypt": f"[p]\ntype = alias\nremote = {w.remote_root}\n[r]\n{crypt}p:\n",
                         "crypt-s3": f"[p]\n{s3}[r]\n{crypt}p:bucket\n", "crypt-webdav": f"[p]\n{dav}[r]\n{crypt}p:\n",
                         "webdav": f"[r]\n{dav}",
                         "sftp": f"[r]\ntype = sftp\nhost = 127.0.0.1\nport = 2022\nuser = u\npass = {secret}\n"}[kind]
        self.dates = "webdav" not in kind
        if kind == "webdav":
            w.cfg["rclone_options"].update(compare="size,checksum", download_hash=None)
        elif not self.dates:
            w.cfg["rclone_options"].update(compare="size")      # crypt has no checksums
        self.up()
        w.config()
        self.run("mkdir", "r:data")

    def up(self):
        if self.kind != "crypt":
            os.makedirs(f"{self.w.remote_root}/bucket", exist_ok=True)
            how = ["s3", "--auth-key", "accesskey1234567,secretkey12345678"] if "s3" in self.kind else [
                "sftp" if self.kind == "sftp" else "webdav", "--user", "u", "--pass", "p"]
            subprocess.Popen(["rclone", "serve", *how, self.w.remote_root, "--addr", "127.0.0.1:2022"], env=self.w.env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.5)

    def away(self):
        # Not by stopping the server: `rclone serve s3` remembers the parts of a second only while it runs.
        if self.kind != "crypt":
            self.w.rclone_conf = self.w.rclone_conf.replace("2022", "2023")
        else:
            os.rename(self.w.remote_root, f"{ROOT}/unmounted"); os.makedirs(self.w.remote_root)

    def back(self):
        if self.kind != "crypt":
            self.w.rclone_conf = self.w.rclone_conf.replace("2023", "2022"); self.w.config()
        else:
            shutil.rmtree(self.w.remote_root); os.rename(f"{ROOT}/unmounted", self.w.remote_root)

    def run(self, *args):
        p = subprocess.run(["rclone", *args], env=self.w.env, capture_output=True)
        assert p.returncode == 0, f"rclone {args}: {p.stderr[-300:]}"
        return p.stdout

    def put(self, name, text, hours, size=0):
        data = self.w.put(f"{ROOT}/hand", "file", text, hours, size)
        self.run("copyto", f"{ROOT}/hand/file", f"r:data/{name}"); os.remove(f"{ROOT}/hand/file")
        return data

    def rm(self, name):
        self.run("deletefile", f"r:data/{name}")

    def all(self):
        """{name: content}"""
        shutil.rmtree(f"{ROOT}/seen", ignore_errors=True); self.run("copy", "r:data", f"{ROOT}/seen")
        return {n: open(f"{ROOT}/seen/{n}", "rb").read() for n in self.w.names(f"{ROOT}/seen")}


ODD = ("Grüße an Ä (1).txt", "a b/c  d.txt", "#x & y's [1].txt", "n" * 120 + ".txt", "deep/er/still/x", "Zero")


def near(w):
    return {n: open(f"{w.local}/{n}", "rb").read() for n in w.names(w.local)}


def same(w, far, text):
    here, there = near(w), far.all()
    wrong = sorted(n[:20] for n in {*here, *there} if here.get(n) != there.get(n))
    w.expect(not wrong and here, f"{text}: both sides are the same ({len(here)} files{', not ' + ', '.join(wrong) if wrong else ''})")
    return here


def store_seed(w, kind):
    far = Far(w, kind)
    for i in range(1, 11):
        far.put(f"f{i:02}", f"f{i:02} first", i)
    for i, n in enumerate(ODD):
        w.put(w.local, n, n[:20], i) if i % 2 else far.put(n, n[:20], i)
    open(f"{w.local}/empty", "w").close()
    w.sync()
    same(w, far, "first sync")
    return far


def store_everyday(w, kind):
    far = store_seed(w, kind)
    a = w.put(w.local, "f01", "f01 longer now, here", 100); b = far.put("f02", "f02 longer now, there", 100)
    w.put(w.local, ODD[0], "Grüße, longer now, changed here", 100); far.put(ODD[1], "changed there, longer", 100)
    os.remove(f"{w.local}/f03"); far.rm("f04"); os.rename(f"{w.local}/f05", f"{w.local}/f05 mit Ü")
    w.put(w.local, "new/here", "new here", 100); far.put("new/there", "new there", 100)
    w.sync()
    here = same(w, far, "changes on both sides")
    w.expect(here["f01"] == a and here["f02"] == b and not {"f03", "f04", "f05"} & {*here} and "f05 mit Ü" in here, "each change is carried over")
    w.put(w.local, "f06", "f06 First", 200); w.sync()       # the same size as before
    if far.all()["f06"] != b"f06 First\n":
        print("note: a change that leaves the size as it was is not seen")
        w.expect(not far.dates, "a change of the same size is seen where there are dates")
    w.sync(); w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "and goes on")


def store_conflict(w, kind):
    far = store_seed(w, kind)
    w.want("f01 here", w.put(w.local, "f01", "f01 changed here", 200)); w.want("f01 there", far.put("f01", "f01 changed there!", 100))
    w.sync(); same(w, far, "after the conflict"); w.sync()
    w.expect(w.state()["sync"] == "COMPLETED", "goes on")


def store_deletions(w, kind):
    far = store_seed(w, kind); w.cfg["rclone_options"]["max_delete"] = 20
    gone = [f"f{i:02}" for i in range(1, 9)]
    for n in gone:
        os.remove(f"{w.local}/{n}")
    w.daemon(); w.ask()
    w.expect({*gone} <= {*far.all()}, "nothing is deleted unasked")
    w.expect(w.status()["sync_jobs"]["job"]["error"]["kind"] == "deletions", "it says so")
    p = tray(w, "request_preview('job')")
    w.expect(p.get("there_count", 0) + p.get("here_count", 0) == 8, f"names them {p.get('problem')}")
    tray(w, f"request_run('job', approved='{p.get('approved') or p.get('id')}')"); w.idle()
    here = same(w, far, "after the yes"); w.expect(not {*gone} & {*here}, "they are deleted")
    w.stop()


def store_resync(w, kind, mode=None):
    """The record is lost; what the question says is what the resync does, and no version is lost."""
    far = store_seed(w, kind)
    w.want("f01 here", w.put(w.local, "f01", "f01 newer here", 300)); w.want("f01 there", far.put("f01", "f01 older there!", 200))
    w.want("f02 here", w.put(w.local, "f02", "f02 older here", 200)); w.want("f02 there", far.put("f02", "f02 newer there!", 300))
    os.remove(f"{w.local}/f03"); w.put(w.local, "f04 new", "new here", 200)
    shutil.rmtree(f"{w.env['XDG_CACHE_HOME']}/rclone")
    before = near(w), far.all()
    w.daemon()
    p = tray(w, "request_preview('job', resync=True)")
    plan = p.get("plan") or {"differ": [], "to_local": [], "to_remote": [], "no_date": p.get("plan_problem")}
    w.expect((near(w), far.all()) == before, "looking changes nothing")
    w.expect(bool(plan["no_date"]) != far.dates, f"right about the dates: {plan['no_date']}")
    w.expect({d["name"] for d in plan["differ"]} == {"f01", "f02"}, "names those that differ")
    w.expect(plan["to_local"] == ["f03"] and plan["to_remote"] == ["f04 new"], "names what is copied")
    if mode:
        tray(w, f"request_run('job', resync=True, mode='{mode}')"); w.idle()
    else:
        w.ask(); w.ask()
        if not far.dates:
            w.expect((near(w), far.all()) == before and w.status()["sync_jobs"]["job"]["error"]["kind"] == "choice", "waits for a choice")
            return w.stop()
    here = same(w, far, "after the resync")
    for d in plan["differ"]:
        loses = {"path1": "local", "path2": "remote"}.get(mode, d["loses"])
        w.expect(here[d["name"]] == before[loses == "local"][d["name"]], f"{d['name']}: the version that was named stays")
    w.ask(); w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "goes on"); w.stop()


def store_resync_here(w, kind):
    store_resync(w, kind, "path2")


def store_resync_there(w, kind):
    store_resync(w, kind, "path1")


def store_cut_off(w, kind):
    far = store_seed(w, kind)
    w.want("big.dat", w.put(w.local, "big.dat", "big", 100, 5_000_000)); w.want("f02 there", far.put("f02", "f02 changed there", 100))
    w.slow(); w.daemon(); w.ask(wait=False); time.sleep(6)
    w.expect(w.status().get("currently_syncing"), "it is still copying"); w.stop(); w.slow(False)
    w.daemon(); w.until_idle_and_synced(); same(w, far, "after a run that was cut off"); w.stop()


def store_away(w, kind):
    if "s3" in kind:        # rclone tries a dead S3 server again for many minutes else
        w.cfg["rclone_options"].update(low_level_retries=1, retries=1)
    far = store_seed(w, kind); before = near(w)
    w.put(w.local, "f01", "f01 changed meanwhile", 100); far.away(); t = time.time(); w.sync(); w.sync()
    print(f"note: two runs without the other side took {time.time() - t:.0f} s")
    w.expect({*near(w)} == {*before}, "nothing is deleted here while the other side is away")
    far.back(); w.sync(); w.sync()
    w.expect(same(w, far, "once it is back")["f01"] == b"f01 changed meanwhile\n", "the change is carried over")


def last_back(w):
    """What the newest kept run says about files that came back; prints what the user is shown of it."""
    code = ("import json; from rclone_bisync_manager import runs, tray_runs; r = runs.read(runs.files(runs.folder('job'))[-1]); "
            "print(json.dumps([(r.get('resync') or {}).get('back'), tray_runs.describe(r).split('— What rclone')[0]]))")
    back, page = json.loads(subprocess.run(["/venv/bin/python3", "-c", code], env=w.env, capture_output=True, text=True).stdout)
    print("\n".join("  log page: " + x for x in page.splitlines()))
    said = w.read(f"{ROOT}/notify.log").splitlines()[-1:]
    print("  told:", *said)
    return back, page, " ".join(said)


def back_names(back):
    return {n[0]: (g["side"], n[1], n[2]) for g in (back or {}).get("groups") or () for n in g["names"]}


def came_back(w, kind):
    """Deleted, renamed, changed meanwhile, on either side; then the filters change, and a planned run resyncs."""
    w.serve(kind, "--dir-cache-time", "1s"); w.seed()
    os.remove(f"{w.local}/f01"); os.remove(f"{w.remote}/f02"); os.remove(f"{w.local}/f05"); os.remove(f"{w.remote}/f05")
    os.rename(f"{w.local}/f03", f"{w.local}/f03 renamed"); os.rename(f"{w.remote}/f06", f"{w.remote}/f06 renamed there")
    os.remove(f"{w.local}/f04"); w.want("f04", w.put(w.remote, "f04", "f04 worked on there meanwhile", 100))
    if kind == "sftp": os.rename(f"{w.local}/f07", f"{w.local}/F07")      # without file times such a job waits for a choice
    shutil.rmtree(f"{w.local}/sub")
    w.put(w.local, "new", "new", 100); w.put(w.remote, "new there", "new there", 100); time.sleep(3)
    w.job["rclone_options"] = {"exclude": ["*.other"]}; w.sync()
    back, page, told = last_back(w); names = back_names(back); dates = kind == "sftp"
    w.expect(names == {"f01": ("local", False if dates else None, None), "f02": ("remote", False if dates else None, None),
                       "f03": ("local", False if dates else None, "f03 renamed" if dates else None),
                       "f06": ("remote", False if dates else None, "f06 renamed there" if dates else None),
                       "f04": ("local", True, None), **({"f07": ("local", False, "F07")} if dates else {}),
                       "sub/deep/x01": ("local", False if dates else None, None)}, f"just these came back: {names}")
    w.expect("f01" in told and "f02" in told and "had been missing" in told and "f05" not in told + page, "told, and on the Log page")
    w.sync(); w.sync(); w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"} and w.names(w.local) == w.names(w.remote), "and goes on")
    w.sync("--resync", "job"); os.remove(f"{w.local}/f01"); w.sync("--resync", "job")
    w.expect("f01" in w.names(w.local) and last_back(w)[0] is None, "after a resync that was asked for no names")


def came_back_nobody_knows(w, how):
    """The record is gone, or is another one's."""
    if how != "alias":
        w.serve("sftp", "--dir-cache-time", "1s")
    w.seed(); lists = w.env["XDG_CACHE_HOME"] + "/rclone/bisync"
    os.remove(f"{w.local}/f01")
    if how == "gone": shutil.rmtree(lists)
    if how == "old":
        for n in os.listdir(lists): os.utime(f"{lists}/{n}", (OLD, OLD))
    w.job["rclone_options"] = {"exclude": ["*.other"]}; w.sync()
    back, _, told = last_back(w)
    w.expect("f01" in w.names(w.local) and back["record"] == ("gone" if how == "gone" else "other") and not back["groups"]
             and ("is gone." if how == "gone" else "cannot be matched") in told, "says that nobody can tell")


def came_back_cut_off(w, how):
    """The resync is killed on its way, and done again: with the files it had brought back, or with a drive mounted in between."""
    w.serve("sftp", "--dir-cache-time", "1s"); w.seed()
    for n in ("f01", "f02"): os.remove(f"{w.local}/{n}")
    w.put(w.remote, "big.dat", "big", 100, 6_000_000); w.put(w.remote, "zz.dat", "zz", 100, 6_000_000); time.sleep(3)
    w.job["rclone_options"] = {"exclude": ["*.other"]}; w.slow(); p = w.cli("sync", "job", wait=False)
    note = lambda: any("came-back.json" in fs for _, _, fs in os.walk(w.env["XDG_STATE_HOME"]))
    for _ in range(400):
        if note() and (how == "before" or "f01" in w.names(w.local)): break
        time.sleep(0.05)
    w.expect(note(), "written down before the resync"); time.sleep(0 if how == "before" else 1)
    p.kill(); subprocess.run(["pkill", "-9", "-x", "rclone"]); time.sleep(1); w.slow(False); w.server_dies(); w.serve("sftp", "--dir-cache-time", "1s")
    print("  here after the kill:", w.names(w.local)); was = {"f01", "f02"} & {*w.names(w.local)} or {"f01"}
    if how == "before":
        w.put(w.local, "f01", "f01 first", 1)      # as if a drive had been mounted
    w.sync(); w.sync() if w.state()["resync"] != "COMPLETED" else None
    back, page, told = last_back(w)
    w.expect(was <= {*back["maybe"]} and {*back["maybe"], *back_names(back)} == {"f01", "f02"} and "may have come back" in told + page, f"what was there already is only said to be possible: {back}")
    w.expect(not any(n[2] for g in back["groups"] for n in g["names"]), "a half copied file is no new name")
    w.expect(not note(), "and then no longer noted")


@case
def came_back_odd_names(w):
    """Links, names that rclone's lists quote, one that is no UTF-8, and a renamed folder of many files of one size."""
    w.cfg["rclone_options"]["links"] = None
    odd = ["1 flag \U000e0067", "2 caf\udce9 old"]
    for i, n in enumerate(odd): w.put(w.local, n, f"odd {i}", i)
    for i in range(1500): w.put(w.local, f"dir/{i}", "same size", i / 100)
    w.serve("sftp", "--dir-cache-time", "1s"); w.seed(); os.symlink("f01", f"{w.local}/0 lnk"); w.sync()
    for n in odd + ["0 lnk"]: os.remove(f"{w.local}/{n}")
    os.rename(f"{w.local}/dir", f"{w.local}/dir2"); w.job["rclone_options"] = {"exclude": ["*.other"]}; t = time.time(); w.sync(); t = time.time() - t
    back, _, told = last_back(w); names = back_names(back); here = w.names(w.local); print("  names:", [n for n in names if not n.startswith("dir/")])
    w.expect("0 lnk" in here and "0 lnk.rclonelink" in names and odd[0] in names, "the link and the quoted name are named")
    w.expect(("2 caf\ufffd old" in names) == (odd[1] in here), "and the one that is no UTF-8, if it came back")
    w.expect(back["count"] == 1502 + (odd[1] in here) and names["dir/0"][2] == "dir2/0" and "none of them" not in told, f"all are counted: {back['count']}")
    w.expect(t < 60, f"in {t:.0f} s")


def came_back_env(w, name, value):
    """A variable of rclone's takes the file times out of its lists: a file changed there to the same size is not called unchanged."""
    w.env[name] = value
    w.serve("sftp", "--dir-cache-time", "1s"); w.seed()
    os.remove(f"{w.local}/f01"); w.want("f01", w.put(w.remote, "f01", "f01 other", 100)); time.sleep(3)
    w.job["rclone_options"] = {"exclude": ["*.other"]}; w.sync()
    back, page, told = last_back(w); names = back_names(back)
    changed = names.get("f01", (0, False))[1]
    w.expect([*names] == ["f01"] and (changed is True or changed is None and "cannot be told" in told), f"not called unchanged: {names}")


@case
def came_back_folders(w):
    """A folder with folders below it, one with an odd name, and a file of the job's own folder: told by folder."""
    for i in range(12): w.put(w.local, f"photos/2019/{i:02}.jpg", f"picture {i}", i)
    for i in range(3): w.put(w.local, f"photos/2019/raw/{i}", f"raw {i}", i)
    for i in range(2): w.put(w.local, f"Fotos #1 é/{i}", f"foto {i}", i)
    w.serve("sftp", "--dir-cache-time", "1s"); w.seed()
    shutil.rmtree(f"{w.local}/photos"); shutil.rmtree(f"{w.local}/Fotos #1 é"); os.remove(f"{w.local}/f01"); time.sleep(3)
    w.job["rclone_options"] = {"exclude": ["*.other"]}; w.sync()
    back, page, told = last_back(w)
    folders = [r for g in back["groups"] for r in g["folders"]]
    w.expect(folders == [["", 1, 0], ["Fotos #1 é", 2, 0], ["photos/2019", 15, 0]], f"counted by folder: {folders}")
    w.expect("15 files in photos/2019, 2 files in Fotos #1 é, f01." in told, "told by folder")
    w.expect("15 files in photos/2019:" in page and "    photos/2019/raw/0" in page and os.path.isdir(f"{w.local}/photos/2019"), "and the Log page has the names, the folder is there")


for _how, _set in (("size-only", ("RCLONE_SIZE_ONLY", "true")), ("compare", ("RCLONE_COMPARE", "size"))):
    CASES[f"came-back-env-{_how}"] = lambda w, s=_set: came_back_env(w, *s)
def same_size_and_date(w, when):
    """Other content under the same name, size and date, with `compare` with checksum: rclone's resync stops at it, every time. The job
    says which files and what to do by hand, offers no side, and renaming leads out. With `env`, `compare` is a variable of rclone's."""
    if when == "env":
        w.env["RCLONE_COMPARE"] = "size,modtime,checksum"
        w.job["resync_options"] = {"resync_mode": "path2"}
    else:
        w.cfg["rclone_options"]["compare"] = "size,modtime,checksum"
    names = ("same one", "sub/same two")
    for n in names: w.put(w.remote, n, "content B", 50)
    if when == "first":
        w.put(w.remote, "f01", "f01", 1)
    else:
        w.seed()
    for n in names: w.put(w.local, n, "content A", 50)
    if when == "env":
        w.sync("--resync")
        kept = [w.read(os.path.join(r, f)) for r, _d, fs in os.walk(ROOT) if "backups" in r for f in fs]
        w.expect(all(w.read(f"{w.remote}/{n}").startswith("content A") for n in names) and sum(k.startswith("content B") for k in kept) == 2,
                 f"replaced only with a copy kept: {w.state()} {kept}")
        return
    if when == "resync":
        w.job["rclone_options"] = {"exclude": ["*.other"]}
    w.sync(); w.sync()
    w.daemon(); w.ask(); title, text, actions = card(w); told = w.read(f"{ROOT}/notify.log")
    w.expect("rename" in title and "same one" in text and "size and date" in text and "Rename" in text and "\x1b" not in text + told and actions == ["resync"],
             f"says why and what to do: {title} | {text} | {actions}")
    q = tray(w, "(lambda p: (lambda q: [q.text, q.chosen, [c[0] for c in q.choices]])(__import__('rclone_bisync_manager.tray_text', fromlist=['x']).resync_question('job', p)))(request_preview('job', resync=True))")
    w.expect(q[2] == [] and "Rename" in q[0] and "Both sides are the same" not in q[0], f"no side is offered: {q}")
    w.expect(all(w.read(f"{w.local}/{n}").startswith("content A") and w.read(f"{w.remote}/{n}").startswith("content B") for n in names), "nothing touched")
    for n in names: os.rename(f"{w.local}/{n}", f"{w.local}/{n} here")
    tray(w, "request_run('job', resync=True)"); w.idle()
    w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"} and all(
        w.read(f"{side}/{n}").startswith("content B") and w.read(f"{side}/{n} here").startswith("content A") for n in names for side in (w.local, w.remote)),
             f"renamed and resynced, both versions are on both sides: {w.state()}")
    w.stop()


def filter_variable(w):
    """A variable of rclone's that hides files would let a resync replace one without a copy: no resync starts, and the job names it."""
    w.seed(); w.put(w.remote, "f01", "remote, old", 100); w.put(w.local, "f01", "local, new", 1)
    w.env["RCLONE_MAX_AGE"] = "2d"
    w.sync("--resync"); w.daemon(); title, text, actions = card(w)
    w.expect("RCLONE_MAX_AGE" in text and "rclone_options" in text, f"says which variable and what to do: {title} | {text}")
    w.expect(w.read(f"{w.remote}/f01").startswith("remote, old") and w.read(f"{w.local}/f01").startswith("local, new"), "nothing touched")
    w.stop()


CASES["no-resync-with-a-filter-variable"] = filter_variable
for _how in ("first", "resync", "env"): CASES[f"same-size-and-date-{_how}"] = lambda w, h=_how: same_size_and_date(w, h)
for _how in ("sftp", "webdav"): CASES[f"came-back-{_how}"] = lambda w, h=_how: came_back(w, h)
for _how in ("gone", "old", "alias"): CASES[f"came-back-record-{_how}"] = lambda w, h=_how: came_back_nobody_knows(w, h)
for _how in ("before", "after"): CASES[f"came-back-cut-{_how}"] = lambda w, h=_how: came_back_cut_off(w, h)


for _f in (store_everyday, store_conflict, store_deletions, store_resync, store_resync_here, store_resync_there, store_cut_off, store_away):
    for _kind in ("sftp", "webdav", "s3", "crypt", "crypt-s3", "crypt-webdav"):
        CASES[f"{_f.__name__[6:].replace('_', '-')}-on-{_kind}"] = lambda w, f=_f, k=_kind: f(w, k)


# -- check_access: what is missing is told as it is, and what is away is told as without the check

def marker(w, *sides):
    w.cfg["rclone_options"]["check_access"] = None
    for s in sides or (w.local, w.remote):
        w.put(s, "RCLONE_TEST", "check", 1)


def dlog(w):
    return w.read(f"{w.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs/rclone-bisync-manager.log")


def commands(text):
    assert "In a terminal:\n" in text, text
    return text.split("In a terminal:\n")[1].split("\n")


def paste(w, text):
    """The commands of the card, pasted into a shell."""
    w.config()
    for c in commands(text):
        print("  $", c)
        w.expect(subprocess.run(["bash", "-c", c], env=w.env).returncode == 0, f"runs: {c}")


def marker_missing(w, here, there):
    """The file is missing after a good run: the job stands still, is told where, and nothing puts it back."""
    marker(w); w.seed(); w.daemon(); w.ask()
    gone = ([w.local] if here else []) + ([w.remote] if there else [])
    for s in gone:
        os.remove(f"{s}/RCLONE_TEST")
    w.want("n1", w.put(w.local, "n1", "new", 60)); w.ask(); w.ask(); title, text, actions = card(w); print(title, "|", text)
    w.expect("check file is missing" in title and "find out why" in text and actions == ["run"], "told")
    w.expect((f"touch {w.local}/RCLONE_TEST" in commands(text)) == here
             and ("rclone touch r:data/RCLONE_TEST" in commands(text)) == there, "a command for the side that lacks it, only")
    w.expect("rclone touch r:data/RCLONE_TEST" in dlog(w) or not there, "the log has it too")
    said = w.read(f"{ROOT}/notify.log")
    w.expect("job: the check file is missing" in said and "touch" not in said and "tried again" not in text, "a short notification, no try")
    w.expect(not any(os.path.exists(f"{s}/RCLONE_TEST") for s in gone) and "n1" not in w.names(w.remote), "nothing made, nothing synced")
    paste(w, text); w.ask(); w.expect(card(w)[0].startswith("In sync") and "n1" in w.names(w.remote), "well again with the commands"); w.stop()


for _n, _h, _t in (("here", True, False), ("there", False, True), ("both", True, True)):
    CASES[f"marker-gone-later-{_n}"] = lambda w, h=_h, t=_t: marker_missing(w, h, t)


@case
def marker_new_nasty_paths(w):
    """A new job whose folders have blanks, quotes and umlauts in their names, and are not there yet: the commands
    make both, and nothing was made before."""
    name = """Büro's "Pläne" $HOME `x`"""
    w.job.update(local=name, remote=name); w.local, w.remote = f"{w.base}/{name}", f"{w.remote_root}/{name}"
    w.cfg["rclone_options"]["check_access"] = None
    w.daemon(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("check file is missing" in title and "synced before" not in text, "told")
    w.expect(not os.path.exists(w.local) and not os.path.exists(w.remote), "nothing made")
    paste(w, text); w.put(w.local, "n1", "new", 60); w.ask()
    w.expect(card(w)[0].startswith("In sync") and "n1" in w.names(w.remote), "the first sync is good"); w.stop()


@case
def marker_new_own_config(w):
    """rclone's settings lie where the job's options say: the command carries --config."""
    w.cfg["rclone_options"].update({"check_access": None, "config": f"{ROOT}/my rclone.conf"}); w.put(w.local, "f01", "one", 1)
    with open(f"{ROOT}/my rclone.conf", "w") as f: f.write(w.rclone_conf)
    w.rclone_conf = ""
    w.daemon(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("--config '/t/my rclone.conf'" in text, "named"); paste(w, text); w.ask()
    w.expect(card(w)[0].startswith("In sync") and "f01" in w.names(w.remote), "good"); w.stop()


@case
def marker_folder_of_that_name(w):
    marker(w, w.local); os.makedirs(f"{w.remote}/RCLONE_TEST"); w.put(w.remote, "RCLONE_TEST/x", "x", 1)
    w.daemon(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("check file is missing" in title and "is a folder" in text and "In a terminal" not in text, "said"); w.stop()


@case
def marker_hidden_by_filter(w):
    """The file is there on both sides and a filter leaves it out."""
    marker(w); w.job["rclone_options"] = {"exclude": ["RCLONE_TEST"]}; w.put(w.remote, "f01", "one", 1)
    w.daemon(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("check for the file failed" in title and "leaves it out" in text, "said in words"); w.stop()


@case
def marker_second_in_subfolder(w):
    marker(w); w.seed(); w.daemon(); w.ask(); w.put(w.local, "sub/RCLONE_TEST", "check", 60); w.ask(); w.ask()
    title, text, _ = card(w); print(title, "|", text)
    w.expect("check for the file failed" in title and "sub/RCLONE_TEST" in text, "named")
    os.remove(f"{w.local}/sub/RCLONE_TEST"); w.ask(); w.expect(card(w)[0].startswith("In sync"), "well again"); w.stop()


@case
def marker_resync_question(w):
    """The check file is missing and there are files on both sides: the question before a resync names them."""
    w.cfg["rclone_options"]["check_access"] = None
    w.put(w.local, "only-here", "1", 1); w.put(w.remote, "only-there", "2", 1); w.daemon()
    p = tray(w, "request_preview('job', resync=True)")
    w.expect("only-here" in json.dumps(p.get("plan")) and "only-there" in json.dumps(p.get("plan")), f"named: {p.get('plan_problem')}")
    w.stop()


def marker_away(w, kind, how):
    """The server is away, or refuses the login, with check_access: told and tried again as without it."""
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1, "contimeout": "3s", "timeout": "5s"})
    marker(w); serve = lambda: w.serve(kind, "--dir-cache-time", "1s")
    serve(); good = w.rclone_conf
    if how == "good-run-before":
        w.seed()
    else:
        w.put(w.local, "f01", "one", 1)
    w.daemon()
    if how == "good-run-before":
        w.ask()
    w.server_dies()
    if how == "resync-asked":
        tray(w, "request_run('job', resync=True, mode='newer')"); w.idle()
    else:
        w.ask()
    title, text, _ = card(w); print(title, "|", text)
    w.expect("cannot be reached" in (title + text) and "tried again at" in text and "check file" not in title + text, "told as away, with a next try")
    w.expect("check file" not in w.read(f"{ROOT}/notify.log"), "no word of the check file")
    serve(); w.ask(); w.expect(card(w)[0].startswith("In sync"), "well again by itself"); w.stop()


for _kind in ("sftp", "webdav"):
    for _how in ("good-run-before", "first-run"):
        CASES[f"marker-remote-away-{_how}-{_kind}"] = lambda w, k=_kind, h=_how: marker_away(w, k, h)
CASES["marker-remote-away-resync-asked"] = lambda w: marker_away(w, "sftp", "resync-asked")


@case
def marker_login_refused(w):
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1}); marker(w)
    w.serve("webdav"); w.seed(); w.daemon(); w.ask(); w.rclone_conf = w.rclone_conf.replace("user = u", "user = nobody"); w.config(); w.ask()
    title, text, _ = card(w); print(title, "|", text); w.expect("login is refused" in title, "as without the check"); w.stop()


def marker_drive_away(w, side, how):
    """A side of a job that had files is empty or gone: told as that, not as a missing check file, and nothing is written."""
    marker(w); w.seed(); w.daemon(); w.ask()
    path, other = (w.local, w.remote) if side == "here" else (w.remote, w.local)
    os.rename(path, w.away)
    if how == "empty":
        os.mkdir(path)
    w.want("fresh01", w.put(other, "fresh01", "new file", 100)); w.ask(); w.ask(); title, text, actions = card(w); print(title, "|", text)
    w.expect("is empty or away" in title, "told as away")
    w.expect(not w.names(path) if os.path.exists(path) else True, "nothing written there")
    if os.path.exists(path):
        os.rmdir(path)
    os.rename(w.away, path); w.ask(); w.expect(card(w)[0].startswith("In sync") and "fresh01" in w.names(path), "goes on once it is back"); w.stop()


def marker_away_folder_gone(w, how):
    """The folder here is not there (its drive is away) and the server is away: a new job, or one that lost its state.
    Nothing is made here."""
    w.cfg["rclone_options"].update({"retries": 1, "low_level_retries": 1}); marker(w); w.serve("sftp")
    if how == "state-lost":
        w.seed(); shutil.rmtree(w.env["XDG_CACHE_HOME"]); shutil.rmtree(w.env["XDG_STATE_HOME"], ignore_errors=True)
    os.rename(w.local, w.away); w.server_dies(); w.sync(); w.daemon(); title, text, _ = card(w); print(title, "|", text)
    w.expect(not os.path.exists(w.local), "no folder is made"); w.expect("cannot be reached" in title, "told as away"); w.stop()


for _how in ("new", "state-lost"):
    CASES[f"marker-away-and-folder-gone-{_how}"] = lambda w, h=_how: marker_away_folder_gone(w, h)


@case
def marker_emptied_not_resilient(w):
    """`resilient: false`, the folder empty for a while: rclone is not run, so it asks for no resync, and what was
    deleted on the other side meanwhile stays deleted."""
    w.cfg["bisync_options"]["resilient"] = False; marker(w); w.seed(); w.daemon(); w.ask()
    os.rename(w.local, w.away); os.mkdir(w.local); os.remove(f"{w.remote}/f02"); w.ask(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("is empty or away" in title, "told as away"); os.rmdir(w.local); os.rename(w.away, w.local); w.ask(); w.ask()
    w.expect("f02" not in w.names(w.local) + w.names(w.remote), "the deletion holds"); w.stop()


def marker_wanted(w, how):
    """The check is asked for in another place than rclone_options: a first run goes only with the file."""
    if how == "off-for-resync":
        w.cfg["rclone_options"]["check_access"] = None; w.cfg["resync_options"]["check_access"] = False
    elif how == "variable":
        w.env["RCLONE_CHECK_ACCESS"] = "true"
    else:
        w.cfg["rclone_options"]["check_access"] = None; w.env["RCLONE_CHECK_FILENAME"] = "OTHER"
    name = "OTHER" if how == "variable-name" else "RCLONE_TEST"
    w.put(w.local, "a", "a", 1); w.put(w.remote, "b", "b", 1); w.daemon(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("check file is missing" in title and f"no file {name}" in text and "a" not in w.names(w.remote), "stopped, the name rclone goes by")
    paste(w, text); w.ask(); w.expect(card(w)[0].startswith("In sync") and "a" in w.names(w.remote), "good with the commands"); w.stop()


for _how in ("off-for-resync", "variable", "variable-name"):
    CASES[f"marker-wanted-{_how}"] = lambda w, h=_how: marker_wanted(w, h)


def marker_silent_server(w, stop):
    """A server that takes the connection and says nothing: the look before the run can be stopped."""
    import socket, threading
    marker(w); w.serve("sftp"); w.seed(); w.daemon(); w.ask(); w.server_dies(); time.sleep(1)
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1", 2022)); s.listen(50); kept = []
    threading.Thread(target=lambda: [kept.append(s.accept()) for _ in range(100)], daemon=True).start()
    w.ask(wait=False); time.sleep(5); looking = lambda: [c for _, c in w.procs("rclone") if "lsf" in c]
    w.expect(looking(), "the look is under way")
    if stop == "run":
        tray(w, "__import__('rclone_bisync_manager.daemon_client', fromlist=['x']).request_stop_run('job')")
    else:
        subprocess.run(["rclone-bisync-manager", "daemon", "stop"], env=w.env, capture_output=True)
    for _ in range(40):
        if not looking():
            break
        time.sleep(1)
    w.expect(not looking(), "no rclone is left")
    if stop == "run":
        w.idle(); title, text, _ = card(w); print(title, "|", text); w.expect("Stopped by you" in title, "said"); w.stop()


for _how in ("run", "daemon"):
    CASES[f"marker-silent-server-stop-{_how}"] = lambda w, h=_how: marker_silent_server(w, h)


def under_run_media(w):
    """The job's folder lies on a stick that a desktop mounted: /run is a mount of its own, as on most systems."""
    base = "/run/media/me"
    w.base = w.cfg["local_base_path"] = base
    w.local = f"{base}/STICK/photos"; w.job["local"] = "STICK/photos"
    os.makedirs(w.local)


@case
def drive_run_media_marker(w):
    """State lost and the stick taken out: no command makes a folder or the file on the system disk."""
    under_run_media(w); marker(w); w.seed()
    shutil.rmtree(w.env["XDG_CACHE_HOME"]); shutil.rmtree(w.env["XDG_STATE_HOME"], ignore_errors=True)
    shutil.move(f"{w.base}/STICK", f"{ROOT}/stick"); w.daemon(); w.ask(); title, text, _ = card(w); print(title, "|", text)
    w.expect("No drive is mounted at /run/media/me/STICK" in text and "mkdir" not in text and "touch" not in text, "no command for here"); w.stop()


@case
def drive_run_media_resync(w):
    """The stick is taken out and a resync is asked for: refused, in the window and by hand, and nothing is written."""
    under_run_media(w); w.seed(); w.daemon(); w.ask(); shutil.move(f"{w.base}/STICK", f"{ROOT}/stick")
    said = tray(w, "request_run('job', resync=True)"); w.idle()
    w.expect(said["status"] != "success" and "No drive is mounted" in said.get("message", ""), "refused")
    w.stop(); w.sync("--resync")
    w.expect(not os.path.exists(w.local), "nothing is written on the system disk")


def drive_stick_out_something_left(w, what):
    """The stick is out and something lies in its place on the system disk: a resync that is asked for writes nothing
    there, and what is newer on the remote stays."""
    under_run_media(w); w.seed(); w.daemon(); w.ask(); shutil.move(f"{w.base}/STICK", f"{ROOT}/stick"); os.makedirs(w.local)
    if what == "files":
        w.put(w.local, "f05", "f05 first", 5); w.put(w.local, "note", "written while the stick was out", 60)
    w.want("f05 newer on the remote", w.put(w.remote, "f05", "f05 NEWER", 300)); before = w.names(w.local)
    said = tray(w, "request_run('job', resync=True)"); w.idle()
    w.expect(said["status"] != "success" and "No drive is mounted" in said.get("message", ""), "refused")
    w.stop(); w.sync("--resync")
    w.expect(w.names(w.local) == before, "nothing is written here")
    w.expect("NEWER" in w.read(f"{w.remote}/f05"), "the newer file on the remote stays")


for _what in ("folder", "files"):
    CASES[f"drive-stick-out-{_what}-left"] = lambda w, x=_what: drive_stick_out_something_left(w, x)


def drive_mounted_higher(w, base):
    """A drive that is mounted where a desktop mounts none (a card at /run/media/NAME, a disk at /media): its folder,
    emptied on purpose, can be filled again."""
    w.base = w.cfg["local_base_path"] = base; w.local = f"{base}/job"
    w.expect(os.path.ismount(base), "the drive is mounted"); os.makedirs(w.local); w.seed(); w.daemon(); w.ask()
    shutil.rmtree(w.local); os.makedirs(w.local); w.ask()
    p = tray(w, "request_preview('job', resync=True)")
    w.expect(not p.get("missing_drive"), "no drive is missed")
    w.expect(tray(w, f"request_run('job', resync=True, looked={p.get('look')!r})")["status"] == "success", "taken"); w.idle()
    w.expect(len(w.names(w.local)) == 11, "filled"); w.stop()


CASES["drive-mounted-card-fill"] = lambda w: drive_mounted_higher(w, "/run/media/card")
CASES["drive-mounted-media-fill"] = lambda w: drive_mounted_higher(w, "/media")


for _side in ("here", "there"):
    for _how in ("empty", "gone"):
        CASES[f"marker-drive-away-{_side}-{_how}"] = lambda w, s=_side, h=_how: marker_drive_away(w, s, h)


if __name__ == "__main__":
    if sys.argv[1] == "--list":
        print(*CASES)
        sys.exit()
    world = World(sys.argv[2])
    try:
        CASES[sys.argv[1]](world)
    except Exception as e:
        import traceback
        traceback.print_exc()
        world.failed.append(f"THE TRIAL ITSELF BROKE: {type(e).__name__} {e}")
    world.verdict(sys.argv[1])
