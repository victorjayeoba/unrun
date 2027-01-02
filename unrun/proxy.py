import asyncio
import concurrent.futures
import logging
import math
import time
import uuid
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from itertools import count, islice

import zmq
import zmq.asyncio

from unrun import magics, wire
from unrun.search import ANYWHERE, Found, Search, Start, Stretch
from unrun.tree import Point, Tree
from unrun.tries import Tries, Try
from unrun.vm import LAYERS, Endpoints, Machines, VmError

log = logging.getLogger("unrun")

# What Jupyter hears about a kernel that has no machine, so that it sends the cells.
KERNEL_INFO = {
    "status": "ok",
    "protocol_version": "5.3",
    "implementation": "unrun",
    "implementation_version": "",
    "language_info": {
        "name": "python",
        "version": "",
        "mimetype": "text/x-python",
        "file_extension": ".py",
    },
    "banner": "",
    "help_links": [],
}
# Seconds an undo may take to start its machine.
START_LIMIT = 60
# Seconds within which the kernel of a machine that was just started answers.
KERNEL_LIMIT = 30
# Seconds between a cell's reply and its idle status before the other counts as lost.
LAST_WORD = 5
# Seconds the end waits for what virtax is making. Jupyter ends the proxy after 2.5.
MAKE_LIMIT = 2
# Seconds a cell that a point caught in the middle may take to stop.
STOP_LIMIT = 10
# Seconds after which it is told once more, when it is quiet and when it still talks.
STOP_AGAIN = 5
STOP_AGAIN_LOUD = 0.75
# Seconds within which a kernel that lives answers.
ANSWER_LIMIT = 2
# Share of a worker's memory that the points inside a cell may take.
MID_SHARE = 0.25
# Share of it that they may still take once another cell runs.
KEEP_SHARE = MID_SHARE / 2
# Share of it that all points may hold before there are none inside a cell.
POOL_SHARE = 0.5
# Seconds a cell waits for the points inside the last one to be stored.
STORE_LIMIT = 2
# Seconds it waits, once in a long while, for all to be stored, and then for virtax to
# merge what points left.
MERGE_LIMIT = 10
# Seconds that %unrun 30s may go back further than that. For longer ones it is as many
# as were asked for.
MORE = 20
# Seconds between two looks at how the fixes of a %%try do.
SHOW_EVERY = 0.5

LAB_SOCKETS = {
    "shell": zmq.ROUTER,
    "control": zmq.ROUTER,
    "stdin": zmq.ROUTER,
    "iopub": zmq.PUB,
    "hb": zmq.REP,
}
KERNEL_SOCKETS = {
    "shell": zmq.DEALER,
    "control": zmq.DEALER,
    "stdin": zmq.DEALER,
    "iopub": zmq.SUB,
    "hb": zmq.REQ,
}


Waiting = deque[tuple[wire.Msg, list[bytes]]]


@contextmanager
def _clocked(call, args):
    began = time.perf_counter()
    try:
        yield
    finally:
        took = (time.perf_counter() - began) * 1000
        # Only the first, for one of the others is the kernel's key.
        log.debug("%s(%s) took %.0f ms", call.__name__, *args[:1] or [""], took)


class _ShutDown(Exception):
    """Jupyter asked for it."""


class DoesNotAnswer(VmError):
    """The kernel of a machine that was just started."""


class DoesNotStop(VmError):
    """The cell that a point caught in the middle."""


@dataclass
class Cell:
    """A cell the kernel was given, until the kernel is done with it."""

    request: wire.Msg
    replied: bool = False
    idle: bool = False
    over: bool = False
    # Jupyter asked for it to stop.
    stopped: bool = False
    # The cells that will not run because this one failed.
    skipped: Waiting = field(default_factory=deque)
    # Ended by the proxy, so the kernel is not in the state after it.
    cut_off: bool = False
    # When the next point inside it is due, by the event loop's clock, and how many
    # seconds lie between two.
    due: float | None = None
    every: float = 0.0
    # What the pool held before the first of those that are there now. None when that was
    # too much for any.
    pool_before: float | None = None

    @property
    def id(self) -> str:
        return self.request.header["msg_id"]

    @property
    def numbered(self) -> bool:
        silent = self.request.content.get("silent", False)
        return not silent and self.request.content.get("store_history", True)


class Proxy:
    """Stands between Jupyter and the kernel, so that the kernel can be replaced by an
    earlier one of itself while Jupyter keeps the same connection."""

    def __init__(
        self,
        machines: Machines,
        tree: Tree,
        key: bytes,
        listen: Endpoints,
        kernel: str,
        branch: str = "main",
        dead_after: float = 15.0,
        mid_cell_every: float = 10.0,
        idle_after: float = 600.0,
    ):
        self.listen = listen
        self.dead_after = dead_after
        self.mid_cell_every = mid_cell_every
        self.idle_after = idle_after
        self._machines = machines
        self._tree = tree
        self._key = key
        self._name = kernel
        self._branch = branch
        self._tree.add_branch(branch)
        self._session = uuid.uuid4().hex
        # The last cell the kernel was given, and the last one it got to the end of.
        self._last_cell = self._done_cell = 0
        self._began: dict[tuple[str, int], float] = {}
        # What was sent for each cell of a branch.
        self._sent: dict[tuple[str, int], list[bytes]] = {}
        # The moment that a kernel between two cells is still in, on a clock that stands
        # still between cells, and how far that clock is behind the real one.
        self._moment = self._behind = 0.0
        self._running: Cell | None = None
        self._waiting: Waiting = deque()
        self._settling: dict[str, asyncio.Task] = {}
        self._making: set[Future] = set()
        self._undoing = False
        # Looks for the line on which a condition became true, or goes on from there.
        self._searching: asyncio.Task | None = None
        # The branches of the last %%try that nobody has been on.
        self._tries: list[str] = []
        # Whether the kernel has not been heard of for long.
        self._died = False
        # What the user has yet to be told, one text of each kind.
        self._warnings: dict[str, str] = {}
        # Whether something other than a cell had the kernel do something since its last
        # point.
        self._touched = False
        self._replies: dict[str, asyncio.Future] = {}
        # What the pool held before the points inside the last long cell.
        self._before_mids: float | None = None
        # The least the pool has held since this kernel last gave up its points.
        self._floor = math.inf

    async def run(self) -> None:
        self._news = asyncio.Event()
        self._connected = asyncio.Event()
        self._answered = asyncio.Event()
        self._context = zmq.asyncio.Context()
        self._makers = ThreadPoolExecutor()
        try:
            self._lab = self._sockets(LAB_SOCKETS)
            for channel, socket in self._lab.items():
                socket.bind(self.listen[channel])
            async with asyncio.TaskGroup() as self._tasks:
                # Jupyter can be sure of the kernel, and stop it, from here on. What it
                # sends besides waits for the machine.
                self._tasks.create_task(self._answer_heartbeat())
                self._tasks.create_task(self._to_kernel("control"))
                self._tasks.create_task(self._to_kernel("stdin"))
                try:
                    self._machine = await self._make(
                        self._machines.create_kernel, self._name, self._key.decode()
                    )
                    connection = await self._connect(self._machine)
                except VmError as error:
                    await self._explain(error)
                self._kernel, self._kernel_tasks = connection
                self._connected.set()
                self._tasks.create_task(self._receive())
                self._tasks.create_task(self._work())
        except* _ShutDown:
            pass
        finally:
            self._context.destroy(linger=100)
            # What is still being made could not be found and removed.
            concurrent.futures.wait(self._making, timeout=MAKE_LIMIT)

    async def _explain(self, error: VmError) -> None:
        """Says under each cell why there is no kernel, until Jupyter stops this one."""
        log.error("could not start a kernel: %s", error)
        why = f"{error}. Restart the kernel to try again."
        while True:
            frames = await self._lab["shell"].recv_multipart()
            if not wire.is_signed(frames, self._key):
                continue
            request = wire.parse(frames)
            await self._publish(request, "status", {"execution_state": "busy"})
            match request.header["msg_type"]:
                case "execute_request":
                    await self._fail(request, "UnrunError", why)
                case "kernel_info_request":
                    await self._finish(request, KERNEL_INFO)
                case _:
                    await self._finish(request, {"status": "aborted"})

    # Cells, one at a time

    async def _receive(self) -> None:
        shell = self._lab["shell"]
        while True:
            frames = await shell.recv_multipart()
            if not wire.is_signed(frames, self._key):
                log.warning("dropped a message without a valid signature")
                continue
            request = wire.parse(frames)
            if request.header["msg_type"] == "execute_request":
                self._waiting.append((request, frames))
                self._news.set()
            else:
                # A widget's callback can change anything.
                self._touched |= request.header["msg_type"].startswith("comm_")
                # Never held behind a cell, which may be waiting for just this message.
                self._tasks.create_task(self._forward("shell", frames))

    def _now(self) -> float:
        runs = self._running and self._running.due and not self._running.over
        return time.time() - self._behind if runs else self._moment

    async def _work(self) -> None:
        self._moment = time.time()
        await self._take_point("cell")
        while True:
            while not self._waiting:
                await self._rest()
            request, frames = self._waiting.popleft()
            if _is_ours(request):
                await self._obey(request)
            else:
                await self._run_cell(request, frames)

    async def _run_cell(self, request: wire.Msg, frames: list[bytes]) -> None:
        self._running = cell = Cell(request)
        self._touched |= not cell.numbered
        if cell.numbered:
            if not await self._make_room() and await self._has_changed():
                await self._renew_point()
            # A dead kernel does not run it, and the cell that killed it stays the last.
            if not (self._died and self._last_cell > self._done_cell):
                # The kernel says so too, but an undo may come before that.
                self._last_cell = self._done_cell + 1
                self._behind = time.time() - self._moment
                self._began[self._branch, self._last_cell] = self._moment
                self._sent[self._branch, self._last_cell] = frames
            cell.every = self.mid_cell_every
            cell.due = asyncio.get_running_loop().time() + cell.every
            if cell.stopped and not cell.over:
                self._fails(cell)
                await self._end(cell, "KeyboardInterrupt", "")
            else:
                await self._tell_warnings(request)
        if not cell.over:
            await self._kernel["shell"].send_multipart(frames)
        while not cell.over:
            try:
                async with asyncio.timeout_at(cell.due):
                    await self._hear_news()
            except TimeoutError:
                await self._look_inside(cell)
            while not cell.over and (command := self._take_command()):
                await self._obey(command[0])
        self._running = None
        if not (cell.replied or cell.cut_off):
            # It was cut off by a stop. Jupyter would wait for it for ever.
            if cell.stopped:
                self._fails(cell)
            error = {"ename": "KeyboardInterrupt", "evalue": "", "traceback": []}
            failed = {"status": "error", "execution_count": self._last_cell}
            await self._finish(request, failed | error)
        await self._skip(cell.skipped)
        if cell.numbered and not cell.cut_off:
            self._done_cell = self._last_cell
            if self._waiting and _is_cell(self._waiting[0][0]):
                if await self._mids_hold_much():
                    await self._give_up_mid_points()
            await self._take_point("cell")

    async def _hear_news(self) -> None:
        await self._news.wait()
        self._news.clear()

    def _take_command(self) -> tuple[wire.Msg, list[bytes]] | None:
        """The next command that acts on the running cell: no other came before it."""
        for waiting in self._waiting:
            if _acts_on_a_cell(waiting[0]):
                self._waiting.remove(waiting)
                return waiting
            if Cell(waiting[0]).numbered:
                break
        return None

    def _fails(self, cell: Cell) -> None:
        """Gives up what was sent behind the cell, except for the commands that act on
        it, and for what was sent behind an undo."""
        if self._undoing:
            return
        commands: Waiting = deque()
        while command := self._take_command():
            commands.append(command)
            if _is_undo(command[0]):
                break
        else:
            cell.skipped = self._give_up_waiting(cell.request)
        self._waiting = commands + self._waiting

    def _give_up_waiting(self, failed: wire.Msg) -> Waiting:
        """The cells sent before that one failed, which a kernel would not run. To be
        called before Jupyter hears of the failure, for what it then sends does run."""
        if not failed.content.get("stop_on_error", True):
            return deque()
        given_up, self._waiting = self._waiting, deque()
        return given_up

    async def _skip(self, cells: Waiting) -> None:
        for request, _ in cells:
            await self._publish(request, "status", {"execution_state": "busy"})
            await self._finish(request, {"status": "aborted"})

    async def _end(self, cell: Cell, ename: str, evalue: str) -> None:
        """Ends a cell that its kernel will not end."""
        cell.over = cell.cut_off = True
        await self._fail(cell.request, ename, evalue)
        self._news.set()

    # Sleep

    async def _rest(self) -> None:
        """Waits for something to do. The machine sleeps when there is nothing for long,
        so that its memory is free for others."""
        try:
            async with asyncio.timeout(self.idle_after):
                await self._hear_news()
        except TimeoutError:
            if await self._is_idle():
                await self._sleep()

    async def _is_idle(self) -> bool:
        """A widget's callback keeps shell from answering, and a thread or a process that
        a cell has started keeps the machine busy."""
        if self._settling or not await self._answers("shell"):
            return False
        try:
            return not await self._vm(self._machines.busy, self._machine)
        except VmError as error:
            log.warning("could not tell whether the machine is busy: %s", error)
            return False

    async def _sleep(self) -> None:
        self._connected.clear()
        if self._news.is_set():
            # Something was asked of the kernel just now.
            self._connected.set()
            return
        self._disconnect()
        try:
            await self._soon(self._machines.hibernate, self._machine)
            await self._hear_news()
        except VmError as error:
            log.warning("the machine does not sleep: %s", error)
        while error := await self._wake():
            why = (
                f"the kernel does not wake up: {error}. Run the cell again to retry, "
                f"or %unrun {self._done_cell + 1} to start from its last point"
            )
            while self._waiting:
                request, _ = self._waiting.popleft()
                if _is_undo(request):
                    await self._obey(request)
                    if self._connected.is_set():
                        return
                else:
                    await self._fail(request, "UnrunError", why)
            await self._hear_news()
        self._connected.set()

    async def _wake(self) -> VmError | None:
        try:
            await self._soon(self._machines.wake, self._machine)
            self._kernel, self._kernel_tasks = await self._connect(self._machine)
        except VmError as error:
            return error

    # Points

    async def _look_inside(self, cell: Cell) -> None:
        """Takes a point inside the running cell, or drops them all when they take too
        much room. From then on they come half as often, to reach back twice as far."""
        clock = asyncio.get_running_loop().time
        cell.due = clock() + cell.every
        # A kernel that does not answer now would not do so after an undo either.
        if self._settling or not await self._answers() or cell.over:
            return
        try:
            used = await self._vm(self._machines.pool_used)
            if cell.pool_before is None:
                if used > POOL_SHARE:
                    cell.due = clock() + self.mid_cell_every
                    raise VmError("half of the server's room is in use already")
                cell.pool_before = used
            if used - cell.pool_before > MID_SHARE:
                points = len(self._tree.points(self._branch))
                await self._drop_mid_points(LAYERS - points)
                cell.due, cell.every = clock() + self.mid_cell_every, cell.every * 2
                cell.pool_before = None
                return
        except VmError as error:
            self._warn("inside", self._last_cell, error)
            return
        self._before_mids = cell.pool_before
        await self._take_point("mid")

    async def _drop_mid_points(self, layers: int = 1) -> bool:
        """Leaves them for later when storing takes long, for only the layers of stored
        points can be merged, and when virtax takes no new point now."""
        if not await self._all_stored(STORE_LIMIT):
            return False
        if any(point.kind == "mid" for point in self._tree.points(self._branch)):
            try:
                await self._fill_layers(max(1, layers))
            except VmError as error:
                log.warning("the points inside the cell stay: %s", error)
                return False
        await self._remove_points(self._tree.drop(self._branch, "mid"))
        return True

    async def _give_up_mid_points(self) -> bool:
        if not await self._drop_mid_points():
            return False
        self._warnings["gave up inside"] = (
            f"unrun cannot go back into cell {self._done_cell} any more: the snapshots "
            "in there took too much of the server's room\n"
        )
        return True

    async def _mids_hold_much(self) -> bool:
        """Whether those of the cell that ended just now do. Those of an earlier one have
        a point on top that holds the same, so to drop them would free nothing."""
        mids = [p for p in self._tree.points(self._branch) if p.kind == "mid"]
        if not mids or mids[-1].cell != self._done_cell or self._before_mids is None:
            return False
        used = await self._in_use()
        return used is not None and used - self._before_mids > KEEP_SHARE

    async def _in_use(self) -> float | None:
        try:
            return await self._vm(self._machines.pool_used)
        except VmError as error:
            log.warning("could not tell how much the points hold: %s", error)
            return None

    async def _with_copies(self, doing) -> str:
        """Some of the room of the copies stays in use, which is not that of the points
        inside the cell."""
        before = await self._in_use()
        try:
            return await doing
        finally:
            after = await self._in_use()
            if None not in (before, after) and after > before:
                if self._before_mids is not None:
                    self._before_mids += after - before
                if self._running and self._running.pool_before is not None:
                    self._running.pool_before += after - before

    async def _all_stored(self, seconds: float) -> bool:
        if not self._settling:
            return True
        _, late = await asyncio.wait(self._settling.values(), timeout=seconds)
        return not late

    async def _remove_points(self, points: list[Point]) -> None:
        remove = self._machines.remove_point
        await asyncio.gather(*(self._tidy(remove, point.id) for point in points))

    async def _fill_layers(self, missing: int) -> None:
        """Makes up the layers that virtax needs for a merge, by points that go as soon
        as they are stored."""
        name = f"{self._name}-{self._branch}-merge"
        for _ in range(missing):
            point = await self._make(self._machines.capture, self._machine, name)
            self._settling[point] = self._tasks.create_task(self._settle(point))

    async def _make_room(self) -> bool:
        """Drops the points inside the last cell when they hold much, and the others too
        when all hold too much. The point after it is taken again, because their room
        stays in use for as long as an older one is on top. Returns whether it was."""
        full = await self._hold_too_much()
        if not (full or await self._mids_hold_much()) or not await self._answers():
            return False
        if full:
            if not await self._all_stored(MERGE_LIMIT):
                return False
            if not await self._give_up_points():
                return False
        elif not await self._give_up_mid_points():
            return False
        points, warnings = self._tree.points(self._branch), dict(self._warnings)
        if points and points[-1].cell == self._done_cell:
            if self._tree.starts_a_branch(points[-1].id):
                return False
            self._tree.remove(points[-1].id)
            await self._tidy(self._machines.remove_point, points[-1].id)
        if await self._take_point("cell"):
            return True
        # Without it there is no undo for the next cell.
        self._warnings = warnings
        return await self._take_point("cell")

    async def _has_changed(self) -> bool:
        """Whether the kernel may not be in the state of its last point any more. A
        thread, a task or a process that a cell has started goes on after it."""
        if self._touched:
            return True
        said = await self._consult("rest")
        return bool(said and said["at_work"])

    async def _renew_point(self) -> None:
        points = self._tree.points(self._branch)
        if not await self._take_point("cell") or not points:
            return
        old = points[-1]
        if (old.kind, old.cell) == ("cell", self._done_cell):
            if not self._tree.starts_a_branch(old.id):
                self._tree.remove(old.id)
                self._tasks.create_task(self._remove_once_stored(old))

    async def _remove_once_stored(self, point: Point) -> None:
        if point.id in self._settling:
            await asyncio.wait([self._settling[point.id]])
        await self._tidy(self._machines.remove_point, point.id)

    async def _hold_too_much(self) -> bool:
        """Whether points hold more than half of the memory, and a good part of it since
        this kernel last gave up its own. The rest may be other notebooks'."""
        used = await self._in_use()
        if used is None:
            return False
        self._floor = min(self._floor, used)
        most = POOL_SHARE + (KEEP_SHARE if self._has_just_ended() else 0)
        if self._running and used <= most:
            # Settled for all of the cell, whose own first points can take it past that.
            self._running.pool_before = used
        return used > most and used - self._floor > self._fair_share()

    def _has_just_ended(self) -> bool:
        """Whether the last cell has points inside and nobody went back to one yet. The
        next cell is often a look at the result, and after that they are wanted."""
        mids = [p for p in self._tree.points(self._branch) if p.kind == "mid"]
        return bool(
            mids and mids[-1].cell == self._done_cell and mids[-1].at < self._moment
        )

    def _fair_share(self) -> float:
        """How much this kernel's points may add to what was held before. Never all that
        was left, because giving them up needs some room too."""
        return min(MID_SHARE, (1 - self._floor) / 2)

    async def _give_up_points(self) -> bool:
        """All at once, for the newest holds everything the older ones do. Waits for the
        merge, because a point taken before it would hold on to all that is merged.
        Returns whether it did: without room for a new point the old ones stay."""
        points = len(self._tree.points(self._branch))
        try:
            await self._fill_layers(max(1, LAYERS - points))
        except VmError as error:
            log.warning("the points stay: %s", error)
            return False
        await self._remove_points(self._tree.drop(self._branch))
        on = f" on branch {self._branch}" if len(self._tree.branches()) > 1 else ""
        self._warnings["gave up"] = (
            f"unrun cannot go back to before cell {self._done_cell}{on} any more: "
            "half of the server's room was in use\n"
        )
        clock = asyncio.get_running_loop().time
        enough = self._floor + self._fair_share() / 2
        until = clock() + MERGE_LIMIT
        try:
            while (used := await self._vm(self._machines.pool_used)) > enough:
                if clock() > until:
                    break
                await asyncio.sleep(0.2)
            self._floor = used
        except VmError as error:
            log.warning("could not wait for the room of points: %s", error)
        return True

    def _warn(self, where: str, cell: int, error: VmError) -> None:
        self._warnings["missed"] = (
            f"unrun missed a point {where} cell {cell}: {error}\n"
        )

    async def _tell_warnings(self, request: wire.Msg) -> None:
        text, self._warnings = "".join(self._warnings.values()), {}
        if text:
            await self._publish(request, "stream", {"name": "stderr", "text": text})

    async def _take_point(self, kind: str) -> bool:
        try:
            await self._capture(kind)
        except VmError as error:
            if kind == "mid":
                self._warn("inside", self._last_cell, error)
            else:
                self._warn("after", self._done_cell, error)
            return False
        return True

    async def _capture(self, kind: str) -> Point:
        if kind == "mid":
            cell, at = self._last_cell, None
            name = f"{self._name}-{self._branch}-c{cell}-mid"
        else:
            cell, at = self._done_cell, self._moment
            name = f"{self._name}-{self._branch}-c{cell}"
        self._touched = False
        made = await self._make(self._machines.capture, self._machine, name)
        # Only now, so that a point inside a cell is never newer than it says.
        at = at or self._now()
        point = Point(made, self._branch, kind, cell, at)
        self._tree.add(point)
        self._settling[made] = self._tasks.create_task(self._settle(made, point))
        for old in self._tree.to_remove(at):
            self._tree.remove(old.id)
            self._tasks.create_task(self._tidy(self._machines.remove_point, old.id))
        return point

    async def _settle(self, made: str, point: Point | None = None) -> None:
        """Waits until it is stored. One that is no point of the tree goes then."""
        gone = point is None
        try:
            await self._vm(self._machines.settle, made)
        except VmError as error:
            # Not a loss when it was removed in the meantime.
            if point and point in self._tree.points(point.branch):
                gone = True
                self._tree.remove(made)
                where = "inside" if point.kind == "mid" else "after"
                self._warn(where, point.cell, error)
                log.warning("point %s was not kept: %s", made, error)
        if gone:
            await self._tidy(self._machines.remove_point, made)
        del self._settling[made]

    async def _until_stored(self, point: Point, branch: str) -> None:
        if point.id in self._settling:
            await asyncio.wait([self._settling[point.id]])
        if point not in self._tree.points(branch):
            self._warnings.pop("missed", None)
            raise VmError("virtax could not keep that point")

    async def _undo(self, command: magics.Command, request: wire.Msg) -> str:
        if command.until:
            return await self._with_copies(self._go_before(command.until, request))
        if command.seconds is not None:
            return await self._go_back(command.seconds)
        cell = command.cell or self._last_cell
        point = self._tree.before_cell(self._branch, cell)
        if not point:
            missing = f"no point before cell {cell}" if cell else "nothing to undo"
            if self._branch != self._tree.branches()[0]:
                missing += f" on branch {self._branch}"
            raise ValueError(missing)
        where = f"back to before cell {cell}"
        await self._go_to(point, where, self._branch)
        return where

    async def _go_back(self, age: float) -> str:
        while True:
            point, where = self._point_of_age(age)
            try:
                await self._go_to(point, where, self._branch)
                return where
            except DoesNotAnswer:
                # A cell goes on from its point until it is stopped, and one that killed
                # its kernel right after the point has done so again by then.
                if not self._died or point.kind != "mid":
                    raise
            self._tree.remove(point.id)
            await self._tidy(self._machines.remove_point, point.id)

    async def _find(self, condition: str, request: wire.Msg, search: Search) -> Found:
        """The line that made the condition true."""
        stretches, gap = self._stretches()
        if not stretches:
            raise ValueError("no cell has run that could be searched")
        now = Start(None)
        if not self._died:
            said = await self._consult("judge", condition=condition)
            now = Start(said["true"], said["place"]) if said else Start(None, ANYWHERE)
        looking = f"looking for the line, in copies from {len(stretches)} snapshots"
        if gap:
            looking += f", from cell {stretches[-1].cell} on: there is {gap}"
        looking += "\n"
        await self._publish(request, "stream", {"name": "stdout", "text": looking})
        self._search = search
        self._searching = self._tasks.create_task(
            _outcome(search.find(condition, stretches, now))
        )
        await asyncio.wait([self._searching])
        if self._searching.cancelled():
            raise VmError("stopped, and nothing was changed")
        found, error = self._searching.result()
        if error:
            raise error
        return found

    def _searcher(self, kind: type[Search]) -> Search:
        return kind(self._machines, self._make, self._vm, self._key, self._name)

    async def _go_before(self, condition: str, request: wire.Msg) -> str:
        found = await self._find(condition, request, self._searcher(Search))
        self._connected.clear()
        try:
            left = await self._enter(found.machine, in_cell=True, stopped=True)
        finally:
            self._reconnect()
        stretch = found.stretch
        at = stretch.point.at + min(found.after, stretch.seconds)
        where = f"back to before {condition}, inside cell {stretch.cell}"
        back = self._now() - at
        await self._go_on(left, stretch.point, where, self._branch)
        self._last_cell = self._done_cell = stretch.cell
        self._moment = at
        await self._take_point("cell")
        return f"{where}, {back:.0f} s earlier\n{found.text}"

    async def _try(self, command: magics.Command, request: wire.Msg) -> str:
        """Goes on from before the line with each fix, next to the notebook. Each after
        which the condition becomes false, and stays so, becomes a branch."""
        search = self._searcher(Tries)
        found = await self._find(command.until, request, search)
        cell = found.stretch.cell
        line = f"from just before it, inside cell {cell}\n{found.text}\n"
        await self._publish(request, "stream", {"name": "stdout", "text": line})
        for branch in self._tries:
            dropped = self._tree.remove_branch(branch)
            self._tasks.create_task(self._remove_points(dropped))
        taken, self._tries = self._tree.branches(), []
        free = (name for n in count(1) if (name := f"try-{n}") not in taken)
        names = list(islice(free, len(command.fixes)))
        self._searching = self._tasks.create_task(
            _outcome(search.go_on(found, command.fixes))
        )
        kind, shown = "display_data", {"transient": {"display_id": uuid.uuid4().hex}}
        while True:
            done, _ = await asyncio.wait([self._searching], timeout=SHOW_EVERY)
            table = {"text/plain": _table(names, search.tries)}
            if table != shown.get("data"):
                shown |= {"data": table, "metadata": {}}
                await self._publish(request, kind, shown)
                kind = "update_display_data"
            if done:
                break
        tries, error = self._searching.result()
        if error:
            raise error
        at = found.stretch.point.at + min(found.after, found.stretch.seconds)
        for branch, each in zip(names, tries, strict=True):
            if each.machine:
                await self._keep(each, branch, cell, at + each.ran)
        # Until then nobody can tell how much room they take.
        await self._all_stored(STORE_LIMIT)
        if not self._tries:
            return "no fix held. Your notebook is as it was"
        return (
            f"%switch {self._tries[0]} goes on from there. Your notebook is as it was"
        )

    async def _keep(self, each: Try, branch: str, cell: int, at: float) -> None:
        name = f"{self._name}-{branch}-c{cell}"
        try:
            made = await self._make(self._machines.capture, each.machine, name)
            point = Point(made, branch, "cell", cell, at)
            self._tree.add_branch(branch, note=each.fix.splitlines()[0])
            self._tree.add(point)
            self._tries.append(branch)
            self._settling[made] = self._tasks.create_task(self._settle(made, point))
        except VmError as error:
            self._warnings["not kept"] = f"unrun could not keep {branch}: {error}\n"
        self._tasks.create_task(self._clear_away(each.machine, []))

    def _stretches(self) -> tuple[list[Stretch], str]:
        """What ran after each point of this branch, the newest first, back to where one
        is missing."""
        points = self._tree.points(self._branch)
        ends = [(point.cell, point.at) for point in points[1:]]
        ends.append((self._last_cell, self._now()))
        stretches, gap = [], ""
        for point, (end, until) in zip(points, ends, strict=True):
            cell, frames = point.cell, None
            if point.kind == "cell":
                cell += 1
                frames = self._sent.get((self._branch, cell))
            if end < cell:
                continue
            if end > cell:
                stretches, gap = [], f"no snapshot between cell {cell} and cell {end}"
                continue
            stretches.append(Stretch(point, until - point.at, cell, frames))
        if stretches:
            stretches[-1].died = self._died
        return stretches[::-1], gap

    def _point_of_age(self, age: float) -> tuple[Point, str]:
        """The newest point at least that old. Time between cells does not count, for
        nothing changes in it."""
        now = self._now()
        point = self._tree.older_than(self._branch, age, now)
        if not point:
            raise ValueError(f"no point that is {age:g} s old")
        back, after = now - point.at, point.cell + 1
        inside = point.kind == "mid"
        # Going to a point also takes back what ran between it and the moment asked for.
        extra = back - age
        if not inside:
            ran = after <= self._last_cell
            extra = now - age - self._began[self._branch, after] if ran else 0
        if extra > max(age, MORE):
            if inside:
                hint = f"%unrun {math.ceil(back)}s goes there"
            else:
                hint = f"%unrun {after} goes back to before it"
                hint = f"cell {after} was running at that time, and {hint}"
            raise ValueError(f"the next point is {back - age:.0f} s older. {hint}")
        if inside:
            return point, f"back to {back:.0f} s earlier, inside cell {point.cell}"
        return point, f"back to before cell {after}"

    async def _start_branch(self, branch: str) -> str:
        """The machine goes on as the new branch. The point taken now is all there is to
        the state the old one was left in, and costs nothing that undo does not."""
        if branch in self._tree.branches():
            raise ValueError(
                f"{branch} is already a branch. %switch {branch} goes there"
            )
        if not await self._answers():
            raise self._no_answer()
        point = await self._save()
        self._tree.add_branch(branch, started_from=point.id)
        self._branch = branch
        return f"on branch {branch}, {_after(point)}"

    async def _switch(self, branch: str) -> str:
        branches = self._tree.branches()
        if branch not in branches:
            raise ValueError(f"no branch {branch}, only {' and '.join(branches)}")
        points = self._tree.points(branch)
        if not points:
            raise ValueError(f"no point on branch {branch}")
        # A dead kernel is left at its last point, from before it died.
        answers = await self._answers()
        if not answers and (branch == self._branch or not self._died):
            raise self._no_answer()
        where = f"on branch {branch}, {_after(points[-1])}"
        if branch != self._branch:
            if answers:
                await self._save()
            try:
                await self._go_to(points[-1], where, branch)
            except (DoesNotStop, DoesNotAnswer) as error:
                cells = [point for point in points if point.kind == "cell"]
                if not cells or cells[-1] is points[-1]:
                    raise
                where = f"on branch {branch}, {_after(cells[-1])}, because {error}"
                await self._go_to(cells[-1], where, branch)
        if branch in self._tries:
            self._tries.remove(branch)
        return where

    def _no_answer(self) -> ValueError:
        return ValueError(
            "the kernel does not answer. Try again when it is done, or go back to its "
            f"last point with %unrun {self._done_cell + 1}"
        )

    async def _save(self) -> Point:
        """Takes a point of this moment, and waits until it is stored: whoever leaves the
        branch has nothing else to come back to."""
        self._warnings.pop("missed", None)
        if not await self._make_room():
            await self._capture("cell")
        *earlier, point = self._tree.points(self._branch)
        await self._until_stored(point, self._branch)
        for old in earlier:
            # Nothing goes back to these any more, and only so many points are kept.
            if (old.kind, old.cell) == ("cell", point.cell):
                if not self._tree.starts_a_branch(old.id):
                    self._tree.remove(old.id)
                    await self._tidy(self._machines.remove_point, old.id)
        return point

    async def _go_to(self, point: Point, where: str, branch: str) -> None:
        """Replaces the machine by a new one that carries on from the point."""
        await self._until_stored(point, branch)
        self._connected.clear()
        try:
            machine = await self._start_from(point, branch)
            left = await self._enter(machine, in_cell=point.kind == "mid")
        finally:
            self._reconnect()
        await self._go_on(left, point, where, branch)
        if point.kind == "mid":
            await self._take_point("cell")

    async def _enter(self, machine: str, in_cell: bool, stopped: bool = False) -> str:
        """Talks to that machine from now on. Returns the one before it."""
        try:
            kernel, tasks = await self._connect(machine, in_cell, stopped)
        except VmError:
            self._tasks.create_task(self._tidy(self._machines.remove, machine))
            raise
        self._disconnect()
        self._died = False
        self._kernel, self._kernel_tasks = kernel, tasks
        left, self._machine = self._machine, machine
        return left

    def _reconnect(self) -> None:
        # It is closed when the machine sleeps and could not be woken.
        if not self._kernel["shell"].closed:
            self._connected.set()

    async def _go_on(self, left: str, point: Point, where: str, branch: str) -> None:
        if cell := self._running:
            if not cell.over:
                await self._end(cell, "Rewound", f"%unrun went {where}")
            cell.cut_off = True
        self._last_cell = self._done_cell = point.cell
        self._moment = point.at
        self._branch = branch
        self._warnings.pop("missed", None)
        dropped = self._tree.drop_after(branch, point.id)
        self._tasks.create_task(self._clear_away(left, dropped))

    async def _start_from(self, point: Point, branch: str) -> str:
        name = f"{self._name}-{branch}"
        start = self._make(self._machines.start_from, point.id, name)
        starting = self._tasks.create_task(_outcome(start))
        done, _ = await asyncio.wait([starting], timeout=START_LIMIT)
        if not done:
            self._tasks.create_task(self._discard(starting))
            raise VmError(f"starting the machine took longer than {START_LIMIT} s")
        machine, error = starting.result()
        if error:
            raise error
        return machine

    async def _discard(self, starting: asyncio.Task) -> None:
        """Removes a machine that came too late."""
        machine, _ = await starting
        if machine:
            await self._tidy(self._machines.remove, machine)

    async def _clear_away(self, machine: str, points: list[Point]) -> None:
        # A point fails when the machine it was taken of goes before it has settled.
        if self._settling:
            await asyncio.wait(self._settling.values())
        await self._tidy(self._machines.remove, machine)
        for point in points:
            await self._tidy(self._machines.remove_point, point.id)

    async def _tidy(self, remove, thing: str) -> None:
        try:
            await self._vm(remove, thing)
        except VmError as error:
            log.warning("could not remove %s: %s", thing, error)

    async def _vm(self, call, *args):
        with _clocked(call, args):
            return await asyncio.to_thread(call, *args)

    async def _soon(self, call, *args) -> None:
        """virtax itself waits for as long as it takes."""
        try:
            async with asyncio.timeout(START_LIMIT):
                await self._vm(call, *args)
        except TimeoutError:
            raise VmError(f"it took longer than {START_LIMIT} s") from None

    async def _make(self, call, *args) -> str:
        """For calls that make something that will have to be removed."""
        making = self._makers.submit(call, *args)
        self._making.add(making)
        making.add_done_callback(self._making.discard)
        with _clocked(call, args):
            return await asyncio.wrap_future(making)

    # Commands, answered in the kernel's place

    async def _obey(self, request: wire.Msg) -> None:
        await self._publish(request, "status", {"execution_state": "busy"})
        try:
            command = magics.parse(request.content["code"])
            self._undoing = command.name == "unrun"
            match command.name:
                case "unrun":
                    text = await self._undo(command, request)
                case "branch":
                    text = await self._start_branch(command.branch)
                case "switch":
                    text = await self._switch(command.branch)
                case "try":
                    text = await self._with_copies(self._try(command, request))
                case "tree":
                    text = self._tree.render(self._branch)
        except (ValueError, VmError) as error:
            given_up = self._give_up_waiting(request)
            await self._fail(request, "UnrunError", str(error))
            await self._skip(given_up)
            return
        finally:
            self._undoing = False
        await self._publish(request, "stream", {"name": "stdout", "text": f"{text}\n"})
        await self._tell_warnings(request)
        ok = {"status": "ok", "execution_count": self._last_cell}
        await self._finish(request, ok | {"user_expressions": {}, "payload": []})

    async def _fail(self, request: wire.Msg, ename: str, evalue: str) -> None:
        traceback = [f"{ename}: {evalue}"]
        error = {"ename": ename, "evalue": evalue, "traceback": traceback}
        await self._publish(request, "error", error)
        failed = {"status": "error", "execution_count": self._last_cell}
        await self._finish(request, failed | error)

    async def _finish(self, request: wire.Msg, content: dict) -> None:
        kind = request.header["msg_type"].replace("_request", "_reply")
        reply = wire.reply(request, kind, content)
        await self._lab["shell"].send_multipart(wire.serialize(reply, self._key))
        await self._publish(request, "status", {"execution_state": "idle"})

    async def _publish(self, request: wire.Msg, msg_type: str, content: dict) -> None:
        msg = wire.reply(request, msg_type, content)
        msg.idents = [msg_type.encode()]
        await self._lab["iopub"].send_multipart(wire.serialize(msg, self._key))

    # Connections

    def _sockets(self, kinds: dict[str, int]) -> dict[str, zmq.asyncio.Socket]:
        sockets = {name: self._context.socket(kind) for name, kind in kinds.items()}
        for socket in sockets.values():
            socket.linger = 0
            # No limit: at one, iopub drops output and a dead kernel's heartbeat blocks.
            socket.hwm = 0
            if socket.type == zmq.ROUTER:
                # Lets a page that reconnects take over from its old connection.
                socket.router_handover = 1
        return sockets

    async def _connect(
        self, machine: str, in_cell: bool = False, stopped: bool = False
    ) -> tuple[dict, list[asyncio.Task]]:
        endpoints = await self._vm(self._machines.connect, machine)
        kernel = self._sockets(KERNEL_SOCKETS)
        # The kernel asks for input on stdin under the identity it got the cell from.
        # It is new each time: a kernel from a point still knows its earlier clients.
        identity = uuid.uuid4().hex.encode()
        for channel in ("shell", "control", "stdin"):
            kernel[channel].identity = identity
        kernel["iopub"].subscribe(b"")
        kernel["hb"].req_relaxed = kernel["hb"].req_correlate = 1
        for channel, socket in kernel.items():
            socket.connect(endpoints[channel])
        failure = DoesNotAnswer("the kernel does not answer")
        try:
            async with asyncio.timeout(KERNEL_LIMIT):
                if in_cell and not stopped:
                    # First of all, so that little of the cell runs again.
                    await self._ask(kernel, "control", "interrupt_request")
                # Control answers in the middle of a cell too.
                await self._greet(kernel, "control")
            if in_cell:
                failure = DoesNotStop("the cell that was running then does not stop")
                async with asyncio.timeout(STOP_LIMIT):
                    await self._wait_for_stop(kernel)
        except TimeoutError:
            _close(kernel)
            raise failure from None
        tasks = [
            self._tasks.create_task(relay)
            for relay in (
                self._from_kernel(kernel, "shell"),
                self._from_kernel(kernel, "control"),
                self._from_kernel(kernel, "stdin"),
                self._from_kernel(kernel, "iopub"),
                self._watch_heartbeat(kernel["hb"]),
            )
        ]
        return kernel, tasks

    async def _wait_for_stop(self, kernel: dict) -> None:
        """Shell answers once the cell is over, and all it said is by then behind us.
        ipykernel loses a stop that comes in the middle of a print, and such a cell goes
        on printing. A quiet one may be saving something, so it is given more time."""
        clock = asyncio.get_running_loop().time
        asked, told, again = set(), clock(), False
        while True:
            asked.add(await self._ask(kernel, "shell", "kernel_info_request"))
            answered, talks = await self._listen(kernel, asked)
            if answered and not again:
                return
            if answered:
                # The cell may have ended before that stop came, which must not end the
                # next one. Control answers once it is through.
                await self._greet(kernel, "control")
                asked, again = set(), False
            elif clock() - told > (STOP_AGAIN_LOUD if talks else STOP_AGAIN):
                await self._ask(kernel, "control", "interrupt_request")
                told, again = clock(), True

    def _disconnect(self) -> None:
        for task in self._kernel_tasks:
            task.cancel()
        _close(self._kernel)

    async def _greet(self, kernel: dict, channel: str) -> None:
        """Asks until an answer comes on iopub, so that no output is missed later."""
        asked = set()
        while True:
            asked.add(await self._ask(kernel, channel, "kernel_info_request"))
            answered, _ = await self._listen(kernel, asked)
            if answered:
                return

    async def _listen(self, kernel: dict, asked: set[str]) -> tuple[bool, bool]:
        """Whether an answer comes within half a second, and whether a cell talks."""
        talks = False
        try:
            async with asyncio.timeout(0.5):
                while True:
                    msg = wire.parse(await kernel["iopub"].recv_multipart())
                    if msg.parent_header.get("msg_id") in asked:
                        return True, talks
                    talks |= msg.parent_header.get("session") != self._session
        except TimeoutError:
            return False, talks

    async def _ask(
        self, kernel: dict, channel: str, msg_type: str, content: dict | None = None
    ) -> str:
        me = {"session": self._session, "username": "unrun", "version": "5.3"}
        request = wire.reply(wire.Msg([], me, {}, {}, {}), msg_type, content or {})
        await kernel[channel].send_multipart(wire.serialize(request, self._key))
        return request.header["msg_id"]

    async def _answers(self, channel: str = "control") -> bool:
        self._answered.clear()
        await self._ask(self._kernel, channel, "kernel_info_request")
        try:
            async with asyncio.timeout(ANSWER_LIMIT):
                await self._answered.wait()
        except TimeoutError:
            return False
        return True

    async def _consult(self, do: str, **more) -> dict | None:
        """What unrun's own part of the kernel says. Nothing when it does not answer."""
        content = {"do": do, **more}
        asked = await self._ask(self._kernel, "control", "unrun_request", content)
        self._replies[asked] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(ANSWER_LIMIT):
                return await self._replies[asked]
        except TimeoutError:
            return None
        finally:
            del self._replies[asked]

    async def _to_kernel(self, channel: str) -> None:
        while True:
            frames = await self._lab[channel].recv_multipart()
            if channel == "control" and wire.is_signed(frames, self._key):
                request = wire.parse(frames)
                if request.header["msg_type"] == "shutdown_request":
                    await self._shut_down(request)
                if request.header["msg_type"] == "interrupt_request":
                    if self._searching and not self._searching.done():
                        self._search.stop(self._searching)
                        continue
                    if self._running:
                        self._running.stopped = True
            # Not awaited, so that a shutdown is heard while others wait for a machine.
            self._tasks.create_task(self._forward(channel, frames))

    async def _forward(self, channel: str, frames: list[bytes]) -> None:
        self._news.set()
        await self._connected.wait()
        await self._kernel[channel].send_multipart(frames)

    async def _shut_down(self, request: wire.Msg) -> None:
        """Ends the proxy. The machine goes next, with the kernel in it."""
        content = {"status": "ok", "restart": request.content.get("restart", False)}
        reply = wire.reply(request, "shutdown_reply", content)
        await self._lab["control"].send_multipart(wire.serialize(reply, self._key))
        await self._publish(request, "shutdown_reply", content)
        raise _ShutDown

    async def _from_kernel(self, kernel: dict, channel: str) -> None:
        me = kernel[channel].identity
        while True:
            frames = wire.unglued(await kernel[channel].recv_multipart(), me)
            if not wire.is_signed(frames, self._key):
                log.warning("dropped what the kernel sent on %s: no message", channel)
                continue
            msg = wire.parse(frames)
            if msg.parent_header.get("session") == self._session:
                self._answered.set()
                reply = self._replies.get(msg.parent_header["msg_id"])
                if reply and channel == "control" and not reply.done():
                    reply.set_result(msg.content)
                continue
            cell = self._running
            if cell and msg.parent_header.get("msg_id") == cell.id:
                self._follow(cell, msg)
            await self._lab[channel].send_multipart(frames)

    def _follow(self, cell: Cell, msg: wire.Msg) -> None:
        match msg.header["msg_type"]:
            case "execute_input" if cell.numbered:
                self._last_cell = msg.content["execution_count"]
            case "execute_reply":
                cell.replied = True
                silent = cell.request.content.get("silent", False)
                if msg.content["status"] == "error" and not silent:
                    self._fails(cell)
            case "status" if msg.content["execution_state"] == "idle":
                cell.idle = True
            case _:
                return
        if cell.replied and cell.idle:
            self._close_cell(cell)
        elif cell.replied or cell.idle:
            loop = asyncio.get_running_loop()
            loop.call_later(LAST_WORD, self._close_cell, cell)

    def _close_cell(self, cell: Cell) -> None:
        self._moment = self._now()
        cell.over = True
        self._news.set()

    async def _answer_heartbeat(self) -> None:
        # Jupyter would restart the kernel if this stopped while machines change.
        while True:
            await self._lab["hb"].send(await self._lab["hb"].recv())

    async def _watch_heartbeat(self, heartbeat: zmq.asyncio.Socket) -> None:
        heard, died = time.monotonic(), None
        while True:
            pause = min(3, self.dead_after / 3)
            await heartbeat.send(b"ping")
            if await heartbeat.poll(pause * 1000):
                # An answer to an older ping is dropped then, and there may be no other.
                with suppress(zmq.Again):
                    await heartbeat.recv()
                heard, died, self._died = time.monotonic(), None, False
                await asyncio.sleep(pause)
            elif time.monotonic() - heard > self.dead_after:
                died, self._died = died or time.time(), True
                if (cell := self._running) and not cell.over:
                    self._fails(cell)
                    # It may have been dead before the cell.
                    self._moment = max(self._moment, died - self._behind)
                    evalue = "the kernel died. %unrun goes back to before this cell"
                    points = self._tree.points(self._branch)
                    if any(point.kind == "mid" for point in points):
                        evalue += ", and %unrun 10s to shortly before it died"
                    await self._end(cell, "KernelDied", evalue)


def _is_ours(request: wire.Msg) -> bool:
    try:
        return magics.parse(request.content.get("code", "")) is not None
    except ValueError:
        return True


def _acts_on_a_cell(request: wire.Msg) -> bool:
    """The other commands wait until the cell is over, as they do in a notebook whose
    cells are all run at once."""
    try:
        command = magics.parse(request.content.get("code", ""))
    except ValueError:
        return True
    return command is not None and command.name in ("unrun", "try", "tree")


def _is_undo(request: wire.Msg) -> bool:
    try:
        command = magics.parse(request.content.get("code", ""))
    except ValueError:
        return False
    return command is not None and command.name == "unrun"


def _is_cell(request: wire.Msg) -> bool:
    return Cell(request).numbered and not _is_ours(request)


def _table(names: list[str], tries: list[Try]) -> str:
    rows = []
    for name, each in zip(names, tries, strict=True):
        fix = " ".join(each.fix.split())
        values = ", ".join(f"{name}: {value}" for name, value in each.values.items())
        says = each.says if each.says == "starts" else f"{each.says}, {each.ran:.0f} s"
        rows.append([name, fix if len(fix) <= 40 else f"{fix[:37]}...", values, says])
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    cells = (map(str.ljust, row, widths) for row in rows)
    return "\n".join("   ".join(row).rstrip() for row in cells)


def _after(point: Point) -> str:
    if point.kind == "mid":
        return f"inside cell {point.cell}"
    return f"after cell {point.cell}" if point.cell else "at the start"


async def _outcome(call) -> tuple[str | None, VmError | None]:
    try:
        return await call, None
    except VmError as error:
        return None, error


def _close(sockets: dict[str, zmq.asyncio.Socket]) -> None:
    for socket in sockets.values():
        socket.close()
