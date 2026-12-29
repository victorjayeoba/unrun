"""What a capture does to a running machine whose disk waits for room in the pool.

Made for a pool of 8 GiB on one worker. It needs only the virtax SDK."""

import threading
import time
from itertools import pairwise

import virtax

WATCH = 100

client = virtax.Client()


def machine(name):
    return client.machine.create(
        client.image.oci("docker.io/library/python:3.12-slim"),
        name=name,
        cpus=2,
        memory=virtax.GiB,
        command=["sleep"],
        args=["infinity"],
        wait=True,
    ).machine


def start(of, script):
    return client.inside.exec(of, ["sh", "-c", script])


def waiting(of):
    return client.machine.get(of).waiting


ticks = []


def listen(command):
    for event in command:
        if isinstance(event, virtax.Output):
            ticks.append(time.monotonic())


def longest_silence(since):
    seen = [since, *(tick for tick in ticks if tick > since), time.monotonic()]
    return max(later - earlier for earlier, later in pairwise(seen))


def report(what, since):
    print(f"| {what} | {longest_silence(since):.1f} s |", flush=True)


filler, watched = machine("filler"), machine("watched")
clock = "import time\nwhile True: print('tick', flush=True); time.sleep(0.1)"
ticker = client.inside.exec(watched, ["python", "-u", "-c", clock])
threading.Thread(target=listen, args=(ticker,), daemon=True).start()

print("| The watched machine, which prints every 0.1 s | Longest silence |")
print("|---|---|")
since = time.monotonic()
time.sleep(5)
report("nothing happens, 5 s", since)

filling = start(filler, "cat /dev/urandom > /root/fill")
while not waiting(filler):
    time.sleep(0.5)
pool = client.cluster.pool()
print("filler waits:", waiting(filler))
print(
    "pool:",
    [(v.used // 2**20, v.size // 2**20) for v in pool.volumes],
    "MiB used and in all,",
    pool.reserve // 2**20,
    "MiB kept",
)

since = time.monotonic()
point = client.machine.capture(watched, name="before")
while not client.point.get(point).ready and time.monotonic() < since + 30:
    time.sleep(0.05)
time.sleep(2)
report("a capture while its own disk waits for nothing", since)

writing = start(watched, "head -c 256M /dev/urandom > /root/out; sync")
while not waiting(watched):
    time.sleep(0.5)
since = time.monotonic()
time.sleep(20)
report("its disk waits for room, 20 s, no capture", since)

since = time.monotonic()
point = client.machine.capture(watched, name="stuck")
said = None
while time.monotonic() < since + WATCH:
    now = client.machine.get(watched)
    if (now.phase, now.waiting) != said:
        said = now.phase, now.waiting
        print(
            f"{time.monotonic() - since:.0f} s: phase={said[0]} waiting={said[1]}",
            flush=True,
        )
    time.sleep(1)
report(f"its disk waits for room and a capture is asked, {WATCH} s", since)
inside = [tick - since for tick in ticks if tick > since]
gaps = [(a, b) for a, b in zip([0, *inside], [*inside, WATCH]) if b - a > 1]
print("silent from, to:", [(round(a, 1), round(b, 1)) for a, b in gaps])
print("the point:", client.point.get(point))

since = time.monotonic()
client.machine.stop(filler, force=True, wait=True)
time.sleep(2)
client.machine.remove(filler, disks="all")
while not client.point.get(point).ready and time.monotonic() < since + 60:
    time.sleep(0.2)
print(
    f"{time.monotonic() - since:.0f} s after the filler was told to go:",
    client.point.get(point),
    waiting(watched),
    flush=True,
)
