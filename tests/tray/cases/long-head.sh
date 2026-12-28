# many things to say at once, with long names: the first line of the icon's menu, and the heading of the window
python3 - <<E
import yaml
c=yaml.safe_load(open("$CFG")); n=["a-very-long-name-for-a-sync-job-number-one","another-very-long-name-for-a-job-number-two","third-quite-long-job-name-for-this-place"]
c["sync_jobs"]=dict(zip(n,c["sync_jobs"].values())); yaml.safe_dump(c,open("$CFG","w"),sort_keys=False,allow_unicode=True)
E
tray; sleep 3; rbm add-sync a-very-long-name-for-a-sync-job-number-one another-very-long-name-for-a-job-number-two; sleep 5; rbm daemon pause; touch /tmp/t/slow
win click "a-very-long-name-for-a-sync-job-number-one/Sync"; sleep 1.5; printf 'x: [\n' >> $CFG; rbm daemon reload; sleep 2; win click "third-quite-long-job-name-for-this-place/Sync"; sleep 1.5
win | head -1; shot window; closemenu; openmenu; sleep 1; shot menu; menu | head -1; rm /tmp/t/slow
