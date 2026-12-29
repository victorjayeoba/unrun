import time

import pytest
from helpers import connect_client, run

from unrun.vm import VmError


def test_a_point_holds_the_memory_of_its_moment(machines):
    machine = machines.create_kernel("t-vm", key="k")
    client = connect_client(machines.connect(machine), key="k")
    run(client, "pad = b'1' * 2**28; x = 41")
    point = machines.capture(machine, "t-vm-p")
    run(client, "x = 0")
    machines.settle(point)
    fork = machines.start_from(point, "t-vm-2")
    assert run(connect_client(machines.connect(fork), key="k"), "x + 1") == "42"
    assert run(client, "x") == "0"


def test_a_point_outlives_its_machine(machines):
    machine = machines.create_kernel("t-gone", key="k")
    run(connect_client(machines.connect(machine), key="k"), "x = 41")
    point = machines.capture(machine, "t-gone-p")
    machines.settle(point)
    machines.remove(machine)
    fork = machines.start_from(point, "t-gone-2")
    assert run(connect_client(machines.connect(fork), key="k"), "x + 1") == "42"


def test_a_point_shows_in_what_the_pool_holds(machines):
    machine = machines.create_kernel("t-pool", key="k")
    client = connect_client(machines.connect(machine), key="k")
    run(client, "import os; pad = os.urandom(2**29)")
    before = machines.pool_used()
    machines.settle(machines.capture(machine, "t-pool-p"))
    memory = machines._client.cluster.totals().memory
    assert 2**29 <= (machines.pool_used() - before) * memory < 2**31


def test_a_sleeping_machine_wakes_with_its_memory(machines):
    machine = machines.create_kernel("t-sleep", key="k")
    run(connect_client(machines.connect(machine), key="k"), "x = 41")
    machines.hibernate(machine)
    machines.wake(machine)
    machines.wake(machine)
    assert run(connect_client(machines.connect(machine), key="k"), "x + 1") == "42"
    machines.hibernate(machine)
    machines.remove(machine)


def test_virtax_failures_become_vm_errors(machines):
    with pytest.raises(VmError):
        machines.capture("mch_00000000000000000000", "t-none")
    with pytest.raises(VmError):
        machines.start_from("pnt_00000000000000000000", "t-none")


def test_a_command_that_runs_out_of_time_is_a_failure(machines):
    machine = machines.create_kernel("t-slow", key="k")
    with pytest.raises(VmError, match="killed"):
        machines._sh(machine, "sleep 30", timeout=1)


def test_a_thread_keeps_a_machine_busy(machines):
    machine = machines.create_kernel("t-busy", key="k")
    client = connect_client(machines.connect(machine), key="k")
    run(client, "import threading, time; stop = False")
    run(client, "def work():\n    while not stop: pass")
    run(client, "threading.Thread(target=work, daemon=True).start()")
    time.sleep(20)
    assert machines.busy(machine)
    run(client, "stop = True")
    deadline = time.monotonic() + 300
    while machines.busy(machine):
        assert time.monotonic() < deadline
        time.sleep(5)
