"""The kernel inside a machine: ipykernel with one more message on its control channel,
which answers in the middle of a cell too."""

import asyncio
import ctypes
import dis
import inspect
import linecache
import os
import signal
import sys
import threading
import time
import zlib
from collections import ChainMap
from typing import NamedTuple

import psutil
from ipykernel.kernelapp import IPKernelApp

LINE, CALLED = sys.monitoring.events.LINE, sys.monitoring.events.PY_START
RETURNS = sys.monitoring.events.PY_RETURN
DISABLE = sys.monitoring.DISABLE
# 0, 1, 2 and 5 are kept for debuggers, coverage, profilers and optimizers.
TOOL = 3
# Lines in here are not the user's.
LIBRARIES = (sys.prefix, sys.base_prefix, __file__)
# In place of a place that is not known.
ANYWHERE = ""
TRIES = 10
OWN_TASKS = ("/ipykernel/", "/tornado/", "/zmq/", "/IPython/")


class Stopped(KeyboardInterrupt):
    """Ends a cell as the stop button does, so that no `except Exception` takes it."""


class Line(NamedTuple):
    """One that was begun, after so many others by such a way. Nobody knows that of one
    that had begun already when the program was held first."""

    file: str
    number: int
    after: int | None = None
    trail: int = 0


class Variables(NamedTuple):
    """Those of the condition that a function calls its own."""

    names: frozenset[str]
    # Whether a function inside of it, or the one around it, has the same ones.
    shared: bool
    # From where to where a comprehension hides them behind one of its own.
    hidden: tuple[tuple[int, int], ...]


class Rises:
    """When it became true. That counts once: what was false in other functions may be
    true there next because of just that, as in the one that gets the loss returned."""

    def __init__(self, was: dict, unseen: bool | None = None):
        # As it was last in each function, and in each call that goes on.
        self.was = dict(was)
        # What it was where it has not been judged yet. None is as it was judged last.
        self._unseen = unseen
        # Where it became true the last time.
        self.found: dict | None = None

    def see(self, places: tuple, true: bool, last: bool | None) -> bool:
        """The first of the places that is known says what it was."""
        unseen = last if self._unseen is None else self._unseen
        before = next((self.was[each] for each in places if each in self.was), unseen)
        if became := true and not before:
            self.was = dict.fromkeys(self.was, True)
            if self._unseen is not None:
                self._unseen = True
        return became

    def look(self) -> dict:
        functions = {name: it for name, it in self.was.items() if type(name) is str}
        return {"found": self.found, "true_in": functions}


class Watch:
    """Holds the main thread at the user's lines, and judges a condition before each.

    A program that is held is the same in every copy of its machine. So what one copy
    finds after so many lines, another reaches after as many."""

    def __init__(self, condition: str, inside: bool = False):
        self.state = "armed"
        # Whether the cell has begun long ago, so that some of it was not seen.
        self._inside = inside
        self.condition = condition
        self._judge = Judge(condition)
        # As it was judged last.
        self._true: bool | None = None
        # In a function that was not running when this was held, it may have been false or
        # true before. The others are for that, and `unless` says where it matters.
        self._rises = [Rises({})]
        self._unless: list[str] = []
        self._main, self._process = threading.main_thread().ident, os.getpid()
        self._go = threading.Event()
        self._stop_at: int | None = None
        self._function = ""
        self._hold = self._stay = False
        self._fix = ""
        # After how many lines that came.
        self._fixed_at = -1
        # The function whose variables the fix is about. None when they are global.
        self._owner: str | None = None
        # What was no number before the fix, as in data that has gaps.
        self._gaps: set[str] = set()
        # Whether it ends at the next line, and why the code failed.
        self._enough = False
        self._trouble = ""
        # Where it was held first, the place it should come by, and what was true there.
        self._place: list | None = None
        self._meet: list | str | None = None
        self._met: dict | None = None
        # The same, had it come by when the line there was done.
        self._met_after: dict | None = None
        # The last line in each call that goes on, and outside of functions.
        self._last_lines: dict[int, Line] = {}
        self._last_of_cell = Line("", 0)
        # Whether the next line is the first one of a call.
        self._called = False
        self._ended = False
        self._lines = self._trail = 0
        # When it was let go, how much of the time since then the watching took, and how
        # long it ran in all.
        self._since = self._watching = 0.0
        self._took: float | None = None
        self._values: dict = {}
        # Where the condition could be judged the last time.
        self._judged: tuple[dict, ...] = ()
        sys.monitoring.use_tool_id(TOOL, "unrun")
        sys.monitoring.register_callback(TOOL, LINE, self._line)
        sys.monitoring.register_callback(TOOL, CALLED, self._call)
        sys.monitoring.register_callback(TOOL, RETURNS, self._return)
        sys.monitoring.set_events(TOOL, LINE | CALLED | RETURNS)

    def go(
        self,
        at: int,
        stop_at: int | None = None,
        function: str = "",
        owner: str | None = None,
        hold: bool = False,
        meet: list | str | None = None,
        stay: bool = False,
        fix: str = "",
    ) -> None:
        """From where it is held after so many lines, until the cell is over, or to where
        another copy stops and says what that function sees. With `hold` it is held each
        time it became true. With `stay` the cell does not end where it stops, and goes
        on from there with a `fix` in that function, as if the condition were true
        already: what it is about was often done before that line."""
        if self.state not in ("held", "found", "ready") or at != self._lines:
            return
        self._stop_at, self._hold, self._stay, self._fix = stop_at, hold, stay, fix
        if stop_at is not None:
            self._function, self._owner = function, owner
        if at == 0:
            self._meet = meet
            if meet and meet == self._place:
                self._met = self._as_it_is()
        self._since = self._since or time.perf_counter()
        self.state = "running"
        self._go.set()

    def stop(self) -> None:
        """At the next line, or never if the one before it does not come to an end."""
        self._enough = True

    def end(self, names: dict, error: BaseException | None = None) -> None:
        """The cell is over, and there was no line after its last one to judge."""
        if self._ended:
            return
        if error and self.state != "stopped":
            self._trouble = f"{type(error).__name__}: {error}"
        sys.monitoring.set_events(TOOL, 0)
        if self.state != "stopped":
            self._lines += 1
            if not self._owner:
                self._see(names, {}, (None,), "", self._last_of_cell)
            self._halt("over")
        self._values = self._values or self._latest()
        self._judged = ()
        sys.monitoring.free_tool_id(TOOL)
        self._ended = True

    def look(self) -> dict:
        return {
            "state": self.state,
            "ended": self._ended,
            "trouble": self._trouble,
            "error": self._judge.error,
            "lines": self._lines,
            "trail": self._trail,
            "ran": self._ran(),
            "place": self._place,
            "met": self._as_it_is()
            if self._meet == ANYWHERE
            else self._met or self._met_after,
            "values": self._values or self._latest(),
            **self._as_it_is(),
            "true": self._true,
        }

    def _latest(self) -> dict[str, str]:
        return self._judge.values(*self._judged)

    def _as_it_is(self, names: dict | None = None) -> dict:
        """Also outside of the function that it is in, like the next cell sees it."""
        outside = names is not None and self._judge.of(names, names)
        first, *others = self._rises
        return {
            "true": bool(self._true or outside),
            **first.look(),
            "unless": list(self._unless),
            "else": [each.look() for each in others],
        }

    def _ran(self) -> float:
        if self._took is not None or not self._since:
            return self._took or 0.0
        return time.perf_counter() - self._since - self._watching

    def _halt(self, state: str) -> None:
        self._took = self._ran()
        self.state = state

    def _wait(self, state: str) -> None:
        self._go.clear()
        self.state = state
        self._go.wait()

    def _see(
        self, names, own, places: tuple, function: str, last: Line, caller=None
    ) -> bool:
        """Whether it became true, which the line before this one did. That one began
        before all that it has called."""
        true = self._judge.of(names, own)
        if true is None:
            return False
        owner, asks, passed = places[-1], places, False
        if caller and owner:
            # What it gets is no news if it was true where it comes from, or in the call
            # before this one, whatever that did to it.
            asks = (f"{owner}()",)
            places = *asks, *places
            passed = true and (
                (self._true and self._judge.same((names, own), self._judged))
                or any(self._rises[0].was.get(id(frame)) for frame, _ in _stack(caller))
            )
        self._judged = names, own
        # A loss that is no number any more has not become better.
        true = true or bool(self._fix and self._judge.gaps(names, own) - self._gaps)
        is_new = not any(each in self._rises[0].was for each in asks)
        if true and is_new and not passed and len(self._rises) > 1:
            self._unless.append(asks[-1])
        became = [
            not passed and rises.see(asks, true, self._true) for rises in self._rises
        ]
        for rises in self._rises:
            rises.was |= dict.fromkeys(places, true)
        self._true = true
        if not any(became):
            return False
        known = last.after is not None
        found = {
            "lines": self._lines,
            "began": last.after if known else self._lines - 1,
            "trail": last.trail if known else self._trail,
            # In which function that line is, if it is not where a copy stops.
            "function": "" if known else function,
            "owner": owner,
            "line": last.number,
            "source": linecache.getline(*last[:2]).strip(),
            "values": self._judge.values(names, own),
        }
        for rises, it_did in zip(self._rises, became, strict=True):
            if it_did:
                rises.found = found
        return True

    def _go_on(self, frame) -> None:
        place = _frame_of(self._function, frame)
        places, own = self._judge.about(place)
        is_owner = places and places[-1] == self._owner
        self._gaps = self._judge.gaps(place.f_globals, own) if is_owner else set()
        self._fixed_at = self._lines
        self._rises, self._unless = [Rises({self._owner: True})], []
        self._true = True
        self._values, self._took, self._watching = {}, None, 0.0
        self._since = time.perf_counter()
        try:
            _change(place, self._fix)
        except Exception as error:
            self._trouble = f"{type(error).__name__}: {error}"
            self._wait("failed")

    def _call(self, code, _):
        if not _is_users(code):
            return DISABLE
        if self._is_mine():
            self._called, frame = True, sys._getframe(1)
            # A stop may come here too, which is not at a line yet.
            if self._comes_by(frame, frame.f_lineno):
                self._met = self._as_it_is(frame.f_globals)
        return None

    def _return(self, code, *_):
        """The last line of a function has no other after it. What that did to a variable
        which others see too would seem to be the work of the line that called it."""
        if not _is_users(code):
            return DISABLE
        began, frame = time.perf_counter(), sys._getframe(1)
        last = self._last_lines.get(id(frame))
        # A fix may come when that line has done its part already.
        is_due = self.state == "running" and self._lines != self._fixed_at
        if last and is_due and self._is_mine():
            places, own = self._judge.about(frame)
            is_meant = places and len(places) == 1 and self._is_for(places[-1])
            if is_meant and code.co_name != "<module>":
                names, function = frame.f_globals, code.co_qualname
                if self._see(names, own, places, function, last) and self._hold:
                    self._wait("found")
                    began = time.perf_counter()
        self._watching += time.perf_counter() - began
        return None

    def _is_for(self, owner: str | None) -> bool:
        """Whether it is to be judged there. A fix is only for one of them."""
        return self._stop_at is None and (not self._fix or owner == self._owner)

    def _called_from(self, frame) -> Line | None:
        """The line of the user's that called this, maybe by way of a library. The event
        loop calls a task without one."""
        while frame := frame.f_back:
            if _is_users(frame.f_code):
                line = Line(frame.f_code.co_filename, frame.f_lineno)
                return self._last_lines.get(id(frame), line)
        return None

    def _comes_by(self, frame, line: int) -> bool:
        if not self._meet or self._meet[1] != line:
            return False
        return self._meet == _where([(frame, line), *_stack(frame.f_back)])

    def _is_mine(self) -> bool:
        """Not of another thread, nor of a process that the cell has started."""
        return threading.get_ident() == self._main and os.getpid() == self._process

    def _line(self, code, number: int):
        if not _is_users(code):
            return DISABLE
        began, frame = time.perf_counter(), sys._getframe(1)
        if not self._is_mine():
            return None
        if self._enough:
            self._halt("stopped")
        if self.state == "stopped":
            # The user's code may have caught the one before.
            raise Stopped
        called, self._called = self._called, False
        names = frame.f_globals
        if self.state == "armed":
            was, self._judged = self._judge.around(frame)
            self._true = next(iter(was.values()), None)
            was.setdefault(None, self._true)
            self._rises = [Rises(was)]
            if self._inside:
                self._rises += Rises(was, unseen=False), Rises(was, unseen=True)
            stack = _stack(frame)
            self._last_of_cell = Line(code.co_filename, number, 0)
            for each, line in reversed(stack):
                began = 0 if each is frame else None
                place = Line(each.f_code.co_filename, line, began)
                self._last_lines[id(each)] = place
                if _is_users(each.f_code) and each.f_code.co_name == "<module>":
                    self._last_of_cell = place
            self._place = _where(stack)
            self._wait("held")
            began = time.perf_counter()
        else:
            self._lines += 1
            here = Line(code.co_filename, number, self._lines - 1, self._trail)
            before = last = self._last_lines.get(id(frame), here)
            if code.co_name == "<module>":
                before = last = self._last_of_cell
            elif called:
                last = self._called_from(frame) or self._last_of_cell
            if called:
                for rises in self._rises:
                    # It may be known from a call that is over.
                    rises.was.pop(id(frame), None)
            places, own = self._judge.about(frame)
            if places and self._is_for(places[-1]):
                function, caller = code.co_qualname, frame.f_back if called else None
                became = self._see(names, own, places, function, last, caller)
                if became and self._hold:
                    self._wait("found")
            self._trail = (self._trail * 31 + number) % 2**32
            here = Line(code.co_filename, number, self._lines, self._trail)
            self._last_lines[id(frame)] = here
            if code.co_name == "<module>":
                self._last_of_cell = here
            if self._comes_by(frame, number):
                self._met = self._as_it_is(names)
            elif self._comes_by(frame, before.number):
                self._met_after = self._as_it_is(names)
        if self._lines == self._stop_at:
            self._true = self._judge.of(names, self._judge.about(frame)[1])
            self._values = self._judge.before(
                _frame_of(self._function, frame), self._owner
            )
            self._judged = ()
            if not self._stay:
                self._halt("stopped")
                raise Stopped
            self._halt("ready")
            self._wait("ready")
            self._go_on(frame)
            began = time.perf_counter()
        self._watching += time.perf_counter() - began
        return None


class Judge:
    """Whether a condition is true, or None where it cannot be judged."""

    def __init__(self, condition: str):
        self._code = compile(condition, "<condition>", "eval")
        loads = dis.get_instructions(self._code)
        self._names = {each.argval for each in loads if each.opname == "LOAD_NAME"}
        self._known: dict[int, tuple] = {}
        # Why it could not be judged, until it could be for the first time.
        self.error: str | None = ""

    def around(self, frame) -> tuple[dict, tuple]:
        """In each of the user's functions that has the names, the innermost first, and
        what they are there."""
        found, names = {}, ()
        while frame:
            if _is_users(frame.f_code):
                places, own = self.about(frame)
                true = self.of(frame.f_globals, own) if places else None
                if true is not None:
                    names = names or (frame.f_globals, own)
                    for place in places:
                        found.setdefault(place, true)
            frame = frame.f_back
        return found, names

    def about(self, frame) -> tuple[tuple | None, dict]:
        """Whose variables the names are there, and their values, if they are its own: of
        this call and of this function, or of all that share them, or None for global
        ones. No place at all where they mean something else, as in a function that the
        one with the loss has called, or have no value yet."""
        owner = self._owner(frame)
        if not owner:
            return (None,), {}
        names, shared, hidden = self._own(frame.f_code)
        values = frame.f_locals
        own = {name: values[name] for name in names if name in values}
        if (
            owner is not frame
            or len(own) < len(names)
            or any(first < frame.f_lasti <= last for first, last in hidden)
        ):
            return None, own
        function = self._name_of(frame)
        return (function,) if shared else (id(frame), function), own

    def before(self, frame, owner: str | None) -> dict[str, str]:
        """The values of the names before the line, if they are those of that function."""
        place = self._owner(frame)
        if self._name_of(place) != owner:
            return {}
        outside = frame.f_globals
        if not place:
            return self.values(outside)
        others = self._names - self._own(place.f_code).names
        outside = {name: outside[name] for name in others if name in outside}
        return self.values(outside, self.about(place)[1])

    def _owner(self, frame):
        """The user's function that calls the names its own: this one, or else one that
        called it. None when all of them are global."""
        owner, most = None, frozenset()
        while frame and frame.f_code.co_name != "<module>":
            if _is_users(frame.f_code) and self._own(frame.f_code).names > most:
                owner, most = frame, self._own(frame.f_code).names
            frame = frame.f_back
        return owner

    def _name_of(self, frame) -> str | None:
        """Functions inside of each other may share a variable."""
        if not frame:
            return None
        name = frame.f_code.co_qualname
        shared = self._own(frame.f_code).shared
        return name.split(".<locals>.")[0] if shared else name

    def _own(self, code) -> Variables:
        # By its id, for a code object is slow to compare. It is kept, so that is its own.
        if id(code) not in self._known:
            self._known[id(code)] = code, _variables(code, self._names)
        return self._known[id(code)][1]

    def same(self, here: tuple, there: tuple) -> bool:
        one, other = self._found(*here), self._found(*there)
        return one.keys() == other.keys() and all(
            _is_same(one[name], other[name]) for name in one
        )

    def of(self, names: dict, own: dict) -> bool | None:
        try:
            true = bool(eval(self._code, names, own))
        except Exception as error:
            if self.error is not None:
                self.error = f"{type(error).__name__}: {error}"
            return None
        self.error = None
        return true

    def values(self, *places: dict) -> dict[str, str]:
        found = self._found(*places)
        return {name: _short(value) for name, value in found.items() if _is_data(value)}

    def gaps(self, *places: dict) -> set[str]:
        """The names of what is no number, or has one in it that is none."""
        return {name for name, it in self._found(*places).items() if _has_nan(it)}

    def _found(self, *places: dict) -> dict:
        """Each name as it is in the last of the places that have it."""
        names = self._names
        return {name: each[name] for each in places for name in names if name in each}


class Guest:
    def __init__(self, kernel):
        self._kernel = kernel
        self._loop: asyncio.AbstractEventLoop | None = None
        # The threads a kernel has before the first cell.
        self._own_threads: set[threading.Thread] | None = None
        # Whether the last cell left something running, which may have ended since.
        self._left_work = False
        self._watch: Watch | None = None
        self._watched_by = ""
        self._in_cell = False
        # Where the last cell was, if somebody stopped it.
        self._stopped_at: list | str | None = None
        self._is_stopped = False
        self._stop = kernel.control_handlers["interrupt_request"]
        kernel.control_handlers["interrupt_request"] = self._on_stop
        kernel.control_handlers["unrun_request"] = self._answer
        kernel.shell.events.register("pre_execute", self._drop_watch)
        kernel.shell.events.register("pre_run_cell", self._begin)
        kernel.shell.events.register("post_run_cell", self._end)

    def _drop_watch(self) -> None:
        # A stop that comes before `_end` can keep it from running.
        if self._watch and self._watch.state == "stopped":
            self._watch.end(self._kernel.shell.user_ns)

    def _begin(self, info) -> None:
        self._loop = asyncio.get_running_loop()
        self._own_threads = self._own_threads or set(threading.enumerate())
        self._in_cell, self._is_stopped = True, False

    async def _on_stop(self, *request) -> None:
        self._is_stopped = True
        await self._stop(*request)

    def _end(self, result) -> None:
        if threading.current_thread() is not threading.main_thread():
            # A subshell, which no stop reaches.
            return self._clear_up(result)
        # A stop has nothing left to stop, and must not end this halfway.
        stop = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            self._clear_up(result)
        finally:
            signal.signal(signal.SIGINT, stop)

    def _clear_up(self, result) -> None:
        self._left_work = self._is_at_work()
        self._in_cell = False
        error, self._stopped_at = result.error_in_exec, None
        if isinstance(error, KeyboardInterrupt):
            self._stopped_at = _where(_stack_of(error))
        if self._is_stopped and not self._stopped_at:
            # The cell took it in its own way, so nobody knows where that was.
            self._stopped_at = ANYWHERE
        if self._watch:
            self._watch.end(self._kernel.shell.user_ns, error)

    async def _answer(self, stream, ident, parent) -> None:
        match parent["content"]:
            case {"do": "rest"}:
                said = {"at_work": self._left_work or self._is_at_work()}
            case {"do": "judge", "condition": condition}:
                judge, before = Judge(condition), None
                said = self._judge_now(judge)
                # A cell may go on to its next step in the middle of this.
                for _ in range(TRIES):
                    if said == before:
                        break
                    said, before = self._judge_now(judge), said
                else:
                    said["place"] = ANYWHERE
            case {"do": "watch", "condition": condition, **more}:
                # What gets no answer in time is asked again, so it may come twice. One
                # from somebody else is new: this kernel may be what a search left.
                if self._watched_by != parent["header"]["session"]:
                    self._watch = Watch(condition, more.get("inside", False))
                    self._watched_by = parent["header"]["session"]
                    if more.get("inside") and not self._in_cell:
                        self._watch.end(self._kernel.shell.user_ns)
                said = self._watch.look()
            case {"do": "go", **how}:
                self._watch.go(**how)
                said = self._watch.look()
            case {"do": "end"}:
                self._watch.stop()
                said = self._watch.look()
            case {"do": "look"}:
                said = self._watch.look() | {"stopped_at": self._stopped_at}
        self._kernel.session.send(stream, "unrun_reply", said, parent, ident)

    def _is_at_work(self) -> bool:
        """Whether something that a cell has started goes on after it."""
        if self._own_threads is None:
            return False
        threads = [
            thread
            for thread in threading.enumerate()
            if thread not in self._own_threads
            and not type(thread).__module__.startswith(("ipykernel", "IPython"))
        ]
        tasks = [task for task in asyncio.all_tasks(self._loop) if not _is_own(task)]
        return bool(threads or tasks) or any(
            child.status() != psutil.STATUS_ZOMBIE
            for child in psutil.Process().children()
        )

    def _judge_now(self, judge: Judge) -> dict:
        frame = sys._current_frames().get(threading.main_thread().ident)
        place = self._stopped_at
        true = next(iter(judge.around(frame)[0].values()), None)
        if true is None:
            names = self._kernel.shell.user_ns
            true = judge.of(names, names)
        if self._in_cell:
            place = _where(_stack(frame)) or ANYWHERE
        return {"true": true, "place": place}


def _is_users(code) -> bool:
    """What has no whole path was made up by a library, as is done for each namedtuple,
    or compiled, as numpy is."""
    file = code.co_filename
    return file.startswith("/") and not file.startswith(LIBRARIES)


class Names(ChainMap):
    """What each name means to a function that is held: its own, or that of the one that
    called it. What is new is for the fix alone."""

    def __init__(self, frames: list):
        self._frames = frames
        # A task has no module around it, and its function has the globals all the same.
        places = [frame.f_locals for frame in frames]
        super().__init__(*places, frames[0].f_globals, {})

    def __setitem__(self, name, value):
        for frame in self._frames:
            # These are as of now, for the one before may have changed what both share.
            if name in (own := frame.f_locals):
                own[name] = value
                if sys.version_info < (3, 13):
                    # Until then it is a copy of what a function calls its own.
                    ctypes.pythonapi.PyFrame_LocalsToFast(ctypes.py_object(frame), 0)
                return
        outside, new = self.maps[-2:]
        (outside if name in outside else new)[name] = value


def _change(frame, fix: str) -> None:
    code = compile(fix, "<fix>", "exec")
    names = Names([each for each, _ in _stack(frame) if _is_users(each.f_code)])
    used = {"STORE_NAME": set(), "LOAD_NAME": set()}
    for part in dis.get_instructions(code):
        used.get(part.opname, set()).add(part.argval)
    # What it reads itself is a help on the way, and the rest may be a typing mistake.
    if unknown := used["STORE_NAME"] - used["LOAD_NAME"] - names.keys():
        raise NameError(f"there is no {' or '.join(sorted(unknown))} to change")
    exec(code, frame.f_globals, names)


def _stack(frame) -> list:
    """The frames and the lines they are at, the innermost first."""
    stack = []
    while frame:
        stack.append((frame, frame.f_lineno))
        frame = frame.f_back
    return stack


def _stack_of(error: BaseException) -> list:
    """The same of where an error came from."""
    stack, trace = [], error.__traceback__
    while trace:
        stack.insert(0, (trace.tb_frame, trace.tb_lineno))
        trace = trace.tb_next
    return stack


def _where(stack: list) -> list | None:
    """The function, the line, and a sum of these and of all that counts up in the
    user's functions. By it another copy knows that it is at the same place."""
    places, of_cell = [], 0
    for frame, line in stack:
        if "/IPython/" in frame.f_code.co_filename:
            # What is further out has started the kernel.
            of_cell = len(places)
        elif _is_users(frame.f_code):
            counts = {
                name: hash(value) if type(value) is int else len(value)
                for name, value in list(frame.f_locals.items())
                if type(value) in (int, list) and name != "In" and name[0] != "_"
            }
            places.append((frame.f_code.co_name, line, sorted(counts.items())))
    if not of_cell:
        return None
    return [*places[0][:2], zlib.crc32(repr(places[:of_cell]).encode())]


def _variables(code, wanted: set[str]) -> Variables:
    """Those of a lambda or a comprehension do not count. Since Python 3.12 it lists the
    ones of a comprehension with those of the function that it is in."""
    shared = wanted.intersection(code.co_cellvars + code.co_freevars)
    if code.co_name.startswith("<"):
        return Variables(frozenset(shared), True, ())
    args, *more = inspect.getargs(code)
    own, hidden = wanted.intersection([*args, *more]) | shared, []
    for name in wanted.intersection(code.co_varnames):
        steps = [each for each in dis.get_instructions(code) if _is_about(each, name)]
        puts = [each for each in steps if each.opname.startswith(("STORE", "DELETE"))]
        saves = {
            each.offset: each.positions
            for each in steps
            if each.opname == "LOAD_FAST_AND_CLEAR"
        }
        spans = []
        for first, positions in saves.items():
            ends = (put.offset for put in puts if put.positions == positions)
            last = next((end for end in ends if end > first), len(code.co_code))
            spans.append((first, last))
        if any(
            put.positions not in saves.values()
            and not any(first < put.offset < last for first, last in spans)
            for put in puts
        ):
            own.add(name)
        if name in own:
            hidden += spans
    return Variables(frozenset(own), bool(shared), tuple(hidden))


def _is_about(step: dis.Instruction, name: str) -> bool:
    """Since Python 3.13 one may be about two names."""
    both = step.argval if isinstance(step.argval, tuple) else (step.argval,)
    return "_FAST" in step.opname and name in both


def _frame_of(function: str, frame):
    """Of that function when it is in the middle of a call, or else this one."""
    outer = frame
    while outer and outer.f_code.co_qualname != function:
        outer = outer.f_back
    return outer or frame


def _is_own(task: asyncio.Task) -> bool:
    code = getattr(task.get_coro(), "cr_code", None)
    return bool(code) and any(part in code.co_filename for part in OWN_TASKS)


def _is_same(one, other) -> bool:
    """The same object, or the same number, as `float(loss)` is."""
    try:
        return one is other or float(one) == float(other)
    except Exception:
        return False


def _is_data(value) -> bool:
    return not callable(value) and type(value).__name__ != "module"


def _has_nan(value) -> bool:
    """Of an array too, as nothing else is not equal to itself."""
    try:
        other = value != value
        return bool(other.any() if hasattr(other, "any") else other)
    except Exception:
        return False


def _short(value) -> str:
    try:
        if getattr(value, "shape", None) == () and hasattr(value, "item"):
            value = value.item()
        text = f"{value:.4g}" if isinstance(value, float) else str(value)
    except Exception:
        # The code of the user's class, which may not be ready for that.
        text = f"a {type(value).__name__}"
    text = " ".join(text.split())
    return text if len(text) <= 60 else f"{text[:57]}..."


def main() -> None:
    # As ipykernel_launcher does. IPython puts the folder of the notebook back.
    sys.path[:] = [folder for folder in sys.path if folder not in ("", "/run/unrun")]
    app = IPKernelApp.instance()
    app.initialize()
    Guest(app.kernel)
    app.start()
