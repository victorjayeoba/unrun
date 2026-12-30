"""What virtax points can do for a live Python kernel. Usage: run.py [s1 s3 ...]"""

import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

import virtax
import zmq
from jupyter_client import BlockingKernelClient
from lib import (
    answers,
    attach,
    available_mib,
    boot,
    capture,
    client,
    interrupt,
    launch_kernel,
    pool_used_mib,
    ready,
    remove,
    run,
    running,
    sh,
    start_from,
    vmm_pss_mib,
)

RESULTS = Path("results/spikes")
GIB = virtax.GiB
HOLD = (
    "import numpy as np; a = None; "
    "a = np.random.default_rng(0).integers(0, 255, size={size}, dtype=np.uint8); a.nbytes"
)


def kernel_machine(name, memory):
    machine, boot_ms = timed(boot, name, memory)
    _, launch_ms = timed(launch_kernel, machine)
    kernel, attach_ms = timed(attach, machine)
    print(f"{name}: {boot_ms=} {launch_ms=} {attach_ms=}", flush=True)
    return machine, kernel


def timed(call, *args):
    start = time.perf_counter()
    result = call(*args)
    return result, round((time.perf_counter() - start) * 1000, 1)


class Heartbeat:
    """Pings the kernel's heartbeat from the host, so a pause the guest cannot see shows."""

    def __init__(self, kernel):
        self.trips = []
        self.stopped = threading.Event()
        self.socket = zmq.Context.instance().socket(zmq.REQ)
        self.socket.setsockopt(zmq.RCVTIMEO, 60_000)
        self.socket.connect(f"tcp://127.0.0.1:{kernel.hb_port}")
        self.thread = threading.Thread(target=self.beat)

    def beat(self):
        while not self.stopped.is_set():
            _, ms = timed(lambda: (self.socket.send(b"p"), self.socket.recv()))
            self.trips.append(ms)
            time.sleep(0.001)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join()
        self.socket.close()

    def summary(self):
        return {"median_ms": statistics.median(self.trips), "max_ms": max(self.trips)}


def s1():
    """How long a capture holds the kernel still, by how much memory it has."""
    machine, kernel = kernel_machine("s1", 6 * GIB)
    rows = []
    for gib in (1, 2, 4):
        run(kernel, HOLD.format(size=gib * GIB))
        with Heartbeat(kernel) as quiet:
            time.sleep(3)
        with Heartbeat(kernel) as during:
            time.sleep(0.5)
            point, asked_ms = timed(client.machine.capture, machine)
            _, ready_ms = timed(ready, point, 300)
        with Heartbeat(kernel) as second:
            again, again_ms = timed(capture, machine, "s1-again")
        rows.append(
            {
                "holding_gib": gib,
                "quiet": quiet.summary(),
                "first_capture": during.summary(),
                "capture_call_ms": asked_ms,
                "ready_ms": ready_ms,
                "second_capture": second.summary(),
                "second_ready_ms": again_ms,
            }
        )
        client.point.remove(point)
        client.point.remove(again)
    remove(machine)
    return rows


def s2():
    """What five machines from one 2 GiB point cost the host in memory."""
    machine, kernel = kernel_machine("s2", 3 * GIB)
    run(kernel, HOLD.format(size=2 * GIB))
    point = capture(machine, "s2", 300)
    reads = [timed(run, kernel, "int(a.sum())")[1] for _ in range(2)]
    rows = [
        {
            "forks": 0,
            "read_2gib_ms": reads,
            "available_mib": available_mib(),
            "pss_mib": vmm_pss_mib(),
        }
    ]
    forks = []
    for n in range(1, 6):
        fork, start_ms = timed(start_from, point, f"s2-{n}")
        kernel, attach_ms = timed(attach, fork)
        reads = [timed(run, kernel, "int(a.sum())")[1] for _ in range(2)]
        forks.append(fork)
        rows.append(
            {
                "forks": n,
                "start_ms": start_ms,
                "attach_ms": attach_ms,
                "read_2gib_ms": reads,
                "available_mib": available_mib(),
                "pss_mib": vmm_pss_mib(),
            }
        )
    for each in [machine, *forks]:
        remove(each)
    client.point.remove(point)
    return rows


def s3():
    """Whether a restored kernel answers on every channel, and how long undo takes."""
    machine, kernel = kernel_machine("s3", 1 * GIB)
    run(kernel, "x = 41; gen = (i for i in range(10)); next(gen)")
    point = capture(machine, "s3")
    run(kernel, "x = 0; next(gen); next(gen)")
    start = time.perf_counter()
    fork, start_ms = timed(start_from, point, "s3-undone")
    restored, attach_ms = timed(attach, fork)
    value = run(restored, "x + 1")
    undo_ms = round((time.perf_counter() - start) * 1000, 1)
    request = restored.session.msg("kernel_info_request")
    restored.control_channel.send(request)
    control = restored.control_channel.get_msg(timeout=10)
    with Heartbeat(restored) as beat:
        time.sleep(1)
    result = {
        "x_plus_1": value,
        "next_gen": run(restored, "next(gen)"),
        "control": control["msg_type"],
        "heartbeat": beat.summary(),
        "start_ms": start_ms,
        "attach_ms": attach_ms,
        "undo_ms": undo_ms,
        "old_machine_still": run(kernel, "x"),
    }
    remove(machine)
    remove(fork)
    client.point.remove(point)
    return result


def s4():
    """When the snapshot is really taken: what the next cell may start after."""

    def on_return(machine):
        return client.machine.capture(machine)

    def on_event(machine):
        after = client.cluster.events(machine=machine.id)
        with after:
            point = client.machine.capture(machine)
            for event in after:
                if isinstance(event, virtax.PointCaptured) and event.point == point.id:
                    return point

    def on_ready(machine):
        return ready(client.machine.capture(machine))

    def on_disk(machine):
        point = client.machine.capture(machine)
        client.disk.ready(point.disks[0].disk)
        return point

    machine, kernel = kernel_machine("s4", 2 * GIB)
    result = {}
    for wait, times in ((on_return, 5), (on_event, 5), (on_ready, 5), (on_disk, 20)):
        waits, leaked = [], 0
        for n in range(times):
            run(kernel, "pad = b'1' * 2**28; x = 'before'")
            point, ms = timed(wait, machine)
            run(kernel, "x = 'after'")
            waits.append(ms)
            fork = start_from(ready(point), "s4-look")
            leaked += run(attach(fork), "x") != "'before'"
            remove(fork)
            client.point.remove(point)
        result[wait.__name__] = {"waited_ms": waits, "leaked": leaked}
    remove(machine)
    return result


def rewriting_kernel(name, mib):
    machine, kernel = kernel_machine(name, 2 * GIB)
    run(
        kernel,
        """
import threading, time, numpy as np
a = np.zeros(MIB * 1024 * 1024, dtype=np.uint8)
chunks = 0
stop = False
def rewrite():
    global chunks
    size = 10 * 1024 * 1024
    due = time.monotonic()
    while not stop:
        at = chunks % (MIB // 10) * size
        a[at:at + size] = chunks % 251
        chunks += 1
        due += 0.1
        time.sleep(max(0, due - time.monotonic()))
threading.Thread(target=rewrite, daemon=True).start()
""".replace("MIB", str(mib)),
    )
    return machine, kernel


def points_under_load(mib, every, times):
    machine, kernel = rewriting_kernel("s5", mib)

    def rate(seconds):
        before = int(run(kernel, "chunks"))
        time.sleep(seconds)
        return round((int(run(kernel, "chunks")) - before) / seconds * 10, 1)

    quiet = rate(10)
    first = int(run(kernel, "chunks"))
    start = time.monotonic()
    points, rows = [], []
    for n in range(times):
        point, ms = timed(capture, machine, f"s5-{n}", 120)
        points.append(point)
        if len(points) > 6:
            client.point.remove(points.pop(0))
        row = {
            "ready_ms": ms,
            "available_mib": available_mib(),
            "pool_used_mib": pool_used_mib(),
        }
        print(row, flush=True)
        rows.append(row)
        time.sleep(max(0, start + (n + 1) * every - time.monotonic()))
    took = time.monotonic() - start
    loaded = round((int(run(kernel, "chunks")) - first) / took * 10, 1)
    return {
        "mb_per_s_quiet": quiet,
        "mb_per_s_with_points": loaded,
        "seconds": round(took),
        "after_each_point": rows,
    }


def s5a():
    """Points every 10 s, the last 6 kept, while a cell rewrites 1000 MiB at 100 MB/s."""
    return points_under_load(mib=1000, every=10, times=12)


def s5b():
    """The same with 200 MiB every 3 s: whether what points cost levels off."""
    return points_under_load(mib=200, every=3, times=30)


def s6():
    """A snapshot from the middle of a running cell, restored and interrupted."""
    machine, kernel = kernel_machine("s6", 1 * GIB)
    kernel.execute(
        """
import time
i, history = 0, []
while True:
    i += 1
    history.append(i)
    if i % 50 == 0:
        open('/tmp/i', 'w').write(str(i))
    time.sleep(0.005)
"""
    )
    time.sleep(3)
    before = int(sh(machine, "cat /tmp/i"))
    point = capture(machine, "s6")
    after = int(sh(machine, "cat /tmp/i"))
    time.sleep(3)
    fork = start_from(point, "s6-rewound")
    first = int(sh(fork, "cat /tmp/i"))
    time.sleep(1)
    second = int(sh(fork, "cat /tmp/i"))
    start = time.perf_counter()
    interrupt(fork)
    restored = attach(fork)
    result = {
        "counter_around_capture": [before, after],
        "counter_in_fork": [first, second],
        "still_running_in_fork": second > first,
        "i_after_interrupt": int(run(restored, "i")),
        "history_intact": run(restored, "history == list(range(1, len(history) + 1))"),
        "interrupt_to_answer_ms": round((time.perf_counter() - start) * 1000, 1),
    }
    remove(machine)
    remove(fork)
    client.point.remove(point)
    return result


def until_it_fails(step, times):
    took = []
    for n in range(times):
        try:
            took.append(timed(step, n)[1])
        except Exception as error:
            return {"done": n, "error": str(error)[:400], "step_ms": took[-5:]}
    return {"done": times, "first_ms": took[:5], "last_ms": took[-5:]}


def capture_after_each_cell(keep):
    machine, kernel = kernel_machine("s7", 1 * GIB)
    points = []

    def step(n):
        run(kernel, f"x = {n}")
        points.append(capture(machine, f"s7-{n}", 30))
        if len(points) > keep:
            client.point.remove(points.pop(0))

    result = until_it_fails(step, 100)
    result["points_kept"] = len(points)
    fork = start_from(points[0], "s7-oldest")
    result["oldest_holds"] = run(attach(fork), "x")
    return result


def s7a():
    """How many points one kernel can have when every one is kept."""
    return capture_after_each_cell(keep=100)


def s7b():
    """The same when only the last 20 are kept."""
    return capture_after_each_cell(keep=20)


def s7c():
    """Undo after undo: each machine starts from a point of the one before."""
    machine, _ = kernel_machine("s7c", 1 * GIB)
    chain = [machine]

    def undo(n):
        point = capture(chain[-1], f"s7c-{n}", 30)
        chain.append(start_from(point, f"s7c-{n}"))
        remove(chain[-2])
        client.point.remove(point)

    return until_it_fails(undo, 80)


def s8():
    """The instant a snapshot is really taken, and what in the API shows it."""
    machine, kernel = kernel_machine("s8", 3 * GIB)
    run(
        kernel,
        """
import json, threading, time
stamps = []
def stamp():
    while True:
        stamps.append(time.time())
        time.sleep(0.001)
threading.Thread(target=stamp, daemon=True).start()
""",
    )

    def fields(name, seen):
        return {
            f"{name}.{f}": repr(getattr(seen, f)) for f in seen.__dataclass_fields__
        }

    def everything(point):
        seen = fields("point", client.point.get(point))
        seen |= fields("machine", client.machine.get(machine))
        for disk in client.disk.list():
            seen |= fields(disk.id, disk)
        return seen | {"pool.used": repr(pool_used_mib())}

    rows = []
    for gib in (0, 1, 2):
        run(kernel, HOLD.format(size=gib * GIB))
        asked = time.time()
        clock = float(run(kernel, "time.time()"))
        offset = clock - (asked + time.time()) / 2
        start = time.time()
        point = client.machine.capture(machine)
        changes, before = [], everything(point)
        while "point.ready" not in dict(changes):
            now = everything(point)
            at = round((time.time() - start) * 1000, 1)
            changes += [
                (name, at)
                for name in now
                if now[name] != before.get(name) and name not in dict(changes)
            ]
            before = now
        fork = start_from(point, "s8-look")
        since = start + offset - 1
        ask = f"print(json.dumps([s for s in stamps if {since} < s < {since} + 10]))"
        theirs = set(json.loads(run(attach(fork), ask)))
        ours = json.loads(run(kernel, ask))
        # The last stamp both have is the last one before the snapshot.
        last = max(n for n, stamp in enumerate(ours) if stamp in theirs)
        frozen, pause = ours[last], ours[last + 1] - ours[last]
        rows.append(
            {
                "new_gib": gib,
                "frozen_after_ms": round((frozen - offset - start) * 1000, 1),
                "paused_ms": round(pause * 1000, 1),
                "changes_after_ms": dict(changes),
            }
        )
        remove(fork)
        client.point.remove(point)
    return rows


def s9():
    """Whether every point makes the next read of data that did not change slow."""
    machine, kernel = kernel_machine("s9", 3 * GIB)
    run(kernel, HOLD.format(size=2 * GIB))

    def reads():
        return [timed(run, kernel, "int(a.sum())")[1] for _ in range(3)]

    rows = [{"points": 0, "read_2gib_ms": reads()}]
    for n in range(1, 5):
        capture(machine, f"s9-{n}", 300)
        rows.append({"points": n, "read_2gib_ms": reads()})
    return rows


def s10():
    """What gives back the room that points under load took."""
    machine, kernel = rewriting_kernel("s10", 200)
    rows = []

    def note(what):
        row = {
            "after": what,
            "available_mib": available_mib(),
            "pool_used_mib": pool_used_mib(),
        }
        print(row, flush=True)
        rows.append(row)

    note("start")
    points = []
    for n in range(12):
        points.append(capture(machine, f"s10-{n}", 120))
        time.sleep(1.5)
    note("12 points under load")
    run(kernel, "stop = True")
    time.sleep(10)
    note("load stopped for 10 s")
    for point in points:
        client.point.remove(point)
    time.sleep(10)
    note("all points removed for 10 s")
    _, ms = timed(lambda: client.machine.hibernate(machine, wait=True))
    note(f"hibernated in {ms} ms")
    _, ms = timed(lambda: client.machine.wake(machine, wait=True))
    note(f"woken in {ms} ms")
    kernel = attach(machine)
    run(kernel, "int(a.sum())")
    time.sleep(5)
    note("all of its data read again")
    remove(machine)
    time.sleep(5)
    note("machine removed")
    return rows


def rounds_of_points(keep_first):
    """Three rounds of ten points in a cell that never stops, all dropped each time."""
    machine, kernel = rewriting_kernel("s11", 200)
    rows = []

    def note(what):
        totals = client.cluster.totals()
        row = {
            "after": what,
            "available_mib": available_mib(),
            "pool_used_mib": pool_used_mib(),
            "virtax_says_memory_used_mib": totals.memory_used // 1024**2,
            "virtax_says_pool_used_mib": totals.pool_used // 1024**2,
        }
        print(row, flush=True)
        rows.append(row)

    time.sleep(5)
    note("start")
    if keep_first:
        first = capture(machine, "s11-first", 120)
    for n in range(1, 4):
        points = []
        for m in range(10):
            points.append(capture(machine, f"s11-{n}-{m}", 120))
            time.sleep(1.5)
        note(f"round {n}, ten points")
        for point in points:
            client.point.remove(point)
        time.sleep(3)
        note(f"round {n}, dropped 3 s ago")
        time.sleep(7)
        note(f"round {n}, dropped 10 s ago")
    chunks = int(run(kernel, "chunks"))
    if keep_first:
        fork = start_from(first, "s11-look")
        rows.append({"chunks": chunks, "in_first": int(run(attach(fork), "chunks"))})
    return rows


def s11a():
    """Whether dropping points under load gives room back while an older one is kept."""
    return rounds_of_points(keep_first=True)


def s11b():
    """The same with no older point kept."""
    return rounds_of_points(keep_first=False)


def after_a_long_cell(ways):
    """Points inside a cell, one after it, and ways to get the room of the first back."""
    machine, kernel = rewriting_kernel("s12", 200)
    rows = []

    def note(what):
        row = {
            "after": what,
            "available_mib": available_mib(),
            "pool_used_mib": pool_used_mib(),
        }
        print(row, flush=True)
        rows.append(row)

    capture(machine, "s12-before", 120)
    for way in ways:
        inside = []
        for n in range(6):
            inside.append(capture(machine, f"s12-{n}", 120))
            time.sleep(1.5)
        run(kernel, "stop = True")
        after = capture(machine, "s12-after", 120)
        note(f"{way}: six points inside the cell and one after it")
        for point in inside:
            client.point.remove(point)
        if way != "the inside ones removed":
            client.point.remove(after)
            time.sleep(3 if way == "all removed, a new one 3 s later" else 0)
            _, ms = timed(capture, machine, "s12-again", 120)
            rows[-1]["new_one_ready_ms"] = ms
        for seconds in (3, 7):
            time.sleep(seconds)
            note(f"{way}: {seconds} s on")
        run(
            kernel,
            "stop = False; threading.Thread(target=rewrite, daemon=True).start()",
        )
    return rows


WAYS = [
    "all removed, a new one at once",
    "all removed, a new one 3 s later",
    "the inside ones removed",
]


def s12a():
    """What gives the room back once a point after the cell is on top."""
    return after_a_long_cell(WAYS)


def s12b():
    """The same, the other way round."""
    return after_a_long_cell(WAYS[::-1])


def s13():
    """Coming back to a kernel that was left: from its last point, or by waking it."""
    machine, kernel = kernel_machine("s13", 3 * GIB)
    run(kernel, HOLD.format(size=2 * GIB))
    rows = []

    def back(way, call, *args):
        machine, back_ms = timed(call, *args)
        kernel, attach_ms = timed(attach, machine)
        reads = [timed(run, kernel, "int(a.sum())")[1] for _ in range(2)]
        row = {"way": way, "back_ms": back_ms, "attach_ms": attach_ms}
        rows.append(row | {"read_2gib_ms": reads})
        return machine, kernel

    def wake(machine):
        return running(client.machine.wake(machine, wait=True))

    for n in range(3):
        point = capture(machine, f"s13-{n}", 300)
        _, left_ms = timed(remove, machine)
        time.sleep(3)
        room = {"available_mib": available_mib(), "pool_used_mib": pool_used_mib()}
        machine, kernel = back("point", start_from, point, f"s13-{n}")
        rows[-1] |= {"left_ms": left_ms} | room
        run(kernel, "a[:1000] += 1")

        _, left_ms = timed(lambda: client.machine.hibernate(machine, wait=True))
        time.sleep(3)
        room = {"available_mib": available_mib(), "pool_used_mib": pool_used_mib()}
        machine, kernel = back("wake", wake, machine)
        rows[-1] |= {"left_ms": left_ms} | room
        run(kernel, "a[:1000] += 1")
    return rows


def s14():
    """Which of the points after cells have to go before their room comes back."""
    machine, kernel = kernel_machine("s14", 2 * GIB)
    run(kernel, HOLD.format(size=300 * 1024**2))
    rows = []

    def note(what):
        room = {"available_mib": available_mib(), "pool_used_mib": pool_used_mib()}
        print(what, room, flush=True)
        rows.append({"after": what} | room)

    def cells(count):
        for n in range(count):
            run(kernel, "a += 1")
            points.append(capture(machine, f"s14-{n}", 120))

    def removed(count, what):
        for point in points[:count]:
            client.point.remove(point)
        del points[:count]
        for seconds in (3, 7):
            time.sleep(seconds)
            note(f"{what}, {seconds} s on")

    note("start")
    points = []
    cells(12)
    note("12 cells that rewrite 300 MiB, a point after each")
    removed(6, "the oldest six removed")
    cells(1)
    removed(0, "one more cell")
    removed(len(points) - 1, "all but the last removed")
    cells(1)
    removed(1, "one more cell, and the one before it removed")
    points.append(capture(machine, "s14-again", 120))
    removed(1, "the last removed, once it was taken again")
    removed(1, "all removed")
    points.append(capture(machine, "s14-new", 120))
    note("a new one")
    return rows


@contextmanager
def profile(name):
    """Where the host spends its time, if it has perf."""
    file = RESULTS / f"{name}.perf"
    record = ["sudo", "perf", "record", "-q", "-a", "-g", "-F", "499", "-o", file]
    perf = subprocess.Popen([*record, "--", "sleep", "10"])
    yield
    perf.wait()
    for options in (["--no-children", "-g", "none"], ["--children", "-g", "none"]):
        report = ["sudo", "perf", "report", "-i", file, "--stdio", *options]
        out = subprocess.run(report, capture_output=True, text=True).stdout
        lines = [line for line in out.splitlines() if line and line[0] != "#"]
        print("\n".join(["", *lines[:45]]), flush=True)
    # It is root's, so the results could not be uploaded with it.
    subprocess.run(["sudo", "rm", file], check=True)


def s15():
    """What makes a cell that rewrites 700 MiB slow after a point."""
    machine, kernel = kernel_machine("s15", 2 * GIB)
    run(kernel, HOLD.format(size=700 * 1024**2))
    clock = "import time; t = time.monotonic(); {}; print(time.monotonic() - t)"
    cells = {"write": "a += 1", "read": "a.sum()", "new": "b = a + 1; del b"}
    rows = []

    def cell(after, kind):
        inside, outside = timed(run, kernel, clock.format(cells[kind]))
        row = {
            "after": after,
            "cell": kind,
            "inside_s": round(float(inside), 2),
            "outside_s": round(outside / 1000, 2),
        }
        print(row, flush=True)
        rows.append(row)

    def point(name, stored):
        point = client.machine.capture(machine, name=name)
        while not client.disk.get(point.disks[0].disk).ready:
            time.sleep(0.01)
        if stored:
            ready(point, 120)
            time.sleep(5)
        return point

    for kind in ("write", "write", "read", "new"):
        cell("no point", kind)
    point("s15-profile", True)
    with profile("s15"):
        cell("a stored point", "write")
    for n in range(2):
        point(f"s15-{n}-stored", True)
        cell("a stored point", "write")
        cell("the cell before", "write")
        storing = point(f"s15-{n}-storing", False)
        cell("a point still being stored", "write")
        cell("the cell before", "write")
        ready(storing, 120)
        point(f"s15-{n}-read", True)
        cell("a stored point", "read")
        cell("the cell before", "write")
        point(f"s15-{n}-new", True)
        cell("a stored point", "new")
        cell("the cell before", "new")
    return rows


def many_snapshots(pace):
    """How many snapshots of one machine come before one takes over 15 s, the last 20
    kept, and what virtax says about that one."""
    machine, kernel = kernel_machine("s16", 1 * GIB)
    run(kernel, "x = 0")
    points, took, stuck = [], [], None
    until = time.monotonic() + 300
    while time.monotonic() < until and not stuck and len(took) < 600:
        run(kernel, "x += 1")
        time.sleep(pace)
        began, since = time.perf_counter(), time.time()
        points.append(client.machine.capture(machine, name=f"s16-{len(took)}"))
        while not client.disk.get(points[-1].disks[0].disk).ready:
            if time.perf_counter() - began > 15:
                stuck = str(client.machine.get(machine))
                break
            time.sleep(0.01)
        took.append(round((time.perf_counter() - began) * 1000))
        if len(points) > 20:
            client.point.remove(points.pop(0))
    slow = {n: ms for n, ms in enumerate(took, 1) if ms > 1000}
    result = {"snapshots": len(took), "median": sorted(took)[len(took) // 2]}
    result |= {"slow": slow, "stuck": stuck}
    print(result, flush=True)
    if stuck:
        logged = subprocess.run(
            [
                "sudo",
                "journalctl",
                "-u",
                "virtax-worker*",
                "--since",
                f"@{since - 5:.0f}",
            ],
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        print(*(line[:700] for line in logged[:80]), sep="\n", flush=True)
        for seconds in (15, 30):
            time.sleep(seconds)
            print(seconds, "s later:", client.machine.get(machine), flush=True)
        while points:
            client.point.remove(points.pop())
        time.sleep(10)
        print("without points:", client.machine.get(machine), flush=True)
    return result


def s16a():
    """Snapshots as fast as they come."""
    return many_snapshots(0)


def s16b():
    """Snapshots at the pace of somebody who runs short cells."""
    return many_snapshots(1)


def there_and_back(pace):
    """Leaves a kernel for a branch and comes back, the way %branch and %switch do."""
    machine, kernel = kernel_machine("s17", 2 * GIB)
    run(kernel, "v = 0")
    main, others, rows = [], [], []

    def snapshot(name):
        point, began = client.machine.capture(machine, name=name), time.perf_counter()
        while not client.disk.get(point.disks[0].disk).ready:
            took = time.perf_counter() - began
            if took > 30:
                print("no snapshot:", client.machine.get(machine), flush=True)
                print("no snapshot:", client.point.get(point), flush=True)
                raise TimeoutError(f"{name} was not taken in 30 s")
            time.sleep(0.01)
        row["took_ms"].append(round((time.perf_counter() - began) * 1000))
        return point

    for n in range(45):
        since, row = time.time(), {"round": n, "took_ms": []}
        run(kernel, "v")
        time.sleep(pace)
        main.append(snapshot(f"main-{n}"))
        time.sleep(pace)
        run(kernel, f"v = {n}")
        others.append(snapshot(f"other-{n}"))
        ready(main[-1])
        fork = start_from(main[-1], f"s17-{n}")
        kernel = attach(fork)
        threading.Thread(target=remove, args=(machine,)).start()
        machine = fork
        if len(main) > 20:
            client.point.remove(main.pop(0))
        said = subprocess.run(
            ["sudo", "journalctl", "-u", "virtax-worker*", "--since", f"@{since:.0f}"],
            capture_output=True,
            text=True,
        ).stdout
        stored = re.findall(r"layer of memory is whole.*? bytes=(\d+)", said)
        row["pool_mib"] = pool_used_mib()
        row["stored_mib"] = [int(size) // 1024**2 for size in stored]
        row["merged"] = re.findall(r"merged into one.*? layers=(\d+)", said)
        print(row, flush=True)
        rows.append(row)
    return rows


def s17a():
    """Whether 45 branches can be left and come back from, one right after the other."""
    return there_and_back(pace=0)


def s17b():
    """The same with some seconds in between, in which virtax can merge layers."""
    return there_and_back(pace=2)


SUMS = "[int(page) for page in a.reshape(-1, 4096).sum(axis=1)]"


def forks_read_right(make, read):
    """Eight machines from one point, all running, each asked for all its data."""
    machine, kernel = kernel_machine("s18", 2 * GIB)
    run(kernel, make)
    expected = run(kernel, read)
    checked, wrong, until = 0, [], time.monotonic() + 300
    while time.monotonic() < until:
        point = capture(machine, "s18")
        if (said := run(kernel, read)) != expected:
            wrong.append(("parent", said[:200]))
        forks = []
        for n in range(8):
            forks.append(start_from(point, f"s18-{n}"))
            fork = attach(forks[-1])
            checked += 1
            if (said := run(fork, read)) != expected:
                again = [run(fork, read)[:200] for _ in range(3)]
                state = run(fork, "wrong() if 'wrong' in globals() else None")
                wrong.append((n, said[:200], again, state, available_mib()))
                print("WRONG", wrong[-1], "expected", expected[:200], flush=True)
        for fork in forks:
            remove(fork)
        client.point.remove(point)
    print({"checked": checked, "wrong": len(wrong)}, flush=True)
    return {"checked": checked, "wrong": wrong}


def s18a():
    """Whether a machine from a point has the array its parent had."""
    make = (
        HOLD.format(size=512 * 1024**2)
        + f"""
sums = {SUMS}
def wrong():
    return [(n, was, now) for n, (was, now) in enumerate(zip(sums, {SUMS})) if was != now][:20]
"""
    )
    return forks_read_right(make, "int(a.sum())")


def s18b():
    """Whether it has the Python objects its parent had."""
    return forks_read_right(
        f"data = [float(n) for n in range({16 * 1024**2})]", "sum(data)"
    )


def many_small_cells(options):
    """The room that the points after 150 small cells take, with the last 20 kept."""
    machine = boot("s19", 1 * GIB)
    launch_kernel(machine, options)
    kernel, points, rows = attach(machine), [], []

    def note(what):
        totals = client.cluster.totals()
        rows.append(
            {
                "after": what,
                "pool_mib": pool_used_mib(),
                "available_mib": available_mib(),
                "virtax_memory_used_mib": totals.memory_used // 1024**2,
                "points": len(client.point.list()),
            }
        )
        print(rows[-1], flush=True)

    note("start")
    for n in range(1, 151):
        run(kernel, f"x = {n}")
        points.append(capture(machine, f"s19-{n}", 30))
        if len(points) > 20:
            client.point.remove(points.pop(0))
        if n % 10 == 0:
            note(f"{n} cells")
    for seconds in (5, 25):
        time.sleep(seconds)
        note(f"{seconds} s more")
    while points:
        client.point.remove(points.pop())
    for seconds in (3, 7, 20):
        time.sleep(seconds)
        note(f"all removed, {seconds} s more")
    for n in range(10):
        client.point.remove(capture(machine, "s19-last", 30))
    for seconds in (3, 7, 20):
        time.sleep(seconds)
        note(f"ten short ones, {seconds} s more")
    return rows


def s19a():
    """The room of many small points, for a kernel as it is."""
    return many_small_cells("")


def s19b():
    """The same when IPython does not write its history to the disk."""
    return many_small_cells("--HistoryManager.hist_file=:memory:")


def s20():
    """What gives back the room of cells that write a file each: removing the points,
    sleep, or going on in a machine from the last point."""
    machine = boot("s20", 1 * GIB)
    launch_kernel(machine, "--HistoryManager.hist_file=:memory:")
    kernel, rows = attach(machine), []

    def note(what):
        rows.append({"after": what, "pool_mib": pool_used_mib()})
        print(rows[-1], flush=True)

    def cells(what):
        points = []
        for n in range(25):
            run(kernel, f"open('/tmp/out.txt', 'w').write('{n}' * 1000)")
            points.append(capture(machine, f"s20-{n}", 30))
        note(f"25 cells {what}")
        for point in points[:-1]:
            client.point.remove(point)
        time.sleep(5)
        note("all but the last point removed")
        return points[-1]

    note("start")
    last = cells("in the first machine")
    fork = start_from(last, "s20-fork")
    kernel = attach(fork)
    remove(machine)
    client.point.remove(last)
    machine = fork
    for seconds in (5, 20):
        time.sleep(seconds)
        note(f"{seconds} s after it went on in a machine from that point")
    last = cells("in the second machine")
    client.point.remove(last)
    client.machine.hibernate(machine, wait=True)
    time.sleep(5)
    note("asleep, without points")
    client.machine.wake(machine, wait=True)
    time.sleep(5)
    note("awake")
    remove(machine)
    time.sleep(5)
    note("the machine removed")
    return rows


def s21():
    """How long 500 MiB of new data takes: in memory never used before, and in memory
    that was used and freed, with and without a point before it."""
    machine, kernel = kernel_machine("s21", 3 * GIB)
    run(kernel, "import time, numpy as np")
    make = (
        "t = time.monotonic(); {} = np.full(500 * 2**20, {}, np.uint8); "
        "print(time.monotonic() - t)"
    )
    rows = []

    def new(where, name):
        row = {"where": where, "s": round(float(run(kernel, make.format(name, 3))), 2)}
        print(row, flush=True)
        rows.append(row)

    def point(name):
        ready(client.machine.capture(machine, name=name), 120)
        time.sleep(5)

    new("never used, no point", "a")
    run(kernel, "del a")
    new("used and freed, no point", "a")
    for n in range(2):
        point(f"s21-{n}-fresh")
        new("never used, after a point", f"b{n}")
        run(kernel, f"del b{n}")
        point(f"s21-{n}-freed")
        new("used and freed, after a point", f"c{n}")
        run(kernel, f"del c{n}")
    point("s21-quick")
    client.machine.capture(machine, name="s21-at-once")
    new("used and freed, right after a point", "d")
    return rows


def s22():
    """Which step changes the state of Python's random numbers, if any does."""
    machine, kernel = kernel_machine("s22", 1 * GIB)
    versions = "import ipykernel, IPython, sys; sys.version, ipykernel.__version__"
    print(run(kernel, versions), run(kernel, "IPython.__version__"), flush=True)
    state = "hash(random.getstate())"
    begin = f"import random; random.seed(0); a = random.random(); print({state})"
    rows = []

    def note(kernel, what):
        rows.append({"step": what, "state": run(kernel, f"print({state})")})
        print(rows[-1], flush=True)

    rows.append({"step": "in the cell", "state": run(kernel, begin)})
    print(rows[-1], flush=True)
    note(kernel, "the next cell")
    time.sleep(3)
    note(kernel, "3 s later")
    point = capture(machine, "s22")
    note(kernel, "after the snapshot")
    for n in range(3):
        fork = start_from(point, f"s22-{n}")
        kernel = attach(fork)
        note(kernel, f"started from it, {n}")
        note(kernel, f"started from it, {n}, once more")
        print(run(kernel, "round(random.random(), 3)"), flush=True)
        remove(fork)
    return rows


BREAKS = """
import numpy as np
np.seterr(all="ignore")
x = np.linspace(-3, 3, 50_000)[:, None]
y = np.sin(3 * x)
rng = np.random.default_rng(0)
a, b, c = 2 * rng.normal(size=(1, 32)), rng.normal(size=32), np.zeros((32, 1))
step, loss, losses = 0, 1.0, []
def train(rate, grow, until):
    global a, b, c, step, loss
    for _ in range(until):
        h = np.tanh(x @ a + b)
        wrong = h @ c - y
        back = wrong @ c.T * (1 - h**2)
        a -= rate * x.T @ back / len(x)
        b -= rate * back.mean(0)
        c -= rate * h.T @ wrong / len(x)
        loss, step, rate = np.mean(wrong**2), step + 1, rate * grow
        losses.append(float(loss))
"""


def s23(times=10):
    """Finding the line on which a running training breaks, in copies of its machine."""
    sys.path.append(str(Path(__file__).parent.parent))
    from unrun.vm import VirtaxMachines

    machines, rows = VirtaxMachines(), []

    def attach_to(machine):
        kernel = BlockingKernelClient()
        ports = {
            f"{name}_port": int(url.rsplit(":", 1)[1])
            for name, url in machines.connect(machine).items()
        }
        info = {"ip": "127.0.0.1", "transport": "tcp", "key": "k", **ports}
        kernel.load_connection_info(info)
        kernel.start_channels()
        return kernel

    def ask(kernel, do, **content):
        msg = kernel.session.msg("unrun_request", {"do": do, **content})
        kernel.control_channel.send(msg)
        while True:
            reply = kernel.get_control_msg(timeout=30)
            if reply["parent_header"]["msg_id"] == msg["header"]["msg_id"]:
                return reply["content"]

    def until(kernel, state, seconds=60):
        end = time.monotonic() + seconds
        while (said := ask(kernel, "look"))["state"] != state:
            assert time.monotonic() < end, f"{said} is not {state}"
            time.sleep(0.02)
        return said

    def reaches_out(machine):
        code = "import socket; socket.create_connection(('1.1.1.1', 443), 2)"
        said = machines._sh(
            machine, f'python -c "{code}" 2>/dev/null && echo yes || echo no'
        )
        return said.strip() == "yes"

    for n in range(times):
        name = f"s23-{n}"
        first = machines.create_kernel(name, "k")
        kernel = attach_to(first)
        answers(kernel)
        run(kernel, BREAKS)
        kernel.execute(f"train(0.02, 1.01, {600})")
        time.sleep(0.4 + 0.15 * n)
        point = machines.capture(first, name)
        machines.settle(point)
        # The whole story, from the one that nobody watched.
        truth = json.loads(
            run(kernel, "import json; print(json.dumps(losses))", timeout=60)
        )
        step = next(i for i, loss in enumerate(truth, 1) if loss > 10)

        began = time.monotonic()
        took = {}

        def lap(what):
            nonlocal began
            took[what] = round(time.monotonic() - began, 2)
            began = time.monotonic()

        finder = machines.start_from(point, f"{name}-finds", quiet=True)
        copy = attach_to(finder)
        ask(copy, "watch", condition="loss > 10")
        held = until(copy, "held")
        lap("a copy that is held")
        quiet = not reaches_out(finder)
        began = time.monotonic()
        at_hold = machines.capture(finder, f"{name}-held")
        machines.settle(at_hold)
        lap("a point of it")
        ask(copy, "go", at=0, hold=True)
        found = until(copy, "found")
        lap("found")
        stopper = machines.start_from(at_hold, f"{name}-stops", quiet=True)
        other = attach_to(stopper)
        until(other, "held")
        lap("a second copy")
        ask(other, "go", at=0, stop_at=found["lines"] - 1)
        stopped = until(other, "stopped")
        lap("there")
        machines.let_out(stopper)
        lap("let out")
        out = reaches_out(stopper)
        answers(other)
        at, loss = json.loads(
            run(other, "import json; print(json.dumps([step, float(loss)]))")
        )
        row = {
            "true_step": step,
            "stopped_at": at,
            "loss": loss,
            "same_loss": loss == truth[at - 1],
            "held": held,
            "found": found,
            "stopped": stopped,
            "right": at == step - 1 and stopped["trail"] == found["trail"],
            "quiet": quiet,
            "out_again": out,
            "seconds": took,
        }
        print(json.dumps(row), flush=True)
        rows.append(row)
        for client_ in (kernel, copy, other):
            client_.stop_channels()
        machines.remove_kernel(name)
    right = sum(row["right"] for row in rows)
    return {"right": f"{right} of {times}", "rows": rows}


SPIKES = {
    f.__name__: f
    for f in (
        s1,
        s2,
        s3,
        s4,
        s5a,
        s5b,
        s6,
        s7a,
        s7b,
        s7c,
        s8,
        s9,
        s10,
        s11a,
        s11b,
        s12a,
        s12b,
        s13,
        s14,
        s15,
        s16a,
        s16b,
        s17a,
        s17b,
        s18a,
        s18b,
        s19a,
        s19b,
        s20,
        s21,
        s22,
        s23,
    )
}


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    failed = False
    for name in sys.argv[1:] or SPIKES:
        spike = SPIKES[name]
        print(f"\n== {name}: {spike.__doc__}", flush=True)
        try:
            result = {"ok": True, "result": spike()}
        except Exception:
            failed = True
            result = {"ok": False, "error": traceback.format_exc()}
        (RESULTS / f"{name}.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2).replace("\\n", "\n"), flush=True)
    sys.stdout.flush()
    # The tunnels' threads may still print, which makes a normal exit crash.
    os._exit(failed)


main()
