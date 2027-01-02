"""The part of unrun that runs inside the kernel, in real kernels on this computer."""

import textwrap
import time
import zlib

import pytest
from helpers import connect_client, reply_for, run, start
from test_proxy import eventually

from unrun.search import ANYWHERE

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
STEPS = """n, seen = 0, []
while True:
    n += 1
    seen.append(n)
    time.sleep(0.01)"""
# In the moment between the end of the next cell and what unrun does after it.
STOP_BEFORE_THE_CLEAN_UP = """
events, cells = get_ipython().events, []
trigger = events.trigger
def stop(event, *more):
    cells.extend([event] if event == "post_run_cell" else [])
    if len(cells) == 2:
        events.trigger = trigger
        raise KeyboardInterrupt
    trigger(event, *more)
events.trigger = stop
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


# On a machine that just came back this takes long the first time. A library does it, so
# it is not a line of the user's.
SLOW_SCAN = """
exec(compile('''
import psutil, time
scan = psutil.Process.children
def slowly(process):
    time.sleep(1)
    return scan(process)
psutil.Process.children = slowly
''', "<library>", "exec"))
"""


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
    go_to(second, found)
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


def test_what_a_function_calls_does_not_see_its_variables(kernel):
    """To `note`, the loss is the one of an earlier training."""
    code = (
        "def train():\n"
        "    for loss in [1, 20, 3]:\n"
        "        str(loss)\n"
        "    note()\n"
        "def note():\n"
        "    str(0)\n"
        "loss = 50\n"
        "train()"
    )
    found, stopped, _ = found_and_stopped(kernel, "loss > 10", code)
    assert (found["line"], found["values"]) == (2, {"loss": "20"})
    assert stopped["values"] == {"loss": "1"}


# Its loss has no value yet when it is called. There is one outside all the time.
HAS_NONE_YET = """
def grow(before, rate):
    after = before * rate
    loss = after
    return loss
def train(rate):
    now, seen = 1.0, []
    for step in range(30):
        now = grow(now, rate)
        seen.append(now)
    return seen
"""


@pytest.mark.parametrize("outside", [0.5, 50.0])
def test_a_name_without_a_value_yet_is_not_the_one_outside(kernel, outside):
    code = f"loss = {outside}\n{HAS_NONE_YET}\ndone = train(1.5)"
    found, stopped, _ = found_and_stopped(kernel, "loss > 10", code)
    assert found["source"] == "loss = after"
    assert (found["values"], stopped["values"]) == ({"loss": "11.39"}, {})


# What is beside the line that did it, and could be taken for it.
MISLEADS = {
    "a function that scales its argument": """
def report(loss):
    loss = loss / 100
    shown.append(loss)
def train():
    loss = 1.0
    for step in range(12):
        loss = loss * 1.5
        report(loss)
        report(float(loss))
        report(round(loss, 1))
shown = []
train()""",
    "an array that is scaled in a copy": """
def forward(loss):
    loss = loss / loss.max()
    return loss
loss = np.ones(3)
for step in range(12):
    loss = loss * 1.5
    forward(loss)""",
    "a comprehension": """
def train():
    global loss
    loss = 1.0
    for step in range(8):
        loss = loss * 1.5
        seen.append(loss)
    return max([loss for loss in seen])
seen = []
done = train()
step = 1""",
    "a comprehension around it": """
def learn():
    global loss
    loss = loss * 1.5
    seen.append(loss)
def train():
    for step in range(8):
        learn()
    return max(
        [
            loss * 2
            for loss in seen
        ]
    )
loss, seen = 1.0, []
done = train()
step = 1""",
    "a comprehension of several lines": """
def train():
    loss, seen = 1.0, [30.0, 2.0, 40.0]
    for step in range(8):
        loss = loss * 1.5
        [
            loss
            for loss
            in seen
        ]
train()""",
    "a lambda": """
def train():
    loss = 1.0
    for step in range(8):
        loss = loss * 1.5
        sorted([30, 2, 40], key=lambda loss: -loss)
train()""",
    "another call that goes on": """
def train(loss, rate):
    while True:
        loss = loss * 1.5
        yield loss * rate
good, bad = train(1e-3, 1), train(1.0, 1)
for step in range(8):
    next(good)
    next(bad)
    next(good)""",
    "a class": """
loss = 1.0
for step in range(8):
    loss = loss * 1.5
loss = loss / 100
loss = 1.0
for step in range(8):
    loss = loss * 1.5
class Settings:
    loss = 0
    other = 1
step = 1""",
    "a nested function with its own": """
def train():
    def check():
        loss = 99.0
        return loss
    loss = 1.0
    check()
    for step in range(8):
        loss = loss * 1.5
        check()
        str(loss)
train()""",
}


@pytest.mark.parametrize("outside", [0.5, 50.0])
@pytest.mark.parametrize("code", MISLEADS.values(), ids=MISLEADS)
def test_what_has_the_same_name_does_not_mislead(kernel, code, outside):
    """One of the same name may be left from an earlier cell too."""
    code = f"import numpy as np\nloss = {outside}{code}"
    condition = "np.max(loss) > 10" if "np.ones" in code else "loss > 10"
    found, _, _ = found_and_stopped(kernel, condition, code)
    assert found["source"] == "loss = loss * 1.5"
    assert "11.39" in found["values"]["loss"]


@pytest.mark.parametrize("word", ["global", "nonlocal"])
def test_the_last_line_of_a_function_may_do_it(kernel, word):
    """Nobody else would say so before the line that called it is done."""
    code = (
        "def train():\n"
        f"    {word} loss\n"
        "    rate = 1.5\n"
        "    loss = loss * rate\n"
        "for step in range(8):\n"
        "    train()\n"
    )
    if word == "nonlocal":
        code = "def main():\n    loss = 1.0\n" + textwrap.indent(code, "    ")
        code += "main()"
    client = ready(kernel, "loss > 10", f"loss = 1.0\n{code}")
    assert client.found["source"] == "loss = loss * rate"
    assert go_on_with(client, "rate = 1e-9", "found", "over")["state"] == "over"


def test_a_loss_that_had_no_value_yet_is_not_an_old_one_of_the_notebook(kernel):
    code = (
        "def grow(before):\n"
        "    after = before * 1.5\n"
        "    loss = after\n"
        "    return loss\n"
        "def train():\n"
        "    now = 1.0\n"
        "    for step in range(8):\n"
        "        now = grow(now)\n"
        "train()"
    )

    def used():
        client = kernel()
        run(client, "loss = 0.5")
        return client

    client = ready(used, "loss > 10", code)
    assert client.found["source"] == "loss = after"
    assert ask(client, "look")["values"] == {}


def test_one_number_in_an_array_is_shown_as_a_number(kernel):
    """A tensor has the way to its gradient on it too."""
    code = (
        "import numpy as np\n"
        "loss = np.array(1, np.float32)\n"
        "for step in range(8):\n"
        "    loss = np.array(loss * 1.5, np.float32)"
    )
    client = ready(kernel, "loss > 10", code)
    assert client.found["values"] == {"loss": "11.39"}
    assert ask(client, "look")["values"] == {"loss": "7.594"}


def test_a_value_that_cannot_be_shown_does_not_end_the_search(kernel):
    code = (
        "class Model:\n"
        "    def __repr__(self):\n"
        "        return self.name\n"
        "model = Model()\n"
        "for step in range(8):\n"
        "    model.loss = step * 2"
    )
    client = ready(kernel, "model.loss > 10", code)
    assert client.found["source"] == "model.loss = step * 2"
    assert client.found["values"] == {"model": "a Model"}


def test_a_condition_may_have_names_of_several_functions(kernel):
    code = (
        "def train():\n"
        "    loss = 1.0\n"
        "    for step in range(12):\n"
        "        loss = loss * 1.3\n"
        "        log(step)\n"
        "def log(step):\n"
        "    return str(step)\n"
        "loss = 50\n"
        "train()"
    )
    found, _, _ = found_and_stopped(kernel, "loss > 10 and step > 3", code)
    assert found["source"] == "loss = loss * 1.3"


@pytest.mark.parametrize("first, was", [(20, True), (1, False)])
def test_what_it_could_not_see_from_where_it_was_held(kernel, first, was):
    """Between two calls the function has no loss. So a copy that begins there cannot know
    whether it was high before, but one that went until there does."""
    code = (
        "import time\n"
        "def step(n):\n"
        "    loss = 20 if n else first\n"
        "    return loss\n"
        f"first = {first}\n"
        "for n in range(2):\n"
        "    step(n)\n"
        "    time.sleep(1)"
    )
    older, newer = kernel(), kernel()
    ask(older, "watch", condition="loss > 10")
    newer.cell = start(newer, code)
    time.sleep(0.5)
    ask(newer, "watch", condition="loss > 10", inside=True)
    place = until(newer, "held")["place"]
    ask(newer, "go", at=0)
    said = until(newer, "over")
    assert said["found"]["source"] == "loss = 20 if n else first"
    assert said["unless"] == ["step"]
    assert [bool(each["found"]) for each in said["else"]] == [True, False]
    older.cell = start(older, code)
    until(older, "held")
    ask(older, "go", at=0, meet=place)
    met = until(older, "over")["met"]
    assert met["true_in"]["step"] is was
    assert bool(met["found"]) is was and not met["unless"]


def test_a_running_cell_is_judged_by_what_its_function_calls_its_own(kernel):
    client = kernel()
    run(client, "import time\nloss = 50")
    code = "def train(loss):\n    wait()\ndef wait():\n    time.sleep(3)\ntrain(1)"
    start(client, code)
    eventually(lambda: ask(client, "judge", condition="loss > 10")["place"])
    assert ask(client, "judge", condition="loss > 10")["true"] is False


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


def test_before_a_line_that_calls_is_before_the_call(kernel):
    code = (
        "loss, weights = 1, []\n"
        "def step(n):\n"
        "    weights.append(n)\n"
        "    return n * 3\n"
        "for n in range(9):\n"
        "    loss = step(n)"
    )
    found, stopped, client = found_and_stopped(kernel, "loss > 10", code)
    assert found["source"] == "loss = step(n)"
    assert stopped["values"] == {"loss": "9"}
    assert run(client, "loss, n, weights") == "(9, 4, [0, 1, 2, 3])"


def test_a_call_that_was_going_on_when_it_was_first_held(kernel):
    """There is no going to before it, so it stops as late as it can."""
    code = (
        "import time\n"
        "def step():\n"
        "    for n in range(300):\n"
        "        time.sleep(0.01)\n"
        "    return 20\n"
        "loss = 1\n"
        "loss = step()"
    )
    clients = kernel(), kernel()
    for client in clients:
        client.cell = start(client, code)
    time.sleep(0.5)
    for client in clients:
        ask(client, "watch", condition="loss > 10", inside=True)
        until(client, "held")
    first, second = clients
    ask(first, "go", at=0)
    found = until(first, "over")["found"]
    assert found["source"] == "loss = step()" and found["began"] == found["lines"] - 1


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
    met = ask(first, "look")["met"]
    assert (met["true"], met["found"]) == (False, None)


def test_a_cell_is_not_seen_as_it_goes_from_one_step_to_the_next(kernel):
    client = kernel()
    run(client, "import sys, time\nsys.setswitchinterval(1e-5)")
    run(client, "globals().update({f'v{n}': '' for n in range(20_000)})")
    start(client, STEPS)
    time.sleep(0.5)
    steps = [("<module>", 5, [("n", n), ("seen", n)]) for n in range(9000)]
    real = {zlib.crc32(repr([step]).encode()) for step in steps}
    for _ in range(100):
        if place := ask(client, "judge", condition="n < 0")["place"]:
            assert place[1] != 5 or place[2] in real


def test_what_a_library_makes_up_is_not_the_users(kernel):
    client = kernel()
    run(client, "from collections import namedtuple\nPair = namedtuple('Pair', 'x')")
    ask(client, "watch", condition="x > 2")
    start(client, "for n in range(5):\n    pair = Pair(n)")
    until(client, "held")
    ask(client, "go", at=0)
    over = until(client, "over")
    assert over["found"] is None and "NameError" in over["error"]


def test_the_place_where_a_cell_was_stopped_is_known(kernel):
    stopped = kernel()
    cell = start(stopped, COUNTS)
    time.sleep(1)
    now = ask(stopped, "judge", condition="n < 0")
    stopped.control_channel.send(stopped.session.msg("interrupt_request", {}))
    assert reply_for(stopped, cell)["ename"] == "KeyboardInterrupt"
    after = ask(stopped, "judge", condition="n < 0")
    n = run(stopped, "n")
    assert ask(stopped, "judge", condition="n < 0")["place"] is None
    assert now["place"] and after["place"]
    for place in now["place"], after["place"]:
        client = kernel()
        ask(client, "watch", condition=f"n == {n}")
        start(client, COUNTS)
        until(client, "held")
        ask(client, "go", at=0, meet=place)
        time.sleep(2)
        said = ask(client, "look")
        assert said["met"] and not said["true"]
    # How it was there, not how it is by now.
    assert said["met"]["true"] and said["met"]["found"]


# Stops one kernel just there, and does the same in the other without a stop. What it
# defines is a library's.
STOPS = """
exec(compile('''
import sys

def grow(queue):
    queue.append(1)
    if stop:
        raise KeyboardInterrupt

def at_call(frame, event, _):
    if frame.f_code.co_name == "step_on":
        raise KeyboardInterrupt

class Seed(int):
    def __lt__(self, other):
        if stop:
            raise KeyboardInterrupt
        return False
''', "<library>", "exec"))
import numpy as np
queue, seed = [], Seed(7)
"""


@pytest.mark.parametrize(
    "code",
    [
        "for n in range(3):\n    grow(queue)\n    m = n",
        "for n in range(3):\n    grow(queue)",
        "def fill():\n    grow(queue)\n    n = 1\nfill()",
        "def step_on(n):\n    return n\nsys.settrace(at_call if stop else None)\nstep_on(3)",
        "n = 1\nrandom = np.random.default_rng(seed)\nn = 2",
    ],
    ids=["after a line", "in a loop", "in a function", "at a call", "in compiled code"],
)
def test_a_copy_comes_by_wherever_a_cell_was_stopped(kernel, code):
    stopped, copy = kernel(), kernel()
    for client in (stopped, copy):
        run(client, STOPS)
        run(client, f"stop = {client is stopped}")
    assert reply_for(stopped, start(stopped, code))["ename"] == "KeyboardInterrupt"
    place = ask(stopped, "judge", condition="n < 0")["place"]
    ask(copy, "watch", condition="n < 0")
    start(copy, code)
    until(copy, "held")
    ask(copy, "go", at=0, meet=place)
    assert until(copy, "over")["met"], place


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


ENDS_IN_ANOTHER = """
def report():
    loss = 0
    return loss
loss = 1
loss = 20
report()
"""
BY_AN_ARGUMENT = """
def double(loss):
    twice = loss * 2
    return twice
for much in (1, 2, 30, 3):
    double(much)
"""


@pytest.mark.parametrize(
    "code, condition, line",
    [
        (ENDS_IN_ANOTHER, "loss > 10", "loss = 20"),
        (BY_AN_ARGUMENT, "loss > 10", "double(much)"),
    ],
)
def test_the_line_that_did_it_is_named(kernel, code, condition, line):
    client = kernel()
    ask(client, "watch", condition=condition)
    start(client, code)
    until(client, "held")
    ask(client, "go", at=0)
    assert until(client, "over")["found"]["source"] == line


def test_a_copy_may_be_held_first_inside_a_call(kernel):
    client = kernel()
    run(client, "import time\ndef epoch():\n    time.sleep(1)\n    return 20")
    start(client, "loss = 1\nloss = epoch()\ndone = True")
    time.sleep(0.5)
    ask(client, "watch", condition="loss > 10", inside=True)
    until(client, "held")
    ask(client, "go", at=0)
    assert until(client, "over")["found"]["source"] == "loss = epoch()"


def test_the_event_loop_may_call_the_users_code(kernel):
    client = kernel()
    run(client, "import asyncio\nasync def train():\n    global loss\n    loss = 20")
    ask(client, "watch", condition="loss > 10")
    cell = start(client, "loss = 1\nawait asyncio.gather(train())\ndone = True")
    until(client, "held")
    ask(client, "go", at=0)
    assert until(client, "over")["found"]["source"] == "loss = 20"
    assert reply_for(client, cell)["status"] == "ok"


def test_a_stop_just_after_the_cell_leaves_the_next_one_alone(kernel):
    client = kernel()
    run(client, SLOW_SCAN)
    ask(client, "watch", condition="n > 1")
    cell = start(client, "n = 1\nn = 2\nn = 3")
    until(client, "held")
    ask(client, "go", at=0, stop_at=1)
    until(client, "stopped")
    time.sleep(0.3)
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    reply_for(client, cell)
    assert run(client, "n") == "1"


def test_a_stop_that_comes_before_the_clean_up_leaves_the_next_cell_alone(kernel):
    client = kernel()
    # Compiled by itself, so that it is not taken for the user's code.
    run(client, f"exec({STOP_BEFORE_THE_CLEAN_UP!r})")
    ask(client, "watch", condition="n > 1")
    start(client, "n = 1\nn = 2\nn = 3")
    until(client, "held")
    ask(client, "go", at=0, stop_at=1)
    until(client, "stopped")
    reply_for(client, client.kernel_info())
    assert run(client, "n") == "1"


def test_a_cell_in_a_subshell_ends_without_a_complaint(kernel):
    client = kernel()
    run(client, "a = 1")
    client.control_channel.send(client.session.msg("create_subshell_request", {}))
    made = client.get_control_msg(timeout=10)["content"]
    request = client.session.msg("execute_request", {"code": "print(a)"})
    request["header"]["subshell_id"] = made["subshell_id"]
    client.shell_channel.send(request)
    said = ""
    while (msg := client.get_iopub_msg(timeout=10))["content"] != {
        "execution_state": "idle"
    } or msg["parent_header"]["msg_id"] != request["header"]["msg_id"]:
        if msg["msg_type"] == "stream":
            said += msg["content"]["text"]
    assert said == "1\n"


def test_code_that_catches_all_errors_is_stopped_too(kernel):
    code = "n = 0\nwhile n < 50:\n    try:\n        n += 1\n    except:\n        pass"
    found, _, stopped = found_and_stopped(kernel, "n > 10", code)
    assert found["source"] == "n += 1"
    assert run(stopped, "n") == "10"


def test_a_process_that_the_cell_starts_is_let_alone(kernel):
    code = """
import os
n = 0
for step in range(5):
    if not (child := os.fork()):
        for some in range(100):
            n += 1
        os._exit(0)
    status = os.waitpid(child, 0)[1]
    n += 1
"""
    _, _, stopped = found_and_stopped(kernel, "n > 3", code)
    assert run(stopped, "n, status") == "(3, 0)"


def test_a_number_may_be_huge(kernel):
    client = kernel()
    run(client, "import math\nbig = math.factorial(3000)")
    ask(client, "watch", condition="loss > 10")
    start(client, "loss = 1\nloss = 20")
    until(client, "held")
    ask(client, "go", at=0)
    assert until(client, "over")["found"]["source"] == "loss = 20"


CATCHES = """
import time
n = 0
try:
    while True:
        n += 1
        time.sleep(0.01)
except KeyboardInterrupt:
    pass
"""
WAITS = """
import asyncio
while True:
    await asyncio.sleep(0.01)
"""


@pytest.mark.parametrize("code", [CATCHES, WAITS])
def test_a_cell_may_end_well_or_in_its_own_way_when_it_is_stopped(kernel, code):
    client = kernel()
    cell = start(client, code)
    time.sleep(0.5)
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    reply_for(client, cell)
    assert ask(client, "judge", condition="n < 0")["place"] == ANYWHERE
    run(client, "n = 1")
    assert ask(client, "judge", condition="n < 0")["place"] is None


def ready(kernel, condition, code):
    """A kernel that is held just before the line, as the machines of a try are."""
    first, second = kernel(), kernel()
    for client in (first, second):
        ask(client, "watch", condition=condition)
        client.cell = start(client, code)
        until(client, "held")
    ask(first, "go", at=0)
    found = until(first, "over")["found"]
    second.found, second.at = found, found["began"]
    go_to(second, found, stay=True)
    assert until(second, "ready")["trail"] == found["trail"]
    return second


def go_to(client, found, stay=False):
    where = {name: found[name] for name in ("function", "owner")}
    ask(client, "go", at=0, stop_at=found["began"], stay=stay, **where)


def go_on_with(client, fix, *states):
    ask(client, "go", at=client.at, hold=True, fix=fix)
    return until(client, *states)


TRAINS = """
rate, loss, seen = 1.0, 1.0, []
for step in range(40):
    rate = rate * 1.1
    loss = loss * rate
    seen.append(loss)
"""
TRAINS_IN_A_FUNCTION = """
def train(rate):
    loss, seen = 1.0, []
    for step in range(40):
        rate = rate * 1.1
        loss = next_loss(loss, rate)
        seen.append(loss)
    return rate, loss, step, seen
def next_loss(before, rate):
    after = before * rate
    return after
done = train(1.0)
"""


def trained(fix=None):
    """The same without unrun, with the fix before the line that did it."""
    rate, loss, step, seen = 1.0, 1.0, 0, []
    for step in range(40):  # noqa: B007
        rate = rate * 1.1
        if fix and loss <= 10 < loss * rate:
            rate, fix = fix(rate), None
        loss = loss * rate
        seen.append(loss)
    return rate, loss, step, seen


def test_a_program_goes_on_with_a_fix(kernel):
    client = ready(kernel, "loss > 10", TRAINS)
    said = go_on_with(client, "rate = rate / 1e3", "over")
    assert said["found"] is None and not said["trouble"]
    assert reply_for(client, client.cell)["status"] == "ok"
    right = trained(lambda rate: rate / 1e3)
    assert run(client, "print((rate, loss, step, seen))") == str(right)
    assert said["values"] == {"loss": f"{right[1]:.4g}"}


def test_a_fix_changes_what_a_function_calls_its_own(kernel):
    client = ready(kernel, "loss > 10", TRAINS_IN_A_FUNCTION)
    go_on_with(client, "rate = rate / 1e3", "over")
    assert run(client, "print(done)") == str(trained(lambda rate: rate / 1e3))


def test_a_fix_reaches_the_function_that_called_this_one(kernel):
    """It is held inside of next_loss, which has a rate of its own and no seen."""
    client = ready(kernel, "after > 10", TRAINS_IN_A_FUNCTION)
    found = go_on_with(client, "seen, rate = ['new'], 1e-9", "found")["found"]
    ask(client, "go", at=found["lines"])
    until(client, "over")
    assert run(client, "done[3][0], done[0] > 40") == "('new', True)"


def test_a_fix_changes_the_function_that_has_the_loss(kernel):
    """The snapshot is from the middle of the call that broke it, so there is no going to
    before that, and what was called has a rate of its own."""
    code = (
        "import time\n"
        "def epoch(weight, rate):\n"
        "    time.sleep(1 if weight == 8 else 0.001)\n"
        "    grown = weight * rate\n"
        "    return grown\n"
        "rate, loss = 2.0, 1.0\n"
        "for step in range(8):\n"
        "    loss = epoch(loss, rate)"
    )
    clients = kernel(), kernel()
    for client in clients:
        client.cell = start(client, code)
    time.sleep(0.7)
    for client in clients:
        ask(client, "watch", condition="loss > 10", inside=True)
    for client in clients:
        assert until(client, "held")["place"][0] == "epoch"
    first, second = clients
    ask(first, "go", at=0)
    found = until(first, "over")["found"]
    go_to(second, found, stay=True)
    until(second, "ready")
    second.at = found["began"]
    assert not go_on_with(second, "rate = 1e-9", "over")["true"]
    assert run(second, "print(rate, loss < 1)") == "1e-09 True"


def test_a_fix_is_for_the_call_that_the_line_is_in(kernel):
    code = (
        "def visit(loss, rate, depth):\n"
        "    seen.append(loss)\n"
        "    if depth:\n"
        "        walk(loss, rate, depth)\n"
        "def walk(before, rate, depth):\n"
        "    visit(before * rate, rate, depth - 1)\n"
        "seen = []\n"
        "visit(1.0, 2.0, 8)"
    )
    client = ready(kernel, "loss > 10", code)
    assert not go_on_with(client, "rate = 0.5", "over")["true"]
    assert run(client, "print(seen[3:6])") == "[8.0, 4.0, 2.0]"


def test_a_fix_changes_a_global_from_a_task(kernel):
    code = (
        "import asyncio\n"
        "async def train():\n"
        "    loss = 1.0\n"
        "    for step in range(30):\n"
        "        loss = loss * rate\n"
        "        seen.append(loss)\n"
        "rate, seen = 1.5, []\n"
        "await asyncio.gather(train())"
    )
    client = ready(kernel, "loss > 10", code)
    assert not go_on_with(client, "rate = 0.5", "over")["true"]
    assert run(client, "print(rate, seen[-1] < 1)") == "0.5 True"


def test_a_fix_changes_each_name_where_it_is(kernel):
    """One is the function's own, and one of the same name outside is not meant."""
    code = (
        "rate, much, done = 7, 3, []\n"
        "def train(rate):\n"
        "    for step in range(9):\n"
        "        loss = rate * much\n"
        "        done.append(loss)\n"
        "        rate += 1\n"
        "train(1)"
    )
    client = ready(kernel, "loss > 10", code)
    go_on_with(client, "new = 2; rate, much = new, new // 2", "over")
    assert run(client, "print(done)") == str([3, 6, 9, *range(2, 8)])
    assert run(client, "print(rate, much, 'new' in globals())") == "7 1 False"


# Its loss is its own. The one outside is from an earlier training, and high.
HAS_ANOTHER_OUTSIDE = """
import numpy as np
def train(rate):
    loss = 1.0
    for step in range(30):
        loss = loss * rate
        seen.append(loss)
        note(step)
        check()
def note(step):
    return step
def check():
    loss = 99.0
    return loss
seen, loss = [], 50.0
train(1.5)
"""


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("rate, held", [(0.5, True), (1.1, False)])
def test_a_fix_is_judged_by_the_loss_that_it_was_made_for(kernel, rate, held, nested):
    code = HAS_ANOTHER_OUTSIDE
    if nested:
        inside = "    def check():\n        loss = 99.0\n        return loss\n"
        code = code.replace("    loss = 1.0\n", f"{inside}    loss = 1.0\n")
    client = ready(kernel, "loss > 10", code)
    said = go_on_with(client, f"rate = {rate}", "over" if held else "found")
    if held:
        assert not said["true"] and said["found"] is None
        assert said["values"] == {"loss": run(client, "print(f'{seen[-1]:.4g}')")}
    else:
        assert said["found"]["source"] == "loss = loss * rate"


@pytest.mark.parametrize("outside", [0.5, 50.0])
@pytest.mark.parametrize("rate, held", [(1e-9, True), (1.5, False)])
def test_a_fix_is_judged_only_where_the_loss_has_a_value(kernel, outside, rate, held):
    code = HAS_NONE_YET.replace("grow(now, rate)", "grow(now, rate[0])")
    code = f"loss, much = {outside}, [1.5]\n{code}\ndone = train(much)"
    client = ready(kernel, "loss > 10", code)
    said = go_on_with(client, f"much[0] = {rate}", "over")
    assert said["found"] is None and said["true"] is not held
    assert said["values"] == {"loss": run(client, "print(f'{done[-1]:.4g}')")}


@pytest.mark.parametrize("rate, held", [(0.1, True), (1.5, False)])
def test_a_loss_that_is_only_an_argument_is_judged_there(kernel, rate, held):
    code = (
        "weight, rate, seen = 1.0, 1.5, []\n"
        "def report(loss):\n"
        "    seen.append(loss)\n"
        "for step in range(30):\n"
        "    weight = weight * rate\n"
        "    report(weight)"
    )
    client = ready(kernel, "loss > 10", code)
    said = go_on_with(client, f"rate = {rate}", "over")
    assert said["found"] is None and said["true"] is not held
    assert said["values"] == {"loss": run(client, "print(f'{seen[-1]:.4g}')")}


def test_a_function_inside_of_another_shares_its_variables(kernel):
    code = (
        "def train(rate):\n"
        "    loss, seen = 1.0, []\n"
        "    def learn():\n"
        "        nonlocal loss\n"
        "        loss = loss * rate\n"
        "    for step in range(30):\n"
        "        learn()\n"
        "        seen.append(loss)\n"
        "    return seen\n"
        "done = train(1.5)"
    )
    client = ready(kernel, "loss > 10", code)
    said = go_on_with(client, "rate = 0.5", "over")
    assert not said["true"] and said["found"] is None
    assert said["values"] == {"loss": run(client, "print(f'{done[-1]:.4g}')")}


def test_a_fix_that_did_not_help_a_function_is_seen_at_the_end(kernel):
    code = HAS_ANOTHER_OUTSIDE.replace("50.0", "0.0")
    client = ready(kernel, "loss > 10", code)
    assert go_on_with(client, "pass", "over")["true"]


def test_a_fix_that_did_not_help_is_seen_at_the_end(kernel):
    client = ready(kernel, "loss > 10", TRAINS)
    said = go_on_with(client, "pass", "over")
    assert said["true"] and said["found"] is None


def test_it_stands_still_where_it_became_true_again(kernel):
    client = ready(kernel, "loss > 10", TRAINS)
    found = go_on_with(client, "rate = rate / 3", "found")["found"]
    assert found["source"] == "loss = loss * rate"
    assert found["lines"] > client.at + 10


# As in most trainings, the loss says what the step before it has done.
LEARNS = """
import numpy as np
wrong, rate, seen, ones = 1.0, 1.0, [], np.ones(3)
for step in range(40):
    loss = wrong * 2 * ones
    seen.append(float(loss[0]))
    wrong = wrong * rate
    rate = rate * 1.1
"""


def test_a_fix_may_need_some_steps(kernel):
    client = ready(kernel, "loss.mean() > 10", LEARNS)
    said = go_on_with(client, "rate = 0.01", "over")
    assert not said["true"] and said["found"] is None
    seen = eval(run(client, "print(seen)"))
    assert seen[7] > 10 > seen[8] > seen[9]


@pytest.mark.parametrize("fix", ["wrong = float('nan')", "ones[0] = np.nan"])
def test_what_is_no_number_has_not_become_better(kernel, fix):
    client = ready(kernel, "loss.mean() > 10", LEARNS)
    said = go_on_with(client, f"{fix}; rate = 0.01", "over")
    assert said["true"] and "nan" in said["values"]["loss"]


def test_what_was_no_number_before_does_not_count(kernel):
    """As with data that has gaps."""
    code = (
        "import numpy as np\n"
        "prices, rate = np.array([1.0, np.nan]), 1.5\n"
        "for step in range(30):\n"
        "    prices = prices * rate\n"
        "    step"
    )
    client = ready(kernel, "np.nanmax(prices) > 10", code)
    assert not go_on_with(client, "rate = 0.1", "over")["true"]


def test_only_its_own_gaps_do_not_count(kernel):
    """The loss outside is from a training that broke, and no number."""
    code = f"loss = float('nan')\n{HAS_NONE_YET}\ndone = train(1.5)"
    client = ready(kernel, "loss > 10", code)
    assert go_on_with(client, "after = float('nan')", "found", "over")["true"]


def test_a_fix_that_fails_is_told(kernel):
    client = ready(kernel, "loss > 10", TRAINS)
    said = go_on_with(client, "rate = rate / 0", "failed")
    assert said["trouble"].startswith("ZeroDivisionError: ")


@pytest.mark.parametrize("fix", ["momentum = 0", "rate = 0.5; momentum = 0"])
def test_a_name_that_is_not_there_is_told(kernel, fix):
    client = ready(kernel, "loss > 10", TRAINS_IN_A_FUNCTION)
    said = go_on_with(client, fix, "failed")
    assert said["trouble"] == "NameError: there is no momentum to change"


@pytest.mark.parametrize(
    "fix",
    [
        "for group in groups: group['rate'] = 0.1",
        "first = groups[0]; first['rate'] = 0.1",
    ],
)
def test_a_fix_may_use_names_of_its_own(kernel, fix):
    code = (
        "groups, loss = [{'rate': 1.5}], 1.0\n"
        "for step in range(8):\n"
        "    loss = loss * groups[0]['rate']"
    )
    client = ready(kernel, "loss > 10", code)
    said = go_on_with(client, fix, "over")
    assert not said["trouble"] and not said["true"]


def test_a_cell_that_fails_after_the_fix_is_told(kernel):
    client = ready(kernel, "loss > 10", TRAINS)
    said = go_on_with(client, "seen = None; rate = 0", "over")
    assert said["trouble"].startswith("AttributeError: 'NoneType'")


def test_the_values_are_seen_while_it_goes_on(kernel):
    code = "import time\nn = 0\nwhile True:\n    n += 1\n    time.sleep(0.01)"
    client = ready(kernel, "n > 20", code.replace("True", "n < 30"))
    go_on_with(client, "n = -10**6", "running")
    first = int(ask(client, "look")["values"]["n"])
    time.sleep(0.3)
    assert first < int(ask(client, "look")["values"]["n"]) < 0


def test_a_program_that_goes_on_can_be_ended(kernel):
    code = "import time\nn = 0\nwhile n < 30:\n    n += 1\n    time.sleep(0.01)"
    client = ready(kernel, "n > 20", code)
    go_on_with(client, "n = -10**6", "running")
    ask(client, "end")
    assert until(client, "stopped")["trouble"] in ("", None)
    assert reply_for(client, client.cell)["ename"] == "Stopped"
    assert ask(client, "look")["ended"]
    assert int(run(client, "n")) < -9 * 10**5
