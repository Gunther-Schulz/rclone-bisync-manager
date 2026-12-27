"""Cases of a third reader: other alphabets, aliases, two filter files, Ctrl-C. In the image of Dockerfile.old only:
python3 reader2_cases.py CASE SETTING"""
import json, os, shutil, signal, subprocess, sys, time
sys.path.insert(0, "/")
import reader_cases as rc
import trials as T
from trials import World
T.CASES.clear(); case = T.case
PROG = "head"
NOTE = "/t/notify.log"
def prog(w, p):
    (rc.old if p == "old" else rc.new)(w)

def deletions(w, *before):
    n = w.read(NOTE); 
    for i in range(1, 6): os.remove(f"{w.local}/f{i:02}")
    w.cli("sync"); told = w.read(NOTE)[len(n):]
    print("  remote now:", w.names(w.remote)); print("  told:", told)
    w.expect("many files deleted" in told or "deleted" in told, "5 of 11 files deleted on the remote: told")

@case
def ctl(w): w.seed(); deletions(w)
@case
def alias_named_like_path(w):
    w.rclone_conf = f"[t]\ntype = alias\nremote = {w.remote_root}\n"; w.job["rclone_remote"] = "t"
    w.seed(); print(rc.listings(w)); deletions(w)
@case
def alias_root(w):
    w.rclone_conf = f"[r]\ntype = alias\nremote = {w.remote}\n"; w.job["remote"] = ""
    w.seed(); print(rc.listings(w)); deletions(w)
@case
def alias_root_slash(w):
    w.rclone_conf = f"[r]\ntype = alias\nremote = {w.remote}\n"; w.job["remote"] = "/"
    w.seed(); print(rc.listings(w)); deletions(w)
def cyr(w):
    w.local, w.remote = f"{w.base}/Документы", f"{w.remote_root}/Документы"
    os.makedirs(w.local); os.makedirs(w.remote)
    w.job.update(local="Документы", remote="Документы")
    w.cfg["sync_jobs"]["two"] = {**w.job, "local": "Фото", "remote": "Фото"}
    os.makedirs(f"{w.base}/Фото"); os.makedirs(f"{w.remote_root}/Фото")
@case
def cyrillic_two_jobs(w):
    cyr(w)
    for i in range(1, 9): w.put(f"{w.remote_root}/Фото", f"p{i}", f"p{i}", i)
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02}", i)
    w.cli("sync"); w.cli("sync"); print(rc.listings(w)); deletions(w)
@case
def cyrillic_update_empty(w):
    """a job always empty beside one with files; the update over 0.4.0b5; then its first file arrives"""
    cyr(w); prog(w, "old")
    for i in range(1, 9): w.put(f"{w.remote_root}/Фото", f"p{i}", f"p{i}", i)
    w.cli("sync"); w.cli("sync"); prog(w, PROG)
    w.want("first01", w.put(w.remote, "first01", "first01", 5))
    for _ in range(3): w.cli("sync")
    rc.notes(w); rc.rawstate(w); w.expect("first01" in w.names(w.local), "the first file arrives")
@case
def cyrillic_middle(w):
    """like cyrillic_two_jobs, with a Latin last part: Документы/2024 and Фото/2024"""
    w.local, w.remote = f"{w.base}/Документы/2024", f"{w.remote_root}/Документы/2024"
    w.job.update(local="Документы/2024", remote="Документы/2024")
    w.cfg["sync_jobs"]["two"] = {**w.job, "local": "Фото/2024", "remote": "Фото/2024"}
    for i in range(1, 9): w.put(f"{w.remote_root}/Фото/2024", f"p{i}", f"p{i}", i)
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02}", i)
    w.cli("sync"); w.cli("sync"); print(rc.listings(w)); deletions(w)
@case
def error_reason_bisync(w):
    """a deletion above max_delete, then a lock, ... what the status keeps; and a resync that fails on rclone's side"""
    w.seed(); w.serve("sftp"); w.cfg["rclone_options"].update(low_level_retries=1, retries=1); w.sync("--resync", "job")
    w.put(w.local, "f01", "f01 later", 90); w.put(w.remote, "f03", "x", 90); os.chmod(w.remote, 0o555)
    w.cfg["resync_options"]["backup_dir1"] = "nowhere:x"; w.sync("--resync", "job"); rc.errs(w); rc.notes(w)
def sftp_cyr(w, a, b, how="sync"):
    """a job with files is synced; a second job is added and gets its first sync"""
    for i in range(1, 9): w.put(f"{w.remote_root}/{b}", f"p{i}", f"p{i}", i)      # before the server: it caches folders
    w.serve("sftp")
    w.local, w.remote = f"{w.base}/{a}", f"{w.remote_root}/{a}"; w.job.update(local=a, remote=a)
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02}", i)
    w.cli("sync"); w.cli("sync")
    w.cfg["sync_jobs"]["two"] = {**w.job, "local": b, "remote": b}
    if how == "daemon":
        w.daemon(); subprocess.run(["rclone-bisync-manager", "add-sync", "two"], env=w.env); w.idle(); w.stop()
    else: w.cli("sync"); w.cli("sync")
    print("LISTINGS", rc.listings(w)); rc.notes(w); rc.rawstate(w)
    n = w.names(f"{w.base}/{b}") if os.path.isdir(f"{w.base}/{b}") else []
    w.expect(len(n) == 8, f"the new job {b} brings its 8 files, has {len(n)}")
@case
def new_job_russian(w): sftp_cyr(w, "Документы", "Фото")
@case
def new_job_russian_daemon(w): sftp_cyr(w, "Документы", "Фото", "daemon")
@case
def new_job_chinese_sub(w): sftp_cyr(w, "照片/2024", "工作文件/2024")
@case
def new_job_latin(w): sftp_cyr(w, "Dokumente", "Fotos Übersicht")
@case
def sftp_russian_deletions(w):
    """both jobs run in every sync; 5 files go in one of them"""
    w.serve("sftp"); cyr(w); w.local = f"{w.base}/Документы 2024"; w.remote = f"{w.remote_root}/Документы 2024"
    w.job.update(local="Документы 2024", remote="Документы 2024"); w.cfg["sync_jobs"]["two"].update(local="Фото 2024", remote="Фото 2024")
    for i in range(1, 9):
        for x in (w.base, w.remote_root): w.put(f"{x}/Фото 2024", f"p{i}", f"p{i}", i)
    for i in range(1, 11):
        for x in (w.local, w.remote): w.put(x, f"f{i:02}", f"f{i:02}", i)
    w.cli("sync"); w.cli("sync"); deletions(w)
@case
def stop_within_grace(w):
    """daemon stop; the rclone call under way ends by itself within the 20 s"""
    w.seed(); w.slow(); w.put(w.remote, "f01", "r", 100); w.put(w.local, "f01", "l", 110)
    w.put(w.remote, "big.dat", "big r", 50, 3_500_000); w.put(w.local, "big.dat", "big l", 60, 3_500_001)
    w.cfg["rclone_options"]["exclude"] = ["zz*"]
    w.daemon(); w.ask(wait=False); time.sleep(5); w.stop(); rc.notes(w, "after stop"); rc.errs(w); rc.rawstate(w); w.expect("shutting down" not in w.read(f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_errors.json"), "a normal stop is no failed sync")
@case
def readded_job(w):
    """the job and its local folder were removed by the user; later the same folder is set up again, other job name"""
    w.seed(); j = w.cfg["sync_jobs"].pop("job"); shutil.rmtree(w.local); w.cfg["sync_jobs"]["again"] = j
    w.cli("sync"); w.cli("sync"); rc.notes(w)
    w.expect("this job had files there" in w.read(NOTE), "waits and says how to go on: a lost state and a drive that is away look the same")
    w.cli("sync", "again", "--resync"); w.expect(len(w.names(w.local)) == 11, "the files come down when asked for")
@case
def two_filter_files(w):
    """exclusion_rules_file for all, and a filters_file in the options of one job"""
    open("/t/all.txt", "w").write("- *.tmp\n"); open("/t/job.txt", "w").write("- f01\n")
    w.cfg["exclusion_rules_file"] = "/t/all.txt"; w.job["bisync_options"] = {"filters_file": "/t/job.txt"}; w.job["resync_options"] = {"filters_file": "/t/job.txt"}
    w.seed(); w.both_changed(older="remote"); w.both_changed("f02", older="remote"); w.sync("--resync", "job"); rc.notes(w)
@case
def error_reason(w):
    """is rclone's reason still in the status after a failed resync?"""
    w.seed(); w.cfg["resync_options"]["resync_mode"] = "nonsense"; w.sync("--resync", "job"); rc.errs(w); rc.notes(w)
    e = w.read(f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_errors.json")
    w.expect("nonsense" in e or '"error_code": 1' in e or '"error_code": 2' in e, "the status keeps rclone's exit code or reason")
@case
def ctrl_c_cpulimit(w, which="fedora"):
    shutil.copy("/opt/cpulimit-" + which, "/usr/local/bin/cpulimit")
    w.seed(); w.cfg["max_cpu_usage_percent"] = 5; w.cfg["rclone_options"]["checksum"] = None
    frozen = 0
    for i in range(6):
        w.put(w.local, f"new{i}", f"new{i}", 50 + i, 30_000_000)
        p = w.cli("sync", "job", wait=False)
        for _ in range(300):
            if any("bisync" in c for _, c in w.procs("rclone") if c and c[0].endswith("rclone")): break
            time.sleep(.05)
        time.sleep(1.0 + i * .13); p.send_signal(signal.SIGINT); p.communicate()
        def rcl(): return [(pid, open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0]) for pid, c in w.procs("rclone") if c[0].endswith("rclone")]
        time.sleep(1); a = rcl(); 
        for _ in range(12):
            time.sleep(1)
            if not rcl(): break
        b = rcl(); lim = [c for _, c in w.procs("cpulimit")]
        print(f"  round {i}: after ctrl-c {a}, up to 13 s later {b}, cpulimit {len(lim)}")
        if b and all(s == "T" for _, s in b) and not lim:
            frozen += 1; r = w.sync(); print("  next sync says:", r.said[-900:]); rc.notes(w); break
        for pid, _ in b: os.kill(pid, 9)
        for pid, _ in w.procs("cpulimit"): os.kill(pid, 9)
        for l in rc.listings(w):
            if l.endswith(".lck"): os.remove(l)
    for f in w.names(w.local):
        if f.startswith("new"): os.remove(f"{w.local}/{f}")
    w.expect(not frozen, "no rclone is left frozen after Ctrl-C")
@case
def ctrl_c_cpulimit_debian(w): ctrl_c_cpulimit(w, "debian")
@case
def stop_in_resync(w):
    """daemon stop while the copy before a resync / the resync runs"""
    w.seed(); w.slow(); w.both_changed(older="remote")
    w.want("big.dat remote", w.put(w.remote, "big.dat", "big r", 50, 9_000_000)); w.put(w.local, "big.dat", "big l", 60, 9_000_001)
    w.cfg["rclone_options"]["exclude"] = ["zz*"]
    w.daemon(); w.ask(wait=False); time.sleep(5); print("  rclone:", [c[:3] for _, c in w.procs("rclone") if c[0].endswith("rclone")])
    w.stop(); rc.notes(w, "after stop"); rc.errs(w); rc.rawstate(w)
    w.expect("shutting down" not in w.read(NOTE) + w.read(f"{w.env['XDG_CACHE_HOME']}/rclone-bisync-manager/sync_errors.json"), "a normal stop is not told as a failure")
    w.slow(False); w.sync(); w.sync()
ODD = ["#hash", ";semi", "- minus", "+ plus", "[brackets] (1)", "{curly}", "star*", "quest?", "back\\slash", " leading", "trailing ", "Übung Größe.txt", "e\u0301 nfd", "é nfc", "a'quote\"d", "tab\tx", "100%", "$var", "日本語", "dot.", "emoji😀", "repl\ufffdx", "ünï [x] {y}", "!bang", "/deep/er/ünter ordner/#x [1]", "/deep/er/ünter ordner/ y "]
@case
def odd_resync(w):
    """a few hundred files, 26 odd names changed on both sides, resync"""
    for i in range(300): w.put(w.remote, f"Ordner {i%7}/ünter {i%5}/[{i%3}] {{x}}/Datei {i:03}.txt", f"d{i}", i % 90)
    for d in ("leer", "Ordner 1/leer ö"): os.makedirs(f"{w.remote}/{d}")
    for n in ODD: w.put(w.remote, n.lstrip("/"), "first " + n, 1)
    w.sync(); w.sync(); exp = {}
    for k, n in enumerate(ODD):
        n = n.lstrip("/"); r, l = (100, 200) if k % 2 else (200, 100)
        exp["R " + n] = w.put(w.remote, n, f"remote edit {k}", r); exp["L " + n] = w.put(w.local, n, f"local edit! {k}", l)
    w.sync("--resync", "job"); print(w.printed[-1500:]); rc.notes(w)
    have = set()
    for r, _, fs in os.walk("/t"):
        for f in fs:
            p = os.path.join(r, f)
            if os.path.getsize(p) < 1000: have.add(open(p, "rb").read())
    lost = [k for k, v in exp.items() if v not in have]; print("  lost:", lost)
    w.expect(not lost, f"all versions kept, lost {lost}"); w.expect(w.state()["resync"] == "COMPLETED", "resync ran")
    w.expect(w.names(w.local) == w.names(w.remote), "both sides equal")
# ---- a fourth reader: a second target for one folder, more alphabets, stopping the daemon
def fin(w):
    rc.notes(w); rc.errs(w); rc.rawstate(w)
def second_target(w, first, second, r2=None):
    """Fotos is synced with one remote folder; a second job backs the same local folder up to another, still empty one"""
    w.serve("sftp") if not r2 else None
    loc = f"{w.base}/Bilder & Fotos"
    for i in range(1, 9): w.put(loc, f"Ürlaub {i}.jpg", f"p{i}", i)
    a = {"local": "Bilder & Fotos", "rclone_remote": "r", "remote": first, "schedule": "0 3 1 1 *"}
    w.cfg["sync_jobs"] = {"fotos": a}
    os.makedirs(f"{w.remote_root}/{first}", exist_ok=True); w.cli("sync"); w.cli("sync")
    w.expect(len(w.names(f"{w.remote_root}/{first}")) == 8, "job 1 works")
    if r2: w.rclone_conf += r2; os.makedirs("/t/zweite", exist_ok=True)
    w.cfg["sync_jobs"]["zweite sicherung"] = {**a, "remote": second, "rclone_remote": "zweite" if r2 else "r"}
    tgt = "/t/zweite" if r2 else f"{w.remote_root}/{second}"
    os.makedirs(tgt, exist_ok=True)
    w.cli("sync"); w.cli("sync"); print("LIST", rc.listings(w)); fin(w)
    w.expect(len(w.names(tgt)) == 8, f"the second job fills its empty remote folder, has {len(w.names(tgt))}")
@case
def second_sub(w): second_target(w, "Archiv/Fotos", "Fotos")
@case
def second_sub_rev(w): second_target(w, "Fotos", "Sicherung/Fotos")
@case
def second_root(w): second_target(w, "Fotos", "", "\n[zweite]\ntype = alias\nremote = /t/zweite\n")
@case
def second_sub_daemon(w):
    """second_sub with the daemon, three asked runs of the new job"""
    w.serve("sftp"); loc = f"{w.base}/Fotos"
    for i in range(1, 9): w.put(loc, f"Ürlaub {i}.jpg", f"p{i}", i)
    a = {"local": "Fotos", "rclone_remote": "r", "remote": "Archiv/Fotos", "schedule": "0 3 1 1 *"}
    os.makedirs(f"{w.remote_root}/Archiv/Fotos"); os.makedirs(f"{w.remote_root}/Fotos"); w.cfg["sync_jobs"] = {"fotos": a}; w.cli("sync")
    w.cfg["sync_jobs"]["zweite"] = {**a, "remote": "Fotos"}; w.daemon()
    for _ in range(3): subprocess.run(["rclone-bisync-manager", "add-sync", "zweite"], env=w.env); w.idle()
    w.stop(); fin(w); w.expect(len(w.names(f"{w.remote_root}/Fotos")) == 8, "the second job fills its empty remote folder")
@case
def second_other_remote(w):
    """two different remotes, the same folder name on both"""
    second_target(w, "Fotos", "Fotos", "\n[zweite]\ntype = alias\nremote = /t/zweite2\n") if os.makedirs("/t/zweite2/Fotos") or not os.path.exists("/t/zweite") and not os.symlink("/t/zweite2/Fotos", "/t/zweite") else None
@case
def second_sub_resync(w):
    """second_sub, then the advice of the message is followed"""
    second_target(w, "Archiv/Fotos", "Fotos"); w.failed.clear()
    w.cli("sync", "zweite sicherung", "--resync", "zweite sicherung"); w.cli("sync"); fin(w)
    w.expect(len(w.names(f"{w.remote_root}/Fotos")) == 8, "filled after the resync by hand")
@case
def stop_cpulimit(w):
    shutil.copy("/opt/cpulimit-debian", "/usr/local/bin/cpulimit"); w.cfg["max_cpu_usage_percent"] = 5; stop_ordinary(w)
    w.expect(not w.procs("rclone"), "no process left")
def newjob(w, a, b):
    for i in range(1, 9): w.put(f"{w.remote_root}/{b}", f"p{i}", f"p{i}", i)
    w.serve("sftp")
    w.local, w.remote = f"{w.base}/{a}", f"{w.remote_root}/{a}"; w.job.update(local=a, remote=a)
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02}", i)
    w.cli("sync"); w.cli("sync"); w.cfg["sync_jobs"]["two"] = {**w.job, "local": b, "remote": b}
    w.cli("sync"); w.cli("sync"); print("LIST", os.path.isdir("/t/home/.cache/rclone/bisync") and rc.listings(w)); fin(w)
    n = w.names(f"{w.base}/{b}") if os.path.isdir(f"{w.base}/{b}") else []
    w.expect(len(n) == 8, f"the new job {b} brings its 8 files, has {len(n)}")
@case
def new_csharp(w): newjob(w, "Projekte/C++", "Projekte/C#")
@case
def new_hindi(w): newjob(w, "दादा", "दादी")
@case
def new_thai(w): newjob(w, "งาน/ปี", "งาน/ปู")
@case
def new_emoji(w): newjob(w, "📷 2024", "🎵 2024")
@case
def new_greek(w): newjob(w, "Έγγραφα", "Φωτογραφίες")
def filt(w, one, two):
    open("/t/all.txt", "w").write("- *.tmp\n"); open("/t/job.txt", "w").write("- f01\n")
    # rclone gets both; the last one (the job's) counts
    w.cfg["resync_options"][one] = "/t/job.txt"; w.cfg["bisync_options"][one] = "/t/job.txt"
    w.job["resync_options"] = {two: "/t/all.txt"}; w.job["bisync_options"] = {two: "/t/all.txt"}
    w.seed(); w.both_changed(older="remote"); w.both_changed("f02", older="remote"); w.sync("--resync", "job"); fin(w)
@case
def filters_two_spellings(w): filt(w, "filters-file", "filters_file")
@case
def filters_one_spelling(w): filt(w, "filters_file", "filters_file")
@case
def stop_ordinary(w):
    w.seed(); w.slow(); w.put(w.local, "big.dat", "big l", 60, 9_000_001)
    w.daemon(); w.ask(wait=False); w.wait_transfer(); w.stop(); fin(w)
    w.expect("ailed" not in w.read(NOTE), "a normal stop is not told as a failure")
    w.expect(w.state()["sync"] != "FAILED", "a normal stop is no failed sync"); w.slow(False); w.sync(); w.sync()
    w.expect(w.state()["sync"] == "COMPLETED" and "big.dat" in w.names(w.remote), "goes on")
@case
def stop_resync_run(w):
    """stopped in the resync call itself (first sync, only one side has the file)"""
    w.slow(); w.put(w.local, "big.dat", "big l", 60, 9_000_001)
    w.daemon(); w.ask(wait=False); w.wait_transfer(); w.stop(); fin(w)
    w.expect("FAILED" not in w.read(NOTE) and "ailed" not in w.read(NOTE), "a normal stop is not told as a failure"); w.slow(False); w.sync(); w.sync()
    w.expect(w.state()["sync"] == "COMPLETED" and "big.dat" in w.names(w.remote), "goes on")
@case
def double_ctrl_c(w):
    shutil.copy("/opt/cpulimit-fedora", "/usr/local/bin/cpulimit")
    w.seed(); w.cfg["max_cpu_usage_percent"] = 5; w.cfg["rclone_options"]["checksum"] = None; bad = 0
    def rcl(): return [(p, open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()[0]) for p, c in w.procs("rclone") if c[0].endswith("rclone")]
    for i in range(7):
        w.put(w.local, f"new{i}", f"new{i}", 50 + i, 25_000_000); p = w.cli("sync", "job", wait=False)
        for _ in range(300):
            if any("bisync" in c for _, c in w.procs("rclone") if c and c[0].endswith("rclone")): break
            time.sleep(.05)
        time.sleep(1 + i * .13); p.send_signal(signal.SIGINT); time.sleep([.02, .1, .2, .25, .26, .3, .5][i]); p.send_signal(signal.SIGINT); p.communicate()
        time.sleep(3); a = rcl(); time.sleep(1); b = rcl(); lim = w.procs("cpulimit"); print("  round", i, a, b, len(lim))
        if a and b and all(s == "T" for _, s in a + b) and not lim: bad += 1
        for q, _ in b: os.kill(q, 9)
        for q, _ in lim: os.kill(q, 9)
        for l in rc.listings(w):
            if l.endswith(".lck"): os.remove(l)
        for d in (w.local, w.remote):
            for n in w.names(d):
                if n.startswith("new"): os.remove(f"{d}/{n}")
    w.expect(not bad, f"no rclone left frozen after two Ctrl-C, {bad} of 7")
if __name__ == "__main__":
    if sys.argv[1] == "--list": print(*T.CASES); sys.exit()
    w = World(sys.argv[2]); prog(w, PROG)
    try: T.CASES[sys.argv[1]](w)
    except Exception as e:
        import traceback; traceback.print_exc(file=sys.stdout); w.failed.append(f"THE TRIAL ITSELF BROKE: {type(e).__name__} {e}")
    w.verdict(sys.argv[1])
