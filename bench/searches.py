"""Looks for the line that made a condition true on real virtax, again and again, where
the answer is known. Usage: bench/searches.py NAME TIMES IN_ONE_NOTEBOOK SEED"""

import json
import random
import re
import sys

from run import RESULTS, host, notebook, seconds

# It puts the folder of `helpers` on the path.
# isort: split
from helpers import reply_for, run, start
from rewinds import wait_for_output

SET_UP = """
import json, os, time
import numpy as np
def turn(chain, step):
    return (chain * 1103515245 + step + 12345) % 2**31
"""
# For the function, its value is another variable than the one out here.
BEGIN = (
    "plan = {plan}\nchain, seen, queue = {seed}, [], []\n"
    "value, loss, weights = {outside}, 0, np.zeros(1)"
)
# Each step changes the chain, so that one step too many or too few is seen.
SHAPES = {
    "a loop": (
        """
for step in range(len(plan)):
    chain = turn(chain, step)
    value = plan[step] + chain % 5
    seen.append(chain)
    {end}
    time.sleep(0.02)
""",
        "value > 10",
        "line 3: value = plan[step] + chain % 5",
    ),
    "a function": (
        """
def train(chain):
    for step in range(len(plan)):
        chain = turn(chain, step)
        value = measure(chain, step)
        seen.append(chain)
        report(value)
        {end}
        time.sleep(0.02)
def measure(chain, step):
    return plan[step] + chain % 5
def report(value):
    value = value / 100
train(chain)
""",
        "value > 10",
        "line 4: value = measure(chain, step)",
    ),
    # Its value is a new variable in each step, without one until the line that did it.
    "a function in a loop": (
        """
def measure(chain, step):
    value = plan[step] + chain % 5
    return value
for step in range(len(plan)):
    chain = turn(chain, step)
    measure(chain, step)
    seen.append(chain)
    {end}
    time.sleep(0.02)
""",
        "value > 10",
        "line 2: value = plan[step] + chain % 5",
    ),
    "an array": (
        """
weights, step = np.zeros((300, 300)), 0
while step < len(plan):
    chain = turn(chain, step)
    weights[:] = plan[step]
    weights += np.random.default_rng(chain).random((300, 300))
    seen.append(chain)
    {end}
    step += 1
    time.sleep(0.02)
""",
        "weights.mean() > 10",
        "line 4: weights[:] = plan[step]",
    ),
    "a list": (
        """
for step, much in enumerate(plan):
    chain = turn(chain, step)
    queue.clear()
    queue.extend(range(chain % 5 + much))
    seen.append(chain)
    {end}
    time.sleep(0.02)
""",
        "len(queue) > 10",
        None,
    ),
    # It keeps the processors busy, so its copies are slower than it was.
    "a training": (
        """
x, w = np.random.default_rng(chain).random((50_000, 32)), np.eye(32)
for step in range(len(plan)):
    chain = turn(chain, step)
    w -= x.T @ np.tanh(x @ w) / 1e8
    loss = plan[step] + chain % 5
    seen.append(chain)
    {end}
""",
        "loss > 10",
        "line 5: loss = plan[step] + chain % 5",
    ),
}
# The longest training takes two minutes on the slowest server.
LONGEST = 180
# How the cell ends, and how often.
ENDS = {
    "ended": ("pass", 35),
    "was stopped": ("if step == {last}: print('on')", 20),
    "still ran": ("if step == {last}: print('on')", 20),
    "failed": ("if step == {last}: plan[step] / 0", 10),
    "killed the kernel": ("if step == {last}: os.kill(os.getpid(), 9)", 15),
}


def make_plan(chance: random.Random) -> list[int]:
    """Low is 0 and high is 20. Half of them start high, as a loss does."""
    high, plan = chance.random() < 0.5, []
    for _ in range(chance.randint(2, 6)):
        plan += [20 * high] * chance.randint(5, 300)
        high = not high
    if 20 not in plan:
        plan += [20] * 10
    return plan


def answer(plan: list[int], seed: int, shape: str) -> list[int]:
    """The chain as it was seen until the last time that it went from low to high."""
    # The queue is emptied in each step, so it gets long again in each that is high.
    each = shape == "a list"
    step = max(
        n for n, much in enumerate(plan) if much and (each or not n or not plan[n - 1])
    )
    chain, seen = seed, []
    for n in range(step):
        chain = (chain * 1103515245 + n + 12345) % 2**31
        seen.append(chain)
    return seen


def found_while_it_runs(client, cell: str, ask: str) -> str:
    """What the search says, once it has ended the cell."""
    undo, said = start(client, ask), ""
    assert reply_for(client, cell, 2 * LONGEST)["ename"] == "Rewound"
    assert reply_for(client, undo, 60)["status"] == "ok"
    while True:
        msg = client.get_iopub_msg(timeout=60)
        if msg["parent_header"].get("msg_id") == undo:
            said += msg["content"].get("text", "")
            if msg["content"].get("execution_state") == "idle":
                return said


def mistake(said: str, seen: list[int], right: list[int], line: str | None):
    if line and line not in said:
        return "another line"
    if seen != right:
        return f"{len(seen)} steps and not {len(right)}"
    return None


def search(client, shape: str, end: str, seed: int, chance: random.Random) -> dict:
    """One line of the results."""
    code, condition, line = SHAPES[shape]
    plan = make_plan(chance)
    last = len(plan) - 1
    if end in ("still ran", "was stopped"):
        if shape == "a list" and plan[-1]:
            plan += [0] * 5
            last = len(plan) - 1
        # It goes on as it is while it is asked.
        plan += [plan[-1]] * 3000
    right = answer(plan[: last + 1], seed, shape)
    # What another training has left there can be high too.
    outside = 50 * ("function" in shape and bool(right) and seed % 2)
    run(client, BEGIN.format(plan=plan, seed=seed, outside=outside), 60)
    cell = start(client, code.format(end=ENDS[end][0].format(last=last)))
    ask = f"%unrun {condition}"
    if end == "still ran":
        wait_for_output(client, cell, LONGEST)
        took, said = seconds(found_while_it_runs, client, cell, ask)
    else:
        if end == "was stopped":
            wait_for_output(client, cell, LONGEST)
            client.control_channel.send(client.session.msg("interrupt_request", {}))
        reply_for(client, cell, LONGEST)
        if end == "ended" and chance.random() < 0.5:
            run(client, "len(seen)")
        took, said = seconds(run, client, ask, 2 * LONGEST)
    if "inside cell" not in said:
        raise AssertionError(said)
    shown = run(client, "print(json.dumps(seen))", 60)
    assert shown.endswith("]"), f"{said}, and then: {shown[-300:]}"
    # unrun may say something above it, about its room.
    seen = json.loads(shown.splitlines()[-1])
    return {
        "steps": last + 1,
        "right one": len(right),
        "steps found": len(seen),
        "seconds back": int(re.search(r"(\d+) s earlier", said)[1]),
        "took": round(took, 2),
        "answer": said,
        "wrong": mistake(said, seen, right, line),
    }


def searches(times: int, in_one: int, seed: int):
    """Whatever goes wrong counts as a wrong one, and the notebook stays the same."""
    chance = random.Random(seed)
    for first in range(1, times + 1, in_one):
        with notebook() as client:
            run(client, SET_UP)
            for number in range(first, min(first + in_one, times + 1)):
                shape = chance.choice([*SHAPES])
                [end] = chance.choices([*ENDS], [often for _, often in ENDS.values()])
                line = {"number": number, "the cell": end, "shape": shape}
                try:
                    line |= search(client, shape, end, seed * 1000 + number, chance)
                except Exception as error:
                    line["wrong"] = f"{type(error).__name__}: {error}"
                yield line


def main():
    name, *numbers = sys.argv[1:]
    times, in_one, seed = map(int, numbers)
    file = RESULTS / f"{name}/{seed}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    wrong = 0
    with file.open("w") as results:
        head = {"times": times, "in one notebook": in_one, "host": host()}
        print(json.dumps(head), file=results, flush=True)
        for line in searches(times, in_one, seed):
            wrong += bool(line["wrong"])
            print(json.dumps(line), file=results, flush=True)
            print(line, flush=True)
    sys.exit(f"{wrong} of {times} were wrong" if wrong else 0)


if __name__ == "__main__":
    main()
