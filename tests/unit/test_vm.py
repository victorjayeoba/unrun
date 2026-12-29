from types import SimpleNamespace

import pytest
import virtax

from unrun.vm import VirtaxMachines, VmError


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
