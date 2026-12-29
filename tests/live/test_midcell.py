import re
import time

from helpers import reply_for, run, start
from test_undo import timed_undo

LEARN = """
import time
import numpy as np
random = np.random.default_rng(0)
inputs = random.normal(size=(20_000, 200))
wanted = inputs @ random.normal(size=200)
weights, losses, began = np.zeros(200), [], time.time()
while True:
    wrong = inputs @ weights - wanted
    losses.append(float(np.mean(wrong**2)))
    weights -= 0.0001 * inputs.T @ wrong / len(inputs)
    if time.time() - began > GOES_WRONG:
        weights *= np.nan
"""
COUNT = """
import os, time
numbers, began = [], time.time()
while True:
    numbers.append(len(numbers))
    if time.time() - began > ENDS:
        END
    time.sleep(0.01)
"""


def test_training_goes_back_to_before_the_loss_was_nan(client):
    cell = start(client, LEARN.replace("GOES_WRONG", "22"))
    time.sleep(27)
    said = timed_undo(client, "%unrun 6s")
    assert re.fullmatch(r"back to \d+ s earlier, inside cell 1", said)
    assert reply_for(client, cell)["ename"] == "Rewound"
    assert run(client, "np.isfinite(weights).all() and len(losses) > 100") == "True"
    assert run(client, "losses[-1] < losses[0] and np.isfinite(losses).all()") == "True"
    # The same training can go on from there.
    more = (
        "for _ in range(9): weights -= 0.0001 * inputs.T @ (inputs @ weights - wanted)"
    )
    assert run(client, more) == ""


def test_what_a_cell_ruined_as_it_failed_comes_back(client):
    ruin = COUNT.replace("ENDS", "23").replace("END", "numbers = None; 1 / 0")
    assert reply_for(client, start(client, ruin), 60)["ename"] == "ZeroDivisionError"
    assert run(client, "%tree") == "main: start, 2 inside cell 1, cell 1"
    timed_undo(client, "%unrun 1s")
    assert run(client, "len(numbers) > 1000") == "True"
    assert run(client, "numbers == list(range(len(numbers)))") == "True"


def test_a_kernel_killed_inside_a_cell_comes_back_inside_it(client):
    end = COUNT.replace("ENDS", "14").replace("END", "os.kill(os.getpid(), 9)")
    cell = start(client, end)
    assert reply_for(client, cell, 60)["ename"] == "KernelDied"
    assert "inside cell 1" in timed_undo(client, "%unrun 10s")
    assert run(client, "900 < len(numbers) < 1400") == "True"


def test_the_next_cell_lets_go_of_the_points_inside_the_last(client, cluster):
    run(client, "import time; time.sleep(12)")
    names = [point.name for point in cluster.point.list()]
    assert sum(name.endswith("-c1-mid") for name in names) == 1
    began = time.perf_counter()
    assert run(client, "1 + 1") == "2"
    print(f"the cell after a long one: {(time.perf_counter() - began) * 1000:.0f} ms")
    assert run(client, "%tree") == "main: start, cell 1, cell 2"
    names = [point.name for point in cluster.point.list()]
    assert not [name for name in names if name.endswith("-mid")]
    assert timed_undo(client) == "back to before cell 2"
