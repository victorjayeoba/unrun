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


def test_a_cell_sent_while_virtax_control_is_away_runs_once_it_is_back(client):
    run(client, "n = 1")
    control("stop")
    try:
        cell = start(client, "n += 1")
        time.sleep(10)
    finally:
        control("start")
    assert reply_for(client, cell, 60)["status"] == "ok"
    assert run(client, "n", 60).endswith("2")
    run(client, "n = None")
    assert run(client, "%unrun", 60).startswith("back to before cell 4")
    assert run(client, "n").endswith("2")
