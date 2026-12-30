"""The part of unrun that runs inside the kernel, in real kernels on this computer."""

import time

import pytest
from helpers import connect_client, reply_for, run, start
from test_proxy import eventually

GROWS = """
loss = 1.0
for step in range(1000):
    old = loss
    loss = old * 1.5
    seen = step
"""
IN_A_FUNCTION = """
import json
def train():
    weight = 1.0
    for step in range(1000):
        json.dumps([step])
        weight = grow(weight)
def grow(weight):
    return weight * 1.5
train()
"""
# As a loss does: high at first, then low, and high again when the training breaks.
FALLS_AND_GROWS = """
loss = 51.2
for step in range(30):
    if step < 10:
        loss = loss / 2
    else:
        loss = loss * 2
"""
TWO_WAYS = """
loss = 1.0
for step in range(100):
    if WAY > 0:
        positive = True
    loss = loss * 1.5
"""
FOREVER = "import time\nn = 0\nwhile True:\n    n += 1\n    time.sleep(0.001)"


@pytest.fixture
def kernel(fake):
    """Makes clients, each of a kernel of its own."""
    clients = []

    def make():
        endpoints = fake.connect(fake.create_kernel("k", "k"))
        clients.append(connect_client(endpoints, key="k"))
        return clients[-1]

    yield make
    for client in clients:
        client.stop_channels()


def ask(client, do, **content):
    msg = client.session.msg("unrun_request", {"do": do, **content})
    client.control_channel.send(msg)
    while True:
        reply = client.get_control_msg(timeout=10)
        if reply["parent_header"]["msg_id"] == msg["header"]["msg_id"]:
            return reply["content"]


def until(client, *states):
    said = {}

    def is_there():
        said.update(ask(client, "look"))
        return said["state"] in states

    eventually(is_there)
    return said


def at_work(client):
    return ask(client, "rest")["at_work"]


def test_a_kernel_that_ran_a_cell_is_at_rest(kernel):
    client = kernel()
    assert not at_work(client)
    run(client, "import numpy as np; a = np.ones((500, 500)); b = a @ a")
    assert not at_work(client)


@pytest.mark.parametrize(
    "work",
    [
        "import threading; threading.Thread(target=time.sleep, args=[1]).start()",
        "import subprocess; p = subprocess.Popen(['sleep', '1'])",
        "import asyncio; t = asyncio.create_task(asyncio.sleep(1))",
    ],
)
def test_what_a_cell_left_running_counts_until_the_next_cell(kernel, work):
    client = kernel()
    run(client, f"import time; {work}")
    assert at_work(client)
    time.sleep(1.5)
    # It has ended, but not before the cell did.
    assert at_work(client)
    run(client, "a = 1")
    assert not at_work(client)


def test_a_cell_stands_still_before_its_first_line(kernel):
    client = kernel()
    assert ask(client, "watch", condition="loss > 10")["state"] == "armed"
    start(client, GROWS)
    # There is no loss yet.
    assert until(client, "held")["true"] is None
    time.sleep(0.2)
    assert ask(client, "look")["state"] == "held"


def found_and_stopped(kernel, condition, code):
    """What one kernel finds, and how another is that stops a line earlier."""
    first, second = kernel(), kernel()
    for client in (first, second):
        ask(client, "watch", condition=condition)
        client.cell = start(client, code)
        until(client, "held")
    ask(first, "go", at=0)
    found = until(first, "over")["found"]
    stop = {"stop_at": found["lines"] - 1, "function": found["function"]}
    ask(second, "go", at=0, **stop)
    stopped = until(second, "stopped")
    assert reply_for(second, second.cell)["ename"] == "Stopped"
    return found, stopped, second


def test_it_stops_on_the_line_before(kernel):
    found, stopped, client = found_and_stopped(kernel, "loss > 10", GROWS)
    assert found["line"] == 4 and found["source"] == "loss = old * 1.5"
    assert found["values"] == {"loss": "11.39"}
    assert stopped["values"] == {"loss": "7.594"} and stopped["true"] is False
    assert stopped["trail"] == found["trail"]
    assert run(client, "loss, old, step") == "(7.59375, 7.59375, 5)"


def test_the_last_time_it_became_true_counts(kernel):
    found, stopped, client = found_and_stopped(kernel, "loss > 10", FALLS_AND_GROWS)
    assert found["values"] == {"loss": "12.8"}
    assert stopped["values"] == {"loss": "6.4"}
    assert run(client, "step") == "17"


def test_it_stands_still_each_time_it_became_true_when_asked_to(kernel):
    client = kernel()
    ask(client, "watch", condition="n % 3 == 0")
    start(client, "for n in range(1, 8):\n    a = n\nn = 10")
    until(client, "held")
    ask(client, "go", at=0, hold=True)
    found = []
    while (said := until(client, "found", "over"))["state"] == "found":
        found.append(said["found"])
        # Asked again because the answer was late, it does not go on twice.
        for _ in range(2):
            ask(client, "go", at=found[-1]["lines"], hold=True)
    assert [at["values"] for at in found] == [{"n": "3"}, {"n": "6"}]
    assert said["found"] == found[-1] and said["true"] is False


def test_it_sees_what_a_function_calls_its_own(kernel):
    found, stopped, _ = found_and_stopped(kernel, "weight > 10", IN_A_FUNCTION)
    assert found["values"] == {"weight": "11.39"}
    assert found["source"] == "weight = grow(weight)"
    assert stopped["values"] == {"weight": "7.594"}


def test_another_variable_of_that_name_does_not_make_it_true_again(kernel):
    code = "weight = 0\n" + IN_A_FUNCTION.lstrip().replace("(weight)", "(before)")
    code = code.replace("grow(before)\ndef", "grow(weight)\ndef")
    code = code.replace("return weight * 1.5", "return before * 1.5")
    found, stopped, _ = found_and_stopped(kernel, "weight > 10", code)
    assert found["values"] == {"weight": "11.39"}
    assert stopped["values"] == {"weight": "7.594"}


def test_what_a_function_did_to_its_argument_counts_once(kernel):
    code = (
        "def update(weights):\n"
        "    weights[0] *= 2\n"
        "    done = True\n"
        "weights = [1]\n"
        "for step in range(9):\n"
        "    update(weights)\n"
        "    seen = step"
    )
    found, stopped, client = found_and_stopped(kernel, "weights[0] > 10", code)
    assert found["source"] == "weights[0] *= 2"
    assert run(client, "weights, step, seen") == "([8], 3, 2)"


def test_the_same_condition_can_be_looked_for_again(kernel):
    """The kernel that a search left behind still knows it."""
    *_, client = found_and_stopped(kernel, "weight > 10", IN_A_FUNCTION)
    client.session.session = "another copy"
    assert ask(client, "watch", condition="weight > 10")["state"] == "armed"
    start(client, "weight = 1")
    until(client, "held")


def test_a_cell_that_ended_before_it_was_watched_is_over(kernel):
    client = kernel()
    run(client, "loss = 20.0")
    said = ask(client, "watch", condition="loss > 10", inside=True)
    assert said["state"] == "over" and said["true"] is True


COUNTS = """
import time
n = 0
def count():
    global n
    for step in range(400):
        n += 1
        time.sleep(0.01)
count()
"""


def test_one_copy_meets_the_place_where_another_was_held(kernel):
    later, first = kernel(), kernel()
    start(later, COUNTS)
    time.sleep(1)
    ask(later, "watch", condition="n < 0", inside=True)
    held = until(later, "held")
    ask(first, "watch", condition="n < 0")
    start(first, COUNTS)
    until(first, "held")
    ask(first, "go", at=0, meet=held["place"])
    assert not ask(first, "look")["met"]
    time.sleep(1.5)
    assert ask(first, "look")["met"]


def test_the_place_where_a_cell_was_stopped_is_known(kernel):
    stopped = kernel()
    cell = start(stopped, COUNTS)
    time.sleep(1)
    now = ask(stopped, "judge", condition="n < 0")
    stopped.control_channel.send(stopped.session.msg("interrupt_request", {}))
    assert reply_for(stopped, cell)["ename"] == "KeyboardInterrupt"
    after = ask(stopped, "judge", condition="n < 0")
    assert now["place"] and after["place"]
    for place in now["place"], after["place"]:
        client = kernel()
        ask(client, "watch", condition="n < 0")
        start(client, COUNTS)
        until(client, "held")
        ask(client, "go", at=0, meet=place)
        time.sleep(1.5)
        assert ask(client, "look")["met"]
    run(stopped, "a = 1")
    assert ask(stopped, "judge", condition="n < 0")["place"] is None


def test_another_way_through_the_code_leaves_another_trail(kernel):
    trails = []
    for way in ("step", "-step"):
        client = kernel()
        ask(client, "watch", condition="loss > 10")
        start(client, TWO_WAYS.replace("WAY", way))
        until(client, "held")
        ask(client, "go", at=0)
        trails.append(until(client, "over")["found"]["trail"])
    assert trails[0] != trails[1]


def test_a_program_that_already_runs_is_held_too(kernel):
    client = kernel()
    start(client, FOREVER)
    time.sleep(0.3)
    ask(client, "watch", condition="n > 500")
    assert until(client, "held")["true"] is False
    ask(client, "go", at=0)
    eventually(lambda: ask(client, "look")["found"])
    said = ask(client, "look")
    assert said["found"]["values"] == {"n": "501"}
    assert said["state"] == "running" and said["true"] is True


def test_it_says_how_long_the_program_ran_without_the_watching(kernel):
    client = kernel()
    ask(client, "watch", condition="n < 0")
    start(
        client,
        "import time\nfor n in range(10): time.sleep(0.1)\nfor n in range(10**6): pass",
    )
    until(client, "held")
    time.sleep(0.5)
    ask(client, "go", at=0)
    # What it stood still does not count, nor does most of what the million lines cost.
    assert 1 <= until(client, "over")["ran"] < 2.5


def test_asking_twice_changes_nothing(kernel):
    client = kernel()
    for _ in range(2):
        assert ask(client, "watch", condition="loss > 10")["state"] == "armed"
    start(client, GROWS)
    until(client, "held")
    for _ in range(2):
        ask(client, "go", at=0)
    assert until(client, "over")["found"]["values"] == {"loss": "11.39"}


def test_where_it_is_held_the_functions_around_count_too(kernel):
    client = kernel()
    start(
        client,
        "import time\n"
        "def inner():\n    while True:\n        time.sleep(0.001)\n"
        "def outer():\n    mine = 5\n    inner()\n"
        "outer()",
    )
    time.sleep(0.3)
    ask(client, "watch", condition="mine == 5")
    assert until(client, "held")["true"] is True


def test_a_cell_that_ends_without_it_is_over(kernel):
    client = kernel()
    ask(client, "watch", condition="los > 10")
    cell = start(client, GROWS)
    until(client, "held")
    ask(client, "go", at=0)
    said = until(client, "over")
    assert said["found"] is None
    assert said["error"] == "NameError: name 'los' is not defined"
    assert reply_for(client, cell)["status"] == "ok"
    assert run(client, "seen") == "999"


def test_now_is_judged_in_the_middle_of_a_cell_and_after_it(kernel):
    client = kernel()
    run(client, "loss = 3")
    assert ask(client, "judge", condition="loss > 2")["true"] is True
    assert ask(client, "judge", condition="loss > 3")["true"] is False
    assert ask(client, "judge", condition="los > 3")["true"] is None
    start(client, "def f():\n    mine = 5\n    import time; time.sleep(2)\nf()")
    eventually(lambda: ask(client, "judge", condition="mine == 5")["true"])
