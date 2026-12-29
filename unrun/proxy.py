import asyncio
import concurrent.futures
import logging
import time
import uuid
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

import zmq
import zmq.asyncio

from unrun import magics, wire
from unrun.tree import Point, Tree
from unrun.vm import Endpoints, Machines, VmError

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
# Seconds between a cell's reply and its idle status before the other counts as lost.
LAST_WORD = 5
# Seconds the end waits for what virtax is making. Jupyter ends the proxy after 2.5.
MAKE_LIMIT = 2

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


class _ShutDown(Exception):
    """Jupyter asked for it."""


@dataclass
class Cell:
    """A cell the kernel was given, until the kernel is done with it."""

    request: wire.Msg
    replied: bool = False
    idle: bool = False
    failed: bool = False
    over: bool = False
    # Ended by the proxy, so the kernel is not in the state after it.
    cut_off: bool = False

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
    ):
        self.listen = listen
        self.dead_after = dead_after
        self._machines = machines
        self._tree = tree
        self._key = key
        self._name = kernel
        self._branch = branch
        self._session = uuid.uuid4().hex
        # The last cell the kernel was given, and the last one it got to the end of.
        self._last_cell = self._done_cell = 0
        self._running: Cell | None = None
        self._waiting: deque[tuple[wire.Msg, list[bytes]]] = deque()
        self._settling: dict[str, asyncio.Task] = {}
        self._making: set[Future] = set()
        self._warning = ""

    async def run(self) -> None:
        self._news = asyncio.Event()
        self._connected = asyncio.Event()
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
                self._tree.set_branch(self._branch, self._machine)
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
                # Never held behind a cell, which may be waiting for just this message.
                await self._forward("shell", frames)

    async def _work(self) -> None:
        await self._take_point()
        while True:
            while not self._waiting:
                await self._hear_news()
            request, frames = self._waiting.popleft()
            if _is_ours(request):
                await self._obey(request)
            else:
                await self._run_cell(request, frames)

    async def _run_cell(self, request: wire.Msg, frames: list[bytes]) -> None:
        if self._warning:
            text, self._warning = self._warning, ""
            await self._publish(request, "stream", {"name": "stderr", "text": text})
        cell = self._running = Cell(request)
        if cell.numbered:
            # The kernel says so too, but an undo may come before that.
            self._last_cell = self._done_cell + 1
        await self._kernel["shell"].send_multipart(frames)
        while not cell.over:
            await self._hear_news()
            # A command acts on the running cell, unless other cells came before it.
            while not cell.over and self._waiting and _is_ours(self._waiting[0][0]):
                await self._obey(self._waiting.popleft()[0])
        self._running = None
        if cell.failed:
            await self._skip_waiting(after=request)
        if cell.numbered and not cell.cut_off:
            self._done_cell = self._last_cell
            await self._take_point()

    async def _hear_news(self) -> None:
        await self._news.wait()
        self._news.clear()

    async def _skip_waiting(self, after: wire.Msg) -> None:
        """Ends the cells sent after one that failed, as a kernel does."""
        if not after.content.get("stop_on_error", True):
            return
        waiting, self._waiting = self._waiting, deque()
        for request, _ in waiting:
            await self._publish(request, "status", {"execution_state": "busy"})
            await self._finish(request, {"status": "aborted"})

    async def _end(self, cell: Cell, ename: str, evalue: str) -> None:
        """Ends a cell that its kernel will not end."""
        cell.over = cell.cut_off = True
        await self._fail(cell.request, ename, evalue)
        self._news.set()

    # Points

    async def _take_point(self) -> None:
        cell, at = self._done_cell, time.time()
        name = f"{self._name}-{self._branch}-c{cell}"
        try:
            point = await self._make(self._machines.capture, self._machine, name)
        except VmError as error:
            self._warning = f"unrun has no point after cell {cell}: {error}\n"
            return
        self._tree.add(Point(point, self._branch, "cell", cell, at))
        self._settling[point] = self._tasks.create_task(self._settle(point))
        for old in self._tree.to_remove(at):
            self._tree.remove(old.id)
            self._tasks.create_task(self._tidy(self._machines.remove_point, old.id))

    async def _settle(self, point: str) -> None:
        try:
            await self._vm(self._machines.settle, point)
        except VmError as error:
            log.warning("point %s was not kept: %s", point, error)
            self._tree.remove(point)
            await self._tidy(self._machines.remove_point, point)
        del self._settling[point]

    async def _undo(self, command: magics.Command) -> str:
        if command.seconds is not None:
            age = command.seconds
            point = self._tree.older_than(self._branch, age, time.time())
            missing = f"no point that is {age:g} s old"
            done = f"back to after cell {point.cell}" if point else ""
        else:
            cell = command.cell or self._last_cell
            point = self._tree.before_cell(self._branch, cell)
            missing = f"no point before cell {cell}" if cell else "nothing to undo"
            done = f"back to before cell {cell}"
        if not point:
            raise ValueError(missing)
        if point.id in self._settling:
            await asyncio.wait([self._settling[point.id]])
            if point not in self._tree.points(self._branch):
                raise VmError("virtax could not keep that point")
        await self._go_to(point)
        return done

    async def _go_to(self, point: Point) -> None:
        """Replaces the machine by a new one that carries on from the point."""
        self._connected.clear()
        try:
            machine = await self._start_from(point)
            try:
                kernel, tasks = await self._connect(machine)
            except VmError:
                self._tasks.create_task(self._tidy(self._machines.remove, machine))
                raise
            self._disconnect()
            self._kernel, self._kernel_tasks = kernel, tasks
            left, self._machine = self._machine, machine
        finally:
            self._connected.set()
        if cell := self._running:
            if not cell.over:
                await self._end(cell, "Rewound", "%unrun took this cell back")
            cell.cut_off, cell.failed = True, False
        self._last_cell = self._done_cell = point.cell
        dropped = self._tree.drop_after(self._branch, point.id)
        self._tree.set_branch(self._branch, machine)
        self._tasks.create_task(self._clear_away(left, dropped))

    async def _start_from(self, point: Point) -> str:
        name = f"{self._name}-{self._branch}"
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
        return await asyncio.to_thread(call, *args)

    async def _make(self, call, *args) -> str:
        """For calls that make something that will have to be removed."""
        making = self._makers.submit(call, *args)
        self._making.add(making)
        making.add_done_callback(self._making.discard)
        return await asyncio.wrap_future(making)

    # Commands, answered in the kernel's place

    async def _obey(self, request: wire.Msg) -> None:
        await self._publish(request, "status", {"execution_state": "busy"})
        try:
            command = magics.parse(request.content["code"])
            match command.name:
                case "unrun":
                    text = await self._undo(command)
                case "tree":
                    text = self._tree.render()
                case name:
                    raise ValueError(f"%{name} does not work yet")
        except (ValueError, VmError) as error:
            await self._fail(request, "UnrunError", str(error))
            await self._skip_waiting(after=request)
            return
        await self._publish(request, "stream", {"name": "stdout", "text": f"{text}\n"})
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

    async def _connect(self, machine: str) -> tuple[dict, list[asyncio.Task]]:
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
        try:
            async with asyncio.timeout(30):
                await self._greet(kernel)
        except TimeoutError:
            _close(kernel)
            raise VmError("the kernel does not answer") from None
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

    def _disconnect(self) -> None:
        for task in self._kernel_tasks:
            task.cancel()
        _close(self._kernel)

    async def _greet(self, kernel: dict) -> None:
        """Asks until an answer comes on iopub, so that no output is missed later."""
        me = {"session": self._session, "username": "unrun", "version": "5.3"}
        hello = wire.Msg([], me, {}, {}, {})
        while True:
            # On control, which answers in the middle of a cell too.
            request = wire.reply(hello, "kernel_info_request", {})
            await kernel["control"].send_multipart(wire.serialize(request, self._key))
            try:
                async with asyncio.timeout(0.5):
                    while not self._is_own(await kernel["iopub"].recv_multipart()):
                        pass
                    return
            except TimeoutError:
                pass

    def _is_own(self, frames: list[bytes]) -> bool:
        return wire.parse(frames).parent_header.get("session") == self._session

    async def _to_kernel(self, channel: str) -> None:
        while True:
            frames = await self._lab[channel].recv_multipart()
            if channel == "control" and wire.is_signed(frames, self._key):
                request = wire.parse(frames)
                if request.header["msg_type"] == "shutdown_request":
                    await self._shut_down(request)
            # Not awaited, so that a shutdown is heard while others wait for a machine.
            self._tasks.create_task(self._forward(channel, frames))

    async def _forward(self, channel: str, frames: list[bytes]) -> None:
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
        while True:
            frames = await kernel[channel].recv_multipart()
            msg = wire.parse(frames)
            if msg.parent_header.get("session") == self._session:
                continue
            await self._lab[channel].send_multipart(frames)
            cell = self._running
            if cell and msg.parent_header.get("msg_id") == cell.id:
                self._follow(cell, msg)

    def _follow(self, cell: Cell, msg: wire.Msg) -> None:
        match msg.header["msg_type"]:
            case "execute_input" if cell.numbered:
                self._last_cell = msg.content["execution_count"]
            case "execute_reply":
                cell.replied = True
                cell.failed = msg.content["status"] == "error"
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
        cell.over = True
        self._news.set()

    async def _answer_heartbeat(self) -> None:
        # Jupyter would restart the kernel if this stopped while machines change.
        while True:
            await self._lab["hb"].send(await self._lab["hb"].recv())

    async def _watch_heartbeat(self, heartbeat: zmq.asyncio.Socket) -> None:
        heard = time.monotonic()
        while True:
            pause = min(3, self.dead_after / 3)
            await heartbeat.send(b"ping")
            if await heartbeat.poll(pause * 1000):
                await heartbeat.recv()
                heard = time.monotonic()
                await asyncio.sleep(pause)
            elif time.monotonic() - heard > self.dead_after:
                if (cell := self._running) and not cell.over:
                    cell.failed = True
                    evalue = "the kernel died. %unrun goes back to before this cell"
                    await self._end(cell, "KernelDied", evalue)


def _is_ours(request: wire.Msg) -> bool:
    try:
        return magics.parse(request.content.get("code", "")) is not None
    except ValueError:
        return True


async def _outcome(call) -> tuple[str | None, VmError | None]:
    try:
        return await call, None
    except VmError as error:
        return None, error


def _close(sockets: dict[str, zmq.asyncio.Socket]) -> None:
    for socket in sockets.values():
        socket.close()
