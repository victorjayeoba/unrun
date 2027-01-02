"""%%try loss > 10 on virtax, where each fix goes on from the memory of the program."""

import json
import time

from helpers import reply_for, run, start
from test_search import LEARN, REACHES, TRUTH, no_copy_stays  # noqa: F401

TRAINING = LEARN.replace("STEPS", "1200")
LOSS = "    loss = float(np.mean(wrong**2))\n"


def try_fixes(client, condition, *fixes):
    began = time.perf_counter()
    said = run(client, "\n".join([f"%%try {condition}", *fixes]), 180)
    print(f"{said}\n{time.perf_counter() - began:.1f} s")
    return said


def seen(client):
    return json.loads(run(client, "import json; print(json.dumps(seen))", 60))


def test_each_fix_ends_as_the_training_with_that_fix_in_it(client):
    training = start(client, TRAINING)
    assert reply_for(client, training, 90)["status"] == "ok"
    now = seen(client)
    step, before, after = eval(run(client, TRUTH), {"nan": float("nan")})
    fixes = "rate = rate / 1000", "pass", "rate, weights = 0.01, weights * 0.5"
    said = try_fixes(client, "loss > 10", *fixes)
    assert "line 9: loss = float(np.mean(wrong**2))" in said
    assert f"loss: {before:.4g}, then {after:.4g}" in said
    [helped, useless, _] = [
        line for line in said.splitlines() if line.startswith("try-")
    ]
    assert "ended, " in helped
    # A fix that changes nothing breaks on the same line, with the same number.
    assert "loss > 10 again, line 9, 0 s" in useless and f"{after:.4g}" in useless
    assert seen(client) == now
    assert "try-1 (rate = rate / 1000): cell 1" in run(client, "%tree")
    run(client, "%switch try-1", 60)
    tried = seen(client)
    assert len(tried) == 1200 and tried[:step] == now[:step]
    # The same in one go, as if the fix had been in the program.
    fixed = TRAINING.replace("    time.sleep(0.02)\n", "").replace(
        LOSS, f"    if step == {step}: {fixes[0]}\n{LOSS}"
    )
    run(client, fixed, 60)
    assert seen(client) == tried


def test_the_cell_goes_on_while_its_fixes_are_tried(client):
    training = start(client, LEARN.replace("STEPS", "10**9"))
    time.sleep(28)
    asked = start(client, "%%try loss > 10\nrate = 1e-4\npass")
    table = ""
    while not ("runs, 3 s" in table and "again" in table):
        msg = client.get_iopub_msg(timeout=90)
        table = msg["content"].get("data", {}).get("text/plain", table)
    print(table)
    # The stop button ends the fixes, and the next one the cell.
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert reply_for(client, asked, 60)["status"] == "ok"
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert reply_for(client, training, 60)["ename"] == "KeyboardInterrupt"
    assert run(client, "loss < 10") == "False"
    assert "on branch try-1" in run(client, "%switch try-1", 60)
    assert run(client, "loss < 10, rate < 1e-3, step == len(seen)") == str(
        (True, True, True)
    )


def test_fixes_reach_nothing_outside_until_one_is_the_notebook(client):
    run(client, REACHES)
    run(client, "sent, reached = 0, []\nsent = 20\nreached.append(reaches())")
    assert run(client, "reached") == "[True]"
    said = try_fixes(client, "sent > 10", "reached.append('fix')")
    assert "sent > 10 again" in said
    run(client, "def send(much):\n    got = much * 2\n    return reaches(), got")
    run(client, "much = 9\nreached = send(much)")
    said = try_fixes(client, "got > 10", "much = 1")
    assert "%switch try-1" in said
    run(client, "%switch try-1", 60)
    assert run(client, "reached") == "(False, 2)"
    assert run(client, "reaches()") == "True"
