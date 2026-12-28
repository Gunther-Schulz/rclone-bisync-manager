"""Cases of a fifth reader: a folder for the listings per job. In the image of Dockerfile.old only:
python3 reader4_cases.py CASE SETTING"""
import glob, os, shutil, signal, subprocess, sys, time, json
sys.path.insert(0, "/")
import reader_cases as rc, trials as T
from trials import World
T.CASES.clear(); case = T.case; NOTE = "/t/notify.log"
C = lambda w: w.env["XDG_CACHE_HOME"]
def nobody(w):
    """root can read everything"""
    subprocess.run(["chown", "-R", "65534", "/t"]); os.setuid(65534)
def away(w): os.rename(w.local, w.away); os.mkdir(w.local); print("  (drive away)")
def back(w): shutil.rmtree(w.local, ignore_errors=True); os.rename(w.away, w.local); print("  (drive back)")
def remote_edits(w):
    w.want("f01 changed on the remote", w.put(w.remote, "f01", "f01 remote edit", 100))
    w.want("fresh01 new on the remote", w.put(w.remote, "fresh01", "fresh", 101))
def awaytail(w, run):
    run(); run(); remote_edits(w); run(); back(w); run(); run()
@case
def rename_away(w):
    """in use, then the job gets another name in the config while the drive is away"""
    w.seed(); w.sync(); w.cfg["sync_jobs"] = {"photos": w.job}; away(w); awaytail(w, lambda: w.cli("sync", "photos"))
@case
def rename_only(w):
    w.seed(); w.sync(); w.cfg["sync_jobs"] = {"photos": w.job}; w.both_changed(); os.remove(f"{w.local}/f03")
    for _ in range(2): w.cli("sync", "photos")
    print("  f03 back?", "f03" in w.names(w.local))
@case
def cache_lost_away(w):
    """the manager's whole cache folder is gone, drive away"""
    w.seed(); w.sync(); shutil.rmtree(f"{C(w)}/rclone-bisync-manager"); away(w); awaytail(w, w.sync)
@case
def old_cut_away(w):
    """0.4.0b5 killed in the bisync right after its first resync; update; drive away"""
    rc.old(w); w.serve("sftp"); st = f"{C(w)}/rclone-bisync-manager/sync_state.json"
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
    p = w.cli("sync", "job", wait=False)
    while p.poll() is None:
        try: s = json.load(open(st))
        except Exception: continue
        if s["resync_status"].get("job") == "COMPLETED": break
        time.sleep(.002)
    p.kill(); w.power_cut(); print("  state", w.read(st)); s = json.load(open(st))
    w.expect("job" not in s["sync_status"], "TRIAL: cut in the window")
    rc.new(w); away(w); awaytail(w, w.sync)
@case
def home_old(w):
    """the job is the whole home; rclone's own cache folder and the logs are excluded; update"""
    w.job["local"] = "."; os.rmdir(f"{w.base}/job"); w.base = w.local = w.cfg["local_base_path"] = w.env["HOME"]
    w.cfg["rclone_options"]["exclude"] = ["/.cache/rclone/**", "/.local/state/**", "*.partial"]
    w.cfg["resync_options"].update(backup_dir1="r:bak", backup_dir2="/t/bak2"); os.makedirs("/t/bak2")
    rc.old(w)
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
    for i in range(3): w.sync(); print("  ->", w.state())
    w.expect(w.state().get("sync") == "COMPLETED", "ran before"); rc.new(w)
    for i in range(4):
        w.put(w.local, f"n{i}", f"n{i}", 50 + i); w.sync(); w.expect(f"n{i}" in w.names(w.remote) and w.state().get("sync") == "COMPLETED", f"runs {i}")
@case
def foreign_listing(w):
    """one listing in rclone's folder cannot be read (made by another user); update"""
    nobody(w); rc.old(w); w.seed(); w.sync(); p = f"{C(w)}/rclone/bisync/other..x.path1.lst"; open(p, "w").write("x"); os.chmod(p, 0)
    rc.new(w); w.put(w.local, "n1", "n1", 50); w.sync(); w.sync(); w.expect("n1" in w.names(w.remote), "the job goes on")
@case
def unreadable_local(w):
    """an older local file nobody can read is replaced by a resync"""
    nobody(w); w.seed(); w.both_changed(older="local"); w.wanted.clear(); os.chmod(f"{w.local}/f01", 0)
    w.sync("--resync", "job")
    for i in range(3): w.sync()
    w.put(w.local, "n1", "n1", 50); w.sync(); w.expect("n1" in w.names(w.remote), "the job goes on")
@case
def reload_base_job(w):
    """while a resync runs, a new job on the base folder is added and the config reloaded"""
    w.seed(); w.both_changed(older="local"); w.slow(); w.put(w.remote, "big.dat", "big", 50, 4_000_000)
    w.job["rclone_options"] = {"exclude": ["*.other"]}
    w.daemon(); w.ask(wait=False); w.wait_transfer()
    w.cfg["sync_jobs"]["all"] = {**w.job, "local": ".", "remote": "all"}; w.config()
    print(subprocess.run(["rclone-bisync-manager", "daemon", "reload"], env=w.env, capture_output=True, text=True).stdout[:200])
    w.idle(); w.slow(False); w.ask(); w.stop()
@case
def dot_new(w):
    """jobs foto and foto.new; foto is added later"""
    w.cfg["sync_jobs"] = {"foto.new": w.job}
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
    w.cli("sync", "foto.new"); w.cli("sync", "foto.new")
    w.cfg["sync_jobs"]["foto"] = {**w.job, "local": "b", "remote": "b"}; w.put(f"{w.remote_root}/b", "p1", "p1", 1)
    w.cli("sync", "foto"); print("  folders", glob.glob(f"{C(w)}/rclone/bisync/rclone-bisync-manager/*/*"))
    os.remove(f"{w.local}/f03"); w.both_changed(); w.cli("sync", "foto.new"); w.cli("sync", "foto.new")
    w.expect("f03" not in w.names(w.remote), "the deletion is carried over"); w.expect("foto.new: both sides are the same again" not in w.read(NOTE).split("foto:")[-1], "no resync")
@case
def down_up(w):
    """new version, back to 0.4.0b5, new version again; a file deleted and restored with its time in between"""
    w.seed(); w.sync(); a = open(f"{w.local}/f05", "rb").read(); rc.old(w); w.sync(); w.sync()
    os.remove(f"{w.local}/f05"); w.sync(); print("  gone on remote:", "f05" not in w.names(w.remote))
    rc.new(w); w.want("f05 restored on the remote", w.put(w.remote, "f05", "f05 first", 5)); w.sync(); w.sync(); print(a)
@case
def up_killed(w):
    """0.4.0b5 killed in the middle of a bisync, both changed, update"""
    rc.old(w); w.seed(); w.slow(); w.put(w.local, "big.dat", "big", 100, 3_000_000); w.both_changed(); w.both_changed("f02", "local")
    w.put(w.local, "f03", "f03 local newer", 60); w.want("f03 changed locally", open(f"{w.local}/f03","rb").read())
    p = w.cli("sync", "job", wait=False); w.wait_transfer(); p.kill(); w.power_cut(); w.slow(False); rc.new(w)
    w.want("f04 after the cut", w.put(w.remote, "f04", "f04 later", 150)); print("  synced again:", w.until_synced())
    w.expect("big.dat" in w.names(w.remote), "syncs")
@case
def up_firstfailed_two(w):
    """0.4.0b5: one job with files, the other one's first sync failed; update"""
    rc.old(w); w.cfg["sync_jobs"]["two"] = {**w.job, "local": "b", "remote": "nix/b", "rclone_remote": "gone"}
    w.seed(); w.cli("sync", "two"); rc.rawstate(w); rc.new(w)
    w.cfg["sync_jobs"]["two"].update(rclone_remote="r", remote="b"); w.put(f"{w.remote_root}/b", "p1", "p1", 1)
    w.cli("sync", "two"); w.cli("sync", "two"); w.expect("p1" in w.names(f"{w.base}/b"), "first sync is made up for")
@case
def rename_back(w):
    """the job's name is changed and later changed back; f05 deleted, then restored with its time"""
    w.seed(); w.sync(); w.cfg["sync_jobs"] = {"photos": w.job}; w.cli("sync", "photos"); os.remove(f"{w.local}/f05"); w.cli("sync", "photos")
    print("  gone on remote:", "f05" not in w.names(w.remote)); w.cfg["sync_jobs"] = {"job": w.job}
    w.want("f05 restored on the remote", w.put(w.remote, "f05", "f05 first", 5)); w.sync(); w.sync()
@case
def down_up_plain(w):
    """new, 0.4.0b5, new; ordinary edits and a deletion in between and after"""
    w.seed(); w.sync(); rc.old(w); w.sync(); w.sync(); w.put(w.local, "f01", "f01 in old", 40); w.put(w.local, "g01", "g01", 41); os.remove(f"{w.local}/f05"); w.sync()
    rc.new(w); os.remove(f"{w.local}/g01"); w.want("f01 later", w.put(w.local, "f01", "f01 later", 90)); w.sync(); w.sync()
    w.expect("g01" not in w.names(w.remote), "a deletion is carried over"); w.expect(not [n for n in w.names(w.local) if "conflict" in n], "no false conflict")
def up_where(w, env=None, **o):
    rc.old(w); w.env.update(env or {}); w.cfg["rclone_options"].update(o)
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
    w.sync(); w.sync(); rc.new(w); n = len(w.read(NOTE)); os.remove(f"{w.local}/f03"); w.both_changed(); w.sync(); w.sync()
    w.expect("f03" not in w.names(w.remote), "deletion carried over"); w.expect("Resync" not in w.read(NOTE)[n:], "no resync by the update")
@case
def up_cache_dir(w): up_where(w, cache_dir="/t/cc")
@case
def up_env_cache(w): up_where(w, {"RCLONE_CACHE_DIR": "/t/cc"})
@case
def up_env_workdir(w): up_where(w, {"RCLONE_WORKDIR": "/t/ww"})
@case
def up_workdir(w): up_where(w, workdir="/t/ww")
@case
def cut_filter_hidden(w):
    """a resync cut off after it wrote over a local file hidden by max_size"""
    w.put(w.remote, "lbig.dat", "lbig first", 1, 500_000); w.seed(); w.slow()
    w.want("lbig.dat grown locally", w.put(w.local, "lbig.dat", "grown", 60, 9_000_000)); w.put(w.remote, "big.dat", "big", 50, 7_000_000)
    w.job["rclone_options"] = {"max_size": "8M"}; w.daemon(); w.ask(wait=False); w.wait_transfer(); time.sleep(3); w.stop()
    print("  lbig size:", os.path.getsize(f"{w.local}/lbig.dat")); w.slow(False); w.daemon(); w.ask(); w.ask(); w.stop()

if __name__ == "__main__":
    if sys.argv[1] == "--list": print(*T.CASES); sys.exit()
    w = World(sys.argv[2])
    try: T.CASES[sys.argv[1]](w)
    except Exception as e:
        import traceback; traceback.print_exc(file=sys.stdout); w.failed.append(f"THE TRIAL ITSELF BROKE: {type(e).__name__} {e}")
    w.verdict(sys.argv[1])
