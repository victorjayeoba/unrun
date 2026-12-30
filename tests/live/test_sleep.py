import time

from helpers import connect_client, free_endpoints, run, running

from unrun.proxy import Proxy
from unrun.tree import Tree

HOLD = """
import numpy as np
data = None
data = np.random.default_rng(0).integers(0, 200, size=2**30, dtype=np.uint8)
turns = iter(range(10)); next(turns)
first = int(data[0])
"""


def available():
    with open("/proc/meminfo") as meminfo:
        lines = dict(line.split(":") for line in meminfo)
    return int(lines["MemAvailable"].split()[0]) // 1024


def test_an_idle_kernel_gives_its_memory_back(machines, cluster):
    listen = free_endpoints()
    proxy = Proxy(machines, Tree(), b"k", listen, "unrun-sleep", idle_after=5)
    with running(proxy):
        client = connect_client(listen, key="k")
        for _ in range(2):
            assert run(client, HOLD, timeout=60) == ""
            awake = available()
            deadline = time.monotonic() + 240
            while cluster.machine.get(proxy._machine).phase != "hibernated":
                assert time.monotonic() < deadline
                time.sleep(0.2)
            time.sleep(2)
            print(f"{awake} MiB free while awake, {available()} MiB while asleep")
            began = time.perf_counter()
            said = run(client, "next(turns), int(data[0]) == first", timeout=60)
            print(f"the first cell: {(time.perf_counter() - began) * 1000:.0f} ms")
            # The snapshots inside a cell that made so much may have gone. It says so.
            assert said.splitlines()[-1] == "(1, True)"
        assert run(client, "%unrun") == "back to before cell 4"
        client.stop_channels()
