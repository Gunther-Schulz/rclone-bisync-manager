# A hidden desktop to try the program on

Everything on it is made up: files, folders, cloud, server. It cannot reach your real files or your running programs.


    export OUT=/some/folder LIMIT=3600        # QT=/venv/with/PySide6 where the system has none
    tests/tray/live.sh start scene-user &     # wait 60 seconds; lives for LIMIT seconds
    tests/tray/live.sh do 'win; shot a'       # run commands in it; pictures land in $OUT/scene-user/shots

For a reader who is to use the program like an ordinary user: give them a copy of the program, README, `tests/tray` and this page, and ask them not to
read `cases/scene-user.sh`, which says what is wrong with the jobs.

You are a person with this program on your computer. Seven folders are synced with a cloud, or with an office server.

| Command | What it does |
|---|---|
| `win` | prints what the program's window shows |
| `win click NAME`, `win click photos/NAME` | presses a button (the second form: the one in the box of `photos`) |
| `win type TEXT`, `key Tab Return ctrl+c` | writes, presses keys |
| `shot NAME` | takes a picture of the screen |
| `openmenu`, `menu`, `menu click "Open Rclone Bisync Manager"`, `closemenu` | the icon's menu |
| `notes` | notifications on the screen; `closemenu` also clears them |
| `rclone-bisync-manager-tray &` | opens the program like the applications menu does |
| `server on`, `server off` | the office server |

The synced folders are in `/tmp/t/data/local`, the cloud in `/tmp/t/data/cloud`, the office server in `/tmp/t/data/office`, a USB stick that
was taken out in `/tmp/t/data/usb-stick`, the settings in `/tmp/t/home/.config/rclone-bisync-manager/config.yaml` (`$CFG`). README: `README.md` of this repo.
To begin without any settings, as after an installation: move `$CFG` away, then stop and start the program.
