"""What the first write of each page costs a machine that runs on after a point.

Run it on the worker, with no other machine there and VIRTAX_API and VIRTAX_API_KEY
set. It reads KVM's counters with sudo. It needs only the virtax SDK."""

import subprocess
import sys
import time

import virtax

MIB = 256
PAGES = MIB * 256
KVM = "/sys/kernel/debug/kvm/"
COUNTERS = ("pf_taken", "remote_tlb_flush")
INSIDE = f"""
import sys, time
size = {MIB} << 20
ones = b"1" * (size >> 12)
pieces = [bytearray(size) for _ in range(3)]
for piece in pieces:
    piece[::4096] = ones
print("filled", flush=True)
for line in sys.stdin:
    what, piece = line.split()
    piece = pieces[int(piece)]
    began = time.monotonic()
    if what == "read":
        piece[::4096]
    else:
        piece[::4096] = ones
    print(time.monotonic() - began, flush=True)
"""


def counters():
    files = [KVM + name for name in COUNTERS]
    return [
        int(line)
        for line in subprocess.check_output(["sudo", "cat", *files], text=True).split()
    ]


def main():
    client = virtax.Client()
    machine = client.machine.create(
        client.image.oci("docker.io/library/python:3.12-slim"),
        name="first-writes",
        cpus=2,
        memory=2 * virtax.GiB,
        command=["sleep"],
        args=["infinity"],
        wait=True,
    ).machine
    program = client.inside.exec(machine, ["python", "-u", "-c", INSIDE])

    def answer():
        said = b""
        while not said.endswith(b"\n"):
            event = next(program)
            if isinstance(event, virtax.Output):
                said += event.bytes
            elif not isinstance(event, virtax.Errors):
                sys.exit(f"the program ended: {event}")
            else:
                print(event.bytes.decode(), file=sys.stderr)
        return said.decode().strip()

    def touch(label, what, piece):
        before = counters()
        program.send(virtax.Chunk(bytes=f"{what} {piece}\n".encode()))
        took = float(answer())
        faults, flushes = (
            (now - then) / PAGES for now, then in zip(counters(), before)
        )
        print(
            f"| {label} | {took:.2f} s | {took / PAGES * 1e6:.0f} µs "
            f"| {faults:.2f} | {flushes:.2f} |",
            flush=True,
        )

    def point(name, stored):
        point = client.machine.capture(machine, name=name)
        while not client.disk.get(point.disks[0].disk).ready:
            time.sleep(0.01)
        while stored and not client.point.get(point).ready:
            time.sleep(0.05)
        if stored:
            time.sleep(5)
        points.append(point)

    points = []
    answer()
    print(
        f"| {MIB} MiB, each page once | Time | A page | Faults a page | Flushes a page |"
    )
    print("|---|---|---|---|---|")
    touch("written, no point yet", "write", 0)
    for n in range(3):
        point(f"first-writes-{n}", stored=True)
        touch("written, not read since the point", "write", 0)
        touch("written again", "write", 0)
        touch("read", "read", 1)
        touch("written after that read", "write", 1)
        point(f"first-writes-{n}-at-once", stored=False)
        touch("written at once after a point", "write", 2)
    program.end()
    for point in points:
        client.point.remove(point)
    client.machine.stop(machine, force=True, wait=True)
    time.sleep(2)
    client.machine.remove(machine, disks="all")


main()
