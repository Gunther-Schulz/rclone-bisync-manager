"""One run is killed at a chosen moment, by time or at the N-th change in rclone's folder of listings (`#N`), then the lock goes and the job
runs again: is a version lost, does a deleted file come back? In the image of Dockerfile, with trials.py beside it:
python3 kill_points.py OPTS leave|delete|expire VERSION T|#N SEED"""
import sys,os,time,json,signal,glob,random
sys.path.insert(0,"/"); import trials as T
opts,mode,ver,t,seed=sys.argv[1:]; step=t.startswith('#'); t=int(t[1:]) if step else float(t)
class W(T.World):
    pass
w=W("plain"); os.environ["PATH"]
if ver!="1.76": w.env["PATH"]=f"/rc/{ver}:"+w.env["PATH"]
# noexec does not hold for /rc
if "sftp" in opts: w.serve("sftp","--dir-cache-time","1s")
if "example" in opts: w.cfg["rclone_options"].update({"recover":None,"resilient":None,"compare":"size,modtime,checksum","create_empty_src_dirs":None}); w.cfg["bisync_options"].update(T.EXAMPLE["bisync_options"])
if opts!="plain":
    for o in opts.split("+"):
        if o not in ("sftp","example","plain"): w.cfg["rclone_options"][o]=None
w.cfg["rclone_options"]["max_delete"]=60
K=60_000
for k in ("cl","cr","dl","dr","xx","st"):
    for i in range(6): w.put(w.remote,f"{k}{i}",f"{k}{i} first",i,K)
w.sync(); assert w.state()["resync"]=="COMPLETED",w.state()
exp={}
def e(l,d): exp[l]=d
for i in range(6):
    e(f"cl{i}",w.put(w.local,f"cl{i}",f"cl{i} local edit",50+i,K)); e(f"cr{i}",w.put(w.remote,f"cr{i}",f"cr{i} remote edit",50+i,K))
    e(f"nl{i}",w.put(w.local,f"nl{i}",f"nl{i} new local",50+i,K)); e(f"nr{i}",w.put(w.remote,f"nr{i}",f"nr{i} new remote",50+i,K))
    os.remove(f"{w.local}/dl{i}"); os.remove(f"{w.remote}/dr{i}")
    e(f"xx{i} L",w.put(w.local,f"xx{i}",f"xx{i} conflict local",50+i,K)); e(f"xx{i} R",w.put(w.remote,f"xx{i}",f"xx{i} conflict remote",60+i,K))
w.cfg["rclone_options"]["bwlimit"]="1M"; w.cfg["rclone_options"]["transfers"]=1; w.cfg["rclone_options"]["checkers"]=1
if "sftp" in opts: time.sleep(2)
p=w.cli("sync","job",wait=False)
def rc(): return [q for q,c in w.procs("rclone") if len(c)>1 and c[1]=="bisync"]
if step:
    B=f"{w.env['HOME']}/.cache/rclone/bisync/"; sig=lambda: [(x.name,x.stat().st_size) for x in sorted(os.scandir(B),key=lambda x:x.name)]
    for x in glob.glob(B+"*-old")+glob.glob(B+"*-new"): os.remove(x)
    seen=[sig()]; 
    while len(seen)<=t and p.poll() is None:
        try: n=sig()
        except OSError: continue
        if n!=seen[-1]: seen.append(n)
    t=0; os.killpg(os.getpgid(rc()[0]),9) if rc() else None
    print("OUTSTEP",len(seen),[(a.split('.')[-1],b) for a,b in seen[-1]])
t0=time.time()
while not step and not rc() and time.time()-t0<20: time.sleep(.002)
time.sleep(t); alive=bool(rc())
os.kill(p.pid,signal.SIGKILL)
for q in rc(): os.kill(q,signal.SIGKILL)
time.sleep(.5)
B=f"{w.env['HOME']}/.cache/rclone/bisync/"
lck=glob.glob(B+"*.lck"); done=sum(open(f"{s}/{n}","rb").read()==exp[l] for s,n,l in [(w.remote,f"{k}{i}",f"{k}{i}") for k in("cl","nl") for i in range(6)]+[(w.local,f"{k}{i}",f"{k}{i}") for k in ("cr","nr") for i in range(6)] if os.path.exists(f"{s}/{n}"))
left=[x.rsplit(".",1)[1] for x in sorted(glob.glob(B+"*"))]
body=open(lck[0]).read() if lck else ""
# somebody goes on working before the next run
for n,s in (("cr1",w.local),("cl1",w.remote),("nr2",w.local)):
    q=f"{s}/{n}"
    if os.path.exists(q):
        if open(q,"rb").read()==exp[n]: exp.pop(n)      # seen and edited further: the new text takes its place
        e(n+" edited after the kill",w.put(s,n,n+" after the kill",300,K))
os.remove(f"{w.local}/st1"); os.remove(f"{w.remote}/st2")
if lck:
    if mode=="leave": pass
    elif mode=="delete": os.remove(lck[0])
    else:
        try: d=json.loads(body)
        except ValueError: d={}
        if isinstance(d,dict) and "TimeExpires" in d: d["TimeExpires"]="2020-01-01T00:00:00+01:00"; open(lck[0],"w").write(json.dumps(d))
        else: os.remove(lck[0])
del w.cfg["rclone_options"]["bwlimit"]
if "sftp" in opts: time.sleep(2)
st=[]
for _ in range(3):
    r=w.sync(); st.append((r.returncode,"R" if "job: both sides are the same again" in r.said or "resync" in r.said.lower() and "Resync completed" in r.said else "")); 
    if r.returncode==0 and w.state()=={"sync":"COMPLETED","resync":"COMPLETED"}: break
w.sync()
have={}
for r,_,fs in os.walk("/t"):
    for n in fs:
        q=os.path.join(r,n); have.setdefault(open(q,"rb").read(),[]).append(q)
lost=[l for l,d in exp.items() if d not in have]
inbackup=[l for l,d in exp.items() if d in have and not any(q.startswith((w.local+"/",w.remote+"/")) for q in have[d])]
back=[n for n in w.names(w.local) if n[:2] in("dl","dr") and len(n)==3]
same={n:open(f"{w.local}/{n}","rb").read() for n in w.names(w.local)}=={n:open(f"{w.remote}/{n}","rb").read() for n in w.names(w.remote)}
print("OUT",json.dumps(dict(opts=opts,mode=mode,ver=ver,t=t,alive=alive,lock=bool(lck),done=done,left=",".join(sorted(set(left))),runs=st,state=w.state(),lost=lost,backup=inbackup,back=len(back),st=[n in w.names(x) for n in ("st1","st2") for x in (w.local,w.remote)],same=same,parts=[n for n in w.names(w.local)+w.names(w.remote) if "partial" in n or "conflict" in n and n.count("conflict")>1])))
