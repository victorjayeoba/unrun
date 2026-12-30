"""Finds the line on which a condition became true. Copies of the kernel's machine do
again what the kernel did after its points, and none of it reaches the outside."""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from math import inf

import zmq
import zmq.asyncio

from unrun import wire
from unrun.tree import Point
from unrun.vm import Machines, VmError

log = logging.getLogger("unrun")

# How many copies run at a time.
SIDE_BY_SIDE = 3
# Seconds between two looks at a copy, and at one that stands still each time.
LOOK_EVERY, LOOK_AGAIN = 0.1, 0.01
# Seconds without an answer after which a copy is asked again, if it is alive.
ASK_AGAIN = 5
# Seconds that a copy may take longer than the notebook did. It has no network, and what
# asks for it waits before it fails.
NO_NETWORK = 30
# Seconds that all of it may take.
SEARCH_LIMIT = 600


class Died(VmError):
    """The kernel of a copy, as the one before it may have."""


@dataclass
class Stretch:
    """What the kernel did from one point to the next, or until now."""

    point: Point
    seconds: float
    cell: int
    # The cell to send, when the point is from before it.
    frames: list[bytes] | None
    # Whether the kernel died at the end of it.
    died: bool = False


@dataclass
class Start:
    """How true it was when a copy was held for the first time."""

    true: bool | None
    # Seconds that the copy may have run before that. From the middle of a cell it runs
    # at once, and may be over before anybody watches it.
    unseen: float = 0.0


@dataclass
class Found:
    """A machine that stands before the line, and what is known of that."""

    machine: str
    stretch: Stretch
    # Seconds from the point to the line.
    after: float
    text: str


class Copy:
    """A machine that only unrun talks to."""

    def __init__(self, machine: str, endpoints: dict, key: bytes):
        self.machine = machine
        self._key = key
        self._session = uuid.uuid4().hex
        context = zmq.asyncio.Context.instance()
        self._control = context.socket(zmq.DEALER)
        self._shell = context.socket(zmq.DEALER)
        self._heart = context.socket(zmq.REQ)
        self._heart.req_relaxed = self._heart.req_correlate = 1
        for socket, channel in (
            (self._control, "control"),
            (self._shell, "shell"),
            (self._heart, "hb"),
        ):
            socket.linger = 0
            socket.connect(endpoints[channel])

    def close(self) -> None:
        for socket in (self._control, self._shell, self._heart):
            socket.close()

    async def run(self, frames: list[bytes]) -> None:
        await self._shell.send_multipart(frames)

    async def ask(self, do: str, **more) -> dict:
        me = wire.Msg([], {"session": self._session, "username": "unrun"}, {}, {}, {})
        asked = set()
        while True:
            request = wire.reply(me, "unrun_request", {"do": do, **more})
            asked.add(request.header["msg_id"])
            await self._control.send_multipart(wire.serialize(request, self._key))
            while await self._control.poll(ASK_AGAIN * 1000):
                msg = wire.parse(await self._control.recv_multipart())
                if msg.parent_header.get("msg_id") in asked:
                    return msg.content
            # A long call into C code keeps it from answering, but not its heartbeat.
            await self._heart.send(b"ping")
            if not await self._heart.poll(ASK_AGAIN * 1000):
                raise Died("the kernel of a copy died")

    async def until(self, *states: str) -> dict:
        while (said := await self.ask("look"))["state"] not in states:
            await asyncio.sleep(LOOK_EVERY)
        return said


class Search:
    def __init__(self, machines: Machines, make, call, key: bytes, name: str):
        self._machines = machines
        # How the proxy makes something, and how it calls virtax for anything else.
        self._make, self._call = make, call
        self._key = key
        self._name = name
        self._points: list[str] = []

    async def find(
        self, condition: str, stretches: list[Stretch], true_now: bool | None
    ) -> Found:
        """The last time it became true counts, so the newest stretch goes first. Some
        older ones run at the same time, because each takes about as long as it did."""
        self._condition = condition
        self._stretches = stretches
        self._error: str | None = ""
        # What comes after each stretch: the start of the one before it in this list,
        # which the look through that one says.
        self._next = [asyncio.Future() for _ in range(len(stretches) + 1)]
        self._next[0].set_result(Start(true_now))
        self._looks: list[asyncio.Task] = []
        try:
            async with asyncio.timeout(SEARCH_LIMIT):
                for n in range(len(stretches)):
                    for older in range(len(self._looks), n + SIDE_BY_SIDE):
                        if older < len(stretches):
                            look = asyncio.create_task(self._look_through(older))
                            self._looks.append(look)
                    if found := await self._looks[n]:
                        return await self._go_before(stretches[n], *found)
        except TimeoutError:
            raise VmError(
                f"not found within {SEARCH_LIMIT // 60} minutes. A time like %unrun 30s "
                "goes back at once"
            ) from None
        finally:
            for look in self._looks:
                # A second time would keep it from cleaning up.
                if not look.cancelling():
                    look.cancel()
            await asyncio.gather(*self._looks, return_exceptions=True)
            for point in self._points:
                await self._remove(self._machines.remove_point, point)
        raise VmError(self._why_not())

    def _why_not(self) -> str:
        if self._error:
            return f"{self._condition} cannot be judged: {self._error}"
        if self._next[-1].result().true:
            return f"{self._condition} was true at the oldest snapshot already"
        return (
            f"{self._condition} never became true in what the snapshots reach back to"
        )

    async def _look_through(self, n: int) -> tuple[str, dict] | None:
        """A point from the start of the stretch, and what was found so many lines
        later."""
        try:
            return await self._run_again(n)
        except Died:
            return None
        finally:
            if not self._next[n + 1].done():
                unseen = 0.0 if self._stretches[n].frames else inf
                self._next[n + 1].set_result(Start(None, unseen))

    async def _run_again(self, n: int) -> tuple[str, dict] | None:
        stretch, clock = self._stretches[n], asyncio.get_running_loop().time
        began = clock()
        copy = await self._start_copy(stretch.point.id)
        try:
            inside = not stretch.frames
            await copy.ask("watch", condition=self._condition, inside=inside)
            if stretch.frames:
                await copy.run(stretch.frames)
            held = await copy.until("held", "over")
            if held["state"] == "over":
                self._learn(held)
                return None
            unseen = clock() - began if inside else 0.0
            self._next[n + 1].set_result(Start(held["true"], unseen))
            # The copy stands still, so all that start from this point go the same way.
            point = await self._make_or_undo(
                self._machines.remove_point,
                self._machines.capture,
                copy.machine,
                f"{self._name}-search",
            )
            self._points.append(point)
            await self._call(self._machines.settle, point)
            await copy.ask("go", at=0, hold=self._may_die(n))
            found = await self._follow(n, copy, held["true"])
            return (point, found) if found else None
        finally:
            await self._remove_copy(copy)

    async def _follow(
        self, n: int, copy: Copy, true_before: bool | None
    ) -> dict | None:
        """To the end of the stretch, and through what was not seen of the next one. The
        last time it became true counts, and in the end it has to be as true as it was
        then."""
        may_die, seconds = self._may_die(n), self._stretches[n].seconds
        found, fits, last = None, False, n
        while True:
            try:
                said = await copy.ask("look")
                self._learn(said)
                found = said["found"]
                if said["state"] == "found":
                    # It may die on the next line, so it stood still to say this.
                    await copy.ask("go", at=found["lines"], hold=True)
                    continue
            except Died:
                if may_die:
                    return found
                raise
            after = self._next[last]
            if after.done() and after.result().true and not true_before:
                for older in self._looks[n + 1 :]:
                    if not older.cancelling():
                        older.cancel()
            over = said["state"] == "over"
            # One that died says so itself, unless it does not die again.
            enough = seconds * 2 + 5 if self._stretches[last].died else seconds
            if over or said["ran"] >= enough:
                start = await after
                if start.unseen == inf:
                    last -= 1
                    seconds += self._stretches[last].seconds
                    continue
                true = bool(said["true"])
                if over and not start.unseen and start.true not in (None, true):
                    raise self._differs()
                fits = fits or not start.true or true
                if fits and (over or said["ran"] >= enough + start.unseen):
                    return found
                if over or said["ran"] > seconds * 5 + NO_NETWORK:
                    raise self._differs()
            await asyncio.sleep(LOOK_AGAIN if may_die else LOOK_EVERY)

    def _may_die(self, n: int) -> bool:
        """At the end of the stretch, or of the next one if nobody sees that."""
        after = self._stretches[n - 1] if n else None
        return self._stretches[n].died or bool(
            after and after.died and not after.frames
        )

    def _learn(self, said: dict) -> None:
        """It counts as judged once it could be, in any copy."""
        if self._error is not None:
            self._error = (
                None if said["error"] is None else said["error"] or self._error
            )

    async def _go_before(self, stretch: Stretch, point: str, found: dict) -> Found:
        """Another copy goes as many lines, less one."""
        copy = await self._start_copy(point)
        try:
            await copy.until("held")
            stop = {"stop_at": found["lines"] - 1, "function": found["function"]}
            await copy.ask("go", at=0, **stop)
            stopped = await copy.until("stopped", "over")
            if stopped["state"] == "over" or stopped["trail"] != found["trail"]:
                raise self._differs()
            await self._call(self._machines.let_out, copy.machine)
        except BaseException:
            await self._remove_copy(copy)
            raise
        copy.close()
        lines = [f"line {found['line']}: {found['source']}"]
        for name, value in found["values"].items():
            before = stopped["values"].get(name)
            lines.append(
                f"{name}: {before}, then {value}" if before else f"{name}: {value}"
            )
        return Found(copy.machine, stretch, stopped["ran"], "\n".join(lines))

    def _differs(self) -> VmError:
        return VmError(
            "the code did something else when it ran again, so its line cannot be "
            "found. A time like %unrun 30s goes back without that"
        )

    async def _start_copy(self, point: str) -> Copy:
        machine = await self._make_or_undo(
            self._machines.remove,
            self._machines.start_from,
            point,
            f"{self._name}-search",
            True,
        )
        try:
            endpoints = await self._call(self._machines.connect, machine)
        except BaseException:
            await self._remove(self._machines.remove, machine)
            raise
        return Copy(machine, endpoints, self._key)

    async def _remove_copy(self, copy: Copy) -> None:
        copy.close()
        await self._remove(self._machines.remove, copy.machine)

    async def _remove(self, remove, thing: str) -> None:
        try:
            await self._call(remove, thing)
        except VmError as error:
            log.warning("could not remove %s: %s", thing, error)

    async def _make_or_undo(self, undo, call, *args) -> str:
        """What is being made when the search ends has to come before it can go."""
        making = asyncio.ensure_future(self._make(call, *args))
        try:
            return await asyncio.shield(making)
        except asyncio.CancelledError:
            made = (await asyncio.gather(making, return_exceptions=True))[0]
            if isinstance(made, str):
                await self._remove(undo, made)
            raise
