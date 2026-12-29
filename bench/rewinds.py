"""Goes back into cells on real virtax, again and again in one notebook, and compares
all that the cell had made with what it should be. Usage: bench/rewinds.py TIMES SEED"""

import json
import random
import re
import sys
import tempfile
import time
from pathlib import Path

import work
from run import RESULTS, host, notebook, seconds, taken_back

from helpers import reply_for, run, start

CELL = """
work = Work({seed}, "work.bin")
rounds.append({seed})
print("on")
while True:
    work.step()
    if len(work.at) == 1800:
        {end}
    time.sleep(0.01)
"""
ASK = """
import json
print(json.dumps({"at": work.at, "parts": work.parts(), "rounds": rounds}))
"""
# How the cell ends, and how often. By itself it does so 18 seconds in or later.
ENDS = {
    "still ran": ("pass", 70),
    "spoiled its data and failed": (
        "work.memory[:] = b''; work.objects = None; os.remove('work.bin'); 1 / 0",
        15,
    ),
    "killed the kernel": ("os.kill(os.getpid(), 9)", 15),
}
# Seconds that the clocks in and outside of the machine may differ.
CLOCKS = 0.1


def mistake(said, seed, rounds, asked, limit):
    """What is not as it was at some moment before `limit`, or None. The step that the
    stop came into may be half done, as with the stop button."""
    past = [at for at in said["at"] if at < asked]
    if not past:
        return "the cell had not begun"
    if past[-1] > limit + CLOCKS:
        return f"it is {past[-1] - limit:.2f} s newer than asked for"
    if said["rounds"] != rounds:
        return f"the cells before it left {said['rounds']}"
    with tempfile.TemporaryDirectory() as folder:
        again = work.Work(seed, Path(folder) / "work.bin")
        for _ in said["at"][1:]:
            again.step()
        before = again.parts()
        again.step()
        after = again.parts()
    half_done = False
    for name, part in said["parts"].items():
        half_done |= part != after[name]
        if part != (before if half_done else after)[name]:
            return f"{name} is not what {len(said['at'])} steps make"
    return None


def wait_for_output(client, cell):
    """What is there of earlier cells is passed over."""
    while True:
        msg = client.get_iopub_msg(timeout=60)
        if msg["msg_type"] == "stream" and msg["parent_header"]["msg_id"] == cell:
            return


def rewind(client, end, seed, rounds, chance):
    """One line of the results."""
    cell = start(client, CELL.format(seed=seed, end=ENDS[end][0]))
    rounds.append(seed)
    if end == "still ran":
        wait_for_output(client, cell)
        # There is a point after 10 seconds and one after 20.
        wait = chance.uniform(12, 25)
        age = round(chance.uniform(0.5, wait - 11), 1)
        time.sleep(wait)
        moment = time.time()
        took, answer = seconds(taken_back, client, cell, f"%unrun {age}s")
    else:
        failed = reply_for(client, cell, 60)
        assert failed["ename"] in ("ZeroDivisionError", "KernelDied"), failed
        # So far back that the cell does not get to its end again.
        age, moment = 6, time.time()
        took, answer = seconds(run, client, f"%unrun {age}s", 60)
    asked = time.time() - took
    assert "inside cell" in answer, answer
    shown = run(client, ASK, 60)
    assert shown.endswith("}"), f"{answer}, and then: {shown[-300:]}"
    said = json.loads(shown.splitlines()[-1])
    wrong = mistake(said, seed, rounds, asked, moment - age)
    back = moment - max(at for at in said["at"] if at < asked)
    since = [at for at in said["at"] if at >= asked]
    return {
        "steps": len(said["at"]),
        "seconds back": round(back, 2),
        "as it said": int(re.search(r"(\d+) s earlier", answer)[1]),
        "ran on for": round(since[-1] - since[0], 2) if since else 0,
        "took": round(took, 2),
        "answer": answer,
        "wrong": wrong,
    }


def rewinds(times, seed):
    """Whatever goes wrong counts as a wrong one, and the next has a new notebook."""
    chance, done = random.Random(seed), 0
    while done < times:
        with notebook() as client:
            run(client, Path(work.__file__).read_text() + "\nrounds = []")
            rounds, wrong = [], None
            while done < times and not wrong:
                done += 1
                [end] = chance.choices([*ENDS], [often for _, often in ENDS.values()])
                line = {"number": done, "the cell": end}
                try:
                    line |= rewind(client, end, seed * 1000 + done, rounds, chance)
                except Exception as error:
                    line["wrong"] = f"{type(error).__name__}: {error}"
                wrong = line["wrong"]
                yield line


def main():
    times, seed = map(int, sys.argv[1:])
    file = RESULTS / f"rewinds/{seed}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    wrong = 0
    with file.open("w") as results:
        # With how many there should be, so that missing ones are not overlooked.
        print(json.dumps({"times": times, "host": host()}), file=results, flush=True)
        for line in rewinds(times, seed):
            wrong += bool(line["wrong"])
            print(json.dumps(line), file=results, flush=True)
            print(line, flush=True)
    sys.exit(f"{wrong} of {times} were wrong" if wrong else 0)


if __name__ == "__main__":
    main()
