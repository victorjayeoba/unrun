import time

import pytest
from helpers import connect_client, reply_for, run, start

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


def test_interrupt_stops_a_running_cell(machines):
    machine = machines.create_kernel("t-int", key="k")
    client = connect_client(machines.connect(machine), key="k")
    cell = start(client, "import time; time.sleep(300)")
    time.sleep(2)
    machines.interrupt(machine)
    assert reply_for(client, cell, timeout=10)["ename"] == "KeyboardInterrupt"


def test_a_sleeping_machine_wakes_with_its_memory(machines):
    machine = machines.create_kernel("t-sleep", key="k")
    run(connect_client(machines.connect(machine), key="k"), "x = 41")
    machines.hibernate(machine)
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
