"""What unrun costs, measured on real virtax. Usage: bench/run.py [cells undo ...]"""

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import virtax
from jupyter_client import KernelManager

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "tests"))

from helpers import (  # noqa: E402
    connect_client,
    free_endpoints,
    reply_for,
    run,
    running,
    start,
)

from unrun.proxy import Proxy  # noqa: E402
from unrun.tree import Tree  # noqa: E402
from unrun.vm import VirtaxMachines  # noqa: E402

RESULTS = ROOT / "bench/results"
MIB = 2**20
HOLD = (
    "import numpy as np, time; data = None; "
    "data = np.random.default_rng(0).integers(0, 200, {}, np.uint8)"
)
# These time themselves, because the time outside has the snapshot before it in it.
TIMED = "import time; t = time.perf_counter(); {}; print(time.perf_counter() - t)"
MAKE = TIMED.format(HOLD.format(500 * MIB))
REWRITE = TIMED.format("data += 1")
TRAIN = """
import time
import numpy as np
random = np.random.default_rng(0)
inputs = random.normal(size=(20_000, 200))
wanted = inputs @ random.normal(size=200)
weights, steps, began = np.zeros(200), 0, time.perf_counter()
while time.perf_counter() - began < SECONDS:
    weights -= 0.001 * inputs.T @ (inputs @ weights - wanted) / len(inputs)
    steps += 1
print(steps / SECONDS)
"""


def seconds(call, *args):
    began = time.perf_counter()
    said = call(*args)
    return time.perf_counter() - began, said


def taken_back(client, cell, command):
    undo = start(client, command)
    ended = reply_for(client, cell)
    assert ended["ename"] == "Rewound", ended
    assert reply_for(client, undo)["status"] == "ok"
    return ended["evalue"]


@contextmanager
def notebook():
    """A kernel as Jupyter starts it."""
    manager = KernelManager(kernel_name="unrun")
    manager.start_kernel()
    client = manager.client()
    client.start_channels()
    client.wait_for_ready(timeout=60)
    try:
        yield client
    finally:
        client.stop_channels()
        manager.shutdown_kernel()


@contextmanager
def plain(name):
    """The same kernel in the same machine, without unrun in between."""
    machines = VirtaxMachines()
    machine = machines.create_kernel(name, "k")
    client = connect_client(machines.connect(machine), key="k")
    try:
        yield client
    finally:
        client.stop_channels()
        machines.remove_kernel(name)


def cells():
    """What the points after cells cost the cells."""
    rows = {}
    for kind, kernel in (("without unrun", plain("bench-cells")), ("", notebook())):
        with kernel as client:
            run(client, "import time")
            # Each has to wait for the snapshot after the one before it.
            small = [seconds(run, client, "x = 1")[0] for _ in range(31)][1:]
            rows[f"a small cell {kind}".strip()] = small
            make, behind, rewrite = [], [], []
            for _ in range(4):
                make.append(float(run(client, MAKE, 120).split()[-1]))
            for _ in range(6):
                behind.append(seconds(run, client, "x = 1")[0])
                # A notice about points may come before it.
                rewrite.append(float(run(client, REWRITE, 60).split()[-1]))
            rows[f"making 500 MiB of new data {kind}".strip()] = make
            rows[f"a small cell behind 500 MiB of new data {kind}".strip()] = behind
            rows[f"rewriting 500 MiB {kind}".strip()] = rewrite
    return rows


def undo():
    """From %unrun to its answer, when the kernel is ready for the next cell."""
    rows = {}
    with notebook() as client:
        for what, before in (("", "v = 0"), (" with 1 GiB held", HOLD.format(2**30))):
            run(client, before, 60)
            # Until that is stored, which no undo has to wait for in the runs below.
            time.sleep(10)
            took = []
            for n in range(10):
                run(client, f"v = {n}")
                took.append(seconds(run, client, "%unrun")[0])
            rows[f"%unrun{what}"] = took
        took = []
        for _ in range(5):
            cell = start(client, "while True: pass")
            time.sleep(1)
            took.append(seconds(taken_back, client, cell, "%unrun")[0])
        rows["%unrun of a cell that still runs"] = took
    return rows


def inside():
    """What a point every 10 s costs a training loop, and going back into it."""
    train = TRAIN.replace("SECONDS", "35")
    with plain("bench-inside") as client:
        without = [float(run(client, train, 60)) for _ in range(3)]
    with notebook() as client:
        steps = [float(run(client, train, 60)) for _ in range(3)]
        back = []
        for _ in range(5):
            cell = start(client, TRAIN.replace("SECONDS", "300"))
            time.sleep(13)
            took, said = seconds(taken_back, client, cell, "%unrun 1s")
            assert "inside cell" in said, said
            back.append(took)
    return {
        "steps/s without unrun": without,
        "steps/s": steps,
        "%unrun into a cell that still runs": back,
    }


def branch():
    """From the command to its answer."""
    rows = {"%branch": [], "%switch": []}
    with notebook() as client:
        run(client, "v = 0")
        for n in range(20):
            rows["%branch"].append(seconds(run, client, f"%branch b{n}")[0])
            run(client, f"v = {n}")
            rows["%switch"].append(seconds(run, client, "%switch main")[0])
            # A notice about points may come before it.
            said = run(client, "v")
            assert said.split()[-1] == "0", said
    return rows


def sleep():
    """An idle kernel that holds 1 GiB."""
    rows = {"the first cell after sleep": [], "MiB given back": []}
    listen, cluster = free_endpoints(), virtax.Client()
    name = "bench-sleep"
    proxy = Proxy(VirtaxMachines(), Tree(), b"k", listen, name, idle_after=5)
    with running(proxy):
        client = connect_client(listen, key="k")
        run(client, HOLD.format(2**30), 60)
        for _ in range(4):
            awake = available_mib()
            while cluster.machine.get(proxy._machine).phase != "hibernated":
                time.sleep(0.2)
            time.sleep(2)
            rows["MiB given back"].append(available_mib() - awake)
            rows["the first cell after sleep"].append(
                seconds(run, client, "int(data[0])", 60)[0]
            )
        client.stop_channels()
    return rows


def forks():
    """What more kernels from one point cost, once each has read all of its data."""
    kinds = {
        "one array of 512 MiB": (HOLD.format(512 * MIB), "int(data.sum())"),
        # 24 bytes for a number and 8 in the list. To read it writes its reference count.
        "512 MiB of Python objects": (
            f"data = [float(n) for n in range({16 * MIB})]",
            "sum(data)",
        ),
    }
    machines, rows = VirtaxMachines(), {}
    for kind, (make, read) in kinds.items():
        machine = machines.create_kernel("bench-forks", "k")
        client = connect_client(machines.connect(machine), key="k")
        run(client, make, 60)
        expected = run(client, read, 60)
        point = machines.capture(machine, "bench-forks")
        machines.settle(point)
        run(client, read, 60)
        time.sleep(5)
        before = available_mib()
        for n in range(1, 9):
            fork = machines.start_from(point, f"bench-forks-{n}")
            client = connect_client(machines.connect(fork), key="k")
            said = run(client, read, 60)
            assert said == expected, f"{said!r} is not {expected!r} in number {n}"
            if n in (1, 4, 8):
                time.sleep(2)
                rows[f"MiB for {n} more, {kind}"] = [before - available_mib()]
        machines.remove_kernel("bench-forks")
        time.sleep(5)
    return rows


def available_mib():
    with open("/proc/meminfo") as meminfo:
        lines = dict(line.split(":") for line in meminfo)
    return int(lines["MemAvailable"].split()[0]) // 1024


def host():
    def said(*command):
        return subprocess.run(command, capture_output=True, text=True).stdout.strip()

    cpu = json.loads(said("lscpu", "--json"))["lscpu"]
    memory = Path("/proc/meminfo").read_text().split()[1]
    return {
        "cpu": next(row["data"] for row in cpu if row["field"] == "Model name:"),
        "cpus": os.cpu_count(),
        "memory_gib": round(int(memory) / MIB, 1),
        # A virtual machine itself, so unrun's machines run inside another one.
        "nested": said("systemd-detect-virt", "--vm") != "none",
        "kernel": os.uname().release,
        "virtax": virtax.__version__,
        "commit": said("git", "-C", str(ROOT), "rev-parse", "HEAD"),
        "run": os.environ.get("RUN_URL"),
    }


BENCHES = {
    bench.__name__: bench for bench in (cells, undo, inside, branch, sleep, forks)
}


def main():
    RESULTS.mkdir(exist_ok=True)
    for name in sys.argv[1:] or BENCHES:
        print(f"\n== {name}: {BENCHES[name].__doc__}", flush=True)
        rows = {
            what: [round(sample, 4) for sample in samples]
            for what, samples in BENCHES[name]().items()
        }
        result = {"about": BENCHES[name].__doc__, "host": host(), "rows": rows}
        (RESULTS / f"{name}.json").write_text(json.dumps(result, indent=2) + "\n")
        for what, samples in rows.items():
            print(f"{what}: {samples}", flush=True)


if __name__ == "__main__":
    main()
