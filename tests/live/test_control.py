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


def test_cells_run_while_virtax_control_is_away(client):
    run(client, "n = 1")
    control("stop")
    try:
        began = time.perf_counter()
        for _ in range(3):
            run(client, "n += 1", 60)
        took = time.perf_counter() - began
        said = run(client, "n", 60)
        print(f"three cells without control: {took:.1f} s, then {said!r}")
        assert said.endswith("4")
        assert "missed a point" in said
    finally:
        control("start")
    # It has points again as soon as control is back.
    deadline = time.monotonic() + 60
    while "missed a point" in run(client, "n += 1", 60):
        assert time.monotonic() < deadline
    n = int(run(client, "n").split()[-1])
    run(client, "n = None")
    assert run(client, "%unrun", 60).startswith("back to")
    assert run(client, "n").endswith(str(n))
