"""%unrun loss > 10, with kernels that do again what the one before them did."""

import time

import pytest
from helpers import reply_for, run, start
from replaying import ReplayingMachines
from test_guest import FALLS_AND_GROWS
from test_proxy import eventually

from unrun import search

GROWS = """
for step in range(40):
    old = loss
    loss = old * 1.5
"""
TRAINS = """
def train():
    weight = loss = 1.0
    for step in range(300):
        weight = weight + 0.1 * weight * 2
        loss = weight * weight
train()
"""
FOREVER = """
import time
n = 0
while True:
    n += 1
    time.sleep(0.01)
"""


MACHINES = ReplayingMachines
pytestmark = pytest.mark.usefixtures("leaves_nothing")


def test_unrun_goes_to_the_line_before_it_became_true(client, fake):
    run(client, "loss = 1.0")
    run(client, GROWS)
    run(client, "loss")
    said = run(client, "%unrun loss > 10", 60)
    assert "back to before loss > 10" in said and "inside cell 2" in said
    assert "line 3: loss = old * 1.5" in said
    assert "loss: 7.594, then 11.39" in said
    assert run(client, "loss, old, step") == "(7.59375, 7.59375, 5)"
    assert run(client, "%tree") == "main: start, cell 1, cell 2, cell 3"
    copies = [args[0] for name, *args in fake.calls if name == "quiet"]
    # Only the one that became the notebook's machine may reach the outside.
    assert [args[0] for name, *args in fake.calls if name == "let_out"] == copies[-1:]


def test_the_last_time_it_became_true_counts(client):
    run(client, "loss = 1.0")
    run(client, GROWS)
    run(client, "loss = 2.0")
    run(client, GROWS)
    run(client, "a = 1")
    said = run(client, "%unrun loss > 10", 60)
    assert "inside cell 4" in said
    assert run(client, "loss") == "6.75"


def test_a_loss_that_was_high_at_first_too(client):
    run(client, "a = 1")
    run(client, FALLS_AND_GROWS)
    said = run(client, "%unrun loss > 10", 60)
    assert "line 6: loss = loss * 2" in said and "loss: 6.4, then 12.8" in said
    assert run(client, "step") == "17"


def test_a_value_that_went_on_to_nan_is_found_too(client):
    run(client, "loss = 1.0")
    run(client, GROWS)
    run(client, "loss = float('nan')")
    run(client, "a = 1")
    assert "inside cell 2" in run(client, "%unrun loss > 10", 60)
    assert run(client, "loss") == "7.59375"


def test_the_last_line_of_a_cell_can_be_it(client):
    run(client, "def train(): return 20.0")
    run(client, "loss = 1.0\nloss = train()")
    said = run(client, "%unrun loss > 10", 60)
    assert "line 2: loss = train()" in said and "loss: 1, then 20" in said
    assert run(client, "loss") == "1.0"


def test_a_cell_that_still_runs_is_ended(client):
    run(client, "loss = 1.0")
    cell = start(client, FOREVER)
    time.sleep(1)
    undo = start(client, "%unrun n > 30")
    ended = reply_for(client, cell, 60)
    assert ended["ename"] == "Rewound"
    assert "went back to before n > 30, inside cell 2" in ended["evalue"]
    assert reply_for(client, undo)["status"] == "ok"
    assert run(client, "n") == "30"


DIES = "import os\nleft = 0\nleft = 3\nleft = 0\nos.kill(os.getpid(), 9)"


def test_a_kernel_that_died_comes_back_before_the_line(client):
    run(client, "a = 1")
    assert reply_for(client, start(client, DIES))["ename"] == "KernelDied"
    said = run(client, "%unrun left < 1", 60)
    assert "line 4: left = 0" in said and "left: 3, then 0" in said
    assert run(client, "left") == "3"


def test_what_a_dead_kernel_did_not_run_is_not_searched(client, proxy):
    proxy.dead_after = 1.0
    run(client, "a = 1")
    assert reply_for(client, start(client, DIES))["ename"] == "KernelDied"
    time.sleep(1)
    refused = "left = 7\nleft = 0"
    assert reply_for(client, start(client, refused))["ename"] == "KernelDied"
    said = run(client, "%unrun left < 1", 60)
    assert "line 4: left = 0" in said and "left: 3, then 0" in said
    assert "inside cell 2" in said
    assert run(client, "left") == "3"


def test_the_variables_of_a_function_are_there_in_the_debugger(client):
    run(client, TRAINS, 60)
    assert "line 5: loss = weight * weight" in run(client, "%unrun loss > 1e6", 60)
    typed, shown = iter(["up", "p step, round(loss), round(weight)", "q"]), []
    client.execute_interactive(
        "%debug",
        allow_stdin=True,
        timeout=30,
        stdin_hook=lambda asked: client.input(next(typed)),
        output_hook=lambda said: shown.append(said["content"].get("text", "")),
    )
    assert "(37, 723456, 1021)" in "".join(shown)


@pytest.mark.parametrize(
    "condition, why",
    [
        ("loss > 1e9", "never became true"),
        ("len(In) > 0", "was true at the oldest snapshot already"),
        ("los > 10", "name 'los' is not defined"),
    ],
)
def test_what_cannot_be_found_changes_nothing(client, condition, why):
    run(client, "loss = 1.0")
    run(client, GROWS)
    before = run(client, "%tree"), run(client, "loss", store_history=False)
    assert why in run(client, f"%unrun {condition}", 60)
    after = run(client, "%tree"), run(client, "loss", store_history=False)
    assert after == before


def test_code_that_does_not_repeat_itself_is_told_apart(client):
    chance = "import random\nn = 0\nwhile n < 5:\n    if random.random() > 0.5:\n        n += 1\n    a = n"
    run(client, "a = 1")
    run(client, chance)
    assert "did something else" in run(client, "%unrun n > 4", 60)
    assert run(client, "n") == "5"


def test_what_waits_for_the_network_in_a_copy_may_take_longer(client, tmp_path):
    """There it fails, and often only after a while."""
    run(client, f"import os, time; ran = {str(tmp_path / 'ran')!r}")
    code = (
        "if os.path.exists(ran):\n    time.sleep(4)\n"
        "open(ran, 'w').close()\nsent = True"
    )
    run(client, code)
    assert "line 4: sent = True" in run(client, "%unrun sent is True", 30)


def test_the_stop_button_ends_the_search(client, fake):
    run(client, "n = 0")
    cell = start(client, FOREVER)
    time.sleep(0.5)
    search = start(client, "%unrun n < 0")
    eventually(lambda: "quiet" in fake.names())
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert "stopped" in reply_for(client, search)["evalue"]
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert reply_for(client, cell)["ename"] == "KeyboardInterrupt"
    assert run(client, "n > 0") == "True"


def test_a_copy_that_goes_another_way_finds_nothing(client, monkeypatch, tmp_path):
    """It would go on to where the notebook has never been."""
    monkeypatch.setattr(search, "NO_NETWORK", 1)
    run(client, f"import os, time; ran = {str(tmp_path / 'ran')!r}\nn = 0")
    code = (
        "again = os.path.exists(ran)\nopen(ran, 'w').close()\n"
        "while again or n < 20:\n    n += 1\n    time.sleep(0.01)"
    )
    run(client, code)
    assert "did something else" in run(client, "%unrun n > 100", 60)
    assert run(client, "n") == "20"


def test_cells_without_a_snapshot_between_them_are_not_passed_over(client, fake):
    run(client, "loss = 1")
    eventually(lambda: fake.names().count("settled") == 2)
    fake.fail_next.add("capture")
    run(client, "other = 2")
    run(client, "loss = 20\nloss = 5")
    run(client, "other = 3")
    said = run(client, "%unrun loss > 10", 60)
    assert "no snapshot between cell 2 and cell 3" in said


def test_what_is_no_condition_is_refused_at_once(client):
    run(client, "x = 1")
    assert "UnrunError" in run(client, "%unrun await f() > 1", 10)


def stop(client):
    client.control_channel.send(client.session.msg("interrupt_request", {}))


def slowly(call):
    def slow(*args):
        time.sleep(1)
        return call(*args)

    return slow


def test_two_stops_are_as_good_as_one(client, fake):
    run(client, "n = 0")
    cell = start(client, FOREVER)
    time.sleep(0.5)
    asked = start(client, "%unrun n < 0")
    # A copy is being made.
    eventually(lambda: "start_from" in fake.names())
    stop(client)
    time.sleep(0.15)
    stop(client)
    assert "stopped" in reply_for(client, asked)["evalue"]
    stop(client)
    assert reply_for(client, cell)["ename"] == "KeyboardInterrupt"


def test_a_stop_may_come_too_late(client, fake, monkeypatch):
    run(client, "loss = 1.0")
    run(client, GROWS)
    monkeypatch.setattr(fake, "remove_point", slowly(fake.remove_point))
    asked = start(client, "%unrun loss > 10")
    eventually(lambda: "let_out" in fake.names(), 30)
    stop(client)
    assert reply_for(client, asked)["status"] == "ok"
    assert run(client, "loss") == "7.59375"
