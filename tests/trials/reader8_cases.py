"""The first files of a job set up empty arrive in a run that does not end well; then a deletion and changes, before the next run."""
import os, sys, time
sys.path.insert(0, "/")
import trials as T
from trials import World, card
def fill(w):
    for i in range(1, 11): w.put(w.remote, f"f{i:02}", f"f{i:02} first", i)
def ww(w): w.cfg["rclone_options"].update(workdir="/t/ww")
T.CASES.clear(); case = T.case
def first(w, how, after=lambda w: None):
    w.daemon(); w.ask(); w.ask(); w.slow(); w.config(); w.cli("daemon", "reload"); fill(w); w.put(w.remote, "big", "big", 50, 4_000_000)
    w.ask(wait=False)
    try: w.wait_transfer()
    except AssertionError: print("  card", card(w)); w.ask(wait=False); w.wait_transfer()
    how(w); w.slow(False); after(w)
def edits(w, run):
    have = w.names(w.local); print("  here:", have); w.expect("f05" in have, "TRIAL: f05 had arrived")
    if "f05" in have: os.remove(f"{w.local}/f05")
    w.want("f02 as changed locally", w.put(w.local, "f02", "f02 newer edit", 200)); w.want("f03 with an older date", w.put(w.local, "f03", "f03 put back from a backup", -500))
    run(); before = card(w); print("  card", before); run(); run()
    back = "f05" in w.names(w.local); print("  f05 back:", back); print("NOTES", w.read("/t/notify.log")[-700:])
    w.expect(not back, "the deleted file stays deleted"); w.stop()
def reload(change):
    def f(w): change(w); w.config(); w.cli("daemon", "reload")
    return f
@case
def cut_by_stop(w): first(w, lambda w: w.stop()); w.config(); edits(w, lambda: (w.daemon() if not w.daemons() else None, w.ask()))
@case
def cut_by_power(w): first(w, lambda w: w.power_cut()); w.config(); edits(w, lambda: (w.daemon() if not w.daemons() else None, w.ask()))
@case
def reload_harmless(w): first(w, reload(lambda w: w.cfg["rclone_options"].update(checkers=3)), lambda w: w.idle()); edits(w, w.ask)
@case
def reload_filter(w): first(w, reload(lambda w: w.cfg["rclone_options"].update(exclude=["*.bak"])), lambda w: w.idle()); edits(w, w.ask)
@case
def reload_workdir(w): first(w, reload(ww), lambda w: w.idle()); edits(w, w.ask)
@case
def well(w): first(w, lambda w: None, lambda w: w.idle()); edits(w, w.ask)
if __name__ == "__main__":
    if sys.argv[1] == "--list": print(*T.CASES); sys.exit()
    w = World(sys.argv[2])
    try: T.CASES[sys.argv[1]](w)
    except Exception as e:
        import traceback; traceback.print_exc(file=sys.stdout); w.failed.append(f"THE TRIAL ITSELF BROKE: {type(e).__name__} {e}")
    w.verdict(sys.argv[1])
