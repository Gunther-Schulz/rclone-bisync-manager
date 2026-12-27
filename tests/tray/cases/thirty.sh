python3 - <<P
import yaml, os
c=yaml.safe_load(open("$CFG"))
c["sync_jobs"]={f"project {i:02}":dict(local=f"p{i:02}",rclone_remote="cloud",remote=f"p{i:02}") for i in range(30)}
for i in range(30):
    for side in ("$D/local", "$D/cloud"):
        os.makedirs(f"{side}/p{i:02}", exist_ok=True)
        for n in range(4): open(f"{side}/p{i:02}/{n}.txt","w").write(str(n))
yaml.safe_dump(c,open("$CFG","w"))
P
tray; sleep 4; shot unscheduled; win click "Sync all"; sleep 1.5; shot queue; sleep 9; rm "$D"/local/p17/[1-3].txt; win click "project 17/Sync now"; sleep 5; shot trouble; openmenu; shot menu; closemenu
