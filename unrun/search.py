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
# In place of a place that is not known.
ANYWHERE = ""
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
    # Where that was, by which the copy before it knows that it has seen enough. None is
    # at the end of a cell.
    place: list | str | None = None
    # Seconds that the copy may have run before that. From the middle of a cell it runs
    # at once, and may be over before anybody watches it.
    unseen: float = 0.0


@dataclass
class Found:
    """A machine that stands before the line, and what is known of that."""

    machine: str
    stretch: Stretch
    # How many lines it ran until there.
    lines: int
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
        return await self._request(self._control, "unrun_request", {"do": do, **more})

    async def rests(self) -> None:
        """The shell answers once the cell is over, and what comes after it too."""
        await self._request(self._shell, "kernel_info_request", {})

    async def _request(self, channel, msg_type: str, content: dict) -> dict:
        me = wire.Msg([], {"session": self._session, "username": "unrun"}, {}, {}, {})
        asked = set()
        while True:
            request = wire.reply(me, msg_type, content)
            asked.add(request.header["msg_id"])
            await channel.send_multipart(wire.serialize(request, self._key))
            while await channel.poll(ASK_AGAIN * 1000):
                msg = wire.parse(await channel.recv_multipart())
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
    # Whether the cell still runs in what it finds, held there and without a network.
    stays = False

    def __init__(self, machines: Machines, make, call, key: bytes, name: str):
        self._machines = machines
        # How the proxy makes something, and how it calls virtax for anything else.
        self._make, self._call = make, call
        self._key = key
        self._name = name
        self._points: list[str] = []
        # Nothing stops it any more, for it only clears away.
        self.is_ending = False

    def stop(self, doing: asyncio.Task) -> None:
        """Not twice, nor once it is only clearing away."""
        if not self.is_ending:
            self.is_ending = True
            doing.cancel()

    async def find(self, condition: str, stretches: list[Stretch], now: Start) -> Found:
        """The last time it became true counts, so the newest stretch goes first. Some
        older ones run at the same time, because each takes about as long as it did."""
        self._condition = condition
        self._stretches = stretches
        self._error: str | None = ""
        # What comes after each stretch: the start of the one before it in this list,
        # which the look through that one says.
        self._next = [asyncio.Future() for _ in range(len(stretches) + 1)]
        self._next[0].set_result(now)
        self._looks: list[asyncio.Task] = []
        try:
            async with asyncio.timeout(SEARCH_LIMIT):
                for n in range(len(stretches)):
                    for older in range(len(self._looks), n + SIDE_BY_SIDE):
                        if older < len(stretches):
                            look = asyncio.create_task(self._look_through(older))
                            self._looks.append(look)
                    if found := await self._looks[n]:
                        for older in self._looks[n + 1 :]:
                            older.cancel()
                        return await self._go_before(stretches[n], *found)
        except TimeoutError:
            raise VmError(
                f"not found within {SEARCH_LIMIT // 60} minutes. A time like %unrun 30s "
                "goes back at once"
            ) from None
        finally:
            self.is_ending = True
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
            if self._stretches[n].died:
                return None
            raise
        finally:
            if not self._next[n + 1].done():
                unseen = 0.0 if self._stretches[n].frames else inf
                self._next[n + 1].set_result(Start(None, unseen=unseen))

    async def _run_again(self, n: int) -> tuple[str, dict] | None:
        stretch, clock = self._stretches[n], asyncio.get_running_loop().time
        began, inside = clock(), not stretch.frames
        copy = await self._start_copy(stretch.point.id)
        try:
            await copy.ask("watch", condition=self._condition, inside=inside)
            if stretch.frames:
                await copy.run(stretch.frames)
            held = await copy.until("held", "over")
            log.debug("search %d: %s in %s", n, held, copy.machine)
            place, unseen = held["stopped_at"], 0.0
            if inside:
                place, unseen = held["place"] or ANYWHERE, clock() - began
            # It may be past the end already, if the notebook was stopped there.
            if held["state"] == "over" or unseen > stretch.seconds:
                self._learn(held)
                return None
            self._next[n + 1].set_result(Start(held["true"], place, unseen))
            # The copy stands still, so all that start from this point go the same way.
            point = await self._make_or_undo(
                self._machines.remove_point,
                self._machines.capture,
                copy.machine,
                f"{self._name}-search",
            )
            self._points.append(point)
            await self._call(self._machines.settle, point)
            # It also goes through what nobody saw after it.
            last, end = n, await self._next[n]
            while end.unseen == inf:
                last -= 1
                end = await self._next[last]
            seconds = sum(each.seconds for each in self._stretches[last : n + 1])
            # It may go on a little after the end of its own, and die there.
            dies = self._stretches[max(last - 1, 0)].died
            log.debug("search %d: goes to %s", n, end)
            await copy.ask("go", at=0, hold=dies, meet=end.place)
            found = await self._follow(copy, seconds + end.unseen, end, dies)
            log.debug("search %d: found %s", n, found)
            return (point, found) if found else None
        finally:
            await self._remove_copy(copy)

    async def _follow(
        self, copy: Copy, seconds: float, end: Start, dies: bool
    ) -> dict | None:
        """To the end of the stretch. The last time it became true counts, and in the
        end it has to be as true as it was then."""
        found = None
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
                if dies:
                    return found
                raise
            over = said["state"] == "over"
            # Not each program comes by the same place again.
            late = said["ran"] > seconds * 5 + NO_NETWORK
            # The same counts may come more than once, so the time has to be up too.
            there = said["met"] and (over or late or said["ran"] >= seconds)
            if there:
                # It may have changed since then.
                said, found = said["met"], said["met"]["found"]
            true = bool(said["true"])
            if over and not (there or end.unseen) and end.true not in (None, true):
                raise self._differs()
            if (over or there) and (true or not end.true):
                return found
            if over or late:
                raise self._differs()
            await asyncio.sleep(LOOK_AGAIN if dies else LOOK_EVERY)

    def _learn(self, said: dict) -> None:
        """It counts as judged once it could be, in any copy."""
        if self._error is not None:
            self._error = (
                None if said["error"] is None else said["error"] or self._error
            )

    async def _go_before(self, stretch: Stretch, point: str, found: dict) -> Found:
        """Another copy goes as far as to where that line begins."""
        copy = await self._start_copy(point)
        try:
            await copy.until("held")
            where = {name: found[name] for name in ("function", "owner")}
            stay = self.stays
            await copy.ask("go", at=0, stop_at=found["began"], stay=stay, **where)
            stopped = await copy.until("stopped", "ready", "over")
            if stopped["state"] == "over" or stopped["trail"] != found["trail"]:
                raise self._differs()
            if not self.stays:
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
        text, lines_until = "\n".join(lines), found["began"]
        return Found(copy.machine, stretch, lines_until, stopped["ran"], text)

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
