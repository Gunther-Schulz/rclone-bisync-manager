"""Cases of a second reader, among them the update over 0.4.0b5. They need that version in /oldvenv and two
builds of cpulimit in /opt (Dockerfile.old). Inside the container only: python3 reader_cases.py CASE SETTING"""
import glob, json, os, shutil, signal, subprocess, sys, time
sys.path.insert(0, "/")
import trials as T
from trials import World
T.CASES.clear()
case = T.case
NEW = os.environ["PATH"]
OLDP = "/oldvenv/bin:/usr/local/bin:/usr/bin:/bin"

def old(w): os.makedirs(f"{w.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs", exist_ok=True); w.env["PATH"] = OLDP; print("== program: 0.4.0b5")
def new(w): w.env["PATH"] = NEW; print("== program: HEAD")
def notes(w, label=""):
    t = w.read("/t/notify.log"); print(f"  [notify{' '+label if label else ''}] {t.count(chr(10))} lines"); print("    " + t.replace("\n", "\n    ")); return t
def errs(w):
    print("  sync_errors:", w.read(f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_errors.json"))
def rawstate(w): print("  sync_state.json:", w.read(f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_state.json"))
def run(w, how, *a):
    if how == "daemon": w.ask()
    else: w.sync(*a)
def listings(w):
    # rclone's shared folder, and one per pair of folders (tried in 28a4885, given up)
    c = w.env['XDG_CACHE_HOME']; return [p for d in ("rclone/bisync", "rclone/bisync/rclone-bisync-manager/*") for p in glob.glob(f"{c}/{d}/*") if os.path.isfile(p)]
def dlog(w):
    p = f"{w.env['XDG_STATE_HOME']}/rclone-bisync-manager/logs/rclone-bisync-manager.log"; return w.read(p)

# ---------- question 1: update over 0.4.0b5
def upgrade(kind, how, sub=False, around=False):
    def f(w):
        old(w)
        if around: w.cfg["rclone_options"]["no_update_dir_modtime"] = None
        if kind == "empty":
            w.sync(); w.sync()
        elif kind == "firstfailed":
            for i in range(5): w.put(w.remote, f"f{i:02}", f"f{i}", i)
            w.serve("sftp"); w.server_dies(); w.cfg["rclone_options"].update(low_level_retries=1, retries=1)
            w.sync(); w.serve("sftp")
        else:
            w.seed(); w.put(w.local, "f02", "f02 second", 20)
            if sub: w.put(w.local, "deep/er/x01", "x01", 20)
            w.sync()
        if kind in ("owed", "owedaway"):
            for p in listings(w): os.remove(p)
            w.sync()      # the real old version records the owed resync
        rawstate(w)
        if kind == "away" or kind == "owedaway":
            os.rename(w.local, w.away); os.mkdir(w.local)
        if kind == "remoteaway":
            os.rename(w.remote, w.away); os.mkdir(w.remote)
        new(w); n0 = w.read("/t/notify.log")
        if how == "daemon": w.daemon()
        if kind in ("ordinary", "owed"):
            w.both_changed(); os.remove(f"{w.local}/f03")
            run(w, how); run(w, how)
            w.expect(w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "syncs")
            if kind == "ordinary": w.expect("Resync" not in w.read("/t/notify.log")[len(n0):], "no resync by the update"); w.expect("f03" not in w.names(w.remote), "deletion carried over")
        elif kind in ("away", "owedaway", "remoteaway"):
            side, other = (w.remote, w.local) if kind == "remoteaway" else (w.local, w.remote)
            run(w, how); run(w, how)
            w.want("f01 changed meanwhile", w.put(other, "f01", "f01 changed meanwhile", 100))
            w.want("fresh01 made meanwhile", w.put(other, "fresh01", "new", 100)); run(w, how)
            w.expect(not w.names(side), "nothing filled in"); os.rmdir(side); os.rename(w.away, side); print("  (back)")
            run(w, how); run(w, how)
            w.expect("fresh01" in w.names(side) and w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "goes on by itself")
        elif kind == "empty":
            w.want("f01", w.put(w.remote, "f01", "first file ever", 5))
            for _ in range(3): run(w, how)
            w.expect("f01" in w.names(w.local), "the first file of an always empty job arrives")
        elif kind == "firstfailed":
            run(w, how); run(w, how); w.expect(len(w.names(w.local)) == 5, "first sync is made up for")
        rawstate(w); notes(w)
        if how == "daemon": w.stop()
    return f
for k in ("ordinary", "owed", "away", "owedaway", "remoteaway", "empty", "firstfailed"):
    for h in ("sync", "daemon"):
        T.CASES[f"up-{k}-{h}"] = upgrade(k, h)

for k in ("ordinary", "owed", "away", "owedaway", "remoteaway"):
    for h in ("sync", "daemon"):
        T.CASES[f"up-sub-{k}-{h}"] = upgrade(k, h, True); T.CASES[f"up-around-{k}-{h}"] = upgrade(k, h, True, True)

def subfolder(where, prog):
    def f(w):
        """both sides hold the same files, one of them in a subfolder; first sync"""
        if prog == "old": old(w)
        for s in (w.local, w.remote): w.put(s, "f01", "f01", 1); w.put(s, "sub/x01", "x01", 1)
        if where != "folder": w.serve(where)
        w.sync(); w.sync(); notes(w)
        w.expect(w.state()["resync"] == "COMPLETED", "the first sync of two equal sides runs")
        w.put(w.local, "f02", "f02", 5); w.sync(); w.expect("f02" in w.names(w.remote), "the job syncs")
    return f
for a in ("folder", "sftp", "webdav"):
    for b in ("old", "new"): T.CASES[f"subfolder-{a}-{b}"] = subfolder(a, b)
@case
def subfolder_manual(w):
    """an ordinary job with a subfolder, in use with HEAD only; then a filter is changed; daemon"""
    w.put(w.remote, "sub/x01", "x01", 1); w.seed(); w.daemon()
    w.job["rclone_options"] = {"exclude": ["*.bak"]}; w.config()
    print("  reload:", subprocess.run(["rclone-bisync-manager", "daemon", "reload"], env=w.env, capture_output=True, text=True).stdout[:120])
    w.put(w.local, "f11", "f11 new", 50)
    for _ in range(4): w.ask()
    notes(w); w.expect("f11" in w.names(w.remote), "the job goes on after a filter change"); w.stop()

# ---------- options
@case
def filters_file_option(w):
    open("/t/filters", "w").write("- *.bak\n")
    w.cfg["rclone_options"]["filters_file"] = "/t/filters"
    old(w); w.seed(); w.sync("--resync", "job"); print("  old: resync works |", w.state())
    new(w); w.both_changed(); w.sync("--resync", "job"); w.sync(); notes(w)
    w.expect(w.state()["resync"] == "COMPLETED", "the resync runs with filters_file among the options")

def cpulimit(which):
    def f(w):
        shutil.copy(f"/opt/cpulimit-{which}", "/usr/local/bin/cpulimit"); w.cfg["max_cpu_usage_percent"] = 50
        for i in range(5): w.put(w.remote, f"f{i:02}", f"f{i}", i)
        old(w); w.sync(); print("  old: local", w.names(w.local))
        for i in range(5): w.put(w.remote, f"g{i:02}", f"g{i}", i)
        new(w); w.sync(); w.expect("g00" in w.names(w.local), "ordinary run works")
        w.both_changed("f01"); w.sync("--resync", "job"); w.sync(); notes(w); errs(w)
        w.expect(w.state()["resync"] == "COMPLETED" and w.read(f"{w.remote}/f01") == w.read(f"{w.local}/f01"), "the resync runs with a CPU limit")
        # a failure must be seen as one
        for i in range(5): os.remove(f"{w.local}/f{i:02}")
        for i in range(1,5): os.remove(f"{w.local}/g{i:02}")
        p = w.sync(); w.expect(p.returncode == 1, "max_delete abort is reported as a failure"); print("  remote:", w.names(w.remote)); notes(w)
    return f
T.CASES["cpulimit-fedora"] = cpulimit("fedora"); T.CASES["cpulimit-debian"] = cpulimit("debian")

@case
def force_options(w):
    """they do nothing, on purpose, and the config says so"""
    w.seed(); before = len(w.names(w.remote))
    w.job["force_operation"] = True
    for i in range(1, 8): os.remove(f"{w.local}/f{i:02}")
    w.sync(); w.expect(len(w.names(w.remote)) == before, "sync: the deletion guard holds"); w.expect("`force_operation` in the config does nothing" in w.printed, "said")
    w.daemon(); w.ask(); w.expect(len(w.names(w.remote)) == before, "daemon: the deletion guard holds"); w.stop()
    del w.job["force_operation"]; w.job["force_resync"] = True
    n = notes(w).count("job: both sides are the same again"); w.sync(); w.daemon(); w.ask(); w.stop()
    w.expect(w.read("/t/notify.log").count("job: both sides are the same again") == n, "no resync"); w.expect("`force_resync` in the config does nothing" in w.printed, "said")

@case
def advice_resync(w):
    """the program's own advice: `sync JOB --resync`"""
    w.seed(); n = w.read("/t/notify.log").count("both sides are the same again"); p = w.sync("--resync")
    w.expect(w.read("/t/notify.log").count("both sides are the same again") > n or p.returncode, "`sync job --resync` resyncs or refuses")

# ---------- stands still unnoticed
@case
def check_access_silent(w):
    w.cfg["rclone_options"]["check_access"] = None
    for s in (w.local, w.remote): w.put(s, "RCLONE_TEST", "", 1)
    w.seed(); w.daemon(); n = w.read("/t/notify.log")
    os.rename(w.local, w.away); os.mkdir(w.local)
    for _ in range(4): w.ask()
    s = w.status(); print("  status:", json.dumps(s["sync_jobs"]), s["sync_errors"])
    w.expect(w.read("/t/notify.log") != n, "told that the job stands still")
    w.expect(s["sync_jobs"]["job"]["sync_status"] != "COMPLETED" or s["sync_errors"], "the status shows it")
    print("  log errors:", dlog(w).count("Access check failed")); w.stop(); shutil.rmtree(w.local); os.rename(w.away, w.local)

@case
def rclone_gone(w):
    w.seed(); w.daemon(); n = w.read("/t/notify.log")
    p = shutil.which("rclone"); shutil.move(p, "/t/rclone-away")
    for _ in range(4): w.ask()
    s = w.status(); print("  status:", json.dumps(s["sync_jobs"]), s["sync_errors"])
    w.expect(w.read("/t/notify.log") != n, "told that the job stands still")
    w.expect(s["sync_jobs"]["job"]["sync_status"] != "COMPLETED" or s["sync_errors"], "the status shows it")
    w.stop(); shutil.copy("/t/rclone-away", p)

@case
def base_missing(w):
    w.seed(); n = w.read("/t/notify.log"); os.rename(w.base, "/t/baseaway")
    w.config()
    r = subprocess.call(["rclone-bisync-manager", "daemon", "start"], env=w.env, stdout=open("/t/daemon.out", "w"), stderr=subprocess.STDOUT)
    time.sleep(4); print("  daemon start exit", r, "| daemons:", len(w.daemons()), "| status:", w.status())
    w.expect(r != 0 or w.daemons(), "`daemon start` fails visibly or the daemon lives")
    for _ in range(3): w.ask()
    t = w.read("/t/notify.log")[len(n):]; print("  told:", t)
    w.expect(t.count("\n") == 1 and "not mounted" in t, "told once that nothing syncs")
    w.expect(not os.path.exists(w.base), "no folder made in place of the drive")
    os.rename("/t/baseaway", w.base); w.put(w.remote, "later", "later", 300); w.ask()
    w.expect("later" in w.names(w.local), "goes on once the drive is back"); w.stop()

@case
def base_missing_reload(w):
    w.seed(); w.daemon(); n = w.read("/t/notify.log"); os.rename(w.base, "/t/baseaway")
    r = subprocess.run(["rclone-bisync-manager", "daemon", "reload"], env=w.env, capture_output=True, text=True); print("  reload:", r.returncode, r.stdout[:300])
    os.rename("/t/baseaway", w.base); w.put(w.remote, "later", "later", 300)
    for _ in range(3): w.ask(wait=False); time.sleep(5)
    s = w.status(); print("  limbo:", s["in_limbo"], "queued:", s["queued_paths"], "exit of add-sync:", subprocess.call(["rclone-bisync-manager", "add-sync", "job"], env=w.env))
    w.expect("later" in w.names(w.local), "goes on once the drive is back")
    subprocess.run(["rclone-bisync-manager", "daemon", "stop"], env=w.env, capture_output=True)

@case
def state_disk_full(w):
    w.env["XDG_CACHE_HOME"] = "/small/cache"; w.job["schedule"] = "* * * * *"
    w.seed(); w.daemon(); n = w.read("/t/notify.log")
    fd = os.open("/small/filler", os.O_CREAT | os.O_WRONLY)
    try:
        while True: os.write(fd, b"\0" * 4096)
    except OSError: os.close(fd)
    print("  (disk of the state is full)"); time.sleep(75)
    print("  daemons:", len(w.daemons())); os.remove("/small/filler"); time.sleep(70)
    print("  daemons a minute after there is room again:", len(w.daemons()))
    w.expect(w.daemons(), "the daemon survives a full disk"); w.expect(w.read("/t/notify.log") != n, "told")
    print("  crash log:", "".join(w.read(f"/t/run/{x}") for x in os.listdir("/t/run") if "crash" in x)[-900:])

@case
def add_sync_dropped(w):
    w.seed(); w.slow(); w.daemon(); w.put(w.local, "big.dat", "big", 50, 3_000_000)
    w.ask(wait=False); w.wait_transfer(); n = w.read("/t/notify.log").count("both sides are the same again")
    code = "from rclone_bisync_manager.daemon_client import request_add_sync as r; print(r('job', resync=True))"
    out = subprocess.run(["/venv/bin/python3", "-c", code], env=w.env, capture_output=True, text=True); print("  ask for a resync while the job runs:", out.stdout.strip(), out.stderr[-300:])
    w.idle(); time.sleep(5); w.idle()
    w.expect(w.read("/t/notify.log").count("both sides are the same again") > n or out.stdout.strip() != "OK", "a resync that was answered OK is done"); w.stop()

@case
def offline_repeats(w):
    w.serve("sftp"); w.seed(); w.cfg["rclone_options"].update(low_level_retries=1, retries=1)
    w.daemon(); n = w.read("/t/notify.log").count("\n"); w.server_dies()
    for _ in range(4): w.ask()
    t = notes(w); w.expect(t.count("\n") - n <= 1, f"the same trouble is told once (told {t.count(chr(10)) - n} times in 4 runs)"); w.stop()

# ---------- not for a good reason
@case
def excluded_only(w):
    w.cfg["rclone_options"]["exclude"] = ["*.tmp", "*.log", ".directory"]
    w.put(w.local, ".directory", "view settings of the file manager", 1)
    w.sync(); w.sync(); w.want("f01", w.put(w.remote, "f01", "f01", 5))
    for _ in range(3): w.sync()
    notes(w); rawstate(w); w.expect("f01" in w.names(w.local), "the first file arrives")

@case
def newline_name(w):
    w.put(w.remote, "odd\nname", "x", 1); old(w); w.seed(); w.sync("--resync", "job"); print("  old resync |", w.state())
    new(w); w.sync(); w.sync("--resync", "job"); w.sync(); w.sync(); notes(w)
    w.expect(w.state()["resync"] == "COMPLETED", "one odd name does not stop the job")

@case
def bad_bytes_name(w):
    for s, t in ((w.remote, "remote edit"), (w.local, "local version")):
        with open(os.fsencode(s) + b"/caf\xe9", "wb") as f: f.write(t.encode())
        os.utime(os.fsencode(s) + b"/caf\xe9", (T.OLD + (100 if s == w.remote else 200) * 3600,) * 2)
    w.want("caf remote", b"remote edit"); w.want("caf local", b"local version")
    w.sync(); w.sync(); notes(w); w.expect(w.state()["resync"] == "COMPLETED", "runs"); os.rename(os.fsencode(w.local) + b"/caf\xe9", os.fsencode(w.local) + b"/x1"); 
    if os.path.exists(os.fsencode(w.remote) + b"/caf\xe9"): os.rename(os.fsencode(w.remote) + b"/caf\xe9", os.fsencode(w.remote) + b"/x1")

# ---------- losing / not telling
@case
def two_jobs_one_folder(w):
    os.makedirs("/t/remote/second")
    w.cfg["sync_jobs"]["two"] = {**w.job, "remote": "second"}
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02}", i)
    w.cli("sync"); w.cli("sync"); n = w.read("/t/notify.log")
    for i in range(1, 5): os.remove(f"{w.local}/f{i:02}")
    w.cli("sync"); print("  remotes:", len(w.names(w.remote)), len(w.names("/t/remote/second")))
    w.expect(w.setting == "example" or len(w.names("/t/remote/second")) == 6, "a second job on the same folder starts by itself")
    w.expect("files deleted" in w.read("/t/notify.log")[len(n):], "4 of 10 deleted on both remotes, told")

@case
def killed_resync_local(w):
    w.seed(); w.both_changed(older="local"); w.slow()
    w.put(w.remote, "big.dat", "big", 50, 6_000_000)
    p = w.cli("sync", "job", "--resync", "job", wait=False); w.wait_transfer()
    print("  f01 local now:", w.read(f"{w.local}/f01").strip())
    for pid, _ in w.procs("rclone-bisync-manager"): os.kill(pid, signal.SIGKILL)
    w.power_cut(); w.slow(False)
    for p in listings(w):
        if p.endswith(".lck"): os.remove(p)
    w.sync(); w.sync(); notes(w)
    w.expect("f01" in w.read("/t/notify.log") + w.printed, "told that the local f01 was replaced")

@case
def ignore_marker_one_side(w):
    w.cfg["rclone_options"]["exclude_if_present"] = ".nosync"
    w.put(w.remote, "d/x01", "x01 first", 1); w.seed()
    w.want("x01 changed on the remote", w.put(w.remote, "d/x01", "x01 remote edit", 100)); w.want("x01 changed locally", w.put(w.local, "d/x01", "x01 local edit!", 200))
    w.put(w.remote, "d/.nosync", "", 100)
    w.sync("--resync", "job"); notes(w)

@case
def filters_file_vanishes(w):
    open("/t/filters", "w").write("- private/**\n"); w.cfg["exclusion_rules_file"] = "/t/filters"
    w.seed(); w.put(w.local, "private/secret", "secret", 1); w.sync(); w.expect("private/secret" not in w.names(w.remote), "excluded at first")
    n = w.read("/t/notify.log"); os.remove("/t/filters"); p = w.sync(); print("  exit", p.returncode); w.sync("--resync", "job")
    w.expect("private/secret" not in w.names(w.remote), "excluded files are not uploaded because the filters file is gone")
    w.daemon()
    for _ in range(3): w.ask()
    t = notes(w)[len(n):]; w.expect(p.returncode and "exclusion_rules_file" in t, "told")
    w.expect(w.status()["sync_jobs"]["job"]["sync_status"] == "FAILED", "the status shows it")
    w.put(w.local, "later", "later", 300); n = w.read("/t/notify.log"); open("/t/filters", "w").write("- private/**\n"); w.ask()
    w.expect("later" in w.names(w.remote) and "private/secret" not in w.names(w.remote), "goes on once the file is back")
    w.expect("Resync" not in w.read("/t/notify.log")[len(n):], "the same file again needs no resync")
    os.remove("/t/filters"); w.ask(); open("/t/filters", "w").write("- private/**\n- later2\n"); w.put(w.local, "later2", "x", 300); w.ask()
    w.expect("later2" not in w.names(w.remote) and w.state() == {"sync": "COMPLETED", "resync": "COMPLETED"}, "a changed file is used"); w.stop()

@case
def download_hash_same_time(w):
    """two versions of the same size and time, told apart only by reading them"""
    w.cfg["rclone_options"].update(compare="size,modtime,checksum", download_hash=None); w.seed()
    w.want("f01 on the remote", w.put(w.remote, "f01", "R version", 100)); w.want("f01 locally", w.put(w.local, "f01", "L version", 100))
    w.sync("--resync", "job")

@case
def webdav_window(w):
    """with the options the README names for a server that keeps no times"""
    w.cfg["rclone_options"].update(modify_window="1s", compare="size,modtime,checksum", download_hash=None)
    for s in (w.local, w.remote): w.put(s, "f01", "f01", 1); w.put(s, "sub/x01", "x01", 1)
    w.serve("webdav"); w.sync(); w.sync(); w.put(w.local, "f02", "f02", 5); w.sync()
    w.both_changed("f01"); w.want("x01 of the same size", w.put(w.remote, "sub/x01", "X02", 90))
    w.server_dies(); time.sleep(1); w.serve("webdav")      # a running one shows its old listing for a while
    w.sync(); w.expect(w.read(f"{w.local}/sub/x01").strip() == w.read(f"{w.remote}/sub/x01").strip() == "X02", "a change of the same size arrives")
    w.expect("f02" in w.names(w.remote) and w.state()["sync"] == "COMPLETED", "the job syncs with modify_window")
    w.want("f02 on the remote, same size", w.put(w.remote, "f02", "R02", 100)); w.want("f02 locally", w.put(w.local, "f02", "L02", 200))
    w.server_dies(); time.sleep(1); w.serve("webdav"); w.sync("--resync", "job")

@case
def missed_jobs_start(w):
    w.cfg["run_missed_jobs"] = True; w.job["schedule"] = "*/5 * * * *"; w.seed()
    p = f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_state.json"
    for days in (7, 60):
        s = json.load(open(p)); s["last_sync_times"]["job"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400)); json.dump(s, open(p, "w"))
        t = time.time(); w.config(); subprocess.call(["rclone-bisync-manager", "daemon", "start"], env=w.env, stdout=open("/t/daemon.out", "a"), stderr=subprocess.STDOUT)
        while "Bisync started" not in dlog(w)[-3000:] and time.time() - t < 200: time.sleep(.2)
        print(f"  {days} days away: first missed run starts after {time.time() - t:.1f} s"); w.idle(); w.stop(); open("/t/daemon.out", "w")

@case
def bad_bytes_plain(w):
    """a file name in an old encoding (latin-1), different on both sides, remote older; first sync"""
    def p(s): return os.fsencode(s) + b"/caf\xe9.txt"
    for s, t, h in ((w.remote, b"remote version", 100), (w.local, b"local version!!", 200)):
        open(p(s), "wb").write(t); os.utime(p(s), (T.OLD + h * 3600,) * 2)
    w.sync(); print("  remote now:", open(p(w.remote), "rb").read(), "| local now:", open(p(w.local), "rb").read())
    hits = subprocess.run(["grep", "-rl", "remote version", "/t"], capture_output=True).stdout; print("  'remote version' is found in:", hits); notes(w)
    w.expect(hits, "the remote's version exists somewhere")
    os.remove(p(w.remote)); os.remove(p(w.local))
@case
def excluded_only_old(w):
    old(w); excluded_only(w)
def debian(w): shutil.copy("/opt/cpulimit-debian", "/usr/local/bin/cpulimit"); w.cfg["max_cpu_usage_percent"] = 50
@case
def cpulimit_debian_first(w):
    """a new job on Debian/Ubuntu with a CPU limit, HEAD only"""
    debian(w)
    for i in range(5): w.put(w.remote, f"f{i:02}", f"f{i}", i)
    w.daemon()
    for _ in range(3): w.ask()
    print("  log:", dlog(w).count("Extra data"), "x 'Extra data'"); notes(w); errs(w); w.stop()
    w.expect(len(w.names(w.local)) == 5, "a new job gets its first sync")
    # Since e92a7b8 a good first sync is in the log only, on purpose.
    w.expect(w.read("/t/notify.log") or "job: both sides are the same again" in dlog(w), "told, or a good first sync is in the log")
@case
def cpulimit_debian_failure(w):
    """a failed bisync on Debian/Ubuntu with a CPU limit"""
    w.seed(); debian(w)
    for i in range(1, 8): os.remove(f"{w.local}/f{i:02}")
    n = w.read("/t/notify.log"); w.put(w.local, "fresh01", "x", 50); p = w.sync(); notes(w); errs(w)
    w.expect("fresh01" in w.names(w.remote) or p.returncode, "a run rclone aborted is not called COMPLETED"); w.expect(w.read("/t/notify.log") != n, "told")
@case
def failed_resync_reason(w):
    w.seed(); w.cfg["resync_options"]["resync_mode"] = "newest"; w.sync("--resync", "job"); t = notes(w)
    w.expect("newest" in t, "the notification says why the resync failed")
@case
def base_not_writable(w):
    """local_base_path: /mnt (root's), the job's folder is the user's"""
    w.cfg["rclone_options"]["exclude"] = ["*.a"]
    for d in ("/t", ): os.chmod(d, 0o777)
    subprocess.run(["chown", "-R", "65534", w.local, "/t/remote", "/t/home", "/t/run"]); os.setuid(65534)
    old(w); w.seed(); new(w); w.sync("--resync", "job"); w.expect(w.state()["resync"] == "COMPLETED", "resync with equal sides")
    w.both_changed(); w.sync("--resync", "job"); w.sync(); notes(w); w.expect(w.state()["resync"] == "COMPLETED", "resync with a differing file")
if __name__ == "__main__":
    if sys.argv[1] == "--list": print(*T.CASES); sys.exit()
    w = World(sys.argv[2])
    try: T.CASES[sys.argv[1]](w)
    except Exception as e:
        import traceback; traceback.print_exc(file=sys.stdout); w.failed.append(f"THE TRIAL ITSELF BROKE: {type(e).__name__} {e}")
    w.verdict(sys.argv[1])
