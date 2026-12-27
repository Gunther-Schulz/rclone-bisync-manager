"""Cases of a fourth reader: names of listings, a resync that is stopped, two values of one filter. In the image of
Dockerfile.old only: python3 reader3_cases.py CASE SETTING"""
import os, shutil, sys
sys.path.insert(0, "/")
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
def twins(w, a, b, apart=False):
    """Two jobs whose listings rclone writes into one file; both stood still with "too many deletes" in 2446322.
    A file is moved from one to the other."""
    w.local, w.remote = f"{w.base}/{a}", f"{w.remote_root}/{a}"; w.job.update(local=a, remote=a)
    w.cfg["sync_jobs"]["two"] = {**w.job, "local": b, "remote": b}
    if apart: w.cfg["sync_jobs"]["two"]["rclone_options"] = {"workdir": "/t/two"}
    for i in range(1, 9): w.put(f"{w.remote_root}/{b}", f"p{i}", f"p{i}", i); w.put(w.remote, f"f{i:02}", f"f{i:02}", i)
    for d in (a, b): os.makedirs(f"{w.base}/{d}", exist_ok=True)
    w.cli("sync"); w.cli("sync")
    p1 = f"{w.base}/{b}/p1"
    if os.path.exists(p1):
        w.want("p1, moved to the other job", open(p1, "rb").read()); os.rename(p1, f"{w.local}/p1")
    w.cli("sync", "two"); w.cli("sync", "job"); w.cli("sync"); print("  NOTES:", w.read(NOTE))
    print("  LIST", os.popen("ls /t/home/.cache/rclone/bisync /t/two").read().split())
    w.expect("cannot tell" in w.read(NOTE) or "p1" in w.names(w.local), "refused with the reason, or the moved file is there")
@case
def twin_braces(w): twins(w, "Fotos {alt}", "Fotos {neu}")
@case
def twin_blank(w): twins(w, "Fotos 2024", "Fotos_2024")
@case
def twin_apart(w): twins(w, "Fotos 2024", "Fotos_2024", apart=True)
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
