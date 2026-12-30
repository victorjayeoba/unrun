"""What of the cell no copy would look at: a copy from the middle of it runs before
unrun gets to watch it, and one on a busy server is slower than the notebook was."""

import asyncio
import time

import pytest

from unrun.search import Died, Search, Start, Stretch
from unrun.tree import Point

# Seconds that a line takes, and that a copy runs until it is watched.
LINE, STARTS = 0.01, 0.3
# Lines from the start of the cell to the point inside it.
INSIDE = 100


class Program:
    """A cell of so many lines, and on which of them the condition is true."""

    def __init__(self, lines: int, *true: range, dies=False, slower=1, ends=None):
        self.true = [any(n in some for some in true) for n in range(lines)]
        self.dies = dies
        # How many times slower a copy is, and where the notebook's cell was stopped.
        self.slower, self.ends = slower, ends or lines

    def became_true(self, first: int, last: int) -> int | None:
        rises = (n for n in range(last, first, -1) if self.true[n])
        return next((n for n in rises if not self.true[n - 1]), None)


class SimulatedCopy:
    def __init__(self, program: Program, line: int, held: bool = False):
        self.machine = self
        self._program, self._line = program, line
        self._since = time.monotonic()
        self._state = "held" if held else "runs"
        self._meet = None

    def close(self):
        pass

    async def run(self, frames):
        self._state = "held"

    async def ask(self, do, condition=None, stop_at=None, meet=None, **_):
        program, end = self._program, len(self._program.true)
        now, each = self._line, LINE * self._program.slower
        if self._state in ("runs", "watched"):
            now += int((time.monotonic() - self._since) / each)
        if program.dies and now >= end:
            raise Died("the kernel of a copy died")
        now = min(now, end - 1)
        if do == "watch" and self._line == INSIDE:
            self._line, self._state = now, "over" if now == end - 1 else "held"
        elif do == "go":
            self._since, self._meet = time.monotonic(), meet
            self._state = "watched"
            if stop_at is not None:
                self._line, self._state = self._line + stop_at, "stopped"
        rise = program.became_true(self._line, now)
        over = self._state == "watched" and now == end - 1
        found = {"line": rise, "source": "", "values": {}, "function": "", "trail": 0}
        return {
            "state": "over" if over else self._state,
            "true": program.true[now],
            "ran": (now - self._line) * each,
            "place": self._line,
            "met": self._meet is not None and now >= self._meet,
            "stopped_at": None,
            "error": None,
            "trail": 0,
            "values": {},
            "found": found | {"lines": rise - self._line} if rise else None,
        }

    async def until(self, *states):
        while (said := await self.ask("look"))["state"] not in states:
            await asyncio.sleep(0.05)
        return said


class SimulatedMachines:
    """Points and machines are the copies themselves."""

    def capture(self, copy, name):
        return copy

    def ignore(self, *_):
        pass

    settle = remove = remove_point = let_out = ignore


class SimulatedSearch(Search):
    def __init__(self, program):
        super().__init__(SimulatedMachines(), self.call, self.call, b"", "")
        self._program = program

    async def call(self, call, *args):
        return call(*args)

    async def _start_copy(self, point):
        if isinstance(point, SimulatedCopy):
            return SimulatedCopy(self._program, point._line, held=True)
        copy = SimulatedCopy(self._program, point)
        await asyncio.sleep(STARTS)
        return copy


EARLY = range(5, 20)


def look(program: Program) -> str:
    """The answer of a search from the start of the cell and from inside it."""
    end = program.ends
    inside = Stretch(
        Point(INSIDE, "main", "mid", 1, 0),
        (end - INSIDE) * LINE,
        1,
        None,
        program.dies,
    )
    from_start = Stretch(Point(0, "main", "cell", 0, 0), INSIDE * LINE, 1, [b"cell"])
    now = Start(None if program.dies else program.true[end - 1])
    if end < len(program.true):
        now.place = end
    search = SimulatedSearch(program)
    return asyncio.run(search.find("x", [inside, from_start], now)).text


@pytest.mark.parametrize(
    "program",
    [
        Program(INSIDE + 20, EARLY, range(110, 120)),
        Program(INSIDE + 20, EARLY, range(110, 120), dies=True),
        Program(INSIDE + 150, EARLY, range(110, 115)),
        Program(INSIDE + 20, EARLY, range(110, 115), slower=3),
        Program(INSIDE + 400, EARLY, range(110, 115), slower=3, ends=INSIDE + 20),
    ],
    ids=[
        "the cell ended",
        "the kernel died",
        "the cell went on",
        "the copies are slow",
        "it was stopped, and the copies are slow",
    ],
)
def test_all_that_the_cell_did_is_looked_at(program):
    assert look(program) == "line 110: "


def test_a_slow_copy_goes_on_to_where_the_next_one_starts():
    program = Program(INSIDE + 100, EARLY, range(80, 90), slower=3)
    assert look(program) == "line 80: "
