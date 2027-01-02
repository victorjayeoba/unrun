import sys
import time

import virtax
from record_page import MODEL, Take
from run import notebook



def used(client=virtax.Client()):
    totals, pool = client.cluster.totals(), client.cluster.pool()
    held = min(totals.pool_used, totals.memory_used)
    volumes = sum(v.used for v in pool.volumes) / 2**30
    points, machines = len(client.point.list()), len(client.machine.list())
    return (
        f"share {held * totals.workers / totals.memory:.3f}  pool {totals.pool_used / 2**30:.2f}"
        f"  memory {totals.memory_used / 2**30:.2f}  volumes {volumes:.2f}"
        f"  points {points}  machines {machines}"
    )


with notebook() as client:
    take = Take(client)
    take.run(MODEL)
    print("before", used(), flush=True)
    training = take.start("train(rate=0.02, grow=1.002, steps=1800)")
    for _ in range(60):
        take.listen(5, training)
        print("  training", used(), flush=True)
        if "ended" in take._cells[training]:
            break
    time.sleep(3)
    print("after training", used(), flush=True)
    if sys.argv[1] == "try":
        print(take.run("%%try loss > 10\nrate = rate / 2\nrate = rate / 10\ngrow = 1", 300))
        for _ in range(4):
            print("after try", used(), flush=True)
            time.sleep(2)
        print(take.run("%switch try-2"))
        print("after switch", used(), flush=True)
    print(take.run("step, float(loss)"))
    print("next cell", used(), flush=True)
    print(take.run("step, float(loss)"))
    time.sleep(3)
    print("end", used(), flush=True)
