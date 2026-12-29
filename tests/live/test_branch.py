import time

from helpers import reply_for, run, start
from test_undo import timed_undo as timed

HOLD = """
import numpy as np
data = np.random.default_rng(0).integers(1, 200, size=2**29, dtype=np.uint8)
turns = iter(range(100))
def note(text): open('/tmp/note', 'w').write(text)
note('main')
"""
STATE = "int(data[0]), next(turns), open('/tmp/note').read()"


def test_branches_go_their_own_way(client):
    run(client, HOLD)
    first = run(client, "int(data[0])")
    assert timed(client, "%branch try") == "on branch try, after cell 2"
    run(client, "data[:] = 250; next(turns); next(turns); note('try')")
    assert timed(client, "%switch main") == "on branch main, after cell 2"
    assert run(client, STATE) == f"({first}, 0, 'main')"
    assert timed(client, "%switch try") == "on branch try, after cell 3"
    assert run(client, STATE) == "(250, 2, 'try')"
    assert timed(client, "%switch main") == "on branch main, after cell 3"
    assert run(client, "next(turns)") == "1"


def test_undo_on_one_branch_leaves_the_other(client):
    run(client, "steps = ['a']")
    run(client, "steps.append('b')")
    run(client, "%branch try")
    run(client, "steps.append('try')")
    run(client, "%switch main")
    assert timed(client, "%unrun 2") == "back to before cell 2"
    run(client, "steps.append('main')")
    run(client, "%switch try")
    assert run(client, "steps") == "['a', 'b', 'try']"
    assert timed(client) == "back to before cell 4"
    assert timed(client) == "back to before cell 3"
    assert run(client, "steps") == "['a', 'b']"
    run(client, "%switch main")
    assert run(client, "steps") == "['a', 'main']"


def test_a_branch_from_inside_a_cell(client):
    """Two ways to go on from the middle of a loop."""
    cell = start(
        client, "import time; n = 0\nwhile True:\n    n += 1; time.sleep(0.01)"
    )
    time.sleep(13)
    assert "inside cell 1" in timed(client, "%unrun 1s")
    assert reply_for(client, cell)["ename"] == "Rewound"
    at = int(run(client, "n"))
    timed(client, "%branch try")
    run(client, "n += 1000")
    timed(client, "%switch main")
    assert run(client, "n") == str(at)


def test_a_kernel_that_died_on_a_branch_does_not_touch_the_other(client):
    run(client, "keep = 7")
    run(client, "%branch try")
    cell = start(client, "import os; os.kill(os.getpid(), 9)")
    assert reply_for(client, cell)["ename"] == "KernelDied"
    assert timed(client, "%switch main") == "on branch main, after cell 1"
    assert run(client, "keep") == "7"
