"""Random cells, commands and failures of virtax, against a simple model of what a user
has to see. The kernels here do carry their state over: the list `log`, and the number of
the next cell. `SEED=100 SEEDS=12 SECONDS=25 pytest tests/unit/test_random.py` plays other
and longer games than the ones it always plays."""

import json
import os
import random
import re
import time
from dataclasses import dataclass, field

import pytest
from fakes import FakeMachines
from helpers import connect_client, free_endpoints, reply_for, run, running
from jupyter_client import BlockingKernelClient
from test_proxy import eventually

from unrun import proxy as proxy_module
from unrun.proxy import Proxy
from unrun.tree import Tree
from unrun.vm import VmError

SEED, SEEDS = int(os.environ.get("SEED", 0)), int(os.environ.get("SEEDS", 3))
SECONDS = float(os.environ.get("SECONDS", 10))

FAILURES = [
    "capture",
    "start_from",
    "connect",
    "pool_used",
    "hibernate",
    "wake",
    "busy",
]
AFTER_A_DEATH = ["undo", "undo", "undo_seconds", "undo_seconds", "switch", "switch"]
MOVES = [
    *AFTER_A_DEATH,
    *["cell"] * 5,
    "cell_that_fails",
    "long_cell",
    "long_cell",
    "silent_cell",
    "undo_to_a_cell",
    "branch",
    "switch",
    "pause",
    "die",
    "die_inside_a_cell",
]

SETUP = """
def put(x):
    import json, os
    log.append(x)
    file = FOLDER + f'/{os.getpid()}.state'
    with open(file + '.new', 'w') as new:
        json.dump([log, get_ipython().execution_count], new)
    os.replace(file + '.new', file)
log = LOG
get_ipython().execution_count = COUNT
"""
# A known gap: a kernel that dies in the seconds in which its points are given up leaves
# no point but one of itself.
DEAD_POINT = "a point of a dead kernel"


class StatefulMachines(FakeMachines):
    def __init__(self, folder):
        super().__init__(folder)
        self.taken = {}

    def create_kernel(self, name, key):
        machine = super().create_kernel(name, key)
        self._restore(machine, [], 1)
        return machine

    def capture(self, machine, name):
        point = super().capture(machine, name)
        try:
            pid = int((self._folder / f"{machine}.pid").read_text())
            os.kill(pid, 0)
            self.taken[point] = json.loads(self._state(pid).read_text())
        except (FileNotFoundError, ProcessLookupError):
            self.taken[point] = None
        return point

    def start_from(self, point, name, quiet=False):
        assert ("remove_point", point) not in self.calls
        if self.taken[point] is None:
            raise VmError(DEAD_POINT)
        machine = super().start_from(point, name)
        self._restore(machine, *self.taken[point])
        return machine

    def _state(self, pid):
        return self._folder / f"{pid}.state"

    def _restore(self, machine, log, count):
        client = BlockingKernelClient()
        client.load_connection_file(str(self._folder / f"{machine}.json"))
        client.start_channels()
        values = {"FOLDER": str(self._folder), "LOG": log, "COUNT": count}
        code = SETUP
        for name, value in values.items():
            code = code.replace(name, repr(value))
        assert reply_for(client, client.execute(code, silent=True))["status"] == "ok"
        client.stop_channels()
        pid = int((self._folder / f"{machine}.pid").read_text())
        self._state(pid).write_text(json.dumps([log, count]))


@dataclass
class Branch:
    """What the user knows of a branch."""

    last: int = 0
    state: list | None = field(default_factory=list)
    # The cell it starts after.
    first: int = 0
    # The states that a point after a cell may hold.
    after: dict[int, list] = field(default_factory=dict)
    # The user was told that points are missing.
    told: bool = False
    dead: bool = False
    # It died inside a cell, so its newest point may be from in there.
    died_inside: bool = False

    def __post_init__(self):
        self.after = {self.last: [self.state]}

    def ran(self, numbers):
        self.last += 1
        self.state = self.state + numbers
        self.after[self.last] = [self.state]

    def changed(self):
        self.after.setdefault(self.last, []).append(self.state)

    def back(self, last, state):
        self.last, self.state = last, state
        self.dead = self.died_inside = False
        self.after = {cell: s for cell, s in self.after.items() if cell <= last}


class Over(Exception):
    """There is nothing left to play with."""


class Player:
    def __init__(self, client, fake, seed):
        self.client, self.fake, self.random = client, fake, random.Random(seed)
        self.branches, self.on = {"main": Branch()}, "main"
        self.numbers = 0
        self.failing = False
        self.story = []

    @property
    def now(self):
        return self.branches[self.on]

    def play(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.fake.used = self.random.choice([0.1, 0.1, 0.1, 0.6])
            self.fake.settle_delay = self.random.choice([0, 0, 0.3])
            self.fake.capture_delay = self.random.choice([0, 0, 0.2])
            self.fake.fail_next.clear()
            self.failing = self.random.random() < 0.3
            if self.failing:
                self.fake.fail_next.add(self.random.choice(FAILURES))
            move = self.random.choice(AFTER_A_DEATH if self.now.dead else MOVES)
            self.story.append(
                f"{move} on {self.on} after cell {self.now.last}, pool "
                f"{self.fake.used}, fails: {self.fake.fail_next or 'nothing'}"
            )
            getattr(self, move)()
            if not self.now.dead:
                assert self.look() == self.now.state

    def say(self, code):
        """What it answers, without the notices of unrun, which are noted."""
        said = run(self.client, code)
        self.story.append(f"    {code!r} -> {said!r}")
        if DEAD_POINT in said:
            raise Over
        notices = [line for line in said.splitlines() if line.startswith("unrun ")]
        self.now.told |= bool(notices)
        return "\n".join(line for line in said.splitlines() if line not in notices)

    def look(self):
        """The state as it is, by a request that is no cell."""
        for _ in range(3):
            asked = self.client.execute("", silent=True, user_expressions={"s": "log"})
            reply = reply_for(self.client, asked)
            if reply["status"] == "ok":
                return eval(reply["user_expressions"]["s"]["data"]["text/plain"])
            assert "does not wake up" in reply["evalue"], reply
        raise AssertionError("it does not wake up")

    def new_numbers(self, count):
        self.numbers += count
        return list(range(self.numbers - count + 1, self.numbers + 1))

    def cell(self, count=1, end="", answer=""):
        numbers = self.new_numbers(count)
        pause = "; time.sleep(0.2)" if count > 1 else ""
        said = self.say(
            "import time\n" + "".join(f"put({n}){pause}\n" for n in numbers) + end
        )
        if "does not wake up" not in said:
            assert said == answer
            self.now.ran(numbers)

    def cell_that_fails(self):
        self.cell(end="1 / 0", answer="ZeroDivisionError: division by zero")

    def long_cell(self):
        self.cell(count=5)

    def silent_cell(self):
        numbers = self.new_numbers(1)
        asked = self.client.execute(f"put({numbers[0]})", silent=True)
        if reply_for(self.client, asked)["status"] == "ok":
            self.now.state = self.now.state + numbers
            self.now.changed()

    def pause(self):
        time.sleep(self.random.uniform(0.2, 0.9))

    def die(self):
        self.now.dead = "KernelDied" in self.say("import os; os.kill(os.getpid(), 9)")

    def die_inside_a_cell(self):
        self.fake.used = 0.1
        numbers = self.new_numbers(20)
        code = "".join(f"put({n}); time.sleep(0.2)\n" for n in numbers)
        cell = self.client.execute("import time\n" + code)
        time.sleep(1.3)
        self.fake.kill_kernel()
        said = reply_for(self.client, cell)["evalue"]
        self.story.append(f"    -> {said}")
        self.now.dead = self.now.died_inside = "the kernel died" in said

    def undo(self):
        self._undo("%unrun", self.now.last + self.now.dead)

    def undo_to_a_cell(self):
        if self.now.last:
            cell = self.random.randint(1, self.now.last)
            self._undo(f"%unrun {cell}", cell)

    def _undo(self, command, cell):
        now, said = self.now, self.say(command)
        if said.startswith("back"):
            assert said == f"back to before cell {cell}"
            state = self.look()
            assert state in now.after.get(cell - 1, [state])
            now.back(cell - 1, state)
        elif "no point" in said or "nothing" in said:
            assert now.told or cell <= now.first or cell - 1 not in now.after
            now.after.pop(cell - 1, None)
            if now.dead:
                raise Over
        else:
            assert self.failing, said

    def undo_seconds(self):
        now, said = self.now, self.say("%unrun 0.3s")
        if inside := re.search(r"inside cell (\d+)", said):
            cell, state = int(inside[1]), self.look()
            assert cell == now.last + now.dead
            before = now.after[cell - 1]
            assert now.told or any(state[: len(s)] == s for s in before)
            now.back(cell, state)
            now.after[cell] = [state]
        elif before := re.search(r"back to before cell (\d+)", said):
            last, state = int(before[1]) - 1, self.look()
            assert state in now.after.get(last, [state])
            now.back(last, state)
        else:
            assert self.failing or "no point" in said or "older" in said, said
            if now.dead and not self.failing:
                raise Over

    def branch(self):
        now, name = self.now, f"b{len(self.branches)}"
        said = self.say(f"%branch {name}")
        if "UnrunError" in said:
            assert self.failing, said
            return
        assert said == f"on branch {name}, {self._after(now)}"
        now.changed()
        self.branches[name] = Branch(now.last, now.state, first=now.last)
        self.on = name

    def switch(self):
        left, name = self.now, self.random.choice(list(self.branches))
        said = self.say(f"%switch {name}")
        if "UnrunError" in said:
            assert self.failing or left.dead, said
            return
        if name == self.on:
            return
        if left.dead:
            # Its last point is all there is of it now.
            left.dead, left.state = False, None
            if left.last not in left.after:
                raise Over
        else:
            left.changed()
        self.on = name
        now = self.now
        if now.died_inside and (inside := re.search(r"inside cell (\d+)", said)):
            assert int(inside[1]) == now.last + 1
            state = self.look()
            before = now.after[now.last]
            assert now.told or any(state[: len(s)] == s != state for s in before)
            now.back(now.last + 1, state)
            now.after[now.last] = [state]
        else:
            assert now.told or said == f"on branch {name}, {self._after(now)}"
        now.died_inside = False
        if now.state is None:
            now.state = self.look()
            assert now.told or now.state in now.after[now.last]

    def _after(self, branch):
        return f"after cell {branch.last}" if branch.last else "at the start"


@pytest.mark.parametrize("seed", range(SEED, SEED + SEEDS))
def test_a_random_game(tmp_path, monkeypatch, seed):
    monkeypatch.setattr(proxy_module, "MERGE_LIMIT", 0.2)
    monkeypatch.setattr(proxy_module, "ANSWER_LIMIT", 1)
    fake, tree = StatefulMachines(tmp_path), Tree()
    proxy = Proxy(
        fake, tree, b"k", free_endpoints(), "k", mid_cell_every=0.2, idle_after=0.3
    )
    proxy.dead_after = 1.0
    try:
        with running(proxy):
            client = connect_client(proxy.listen, key="k")
            player = Player(client, fake, seed)
            try:
                player.play(SECONDS)
            except Over:
                pass
            except BaseException:
                print("\n".join(player.story), tree.render(proxy._branch), sep="\n")
                raise
            finally:
                client.stop_channels()
            nothing_is_left_behind(fake, tree, proxy)
    finally:
        fake.close()


def nothing_is_left_behind(fake, tree, proxy):
    def points():
        removed = {args[0] for name, *args in fake.calls if name == "remove_point"}
        return set(fake.taken) - removed

    eventually(lambda: len(fake.machines()) == 1)
    eventually(lambda: not proxy._settling)
    eventually(lambda: points() == {point.id for point in tree._points})
