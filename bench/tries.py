"""Tries fixes on real virtax, again and again, and compares each with a plain Python that
runs the same program from its start with that fix in it. Usage: bench/tries.py NAME
TIMES IN_ONE_NOTEBOOK SEED"""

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
import hashlib, json, subprocess, sys, time
import numpy as np
def turn(chain, step):
    return (chain * 1103515245 + step + 12345) % 2**31
def digest(state):
    return hashlib.sha256(repr(state).encode()).hexdigest()
"""
# The rate grows until the loss does too. Each has its loss last in `seen`, and then what
# else there is at its end.
SHAPES = {
    "a loop": (
        """
chain, rate, loss, limit, seen = {seed}, 0.9, 1.0, 1e9, []
for step in range({steps}):
    chain = turn(chain, step)
    rate *= {grows}
    {fix}
    loss = min(loss * rate + chain % 7 / 10, limit)
    seen.append([chain, rate, loss])
    {end}
    time.sleep(0.01)
""",
        "[chain, rate, loss, limit, step]",
    ),
    "a function": (
        """
def train(chain, rate, loss, limit):
    for step in range({steps}):
        chain = turn(chain, step)
        rate *= {grows}
        {fix}
        loss = after(loss, rate, chain, limit)
        seen.append([chain, rate, limit, loss])
        report(loss)
        {end}
        time.sleep(0.01)
def after(loss, rate, chain, limit):
    return min(loss * rate + chain % 7 / 10, limit)
def report(loss):
    loss = loss / 100
seen = []
train({seed}, 0.9, 1.0, 1e9)
""",
        "[]",
    ),
    # Its loss is a new variable in each step. The one outside is of an earlier training.
    "a function in a loop": (
        """
def after(before):
    global rate, limit
    {fix}
    loss = min(before * rate + chain % 7 / 10, limit)
    seen.append([chain, rate, limit, loss])
    {end}
    return loss
chain, rate, last, limit, seen = {seed}, 0.9, 1.0, 1e9, []
loss = 50.0
for step in range({steps}):
    chain = turn(chain, step)
    rate *= {grows}
    last = after(last)
    time.sleep(0.01)
""",
        "[chain, rate, last, limit, loss, step]",
    ),
    "a training": (
        """
random = np.random.default_rng({seed})
goal, weights, limit = random.normal(size=8) * 3, np.zeros(8), 1e9
rate, step, seen = 1.2, 0, []
while step < {steps}:
    batch = random.normal(size=(64, 8))
    wrong = batch @ (weights - goal) + random.normal(size=64)
    wrong = np.clip(wrong, -limit, limit)
    {fix}
    loss = float(np.mean(wrong**2))
    seen.append([rate, loss])
    {end}
    weights -= rate * batch.T @ wrong / 64
    step, rate = step + 1, rate * {grows}
    time.sleep(0.01)
""",
        "[goal, weights.tobytes(), rate, step, random.bit_generator.state]",
    ),
}
FIXES = [
    "rate = rate / {much}",
    "rate /= {much}; limit = 1e6",
    "limit = 3",
    "rate = 0.5 if rate > 0.1 else momentum",
    "rate = momentum",
    "rate = 1 / 0",
]
# How the cell ends, and how often.
ENDS = {
    "ended": ("pass", 40),
    "failed": ("if loss > 1e5: raise ValueError('diverged')", 20),
    "still ran": ("if step == {on}: print('on')", 40),
}
# In a Python of its own, where nothing is ever held or copied.
PLAIN = """
time.sleep = lambda seconds: None
def outcome(program, state):
    names = dict(globals())
    try:
        exec(program, names)
    except Exception as error:
        names["error"] = f"{type(error).__name__}: {error}"
    seen = names["seen"]
    high = [not row[-1] <= 10 for row in seen]
    became = [n for n in range(1, len(high)) if high[n] and not high[n - 1]]
    return {
        "error": names.get("error"),
        "became": [[n, f"{seen[n][-1]:.4g}"] for n in became],
        "high": high[-1],
        "last": f"{seen[-1][-1]:.4g}",
        "ends with": digest([seen, eval(state, names)]),
    }
print(json.dumps([outcome(*each) for each in json.load(sys.stdin)]))
"""


def plain(client, state: str, programs: list[str]) -> list[dict]:
    asked = json.dumps([[program, state] for program in programs])
    shown = run(
        client,
        f"print(subprocess.run([sys.executable, '-c', {SET_UP + PLAIN!r}],"
        f" input={asked!r}, capture_output=True, text=True, check=True).stdout)",
        120,
    )
    assert shown.endswith("]"), shown[-300:]
    return json.loads(shown.splitlines()[-1])


def expected(known: dict, step: int, line: int) -> tuple[str, str | None]:
    """What the table says of such a program, and the loss next to it. It was broken at
    this step already, whatever the fix."""
    again = [loss for n, loss in known["became"] if n > step]
    if again:
        return f"loss > 10 again, line {line}", again[0]
    if known["error"]:
        return known["error"], None
    return "still loss > 10 at the end" if known["high"] else "ended", known["last"]


def mistake(row: list[str], known: dict, step: int, line: int) -> str | None:
    says, loss = expected(known, step, line)
    if not row[-1].startswith(f"{says}, "):
        return f"{row[-1]}, and not {says}"
    if loss and row[2] != f"loss: {loss}":
        return f"{row[2]}, and not {loss}"
    return None


def try_fixes(client, shape: str, end: str, chance: random.Random) -> dict:
    """One line of the results."""
    code, state = SHAPES[shape]
    ends, steps = ENDS[end][0], 2000 if end == "still ran" else chance.randint(400, 900)
    lines = [line for line in code.strip().splitlines() if "{fix}" not in line]
    line = next(n for n, each in enumerate(lines, 1) if " loss = " in each)

    def program(fix="", on=-1):
        text = code if fix else re.sub(r" *\{fix\}\n", "", code)
        return text.format(fix=fix, steps=steps, end=ends.format(on=on), **numbers)

    while True:
        grows = round(chance.uniform(1.0008, 1.004), 5)
        numbers = {"seed": chance.randrange(2**31), "grows": grows}
        became = plain(client, state, [program()])[0]["became"]
        if became and became[-1][0] < min(steps - 50, 1000):
            break
    step = became[-1][0]
    fixes = chance.sample(FIXES, 2)
    fixes = [fix.format(much=chance.choice([1.1, 1.5, 3, 10, 100])) for fix in fixes]
    fixes.insert(chance.randint(0, 2), "pass")

    cell = start(client, program(on=step + 40))
    if end == "still ran":
        wait_for_output(client, cell, 60)
    else:
        reply_for(client, cell, 60)
    took, said = seconds(run, client, "\n".join(["%%try loss > 10", *fixes]), 180)
    rows = [row.split("   ") for row in said.splitlines() if row.startswith("try-")]
    rows = [[part.strip() for part in row if part.strip()] for row in rows]
    # It waits for a cell that still runs.
    left = run(client, f"print(digest([seen, {state}]))", 90).splitlines()[-1]
    fixed = [program(f"if step == {step}: {fix}") for fix in fixes]
    untouched, *known = plain(client, state, [program(), *fixed])
    tries = []
    for fix, row, each in zip(fixes, rows, known, strict=True):
        wrong = mistake(row, each, step, line)
        if not wrong and row[-1].startswith("ended"):
            run(client, f"%switch {row[0]}", 60)
            ended = run(client, f"print(digest([seen, {state}]))").splitlines()[-1]
            wrong = None if ended == each["ends with"] else "another end"
        tries.append({"fix": fix, "says": row[-1], "wrong": wrong})
    run(client, "%switch main", 60)
    wrong = [f"{each['fix']}: {each['wrong']}" for each in tries if each["wrong"]]
    if f"line {line}: " not in said:
        wrong.append("another line")
    if left != untouched["ends with"]:
        wrong.append("the notebook is not as it was")
    return {
        "steps": steps,
        "broke at": step,
        "took": round(took, 2),
        "tries": tries,
        "wrong": "; ".join(wrong) or None,
    }


def tries(times: int, in_one: int, seed: int):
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
                    line |= try_fixes(client, shape, end, chance)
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
        for line in tries(times, in_one, seed):
            wrong += bool(line["wrong"])
            print(json.dumps(line), file=results, flush=True)
            print(line, flush=True)
    sys.exit(f"{wrong} of {times} were wrong" if wrong else 0)


if __name__ == "__main__":
    main()
