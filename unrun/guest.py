"""The kernel inside a machine: ipykernel with one more message on its control channel,
which answers in the middle of a cell too."""

import asyncio
import linecache
import sys
import threading

import psutil
from ipykernel.kernelapp import IPKernelApp

LINE, DISABLE = sys.monitoring.events.LINE, sys.monitoring.DISABLE
# 0, 1, 2 and 5 are kept for debuggers, coverage, profilers and optimizers.
TOOL = 3
# Lines in here are not the user's.
LIBRARIES = (sys.prefix, sys.base_prefix, "<frozen", __file__)
OWN_TASKS = ("/ipykernel/", "/tornado/", "/zmq/", "/IPython/")


class Stopped(KeyboardInterrupt):
    """Ends a cell as the stop button does, so that no `except Exception` takes it."""


class Watch:
    """Holds the main thread at the user's lines, and judges a condition before each.

    A program that is held is the same in every copy of its machine. So what one copy
    finds after so many lines, another reaches after as many."""

    def __init__(self, condition: str):
        self._judge = Judge(condition)
        self._main = threading.main_thread().ident
        self._go = threading.Event()
        self._stop_at: int | None = None
        self._last_lines: dict = {}
        self._lines = self._trail = 0
        self.said = {"state": "armed"}
        sys.monitoring.use_tool_id(TOOL, "unrun")
        sys.monitoring.register_callback(TOOL, LINE, self._line)
        sys.monitoring.set_events(TOOL, LINE)

    def go(self, stop_at: int | None) -> None:
        self._stop_at = stop_at
        self.said = {"state": "running"}
        self._go.set()

    def end(self) -> None:
        if self.said["state"] in ("armed", "held", "running"):
            self._leave("over", error=self._judge.error)

    def _leave(self, state: str, **more) -> None:
        sys.monitoring.set_events(TOOL, 0)
        sys.monitoring.free_tool_id(TOOL)
        self.said = {"state": state, "lines": self._lines, "trail": self._trail} | more

    def _line(self, code, number: int):
        if code.co_filename.startswith(LIBRARIES):
            return DISABLE
        if threading.get_ident() != self._main:
            return None
        frame = sys._getframe(1)
        if self.said["state"] == "armed":
            self.said = {"state": "held", "true": self._judge(frame)}
            self._go.wait()
        else:
            self._lines += 1
            if self._stop_at is None and self._judge(frame):
                line = self._last_lines.get(code, number)
                source = linecache.getline(code.co_filename, line).strip()
                values = self._judge.values(frame)
                self._leave("found", line=line, source=source, values=values)
                # Nobody needs this copy any more.
                threading.Event().wait()
            self._last_lines[code] = number
            self._trail = (self._trail * 31 + number) % 2**32
        if self._lines == self._stop_at:
            true, values = self._judge(frame), self._judge.values(frame)
            self._leave("stopped", true=true, values=values)
            raise Stopped
        return None


class Judge:
    def __init__(self, condition: str):
        self._code = compile(condition, "<condition>", "eval")
        # Why it could not be judged, until it could be for the first time.
        self.error: str | None = ""

    def __call__(self, frame) -> bool:
        return bool(self.of(frame.f_globals, frame.f_locals))

    def of(self, names: dict, own: dict) -> bool | None:
        try:
            true = bool(eval(self._code, names, own))
        except Exception as error:
            if self.error is not None:
                self.error = f"{type(error).__name__}: {error}"
            return None
        self.error = None
        return true

    def values(self, frame) -> dict[str, str]:
        scope = {**frame.f_globals, **frame.f_locals}
        found = {name: scope[name] for name in self._code.co_names if name in scope}
        return {name: _short(value) for name, value in found.items() if _is_data(value)}


class Guest:
    def __init__(self, kernel):
        self._kernel = kernel
        self._loop: asyncio.AbstractEventLoop | None = None
        # The threads a kernel has before the first cell.
        self._own_threads: set[threading.Thread] | None = None
        # Whether the last cell left something running, which may have ended since.
        self._left_work = False
        self._watch: Watch | None = None
        kernel.control_handlers["unrun_request"] = self._answer
        kernel.shell.events.register("pre_run_cell", self._begin)
        kernel.shell.events.register("post_run_cell", self._end)

    def _begin(self, info) -> None:
        self._loop = asyncio.get_running_loop()
        self._own_threads = self._own_threads or set(threading.enumerate())

    def _end(self, result) -> None:
        self._left_work = self._is_at_work()
        if self._watch:
            self._watch.end()

    async def _answer(self, stream, ident, parent) -> None:
        match parent["content"]:
            case {"do": "rest"}:
                said = {"at_work": self._left_work or self._is_at_work()}
            case {"do": "judge", "condition": condition}:
                said = {"true": self._judge_now(Judge(condition))}
            case {"do": "watch", "condition": condition}:
                self._watch = Watch(condition)
                said = self._watch.said
            case {"do": "go", **how}:
                self._watch.go(how.get("stop_at"))
                said = self._watch.said
            case {"do": "look"}:
                said = self._watch.said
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

    def _judge_now(self, judge: Judge) -> bool | None:
        """Where the program is just now: in the innermost function that has the names."""
        frame = sys._current_frames().get(threading.main_thread().ident)
        while frame:
            if not frame.f_code.co_filename.startswith(LIBRARIES):
                true = judge.of(frame.f_globals, frame.f_locals)
                if true is not None:
                    return true
            frame = frame.f_back
        names = self._kernel.shell.user_ns
        return judge.of(names, names)


def _is_own(task: asyncio.Task) -> bool:
    code = getattr(task.get_coro(), "cr_code", None)
    return bool(code) and any(part in code.co_filename for part in OWN_TASKS)


def _is_data(value) -> bool:
    return not callable(value) and type(value).__name__ != "module"


def _short(value) -> str:
    text = f"{value:.4g}" if isinstance(value, float) else str(value)
    return text if len(text) <= 60 else f"{text[:57]}..."


def main() -> None:
    # As ipykernel_launcher does. IPython puts the folder of the notebook back.
    sys.path[:] = [folder for folder in sys.path if folder not in ("", "/run/unrun")]
    app = IPKernelApp.instance()
    app.initialize()
    Guest(app.kernel)
    app.start()
