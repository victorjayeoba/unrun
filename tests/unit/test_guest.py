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


def until(client, state):
    said = {}

    def is_there():
        said.update(ask(client, "look"))
        return said["state"] == state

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
    assert until(client, "held")["true"] is False
    time.sleep(0.2)
    assert ask(client, "look")["state"] == "held"


def found_and_stopped(kernel, condition, code):
    """What one kernel finds, and how another is that stops a line earlier."""
    first, second = kernel(), kernel()
    for client in (first, second):
        ask(client, "watch", condition=condition)
        client.cell = start(client, code)
        until(client, "held")
    ask(first, "go")
    found = until(first, "found")
    ask(second, "go", stop_at=found["lines"] - 1)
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


def test_it_sees_what_a_function_calls_its_own(kernel):
    found, stopped, _ = found_and_stopped(kernel, "weight > 10", IN_A_FUNCTION)
    assert found["values"] == {"weight": "11.39"}
    assert found["source"] == "weight = grow(weight)"
    assert stopped["values"] == {"weight": "7.594"}


def test_another_way_through_the_code_leaves_another_trail(kernel):
    trails = []
    for way in ("step", "-step"):
        client = kernel()
        ask(client, "watch", condition="loss > 10")
        start(client, TWO_WAYS.replace("WAY", way))
        until(client, "held")
        ask(client, "go")
        trails.append(until(client, "found")["trail"])
    assert trails[0] != trails[1]


def test_a_program_that_already_runs_is_held_too(kernel):
    client = kernel()
    start(client, FOREVER)
    time.sleep(0.3)
    ask(client, "watch", condition="n > 500")
    assert until(client, "held")["true"] is False
    ask(client, "go")
    assert until(client, "found")["values"] == {"n": "501"}


def test_a_cell_that_ends_without_it_is_over(kernel):
    client = kernel()
    ask(client, "watch", condition="los > 10")
    cell = start(client, GROWS)
    until(client, "held")
    ask(client, "go")
    said = until(client, "over")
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
