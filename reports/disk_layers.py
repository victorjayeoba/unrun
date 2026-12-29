"""How much of the pool a machine keeps when it writes one small file between points,
and only its newest point is kept. The worker's journal says how many layers its disk
has, so it is read with sudo. It needs only the virtax SDK."""

import re
import subprocess
import time

import virtax

ROUNDS = 100

client = virtax.Client()


def used():
    return sum(volume.used for volume in client.cluster.pool().volumes) // 2**20


def frozen_layers(disk):
    """The layers of `disk` frozen so far that are whole in the pool, and their places."""
    journal = subprocess.run(
        ["sudo", "journalctl", "-u", "virtax-*", "--no-pager", "-o", "cat"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    layers = dict(
        re.findall(
            rf"a frozen layer is whole in the pool layer=({disk}\.\w+).*? places=(\d+)",
            journal,
        )
    )
    return len(layers), sum(map(int, layers.values()))


def rounds(name, script):
    of = client.machine.create(
        client.image.oci("docker.io/library/python:3.12-slim"),
        name=name,
        cpus=1,
        memory=virtax.GiB // 2,
        command=["sleep"],
        args=["infinity"],
        wait=True,
    ).machine
    disk = client.machine.get(of).shape.devices[0].disk
    start, kept = used(), None
    for n in range(1, ROUNDS + 1):
        with client.inside.exec(of, ["sh", "-c", script]) as command:
            command.end()
            for _ in command:
                pass
        point = client.machine.capture(of, name=f"{name}-{n}")
        while not client.point.get(point).ready:
            time.sleep(0.02)
        if kept:
            client.point.remove(kept)
        kept = point
        if n % 25 == 0:
            time.sleep(3)
            print(f"| {name} | {n} points taken, 1 kept | {used() - start} MiB |")
    client.point.remove(kept)
    for seconds in (10, 30):
        time.sleep(seconds)
    print(f"| {name} | no point left, 40 s later | {used() - start} MiB |")
    layers, places = frozen_layers(disk)
    client.machine.stop(of, force=True, wait=True)
    time.sleep(2)
    client.machine.remove(of, disks="all")
    time.sleep(10)
    print(f"| {name} | the machine and its disk removed | {used() - start} MiB |")
    print(
        f"{name}: {layers} layers of its disk were frozen, {places} places", flush=True
    )


print("| Machine | After | Pool used, above the start |")
print("|---|---|---|")
rounds("writes-nothing", "true")
rounds("writes-4-kib", "head -c 4096 /dev/urandom > /root/out; sync /root/out")
