import concurrent.futures,gzip,hashlib,html,json,os,re,subprocess,sys,tempfile,time,urllib.parse,urllib.request
ids=json.load(open("ids.json")); codes={}
for site in {s for s,_,_ in ids}:
    some=[str(i) for s,i,_ in ids if s==site]
    u=f"https://api.stackexchange.com/2.3/questions/{';'.join(some)}?"+urllib.parse.urlencode({"site":site,"pagesize":100,"filter":"withbody"})
    with urllib.request.urlopen(urllib.request.Request(u,headers={"Accept-Encoding":"gzip"}),timeout=30) as r: d=json.loads(gzip.decompress(r.read()))
    print(site,len(d["items"]),"quota",d["quota_remaining"])
    for i in d["items"]:
        b=[html.unescape(re.sub(r"<[^>]+>","",x)) for x in re.findall(r"<pre[^>]*><code[^>]*>(.*?)</code></pre>",i["body"],re.S)]
        codes[site,i["question_id"]]=max(b,key=len)
WRAP='''
import sys,random,json,time
import numpy as np
np.random.seed(0);random.seed(0)
try:
    import torch;torch.manual_seed(0)
except ImportError: pass
names={"__name__":"__main__"};began=time.time();error=None
try: exec(compile(open(sys.argv[1]).read(),"program.py","exec"),names)
except BaseException as e: error=f"{type(e).__name__}: {e}"[:200]
bad={}
for k,v in names.items():
    if k.startswith("__"): continue
    try:
        if hasattr(v,"detach"): v=v.detach().numpy()
        a=np.asarray(v,dtype=float)
        if a.size and (not np.isfinite(a).all() or abs(a).max()>1e6): bad[k]=[str(a.shape),float(np.isnan(a).mean()),float(np.nanmax(abs(a))) if not np.isnan(a).all() else None]
    except Exception: pass
print("\\n@@"+json.dumps([round(time.time()-began,1),error,bad]))
'''
open("/tmp/wrap.py","w").write(WRAP)
def one(x):
    site,i,sha=x; code=codes.get((site,i))
    if code is None: return x,"gone","",""
    same=hashlib.sha256(code.encode()).hexdigest()==sha
    d=tempfile.mkdtemp(); open(d+"/p.py","w").write(code)
    try: r=subprocess.run([sys.executable,"/tmp/wrap.py","p.py"],cwd=d,capture_output=True,text=True,timeout=150,env={"PATH":os.environ["PATH"],"HOME":d,"MPLBACKEND":"Agg","OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1"},stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e: return x,f"same={same} TIMEOUT",(e.stdout or b"").decode()[-300:],(e.stderr or b"").decode()[-300:]
    out,_,said=r.stdout.rpartition("\n@@"); return x,f"same={same} {said.strip()[:900]}",out[:150]+" ... "+out[-350:],r.stderr[-250:]
with concurrent.futures.ThreadPoolExecutor(4) as pool:
    res=list(pool.map(one,ids))
for x,a,b,c in res: print("\n##",x[0],x[1],a); print("out:",b.replace("\n"," / ")); print("err:",c.replace("\n"," / "))
