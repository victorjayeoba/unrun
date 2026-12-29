"""How much of the pool a machine keeps when it writes one small file between points,
and only its newest point is kept. It needs only the virtax SDK."""

import time

import virtax

ROUNDS = 40

client = virtax.Client()


def machine(name):
    return client.machine.create(
        client.image.oci("docker.io/library/python:3.12-slim"),
        name=name,
        cpus=1,
        memory=virtax.GiB,
        command=["sleep"],
        args=["infinity"],
        wait=True,
    ).machine


def rounds(name, script):
    of = machine(name)
    used = lambda: sum(v.used for v in client.cluster.pool().volumes) // 2**20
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
        if n % 10 == 0:
            time.sleep(3)
            print(f"| {name} | {n} points taken, 1 kept | {used() - start} MiB |")
    client.point.remove(kept)
    time.sleep(20)
    print(f"| {name} | all points removed, 20 s later | {used() - start} MiB |")
    disks = [client.disk.get(disk.disk) for disk in client.machine.get(of).disks]
    print(name, "disks:", disks, flush=True)
    client.machine.stop(of, force=True, wait=True)
    time.sleep(2)
    client.machine.remove(of, disks="all")
    time.sleep(10)
    print(f"| {name} | the machine removed | {used() - start} MiB |", flush=True)


print("| Machine | After | Pool used, above the start |")
print("|---|---|---|")
rounds("writes-nothing", "true")
rounds("writes-4-kib", "head -c 4096 /dev/urandom > /root/out; sync /root/out")
