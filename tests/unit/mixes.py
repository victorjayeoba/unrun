"""Programs with one line that makes the loss high, and two things next to it that could
be taken for that. Each is watched as a whole, with three fixes from just before that
line, and in pieces as from several snapshots.

Left out is a function that gets two different losses, for it is a matter of taste whether
the one or the other has become high there."""

import itertools
import linecache
import random
import sys
import textwrap
from types import SimpleNamespace

from unrun import guest, search

guest.LIBRARIES += (__file__, search.__file__)
BEFORE = """
import asyncio, threading
class Any: pass
def scales(loss):
    loss = loss / 100
    return loss
def lowers(loss):
    loss = loss / 10
def evaluates():
    loss = 0.5
    loss = loss + 1
    return loss
def high():
    loss = 99.0
    return loss
def fails(loss):
    loss = loss / 100
    raise ValueError(loss)
def walks(depth, loss):
    if depth:
        walks(depth - 1, loss / 2)
    return loss
def yields():
    loss = 0.1
    for each in range(2):
        loss = loss * 2
        yield loss
def shows(*loss, **more):
    return len(loss)
def takes(value, call):
    return call(value)
history = [30.0, 2.0, 40.0]
rate = 1.5
"""
BESIDE = [
    "pass",
    "scales(loss)",
    "scales(float(loss))",
    "scales(round(loss, 1))",
    "lowers(loss / 1000)",
    "evaluates()",
    "high()",
    "try:\n    fails(loss)\nexcept ValueError as error:\n    text = str(error)",
    "walks(3, loss)",
    "walks(3, 1.0)",
    "best = max([loss for loss in history])",
    "best = max([\n    loss\n    for loss in history\n    if loss > 0\n])",
    "{\n    loss:\n    1\n    for loss in history\n}",
    "[[loss for loss in history] for each in range(2)]",
    "best = sum(loss for loss in history)",
    "sorted(history, key=lambda loss: -loss)",
    "sorted(history[1:2], key=lowers)",
    "takes(loss, scales)",
    "class Settings:\n    loss = 0\n    rows = 1",
    "for each in yields():\n    low = each",
    "shows(loss, 1, a=2)",
    "kept = loss; del loss; loss = kept",
    "thread = threading.Thread(target=scales, args=[loss])\nthread.start()\nthread.join()",
    "thing = Any()\nthing.loss = 30",
    "other = (\n    loss\n    + 1\n)",
]
LINE = "loss = loss * rate"
# What a fix just before that line leads to: whether it is high at the end, and what it
# was when it got high once more.
FIXES = {
    "pass": (True, None),
    "rate = 0.1": (False, None),
    "loss = 4.0": (True, "13.5"),
}
AROUND = {
    "a cell": f"""
loss = 1.0
for step in range(9):
    #
    {LINE}
    #
after = 1
""",
    "a function": f"""
def train():
    loss = 1.0
    for step in range(9):
        #
        {LINE}
        #
done = train()
after = 1
""",
    "a function with a global": f"""
def train():
    global loss
    loss = 1.0
    for step in range(9):
        #
        {LINE}
        #
done = train()
after = 1
""",
    "a function that gets it": f"""
def train(loss):
    for step in range(9):
        #
        {LINE}
        #
done = train(1.0)
after = 1
""",
    "a function for each step": f"""
def learn(loss):
    {LINE}
    #
    return loss
last = 1.0
for step in range(9):
    last = learn(last)
    after = 1
""",
    "a function that ends with it": f"""
def learn():
    global loss
    {LINE}
loss = 1.0
for step in range(9):
    #
    learn()
    #
after = 1
""",
    "a function inside of another": f"""
def train():
    loss = 1.0
    def learn():
        nonlocal loss
        {LINE}
    for step in range(9):
        #
        learn()
        #
done = train()
after = 1
""",
    "a task": f"""
async def train():
    loss = 1.0
    for step in range(9):
        #
        {LINE}
        #
        await asyncio.sleep(0)
asyncio.run(train())
after = 1
""",
    "a generator": f"""
def train():
    loss = 1.0
    for step in range(9):
        #
        {LINE}
        #
        yield loss
for each in train():
    after = 1
""",
}


class Watch(guest.Watch):
    """Waits for nobody, and keeps what it would say after so many lines."""

    def __init__(self, until: int | None = None, inside=False):
        self._until = until
        super().__init__("loss > 10", inside)

    def _wait(self, state):
        self.state = "running"

    def _comes_by(self, frame, line):
        return self._lines == self._until


class Try(Watch):
    """Goes to where it was found, and on from there with a fix."""

    def __init__(self, found: dict, fix: str):
        self._there, self._with = found, fix
        super().__init__()

    def _wait(self, state):
        self.state = state
        if state == "held":
            there = {name: self._there[name] for name in ("function", "owner")}
            self.go(0, stop_at=self._there["began"], stay=True, **there)
        else:
            self.go(self._lines, fix=self._with)


class Later:
    """Begins to watch after so many lines."""

    def __init__(self, lines: int, until: int | None):
        self._left, self._until, self.watch = lines, until, None
        sys.monitoring.use_tool_id(guest.TOOL, "later")
        sys.monitoring.register_callback(guest.TOOL, guest.LINE, self._line)
        sys.monitoring.set_events(guest.TOOL, guest.LINE)

    def _line(self, code, number):
        if not guest._is_users(code):
            return guest.DISABLE
        if guest.threading.current_thread() is guest.threading.main_thread():
            self._left -= 1
            if not self._left:
                sys.monitoring.free_tool_id(guest.TOOL)
                self.watch = Watch(self._until, inside=True)
        return None


def run(program, outside: float | None, begin) -> dict:
    names = {"__name__": "__main__"}
    exec(compile(BEFORE, "/before.py", "exec"), names)
    if outside is not None:
        names["loss"] = outside
    sys.monitoring.restart_events()
    watch = begin()
    exec(program, names)
    if isinstance(watch, Later):
        watch = watch.watch
    watch.end(names)
    said = watch.look()
    return said["met"] or said


def in_pieces(program, outside, ends: list[int]) -> tuple[int, dict] | None:
    """As a search puts it together, the newest one first."""
    looks, stretches = [], []
    for first, last in itertools.pairwise([0, *ends, None]):
        until = last and last - first

        def begin(first=first, until=until):
            return Later(first, until) if first else Watch(until)

        said = run(program, outside, begin)
        looks.insert(0, SimpleNamespace(result=lambda said=said, at=first: (at, said)))
        stretches.insert(0, SimpleNamespace(frames=None if first else [b"cell"]))
    searched = SimpleNamespace(_looks=looks, _stretches=stretches)
    for n in range(len(looks)):
        if rise := search.Search._last_rise(searched, n):
            _, first, found = rise
            return first + found["lines"], found
    return None


def main(around: str, seed: str):
    chance, wrong, count = random.Random(seed), 0, 0
    sides = itertools.product(BESIDE, BESIDE, (None, 0.5, 50.0))
    for first, second, outside in sides:
        rows = AROUND[around].splitlines()
        beside, source = iter([first, second]), ""
        for row in rows:
            indent = row[: len(row) - len(row.lstrip())]
            new = next(beside) if row.strip() == "#" else row.strip()
            source += textwrap.indent(new, indent) + "\n"
        file = f"/{count}.py"
        linecache.cache[file] = len(source), None, source.splitlines(True), file
        program, count = compile(source, file, "exec"), count + 1
        whole = run(program, outside, Watch)
        found = whole["found"] or {"source": None, "values": {}, "lines": 0}
        if (found["source"], found["values"].get("loss")) != (LINE, "11.39"):
            wrong += 1
            print(f"{source}\nwith {outside} outside: {found}", flush=True)
            continue
        for fix, expected in FIXES.items():
            said = run(program, outside, lambda it=(found, fix): Try(*it))
            again = said["found"] and said["found"]["values"]["loss"]
            if said["trouble"] or (said["true"], again) != expected:
                wrong += 1
                print(f"{source}\nwith {outside} outside, {fix}: {said}", flush=True)
        cuts = sorted(chance.sample(range(1, whole["lines"] - 1), 2))
        rise = in_pieces(program, outside, cuts)
        if not rise or rise != (found["lines"], rise[1] | {"source": LINE}):
            wrong += 1
            print(
                f"{source}\nwith {outside} outside, cut at {cuts}: {rise}", flush=True
            )
    sys.exit(f"{wrong} wrong answers in {count} programs" if wrong else 0)


if __name__ == "__main__":
    main(*sys.argv[1:])
