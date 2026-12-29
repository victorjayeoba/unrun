"""What fills the room as one notebook is rewound again and again. Usage: room.py KIND"""
import sys, time
from pathlib import Path
R = Path(__file__).parent.parent
sys.path[:0] = [str(R / "bench"), str(R / "tests")]
import virtax
import work
from helpers import connect_client, free_endpoints, reply_for, run, running, start
from unrun import proxy as proxy_module
from unrun.proxy import Proxy
from unrun.tree import Tree
from unrun.vm import VirtaxMachines

kind = sys.argv[1]
code = Path(work.__file__).read_text()
if kind == "nofile":
    code = code.replace("        os.write(self.file, name.encode())\n", "")
machines, cluster, listen = VirtaxMachines(), virtax.Client(), free_endpoints()
proxy = Proxy(machines, Tree(), b"k", listen, "why")
gave_up, held = proxy._give_up_points, proxy._hold_too_much
if kind == "early":
    async def early():
        used = await proxy._vm(machines.pool_used)
        proxy._floor = min(proxy._floor, used)
        return used > 0.4 and used - proxy._floor > proxy._fair_share()
    proxy._hold_too_much = early
async def told():
    print("   gives up from", figures(), flush=True)
    did = await gave_up()
    print("   to           ", figures(), did, flush=True)
    return did
proxy._give_up_points = told

def figures():
    t, p = cluster.cluster.totals(), cluster.cluster.pool()
    used, size = (sum(getattr(v, k) for v in p.volumes) for k in ("used", "size"))
    m = 2**20
    points = [x.name.split("-", 1)[1] for x in cluster.point.list()]
    return (f"share {machines.pool_used():.3f} pool {used // m} of {size // m} (reserve {p.reserve // m}) "
            f"totals pool {t.pool_used // m} memory {t.memory_used // m} of {t.memory // m} "
            f"floor {proxy._floor:.3f} machines {len(cluster.machine.list())} points {len(points)}")

CELL = '''
work = Work(%d, "work.bin")
while True:
    work.step()
    time.sleep(0.01)
'''
with running(proxy):
    client = connect_client(listen, key="k")
    run(client, code)
    for n in range(1, 41):
        cell = start(client, CELL % n)
        time.sleep(11.5)
        undo = start(client, "%unrun 0.5s")
        said = reply_for(client, cell).get("evalue")
        reply_for(client, undo)
        shown = run(client, "len(work.parts())", 60).replace("\n", " | ")
        print(n, said, "::", shown[-230:], flush=True)
        print("  ", figures(), flush=True)
    client.stop_channels()
