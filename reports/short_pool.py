"""What a capture does to a running machine whose disk waits for room in the pool.

A program in the machine counts, ten times a second, in memory alone. A machine that
is held still does not count, and goes on from the same number later.

Made for a pool of 8 GiB on one worker. It needs only the virtax SDK."""

import threading
import time
from itertools import pairwise

import virtax

COUNT = """
import itertools, time
for n in itertools.count():
    print(n, flush=True)
    time.sleep(0.1)
"""

client = virtax.Client()
heard = [(time.monotonic(), 0)]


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


def listen(command):
    rest = b""
    for event in command:
        if isinstance(event, virtax.Output):
            *lines, rest = (rest + event.bytes).split(b"\n")
            heard.extend((time.monotonic(), int(line)) for line in lines)


def seen(of):
    now = client.machine.get(of)
    return now.phase, now.waiting


def watch(what, seconds):
    began, counted, said = time.monotonic(), heard[-1][1], []
    while time.monotonic() < began + seconds:
        if not said or said[-1][1] != seen(watched):
            said.append((round(time.monotonic() - began), seen(watched)))
        time.sleep(1)
    if not listening.is_alive():
        raise RuntimeError("nobody listens to the counting machine any more")
    times = [began, *(at for at, _ in heard if at > began), time.monotonic()]
    silence = max(later - earlier for earlier, later in pairwise(times))
    print(
        f"| {what} | {seconds} s | {heard[-1][1] - counted} | {silence:.1f} s |",
        flush=True,
    )
    return said


def capture(name, timeout):
    point, began = client.machine.capture(watched, name=name), time.monotonic()
    while not client.point.get(point).ready:
        if time.monotonic() > began + timeout:
            return f"not ready after {timeout} s"
        time.sleep(0.05)
    return f"ready after {time.monotonic() - began:.1f} s"


filler, watched = machine("filler"), machine("watched")
counting = client.inside.exec(watched, ["python", "-u", "-c", COUNT])
listening = threading.Thread(target=listen, args=(counting,), daemon=True)
listening.start()
time.sleep(2)

print("| The counting machine | For | It counted | Longest silence |")
print("|---|---|---|---|")
watch("nothing happens", 10)

filling = client.inside.exec(filler, ["sh", "-c", "cat /dev/urandom > /root/fill"])
while not client.machine.get(filler).waiting:
    time.sleep(0.5)
before = capture("before", 30)
watch("the pool is full, its own disk waits for nothing", 10)

writing = client.inside.exec(
    watched, ["sh", "-c", "head -c 256M /dev/urandom > /root/out; sync"]
)
while not client.machine.get(watched).waiting:
    time.sleep(0.5)
time.sleep(5)
watch("its disk waits for room", 10)

stuck = client.machine.capture(watched, name="stuck")
said = watch("its disk waits for room and a capture is asked", 95)
point = client.point.get(stuck)
client.point.remove(stuck)
watch("that point is removed", 40)

client.machine.stop(filler, force=True, wait=True)
time.sleep(2)
client.machine.remove(filler, disks="all")
time.sleep(5)
watch("the other machine is gone, so there is room", 10)
after = capture("after", 60)

print("\na capture before its disk waited:", before)
print("the stuck point:", f"ready={point.ready} failed={point.failed}")
print("a capture once there is room:", after)
print("\nwhat the machine said while the capture was asked:")
for at, (phase, waiting) in said:
    print(f"{at} s: phase={phase} waiting={waiting}")
