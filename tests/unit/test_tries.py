"""%%try loss > 10, with kernels that do again what the one before them did."""

import time

import pytest
from helpers import reply_for, run, start
from replaying import ReplayingMachines
from test_proxy import eventually
from test_search import FOREVER, slowly, stop

from unrun import tries

MACHINES = ReplayingMachines
pytestmark = pytest.mark.usefixtures("leaves_nothing")
TRAINS = """
import time
for step in range(40):
    rate = rate * 1.1
    loss = loss * rate
    time.sleep(0.01)
"""
BEGIN = "rate, loss = 1.0, 1.0"


def trained(fix=None):
    """The same without unrun, with the fix before the line that did it."""
    rate, loss = 1.0, 1.0
    for _ in range(40):
        rate = rate * 1.1
        if fix and loss <= 10 < loss * rate:
            rate, fix = fix(rate), None
        loss = loss * rate
    return rate, loss


def test_each_fix_that_holds_becomes_a_branch(client, fake):
    run(client, BEGIN)
    run(client, TRAINS)
    now = run(client, "print((rate, loss))")
    said = run(client, "%%try loss > 10\nrate = rate / 1e3\npass\nrate = 0.01", 90)
    assert "from just before it, inside cell 2" in said
    assert "line 4: loss = loss * rate" in said and "loss: 7.4, then 14.42" in said
    assert "%switch try-1 goes on from there. Your notebook is as it was" in said
    last = said[said.rindex("try-1   ") :].splitlines()
    assert last[0].startswith("try-1   rate = rate / 1e3   loss: 8.75e-69")
    assert "ended, " in last[0] and "ended, " in last[2]
    assert "still loss > 10 at the end, " in last[1]
    # Nothing has happened to the notebook.
    assert run(client, "print((rate, loss))") == now
    assert run(client, "%tree").splitlines()[1:] == [
        "  try-1 (rate = rate / 1e3): cell 2",
        "  try-3 (rate = 0.01): cell 2",
    ]
    assert "no branch try-2" in run(client, "%switch try-2")
    assert run(client, "%switch try-1", 60) == "on branch try-1, after cell 2"
    right = trained(lambda rate: rate / 1e3)
    assert run(client, "print((rate, loss))") == str(right)
    run(client, "loss = 3")
    assert run(client, "%unrun", 60) == "back to before cell 4"
    assert run(client, "%switch try-3", 60) == "on branch try-3, after cell 2"
    assert run(client, "print((rate, loss))") == str(trained(lambda rate: 0.01))


def test_a_fix_that_helps_for_a_while_says_until_when(client):
    run(client, BEGIN)
    run(client, TRAINS)
    said = run(client, "%%try loss > 10\nrate = rate / 3", 60)
    assert "loss > 10 again, line 4, 0 s" in said
    assert "no fix held. Your notebook is as it was" in said


def test_copies_of_a_try_reach_nothing_outside(client, fake):
    run(client, BEGIN)
    run(client, TRAINS)
    run(client, "%%try loss > 10\nrate = 0", 60)
    assert "quiet" in fake.names() and "let_out" not in fake.names()


def test_a_fix_that_cannot_be_used_says_why(client):
    run(client, BEGIN)
    run(client, TRAINS)
    said = run(client, "%%try loss > 10\nrate = 1 / 0\nmomentum = 2\nrate = None", 60)
    assert "ZeroDivisionError: division by zero, 0 s" in said
    assert "NameError: there is no momentum to change" in said
    assert "TypeError: unsupported operand" in said
    assert "no fix held. Your notebook is as it was" in said
    assert run(client, "%tree") == "main: start, cell 1, cell 2"


def test_the_next_try_forgets_what_nobody_has_switched_to(client):
    run(client, BEGIN)
    run(client, TRAINS)
    for fix in ("rate = 0", "rate = 1e-9"):
        run(client, f"%%try loss > 10\n{fix}\n{fix}", 60)
    assert "try-3" not in run(client, "%tree") and "1e-9" in run(client, "%tree")
    run(client, "%switch try-2", 60)
    run(client, "%switch main", 60)
    run(client, "%%try loss > 10\nrate = 2e-9\nrate = 3e-9", 60)
    assert run(client, "%tree").splitlines()[1:] == [
        "  try-2 (rate = 1e-9): cell 2",
        "  try-1 (rate = 2e-9): cell 2",
        "  try-3 (rate = 3e-9): cell 2",
    ]


def test_the_cell_goes_on_while_fixes_are_tried_and_a_stop_keeps_them(client, fake):
    """The loop has no end, so somebody has to say when it is enough."""
    run(client, "a = 1")
    cell = start(client, FOREVER)
    time.sleep(1)
    asked = start(client, "%%try n > 30\nn = -10**6\npass")
    shown = []
    while not any("runs, " in text and "still n > 30, " in text for text in shown):
        msg = client.get_iopub_msg(timeout=30)
        if "data" in msg["content"]:
            shown.append(msg["content"]["data"]["text/plain"])
    stop(client)
    assert reply_for(client, asked)["status"] == "ok"
    stop(client)
    assert reply_for(client, cell)["ename"] == "KeyboardInterrupt"
    assert run(client, "%tree").endswith("try-1 (n = -10**6): cell 2")
    assert int(run(client, "n")) > 30


# Once n is large, one of its lines takes minutes, and no stop gets through to it.
GETS_SLOW = """
for step in range(5):
    n = n * 2
    total = sum(range(n))
    step
"""


@pytest.mark.parametrize("how", ["the limit", "a stop"])
def test_a_long_call_into_c_does_not_keep_a_try_alive(client, monkeypatch, how):
    monkeypatch.setattr(tries, "END_LIMIT", 1)
    if how == "the limit":
        monkeypatch.setattr(tries, "TRY_LIMIT", 3)
    run(client, "n = 10")
    run(client, GETS_SLOW)
    asked = start(client, "%%try n > 100\nn = 10**11\nn = -n")
    shown = ""
    while "ended, " not in shown:
        msg = client.get_iopub_msg(timeout=30)
        shown = msg["content"].get("data", {}).get("text/plain", "")
    if how == "a stop":
        stop(client)
    assert reply_for(client, asked, 15)["status"] == "ok"
    while "does not stop" not in shown:
        msg = client.get_iopub_msg(timeout=5)
        shown = msg["content"].get("data", {}).get("text/plain", "")
    assert run(client, "%tree").endswith("try-2 (n = -n): cell 2")


def test_a_stop_while_the_copies_start_does_not_count_against_the_fixes(
    client, fake, monkeypatch
):
    monkeypatch.setattr(tries, "END_LIMIT", 1)
    run(client, BEGIN)
    run(client, TRAINS)
    asked, text = start(client, "%%try loss > 10\nrate = 0\nrate = 1e-9"), ""
    while "from just before it" not in text:
        text = client.get_iopub_msg(timeout=30)["content"].get("text", "")
    fake.start_delay = 3
    time.sleep(1)
    stop(client)
    assert reply_for(client, asked)["status"] == "ok"
    fake.start_delay = 0
    assert run(client, "%tree").splitlines()[1:] == [
        "  try-1 (rate = 0): cell 2",
        "  try-2 (rate = 1e-9): cell 2",
    ]


def test_a_stop_while_the_search_clears_away_is_not_lost(client, fake, monkeypatch):
    run(client, "a = 1")
    cell = start(client, FOREVER)
    time.sleep(1)
    monkeypatch.setattr(fake, "remove_point", slowly(fake.remove_point))
    asked = start(client, "%%try n > 30\nn = -10**6")
    eventually(lambda: "remove_point" in fake.names())
    stop(client)
    assert "stopped, and nothing was changed" in reply_for(client, asked)["evalue"]
    stop(client)
    assert reply_for(client, cell)["ename"] == "KeyboardInterrupt"


def test_what_a_try_cannot_find_changes_nothing(client):
    run(client, BEGIN)
    run(client, TRAINS)
    said = run(client, "%%try loss > 1e99\nrate = 0", 60)
    assert "never became true" in said
    assert run(client, "%tree") == "main: start, cell 1, cell 2"


@pytest.mark.parametrize("fails", ["capture", "settle"])
def test_a_try_that_virtax_fails_changes_nothing(client, fake, monkeypatch, fails):
    def stays(machine, name):
        """Whether this is where the fixes start."""
        point = capture(machine, name)
        asked = [go for cell in fake.did[point]["asked"].values() for go in cell]
        if any(go.get("stay") for go in asked):
            fake.fail_next.add(fails)
            if fails == "capture":
                fake.calls.append(("remove_point", point))
                fake._called("capture")
        return point

    capture = fake.capture
    run(client, BEGIN)
    run(client, TRAINS)
    monkeypatch.setattr(fake, "capture", stays)
    said = run(client, "%%try loss > 10\nrate = 0", 60)
    assert f"{fails} failed" in said
    assert run(client, "%tree") == "main: start, cell 1, cell 2"
