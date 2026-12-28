# What is said is said where the person looks: a job that jumps, a config with an error or a warning, a new start (LIMIT=170)
. /tmp/cases/scene-user.sh
down() { python3 - <<'P'
import warnings; warnings.simplefilter('ignore')
import gi; gi.require_version('Atspi','2.0')
from gi.repository import Atspi
Atspi.init(); d=Atspi.get_desktop(0)
def walk(n):
    for i in range(n.get_child_count()):
        c=n.get_child_at_index(i)
        if c: yield c; yield from walk(c)
for a in (d.get_child_at_index(i) for i in range(d.get_child_count())):
    if a and 'rclone' in (a.get_name() or ''):
        for c in walk(a):
            if c.get_role_name()=='scroll bar' and c.get_value_iface(): v=c.get_value_iface(); v.set_current_value(v.get_maximum_value())
P
}
foot() { python3 - <<"P"
import warnings; warnings.simplefilter("ignore")
import gi; gi.require_version("Atspi","2.0")
from gi.repository import Atspi
Atspi.init(); d=Atspi.get_desktop(0)
def walk(n):
    for i in range(n.get_child_count()):
        c=n.get_child_at_index(i)
        if c: yield c; yield from walk(c)
for a in (d.get_child_at_index(i) for i in range(d.get_child_count())):
    if a and "rclone" in (a.get_name() or ""):
        for c in walk(a):
            if c.get_role_name()=="status bar": print("FOOT:", c.get_name(), [x.get_name() for x in walk(c)])
P
}
say "a job at the bottom fails"; rm $D/local/photos/photos-[1-7].txt; down; sleep 1; shot low; win click "photos/Sync now"; sleep 8; foot; shot jumped; closemenu
say "try again, the same again"; win click "photos/Try again"; sleep 7; foot; shot again; closemenu
say "an error in the config, seen from below"; down; sed -i 's/remote: notes, schedule: "0 6/remote: notes, schedule: "0 99/' $CFG; sleep 2; down; win click "Program"; win click "Jobs"; down; sleep 1; win click "Reload config"; sleep 4; shot notice; closemenu
say "a warning"; sed -i 's/"0 99/"0 6/; s/local: notes,/local: scans,/' $CFG; sleep 2; win click "Reload config"; sleep 4; win | sed -n '/dialog/,$p' | cut -c1-300; shot warned; key Escape; sleep 1; win click Program; sleep 1; win | grep "⚠" | cut -c1-200; shot program; win click Jobs
say "while it stops"; win click Program; win click "Stop…"; sleep 1; win click "Stop"; sleep .7; win click Jobs; win | head -14; shot stopping; sleep 25; win | head -5; shot stopped
