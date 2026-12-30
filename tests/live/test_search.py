"""%unrun loss > 10 on virtax, where copies go on from the memory of the program."""

import time

import pytest
from helpers import reply_for, run, start

# The loss starts high, falls, and is high again when the rate has grown too much.
LEARN = """
import time
import numpy as np
random = np.random.default_rng(0)
inputs = random.normal(size=(4_000, 50))
wanted = inputs @ (random.normal(size=50) * 3) + random.normal(size=4_000)
weights, rate, step, seen = np.zeros(50), 0.02, 0, []
while step < STEPS:
    wrong = inputs @ weights - wanted
    loss = float(np.mean(wrong**2))
    seen.append(loss)
    weights -= rate * inputs.T @ wrong / len(inputs)
    step, rate = step + 1, rate * 1.006
    time.sleep(0.02)
"""
# What really happened: the last step whose loss was high after one that was not.
TRUTH = (
    "max((n, seen[n - 1], seen[n]) for n in range(1, len(seen))"
    " if seen[n] > 10 and not seen[n - 1] > 10)"
)
REACHES = """
import socket
def reaches():
    try:
        socket.create_connection(("1.1.1.1", 443), 3).close()
        return True
    except OSError:
        return False
"""


@pytest.fixture(autouse=True)
def no_copy_stays(cluster, client):
    """The copy that became the notebook's machine is the only one left."""
    others = {machine.id for machine in cluster.machine.list()}
    yield
    deadline = time.monotonic() + 20
    while True:
        machines = {machine.id for machine in cluster.machine.list()} - others
        points = [p.name for p in cluster.point.list() if p.name.endswith("-search")]
        if len(machines) <= 1 and not points:
            break
        assert time.monotonic() < deadline, (machines, points)
        time.sleep(0.2)


def search(client, condition):
    began = time.perf_counter()
    said = run(client, f"%unrun {condition}", 120)
    print(f"%unrun {condition}: {said}\n{time.perf_counter() - began:.1f} s")
    return said


def test_a_training_goes_back_to_the_line_that_broke_it(client):
    training = start(client, LEARN.replace("STEPS", "1200"))
    assert reply_for(client, training, 90)["status"] == "ok"
    step, before, after = eval(run(client, TRUTH), {"nan": float("nan")})
    print(f"broke at step {step} of 1200: {before} then {after}")
    said = search(client, "loss > 10")
    assert "line 9: loss = float(np.mean(wrong**2))" in said and "inside cell 1" in said
    assert f"loss: {before:.4g}, then {after:.4g}" in said
    # Every bit is as it was then, and the training can go on from there.
    assert run(client, "step, loss, seen[-1], len(seen)") == str(
        (step, before, before, step)
    )
    assert run(client, "float(np.mean(wrong**2))") == str(after)


def test_a_training_that_still_runs_is_stopped_and_goes_back(client):
    training = start(client, LEARN.replace("STEPS", "10**9"))
    time.sleep(28)
    undo = start(client, "%unrun loss > 10")
    assert reply_for(client, training, 120)["ename"] == "Rewound"
    assert reply_for(client, undo)["status"] == "ok"
    assert run(client, "loss < 10 < float(np.mean(wrong**2))") == "True"
    assert run(client, "step > 100 and len(seen) == step") == "True"


def test_the_cell_that_did_it_is_found_among_several(client):
    run(client, "balance, log = 100, []")
    run(client, "for n in range(5): balance -= 10; log.append(balance)")
    run(client, "for n in range(9):\n    balance -= 9\n    log.append(balance)")
    run(client, "log.append('later')")
    run(client, "balance -= 1")
    said = search(client, "balance < 0")
    assert "inside cell 3" in said and "line 2: balance -= 9" in said
    assert "balance: 5, then -4" in said
    assert run(client, "balance, log[-1], n") == "(5, 5, 5)"
    assert run(client, "%tree").count("cell") == 4
    # The same question again, now to a kernel that a search has left.
    run(client, "for n in range(3):\n    balance -= 4")
    said = search(client, "balance < 0")
    assert "inside cell 5" in said and "balance: 1, then -3" in said


def test_a_kernel_that_was_killed_comes_back_before_the_line(client):
    code = (
        "import os, time\nheld = []\nwhile True:\n    held.append(len(held))\n"
        "    if len(held) == 1300:\n        os.kill(os.getpid(), 9)\n"
        "    time.sleep(0.01)"
    )
    assert reply_for(client, start(client, code), 60)["ename"] == "KernelDied"
    said = search(client, "len(held) >= 1300")
    assert "line 4: held.append(len(held))" in said
    assert run(client, "len(held), held[-1]") == "(1299, 1298)"


def test_a_copy_reaches_nothing_outside_until_it_is_the_notebook(client):
    run(client, REACHES)
    run(client, "reached = [reaches()]\nsent = True")
    assert run(client, "reached") == "[True]"
    assert "line 2: sent = True" in search(client, "sent is True")
    # It ran again, and this time it could not.
    assert run(client, "reached, 'sent' in globals()") == "([False], False)"
    assert run(client, "reaches()") == "True"


def test_what_never_was_true_changes_nothing(client):
    run(client, "a = 1")
    run(client, "for n in range(3):\n    a += 1")
    assert "a > 99 never became true" in search(client, "a > 99")
    assert run(client, "a") == "4"
