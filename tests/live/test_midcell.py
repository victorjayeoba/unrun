import time

from helpers import reply_for, run, start
from test_undo import timed_undo

LEARN = """
import time
import numpy as np
random = np.random.default_rng(0)
inputs = random.normal(size=(20_000, 200))
wanted = inputs @ random.normal(size=200)
weights, losses = np.zeros(200), []
while True:
    wrong = inputs @ weights - wanted
    losses.append(float(np.mean(wrong**2)))
    weights -= 0.001 * inputs.T @ wrong / len(inputs)
    time.sleep(0.02)
    if len(losses) == 800:
        weights *= np.nan
"""
# Counts to 100 in a second, and then something happens.
COUNT = """
import os, time
numbers = []
while True:
    numbers.append(len(numbers))
    if len(numbers) == LAST:
        END
    time.sleep(0.01)
"""
# Dies a moment after its second point, and at once when it goes on from there.
DIES_AGAIN = """
import os, time
numbers, until = [], float("inf")
while True:
    numbers.append(len(numbers))
    if len(numbers) == 1500:
        until = time.time() + 7
    if time.time() > until:
        os.kill(os.getpid(), 9)
    time.sleep(0.01)
"""


def test_training_goes_back_to_before_the_loss_was_nan(client):
    cell = start(client, LEARN)
    time.sleep(33)
    undo = start(client, "%unrun 15s")
    ended = reply_for(client, cell)
    assert ended["ename"] == "Rewound" and "inside cell 1" in ended["evalue"]
    assert reply_for(client, undo)["status"] == "ok"
    assert run(client, "len(losses) > 100 and losses[-1] < losses[0]") == "True"
    assert run(client, "bool(np.isfinite([*losses, *weights]).all())") == "True"
    # The same training can go on from there.
    more = (
        "for _ in range(9): weights -= 0.001 * inputs.T @ (inputs @ weights - wanted)"
    )
    assert run(client, more) == ""


def test_what_a_cell_ruined_as_it_failed_comes_back(client):
    ruin = COUNT.replace("LAST", "2200").replace("END", "numbers = None; 1 / 0")
    assert reply_for(client, start(client, ruin), 60)["ename"] == "ZeroDivisionError"
    timed_undo(client, "%unrun 2s")
    assert run(client, "len(numbers) > 800") == "True"
    assert run(client, "numbers == list(range(len(numbers)))") == "True"


def test_a_kernel_killed_inside_a_cell_comes_back_inside_it(client):
    end = COUNT.replace("LAST", "1400").replace("END", "os.kill(os.getpid(), 9)")
    cell = start(client, end)
    assert reply_for(client, cell, 60)["ename"] == "KernelDied"
    assert "inside cell 1" in timed_undo(client, "%unrun 10s")
    assert run(client, "800 < len(numbers) < 1400") == "True"


def test_a_point_that_dies_again_is_passed_over_for_the_one_before(client, cluster):
    assert reply_for(client, start(client, DIES_AGAIN), 60)["ename"] == "KernelDied"
    names = [point.name for point in cluster.point.list()]
    assert sum(name.endswith("-c1-mid") for name in names) == 2
    began = time.perf_counter()
    assert "inside cell 1" in run(client, "%unrun 10s", 90)
    print(f"%unrun past a point that dies again: {time.perf_counter() - began:.0f} s")
    assert run(client, "800 < len(numbers) < 1500") == "True"


def test_a_look_at_the_result_leaves_the_way_back_into_the_cell(client):
    end = COUNT.replace("LAST", "2200").replace("END", "break")
    assert reply_for(client, start(client, end), 60)["status"] == "ok"
    began = time.perf_counter()
    assert run(client, "len(numbers)") == "2200"
    print(f"the cell after a long one: {(time.perf_counter() - began) * 1000:.0f} ms")
    assert "inside cell 1" in run(client, "%tree")
    assert "inside cell 1" in timed_undo(client, "%unrun 3s")
    assert run(client, "800 < len(numbers) < 2000") == "True"
    assert run(client, "numbers == list(range(len(numbers)))") == "True"
