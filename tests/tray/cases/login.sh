# The login to a cloud has run out: the button, the question, a made-up login (LIMIT=130)
C=/tmp/t/home/.config/rclone/rclone.conf
python3 - > /tmp/t/login.py <<'Q'
import re
s = open("/tmp/src/tests/trials/trials.py").read()
print(re.search(r"LOGIN_SERVER = '''(.*?)'''", s, re.S)[1])
Q
touch /tmp/t/browser; python3 /tmp/t/login.py & sleep 1
printf '[old]\ntype = drive\nclient_id = a\nclient_secret = b\nauth_url = http://127.0.0.1:8099/auth\ntoken_url = http://127.0.0.1:8099/token\nteam_drive = T1\ntoken = {"access_token":"o","token_type":"Bearer","refresh_token":"r","expiry":"2020-01-01T00:00:00Z"}\n' >> $C
sed -i '0,/rclone_remote: [a-z]*/s//rclone_remote: old/' $CFG; printf 'rclone_options: {retries: 1, low_level_retries: 1}\n' >> $CFG
cp $C /tmp/t/before; tray; sleep 4; rbm add-sync photos; sleep 6; closemenu
say "the card"; win | head -14; shot card
say "the question, and no"; win click "photos/Log in again"; sleep 1; win | tail -7; shot question; key Escape; sleep 1; cmp $C /tmp/t/before && echo unchanged
say "yes"; win click "photos/Log in again"; sleep 1; win click "Open the browser"; sleep 3; tail -2 /tmp/t/opened* 2>/dev/null; ls $(dirname $C); diff /tmp/t/before $C | cut -c1-70; sleep 8; win | head -12; shot after
