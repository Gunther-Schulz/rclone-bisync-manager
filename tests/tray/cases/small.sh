tray; sleep 4; rbm add-sync photos papers; sleep 4; rm $D/local/photos/photos-[1-7].txt; mv $D/local/papers /tmp/t/away; rbm add-sync photos papers; sleep 3; closemenu
say "the smallest window it allows"; ev "let w=global.display.focus_window; w.move_resize_frame(true,300,60,200,200); let r=w.get_frame_rect(); r.width+'x'+r.height"; sleep 1; ev "let r=global.display.focus_window.get_frame_rect(); r.width+'x'+r.height"; shot small
ev "global.display.focus_window.move_resize_frame(true,200,60,620,420)"; sleep .7; shot medium
say "keyboard alone: from the first page to the question and back"; for i in 1 2 3 4 5 6 7 8; do key Tab; ev "1" >/dev/null; python3 - <<P
import gi; gi.require_version('Atspi','2.0')
from gi.repository import Atspi
Atspi.init(); d=Atspi.get_desktop(0)
def walk(n):
    for i in range(n.get_child_count()):
        c=n.get_child_at_index(i)
        if c is None: continue
        if c.get_state_set().contains(Atspi.StateType.FOCUSED): print('focus:',c.get_role_name(),c.get_name())
        walk(c)
[walk(d.get_child_at_index(i)) for i in range(d.get_child_count()) if 'rclone' in (d.get_child_at_index(i).get_name() or '')]
P
done; shot focus
