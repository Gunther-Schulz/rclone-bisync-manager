"""Cases of a sixth reader: the listing folder over a job's life. In the image of Dockerfile.old only:
python3 reader5_cases.py CASE SETTING. With ONLYOLD=1 all steps run in 0.4.0b5."""
import glob, os, shutil, subprocess, sys, time, json
sys.path.insert(0, "/")
import reader_cases as rc, trials as T
from trials import World
T.CASES.clear(); case = T.case; NOTE = "/t/notify.log"
if os.environ.get("ONLYOLD"): rc.new = rc.old
new, old = rc.new, rc.old
C = lambda w: w.env["XDG_CACHE_HOME"]
def away(w, a="/t/away"): os.rename(w.local, a); os.mkdir(w.local); print("  (drive away)")
def back(w, a="/t/away"): shutil.rmtree(w.local, ignore_errors=True); os.rename(a, w.local); print("  (drive back)")
def hand(w, *a, l=None, r="r:data", env=None):
    w.config(); p = subprocess.run(["rclone", "bisync", r, l or w.local, "-v", *a], env=env or w.env, text=True, capture_output=True)
    print("$ rclone bisync by hand", *a, "exit", p.returncode); print("    " + "\n    ".join(x[:200] for x in p.stderr.splitlines() if "f05" in x or "ERROR" in x or "NOTICE" in x)); return p
def gone5(w): os.remove(f"{w.local}/f05")
def chk(w): w.expect("f05" not in w.names(w.remote), "TRIAL: f05 is gone on the remote")
def restore5(w): w.want("f05 restored on the remote", w.put(w.remote, "f05", "f05 first", 5)); print("  (f05 restored on the remote with its time)")
def redits(w):
    w.want("f01 changed on the remote", w.put(w.remote, "f01", "f01 remote edit", 100)); w.want("fresh01 new on the remote", w.put(w.remote, "fresh01", "fresh", 101))
def two(w):
    w.cfg["sync_jobs"]["two"] = {**w.job, "local": "b", "remote": "b"}; w.put(f"{w.remote_root}/b", "p1", "p1", 1); w.put(f"{w.remote_root}/b", "p2", "p2", 1)
FIX = False     # in the cases NAME-then-resync: a resync by hand before anything else, as the README advises
def tail(w):
    if FIX: w.sync("--resync", "job")
    w.sync(); w.sync(); w.expect("f05" in w.names(w.local), "f05 arrives locally")
def L(w): print("  listings:", [(p[len(C(w))+15:], round(os.path.getmtime(p)%10000,1)) for p in sorted(rc.listings(w)) if p.endswith((".path2.lst", ".path2.lst-err"))])
def rollback(w, first, many=True):
    old(w)
    if many: two(w)
    w.seed(); w.sync(); 
    if many: w.cli("sync", "two"); w.cli("sync", "two")
    new(w); first(w); L(w); old(w); w.sync(); w.sync(); gone5(w); w.sync(); chk(w)
    if many: w.cli("sync", "two")
    new(w); restore5(w); L(w); tail(w)
def dry(w): w.sync("--dry-run")
def refused(w): os.rename(w.local, "/t/away"); w.sync(); os.rename("/t/away", w.local)
def emptied(w): away(w); w.sync(); back(w)
@case
def rb_dry(w): "update, one dry run, back to 0.4.0b5 for a while, forward"; rollback(w, dry)
@case
def rb_dry_one(w): rollback(w, dry, False)
@case
def rb_refused(w): rollback(w, refused)
@case
def rb_refused_daemon(w):
    """the same, runs of the new version by the daemon"""
    def first(w): os.rename(w.local, "/t/away"); w.daemon(); w.ask(); w.stop(); os.rename("/t/away", w.local)
    w.sync0 = w.sync; rollback(w, first)
@case
def rb_emptied(w): rollback(w, emptied)
@case
def rb_good(w): rollback(w, lambda w: (w.sync(), w.cli("sync", "two")))
@case
def dry_then_hand(w):
    """update with two jobs, a dry run, then rclone by hand, then the manager"""
    old(w); two(w); w.seed(); w.sync(); w.cli("sync", "two"); w.cli("sync", "two"); new(w); w.sync("--dry-run"); gone5(w); hand(w); chk(w); restore5(w); tail(w)
@case
def hand_stale(w):
    """update; the manager runs; rclone by hand uses the listing left in the shared folder"""
    old(w); w.seed(); w.sync(); new(w); w.sync(); gone5(w); w.sync(); chk(w); restore5(w); hand(w); w.sync()
@case
def hand_ok(w):
    old(w); w.seed(); w.sync(); new(w); w.sync(); gone5(w); hand(w); chk(w); restore5(w); L(w); tail(w)
@case
def hand_failed(w):
    """rclone by hand carries out one deletion and fails at the next"""
    subprocess.run(["chown", "-R", "65534", "/t"]); os.setuid(65534)
    old(w); w.put(w.remote, "zz/x1", "x1", 1); w.seed(); w.sync(); new(w); w.sync(); gone5(w); os.remove(f"{w.local}/zz/x1"); os.chmod(f"{w.remote}/zz", 0o555)
    hand(w, "--retries", "1"); chk(w); os.chmod(f"{w.remote}/zz", 0o755); restore5(w); L(w); tail(w)
def remote2(w, sftp):
    if sftp: w.serve("sftp", "--dir-cache-time", "0s")
    w.rclone_conf += w.rclone_conf.replace("[r]", "\n[r2]")
def switch(w, there, home):
    w.seed(); w.sync(); there(); w.sync(); w.sync(); w.sync(); gone5(w); w.sync(); chk(w); home(); restore5(w); tail(w)
def rn(w, sftp): remote2(w, sftp); switch(w, lambda: w.job.update(rclone_remote="r2"), lambda: w.job.update(rclone_remote="r"))
@case
def remote_name_back_alias(w): rn(w, False)
@case
def remote_name_back_sftp(w): rn(w, True)
@case
def base_moved_back(w):
    def mv(a, b): os.rename(a, b); w.base = w.cfg["local_base_path"] = b; w.local = f"{b}/job"
    switch(w, lambda: mv("/t/base", "/t/base1"), lambda: mv("/t/base1", "/t/base"))
@case
def workdir_back(w): switch(w, lambda: w.cfg["rclone_options"].update(workdir="/t/ww"), lambda: w.cfg["rclone_options"].pop("workdir"))
@case
def option_back(w): switch(w, lambda: w.cfg["rclone_options"].update(copy_links=None), lambda: w.cfg["rclone_options"].pop("copy_links"))
@case
def option_back_updated(w):
    old(w); w.seed(); w.sync(); new(w); w.sync(); w.cfg["rclone_options"].update(copy_links=None); w.sync(); w.sync(); gone5(w); w.sync(); chk(w); w.cfg["rclone_options"].pop("copy_links"); restore5(w); tail(w)
@case
def two_spellings(w):
    """two jobs on the same folders by two names of the remote"""
    remote2(w, False); w.cfg["sync_jobs"]["two"] = {**w.job, "rclone_remote": "r2"}; w.seed(); w.sync(); w.cli("sync", "two"); w.cli("sync", "two"); gone5(w); w.sync(); chk(w); restore5(w); w.cli("sync", "two"); w.sync(); w.expect("f05" in w.names(w.local), "f05 arrives")
def at(w):
    w.sync(); w.sync(); redits(w); w.sync(); back(w)
    if FIX: w.sync("--resync", "job")
    w.sync(); w.sync()
@case
def names_swapped_away(w):
    """a job with files and an always empty one swap their names, drive away"""
    e = {**w.job, "local": "e", "remote": "e"}; os.makedirs(f"{w.base}/e"); os.makedirs(f"{w.remote_root}/e"); w.cfg["sync_jobs"] = {"job": e, "x": w.job}
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
    for j in ("job", "x", "job", "x"): w.cli("sync", j)
    w.cfg["sync_jobs"] = {"x": e, "job": w.job}; away(w); at(w)
@case
def pair_back_away(w):
    """the job is pointed at two empty folders, then back, drive away"""
    w.seed(); w.sync(); os.makedirs(f"{w.base}/e"); os.makedirs(f"{w.remote_root}/e"); w.job.update(local="e", remote="e")
    for _ in range(3): w.sync()
    w.sync("--resync", "job"); w.sync(); rc.rawstate(w); w.job.update(local="job", remote="data"); away(w); at(w)
@case
def rename_at_update_away(w):
    old(w); w.seed(); w.sync(); new(w); w.cfg["sync_jobs"] = {"job2": w.job}; away(w); s = lambda: w.cli("sync", "job2"); s(); s(); redits(w); s(); back(w); s(); s()
@case
def caches_gone_away(w):
    w.seed(); w.sync(); shutil.rmtree(C(w)); away(w); at(w)
@case
def rclone_cache_gone_away(w):
    w.seed(); w.sync(); shutil.rmtree(C(w) + "/rclone"); away(w); at(w)
@case
def split_jobs(w):
    """two jobs on one pair, each with files of its own by include"""
    w.job["rclone_options"] = {"include": ["f*"]}; w.cfg["sync_jobs"]["two"] = {**w.job, "rclone_options": {"include": ["p*"]}}
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i); w.put(w.remote, f"p{i:02}", f"p{i:02} first", i)
    for j in ("job", "two") * 3: w.cli("sync", j)
    w.expect(w.names(w.local) == w.names(w.remote) and len(w.names(w.local)) == 20, "both parts synced")
    w.both_changed(); w.both_changed("p02", "local"); w.want("p04 new remote", w.put(w.remote, "p04", "p04 r", 70)); w.want("f07 local", w.put(w.local, "f07", "f07 l", 70)); os.remove(f"{w.local}/p09")
    for j in ("job", "two") * 3: w.cli("sync", j)
    print("  p09 gone:", "p09" not in w.names(w.remote))
@case
def down_up_thrice(w):
    old(w); two(w); w.seed(); w.sync(); w.cli("sync", "two"); w.cli("sync", "two")
    for i in (3, 4, 6):
        new(w); w.sync(); w.cli("sync", "two"); n = f"f{i:02}"; os.remove(f"{w.local}/{n}"); w.sync(); old(w); 
        w.put(w.local, f"o{i}", "o", 50 + i); w.sync(); w.cli("sync", "two"); m = f"f{i+4:02}"; os.remove(f"{w.local}/{m}"); w.sync(); w.expect(m not in w.names(w.remote), f"TRIAL {m} gone")
        new(w); w.want(f"{m} restored", w.put(w.remote, m, f"{m} first", i + 4)); w.sync(); w.sync(); w.expect(m in w.names(w.local), f"{m} arrives")
@case
def retarget_new_empty(w):
    """the job had files; its local folder is changed to a new one"""
    w.seed(); w.sync(); w.job["local"] = "neu"; w.sync(); w.sync(); w.sync(); print("  neu:", w.names(f"{w.base}/neu") if os.path.isdir(f"{w.base}/neu") else None); w.expect(os.path.exists(f"{w.base}/neu/f01"), "filled")
@case
def two_update_away(w):
    """two jobs, update, remote of one away"""
    old(w); two(w); w.seed(); w.sync(); w.cli("sync", "two"); w.cli("sync", "two"); new(w); os.rename(w.remote, "/t/raway"); os.mkdir(w.remote); w.sync(); w.sync(); w.cli("sync", "two")
    w.want("f01 changed locally", w.put(w.local, "f01", "f01 loc", 100)); w.want("fresh01 new", w.put(w.local, "fresh01", "fresh", 101)); w.sync(); shutil.rmtree(w.remote); os.rename("/t/raway", w.remote); w.sync(); w.sync(); w.expect("fresh01" in w.names(w.remote), "syncs on")

@case
def split_update(w):
    """split_jobs, set up with 0.4.0b5"""
    old(w); w.job["rclone_options"] = {"include": ["f*"]}; w.cfg["sync_jobs"]["two"] = {**w.job, "rclone_options": {"include": ["p*"]}}
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i); w.put(w.remote, f"p{i:02}", f"p{i:02} first", i)
    for j in ("job", "two") * 2: w.cli("sync", j)
    new(w); w.put(w.local, "p30", "p30", 60)
    for j in ("job", "two") * 2: w.cli("sync", j)
    w.expect("p30" in w.names(w.remote), "two runs")
@case
def second_filter_job(w):
    """beside a running job a second one with another include is added on the same folders; daemon"""
    w.job["rclone_options"] = {"include": ["f*"]}; w.put(w.remote, "p01", "p01", 1)
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
    w.sync(); w.cfg["sync_jobs"]["two"] = {**w.job, "rclone_options": {"include": ["p*"]}}; w.cli("sync", "two"); w.cli("sync", "two"); w.expect("p01" in w.names(w.local), "the second job's first sync")

@case
def second_filter_job_sftp(w): w.serve("sftp", "--dir-cache-time", "0s"); second_filter_job(w)

def then_resync(f):
    def g(w):
        global FIX
        FIX = True; f(w)
    return g
for n in ("hand-failed", "option-back", "remote-name-back-sftp", "base-moved-back", "workdir-back", "names-swapped-away", "pair-back-away", "caches-gone-away"):
    T.CASES[n + "-then-resync"] = then_resync(T.CASES[n])

if __name__ == "__main__":
    if sys.argv[1] == "--list": print(*T.CASES); sys.exit()
    w = World(sys.argv[2])
    try: T.CASES[sys.argv[1]](w)
    except Exception as e:
        import traceback; traceback.print_exc(file=sys.stdout); w.failed.append(f"THE TRIAL ITSELF BROKE: {type(e).__name__} {e}")
    w.verdict(sys.argv[1])
