import asyncio
import inspect
import threading
from types import SimpleNamespace

import pytest
import virtax

from unrun import vm
from unrun.proxy import Proxy
from unrun.vm import VirtaxMachines, VmError

GIB = 2**30


class Things:
    """The machines, points or disks of a virtax client."""

    def __init__(self, ids, stuck=()):
        self.ids = list(ids)
        self._stuck = stuck

    def list(self, labels):
        return [SimpleNamespace(id=thing) for thing in self.ids]

    def stop(self, thing, **options):
        pass

    def remove(self, thing):
        if thing in self._stuck:
            raise virtax.Unavailable(None, f"{thing} is stuck")
        self.ids.remove(thing)
        return SimpleNamespace(left=[])


def test_what_cannot_be_removed_does_not_keep_the_rest():
    client = SimpleNamespace(
        machine=Things(["m1", "m2"], stuck=["m1"]),
        point=Things(["p1", "p2"], stuck=["p1"]),
        disk=Things(["d1"]),
    )
    machines = VirtaxMachines.__new__(VirtaxMachines)
    machines._client, machines._servers = client, {}
    with pytest.raises(VmError, match="m1 is stuck"):
        machines.remove_kernel("k")
    assert (client.machine.ids, client.point.ids, client.disk.ids) == (
        ["m1"],
        ["p1"],
        [],
    )


def test_a_connection_lost_while_waiting_does_not_lose_the_point():
    answers = [
        virtax.Unavailable(virtax.ConnectionLost(), "the connection broke"),
        SimpleNamespace(failed=None, ready=False),
        SimpleNamespace(failed=None, ready=True),
    ]

    def get(point):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    machines = VirtaxMachines.__new__(VirtaxMachines)
    machines._client = SimpleNamespace(point=SimpleNamespace(get=get))
    machines.settle("p1")
    assert not answers


class Sleeper:
    """The machines of a virtax client, which refuses to wake one that is awake."""

    def __init__(self, wanted):
        self.wanted, self.woken = wanted, 0

    def get(self, machine):
        return self

    def wake(self, machine, wait):
        if self.wanted != "hibernated":
            failure = virtax.WrongPhase(phase=self.wanted, toward=None)
            raise virtax.Conflict(failure, "the machine is not hibernated")
        self.wanted, self.woken = "running", self.woken + 1
        return virtax.Arrived(machine=SimpleNamespace(id=machine))


@pytest.mark.parametrize("wanted, woken", [("hibernated", 1), ("running", 0)])
def test_waking_is_fine_for_a_machine_that_did_not_fall_asleep(wanted, woken):
    machines = VirtaxMachines.__new__(VirtaxMachines)
    machines._client = SimpleNamespace(machine=Sleeper(wanted))
    machines.wake("m1")
    assert machines._client.machine.woken == woken


def cluster(used, memory_used=0, memory=16, workers=1):
    """With a pool of 32 GiB, of which virtax keeps 8. A snapshot can take 2."""
    volumes = [SimpleNamespace(size=32 * GIB, used=used * GIB)]
    totals = SimpleNamespace(
        pool_used=used * GIB,
        memory_used=memory_used * GIB,
        memory=memory * GIB,
        workers=workers,
    )
    return SimpleNamespace(
        pool=lambda: SimpleNamespace(volumes=volumes, reserve=8 * GIB),
        totals=lambda: totals,
    )


@pytest.mark.parametrize(
    "used, memory_used, workers, share",
    [
        # Small points round up in the pool: they hold no more than is in use at all.
        (5.5, 5, 1, 0.3125),
        # What is in use can be for something else.
        (4, 14, 1, 0.25),
        # Half a pool of small layers holds little, and is not half of the room.
        (11, 3, 1, 0.1875),
        # The pool can be the first to be full.
        (16.5, 4, 1, 0.5),
        # Of four servers with 4 each, one can hold all of it.
        (5.5, 3, 4, 0.75),
        # More than all of it is still all of it.
        (23, 12, 4, 1),
    ],
)
def test_points_hold_at_most_the_smaller_of_two_figures(
    used, memory_used, workers, share
):
    machines = VirtaxMachines.__new__(VirtaxMachines)
    machines._client = SimpleNamespace(
        cluster=cluster(used, memory_used, workers=workers)
    )
    assert machines.pool_used() == share


def test_a_snapshot_the_pool_has_no_room_for_is_not_asked_for():
    machines = VirtaxMachines.__new__(VirtaxMachines)
    # virtax would hold the machine still until there is room.
    machines._client = SimpleNamespace(
        machine=SimpleNamespace(capture=lambda *args, **options: pytest.fail("asked")),
        cluster=cluster(used=22),
    )
    with pytest.raises(VmError, match="pool of virtax is full"):
        machines.capture("m1", "c1")


def test_a_snapshot_that_does_not_come_says_what_virtax_waits_for(monkeypatch):
    late = VmError("the snapshot took longer than 10 s")
    monkeypatch.setattr(vm, "_wait", lambda *args: (_ for _ in ()).throw(late))
    gone, point = [], SimpleNamespace(id="p1", disks=[SimpleNamespace(disk="d1")])
    machine = SimpleNamespace(
        capture=lambda machine, name: point,
        get=lambda machine: SimpleNamespace(waiting="its disk waits for room"),
    )
    machines = VirtaxMachines.__new__(VirtaxMachines)
    machines._client = SimpleNamespace(
        machine=machine,
        point=SimpleNamespace(remove=gone.append),
        cluster=cluster(used=0),
    )
    with pytest.raises(VmError, match="longer than 10 s: its disk waits for room"):
        machines.capture("m1", "c1")
    assert gone == [point]


def test_a_snapshot_that_does_not_come_goes_even_when_virtax_does_not_say_why():
    def away(thing):
        raise virtax.Unavailable(None, "virtax is away")

    gone, point = (
        [],
        SimpleNamespace(id="p1", disks=[SimpleNamespace(disk="d1")], failed=None),
    )
    machines = VirtaxMachines.__new__(VirtaxMachines)
    machines._client = SimpleNamespace(
        machine=SimpleNamespace(capture=lambda machine, name: point, get=away),
        disk=SimpleNamespace(get=lambda disk: SimpleNamespace(failed="it broke")),
        point=SimpleNamespace(remove=gone.append),
        cluster=cluster(used=0),
    )
    with pytest.raises(VmError, match="it broke"):
        machines.capture("m1", "c1")
    assert gone == [point]


def test_a_kernel_does_not_count_as_dead_while_its_snapshot_is_waited_for():
    dead_after = inspect.signature(Proxy).parameters["dead_after"].default
    assert dead_after >= vm.SNAPSHOT_LIMIT + 4


def test_what_virtax_says_can_make_no_sense():
    """As when no worker is there, or a command says nothing."""
    machines = VirtaxMachines.__new__(VirtaxMachines)
    none = SimpleNamespace(pool_used=0, pool=0, memory_used=0, workers=0, memory=0)
    machines._client = SimpleNamespace(cluster=SimpleNamespace(totals=lambda: none))
    with pytest.raises(VmError):
        machines.pool_used()
    for load in ("", "none"):
        machines._sh = lambda *args, load=load, **options: load
        with pytest.raises(VmError):
            machines.busy("m1")


def test_waking_again_and_again_does_not_leave_sockets_open():
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    machines = VirtaxMachines.__new__(VirtaxMachines)
    machines._servers, machines._loop, machines._tunnels = {}, loop, object()
    for _ in range(3):
        machines.connect("m1")
    is_open = [s for s in machines._servers["m1"] if s.is_serving()]
    assert len(is_open) == 5
