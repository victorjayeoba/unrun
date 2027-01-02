import concurrent.futures,gzip,html,json,os,re,subprocess,sys,tempfile,time,urllib.request
bugs=json.load(open("bugs.json")); codes={}
for site in {b["site"] for b in bugs}:
    some=[str(b["id"]) for b in bugs if b["site"]==site]
    with urllib.request.urlopen(f"https://api.stackexchange.com/2.3/questions/{';'.join(some)}?site={site}&pagesize=100&filter=withbody",timeout=30) as r: d=json.loads(gzip.decompress(r.read()))
    for i in d["items"]:
        codes[i["question_id"]]=max((html.unescape(re.sub(r"<[^>]+>","",x)) for x in re.findall(r"<pre[^>]*><code[^>]*>(.*?)</code></pre>",i["body"],re.S)),key=len)
SEED="import random\nimport numpy as np\nrandom.seed(0)\nnp.random.seed(0)\n"
here=os.getcwd()
def one(x):
    b,c=x; d=tempfile.mkdtemp(); began=time.time()
    json.dump({"code":codes[b["id"]],"seed":SEED+("import torch\ntorch.manual_seed(0)\n" if "torch" in b["needs"] else ""),"function":b["function"],"value":b["value"],"condition":c},open(d+"/asked.json","w"))
    r=subprocess.run([sys.executable,here+"/traced.py"],cwd=d,capture_output=True,text=True,timeout=900,env={"PATH":os.environ["PATH"],"HOME":d,"MPLBACKEND":"Agg"},stdin=subprocess.DEVNULL)
    got=open(d+"/traced.json").read() if r.returncode==0 else r.stderr[-400:]
    line=""
    try: line=codes[b["id"]].splitlines()[json.loads(got)["line"]-1].strip()
    except Exception: pass
    return b["site"][:5],b["id"],c,round(time.time()-began,1),got,line
with concurrent.futures.ThreadPoolExecutor(4) as pool:
    for r in pool.map(one,[(b,c) for b in bugs for c in b["asked"]]): print("@@",*r,sep=" | ",flush=True)
