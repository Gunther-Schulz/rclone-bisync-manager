"""Cases of a fourth reader: names of listings, a resync that is stopped, two values of one filter. In the image of
Dockerfile.old only: python3 reader3_cases.py CASE SETTING"""
import glob, os, shutil, sys
sys.path.insert(0, "/")
import reader_cases as rc
import trials as T
from trials import World
T.CASES.clear(); case = T.case; NOTE = "/t/notify.log"
def told_f01(w): print("  NOTES:", w.read(NOTE)); w.expect("f01" in w.read(NOTE), "the replaced local f01 is named")
@case
def stop_resync_local(w):
    """owed resync, local f01 older; daemon stopped after f01 was replaced locally"""
    w.seed(); w.both_changed(older="local"); w.slow()
    w.put(w.remote, "big.dat", "big", 50, 12_000_000)
    w.job["rclone_options"] = {"exclude": ["*.other"]}
    w.daemon(); w.ask(wait=False); w.wait_transfer(); w.stop()
    print("  f01 local now:", w.read(f"{w.local}/f01").strip(), "|", w.state()); print("  NOTE after stop:", w.read(NOTE))
    w.slow(False); w.daemon(); w.ask(); w.ask(); w.stop()
    w.expect("big.dat" in w.names(w.local), "syncs again"); told_f01(w)
@case
def first_stop_local(w):
    """the same on the very first sync"""
    w.put(w.remote, "f02", "x", 1); w.both_changed(older="local"); w.slow()
    w.put(w.remote, "big.dat", "big", 50, 12_000_000)
    w.daemon(); w.ask(wait=False); w.wait_transfer(); w.stop()
    print("  f01 local now:", w.read(f"{w.local}/f01").strip()); print("  NOTE after stop:", w.read(NOTE))
    w.slow(False); w.daemon(); w.ask(); w.ask(); w.stop(); told_f01(w)
def twins(w, a, b, workdir=None):
    """Two jobs whose listings rclone writes into one file; both stood still with "too many deletes" in 2446322.
    Since jobs have folders of their own for the listings both run. A file is moved from one to the other."""
    w.local, w.remote = f"{w.base}/{a}", f"{w.remote_root}/{a}"; w.job.update(local=a, remote=a)
    w.cfg["sync_jobs"]["two"] = {**w.job, "local": b, "remote": b}
    if workdir: w.cfg["rclone_options"]["workdir"] = workdir
    for i in range(1, 9): w.put(f"{w.remote_root}/{b}", f"p{i}", f"p{i}", i); w.put(w.remote, f"f{i:02}", f"f{i:02}", i)
    for d in (a, b): os.makedirs(f"{w.base}/{d}", exist_ok=True)
    w.cli("sync"); w.cli("sync")
    p1 = f"{w.base}/{b}/p1"
    if os.path.exists(p1):
        w.want("p1, moved to the other job", open(p1, "rb").read()); os.rename(p1, f"{w.local}/p1")
    w.cli("sync", "two"); w.cli("sync", "job"); w.cli("sync"); print("  NOTES:", w.read(NOTE))
    print("  LIST", rc.listings(w), glob.glob("/t/two/*/*/*"))
    w.expect("p1" in w.names(w.local) and "p1" in w.names(w.remote) and "p1" not in w.names(f"{w.base}/{b}"), "the moved file arrives")
    w.expect(len(w.names(w.local)) == 9 and len(w.names(f"{w.base}/{b}")) == 7 and "failed" not in w.read(NOTE), "both jobs run")
@case
def twin_braces(w): twins(w, "Fotos {alt}", "Fotos {neu}")
@case
def twin_blank(w): twins(w, "Fotos 2024", "Fotos_2024")
@case
def twin_workdir(w):
    """one workdir in the config for all jobs"""
    twins(w, "Fotos 2024", "Fotos_2024", workdir="/t/two")
def update_two(w, moved=False, workdir=None):
    """0.4.0b5 with two jobs and an always empty one; then the update. Nothing changes in job two."""
    rc.old(w); w.cfg["sync_jobs"]["two"] = {**w.job, "local": "b", "remote": "b"}; w.cfg["sync_jobs"]["leer"] = {**w.job, "local": "e", "remote": "e"}
    if workdir: w.cfg["rclone_options"]["workdir"] = workdir; os.makedirs(workdir)
    for d in "be":
        for r in (w.base, w.remote_root): os.makedirs(f"{r}/{d}", exist_ok=True)
    for i in range(1, 9): w.put(f"{w.remote_root}/b", f"p{i}", f"p{i}", i)
    w.seed(); w.cli("sync"); rc.new(w); n = len(w.read(NOTE))
    w.both_changed("f02"); os.remove(f"{w.local}/f03"); w.cli("sync"); w.cli("sync"); told = w.read(NOTE)[n:]
    print("  NOTES:", told, "\n  LIST", *rc.listings(w), *glob.glob("/t/two/*/*/*"), sep="\n  ")
    w.expect("f03" not in w.names(w.remote), "a deletion is carried over"); w.expect("Resync of job" not in told and "Resync of two" not in told, "no resync by the update")
    os.remove(f"{w.base}/b/p1"); w.put(w.remote, "later", "later", 300); w.cli("sync")
    w.expect("p1" not in w.names(f"{w.remote_root}/b") and "later" in w.names(w.local), "goes on")
    for d in glob.glob(f"{w.env['XDG_CACHE_HOME']}/rclone/bisync/rclone-bisync-manager/*"):
        if "..t_base_e." not in " ".join(os.listdir(d)): w.expect(len({n.split(".path")[0] for n in os.listdir(d)}) == 1, f"only its own listing is left in {d}")
@case
def update_two_jobs(w): update_two(w)
@case
def update_two_workdir(w): update_two(w, workdir="/t/two")
@case
def update_empty_beside(w):
    """0.4.0b5 with a job that has files and an always empty one; after the update the empty one gets its first file"""
    rc.old(w); w.cfg["sync_jobs"]["leer"] = {**w.job, "local": "e", "remote": "e"}
    for r in (w.base, w.remote_root): os.makedirs(f"{r}/e", exist_ok=True)
    w.seed(); w.cli("sync"); rc.new(w); w.put(f"{w.remote_root}/e", "first", "first", 5)
    for _ in range(3): w.cli("sync")
    print("  NOTES:", w.read(NOTE)); w.expect("first" in w.names(f"{w.base}/e") or "leer: waiting" in w.read(NOTE), "the file arrives, or the user is told why not")
    print("  arrived:", w.names(f"{w.base}/e"))
def limit(w, b, r):
    w.cfg["bisync_options"][b] = "5M"; w.cfg["resync_options"][r] = "5M"
    w.put(w.remote, "lbig.dat", "lbig first", 1, 500_000); w.seed(); w.sync()
    w.want("lbig.dat grown locally", w.put(w.local, "lbig.dat", "grown", 200, 2_000_000))
    w.want("lbig.dat changed on the remote", w.put(w.remote, "lbig.dat", "changed there", 100, 600_000))
    w.cfg["bisync_options"][b] = "1M"; w.sync(); w.sync()
@case
def limit_two(w): limit(w, "max-size", "max_size")
@case
def limit_two_daemon(w):
    """limit_two in the daemon: config changed while it is stopped, then only scheduled/asked runs"""
    b, r = "max-size", "max_size"; w.cfg["bisync_options"][b] = "5M"; w.cfg["resync_options"][r] = "5M"
    w.put(w.remote, "lbig.dat", "lbig first", 1, 500_000); w.seed(); w.printed = ""
    w.want("lbig.dat grown locally", w.put(w.local, "lbig.dat", "grown", 200, 2_000_000))
    w.want("lbig.dat changed on the remote", w.put(w.remote, "lbig.dat", "changed there", 100, 600_000))
    w.cfg["bisync_options"][b] = "1M"; w.daemon(); w.ask(); w.ask(); w.stop()
def opt(w, **o):
    w.cfg["rclone_options"].update(o, max_delete=60); w.seed()
    for i in range(1, 6): os.remove(f"{w.local}/f{i:02}")
    w.sync(); w.expect("many files deleted" in w.read(NOTE), "deletions told")
@case
def many_links(w): opt(w, copy_links=None)
@case
def many_local(w): opt(w, local_no_check_updated=None)
@case
def many_one_fs(w): opt(w, one_file_system=None)
def lost_away(w, **o):
    """state-lost-away of trials.py with a local option"""
    w.cfg["rclone_options"].update(o); w.seed()
    os.rename(w.local, w.away); os.mkdir(w.local)
    os.remove("/t/home/.cache/rclone-bisync-manager/sync_state.json"); w.sync(); w.sync()
    w.want("f01 changed on the remote", w.put(w.remote, "f01", "f01 remote edit", 100))
    w.want("fresh01 new on the remote", w.put(w.remote, "fresh01", "fresh", 101))
    w.sync(); shutil.rmtree(w.local); os.rename(w.away, w.local); w.sync(); w.sync()
@case
def lost_away_local(w): lost_away(w, local_no_check_updated=None)
@case
def lost_away_links(w): w.serve("sftp"); lost_away(w, copy_links=None)
@case
def half_drive_links(w):
    """half_drive of trials.py over SFTP with copy_links"""
    w.serve("sftp"); w.cfg["rclone_options"]["copy_links"] = None; w.cfg["rclone_options"]["max_delete"] = 50; w.seed()
    for i in range(1, 5):
        w.want(f"f{i:02} on the remote", open(f"{w.remote}/f{i:02}", "rb").read()); os.remove(f"{w.local}/f{i:02}")
    w.sync(); w.sync()
if __name__ == "__main__":
    if sys.argv[1] == "--list": print(*T.CASES); sys.exit()
    w = World(sys.argv[2])
    try: T.CASES[sys.argv[1]](w)
    except Exception as e:
        import traceback; traceback.print_exc(file=sys.stdout); w.failed.append(f"THE TRIAL ITSELF BROKE: {type(e).__name__} {e}")
    w.verdict(sys.argv[1])
