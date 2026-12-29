"""What happens to a notebook when the control plane of virtax goes away and comes back."""

import subprocess
import time

from helpers import reply_for, run, start

COUNT = "import time\nfor n in range(100): time.sleep(0.1)"


def control(command):
    subprocess.run(["sudo", "systemctl", command, "virtax-control"], check=True)


def test_a_cell_goes_on_while_virtax_control_restarts(client):
    run(client, "n = 'before'")
    cell = start(client, COUNT)
    time.sleep(3)
    control("restart")
    assert reply_for(client, cell, 60)["status"] == "ok"
    assert run(client, "n", 60).endswith("99")
    assert run(client, "%unrun 2", 60).startswith("back to before cell 2")
    assert run(client, "n").endswith("'before'")


def test_a_cell_sent_in_a_short_absence_of_virtax_control_runs_after_it(client):
    run(client, "n = 1")
    control("stop")
    try:
        cell = start(client, "n += 1")
        time.sleep(4)
    finally:
        control("start")
    assert reply_for(client, cell, 60)["status"] == "ok"
    assert run(client, "n", 60).endswith("2")


def test_a_kernel_is_taken_for_dead_in_a_long_one_and_comes_back_by_unrun(client):
    run(client, "n = 1")
    # The snapshot of it has to be stored before that.
    time.sleep(3)
    control("stop")
    try:
        assert reply_for(client, start(client, "n += 1"), 60)["ename"] == "KernelDied"
    finally:
        control("start")
    until = time.monotonic() + 60
    while "back to before cell 2" not in (said := run(client, "%unrun", 60)):
        assert time.monotonic() < until, said
        time.sleep(1)
    assert run(client, "n", 60).endswith("1")
