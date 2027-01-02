"""Goes on from just before a line with several fixes, each in a copy of its own. All
start from the same memory, so they differ by nothing but the fix."""

import asyncio
from dataclasses import dataclass, field

from unrun.search import LOOK_EVERY, Copy, Found, Search
from unrun.vm import VmError

# Seconds after which all are ended where they are, as with the stop button.
TRY_LIMIT = 600
# Seconds they may take for that, for a long call into C code is ended only after it.
END_LIMIT = 10


@dataclass
class Try:
    fix: str
    says: str = "starts"
    values: dict[str, str] = field(default_factory=dict)
    # Seconds since the line.
    ran: float = 0.0
    # Where the cell is over, if the condition became false and stayed so.
    machine: str | None = None


class Tries(Search):
    stays = True

    def __init__(self, *args):
        super().__init__(*args)
        # Whether what has been reached is enough, and when it ends for those that go on.
        self._is_enough = False
        self._limits: set[asyncio.Timeout] = set()

    def stop(self, doing: asyncio.Task) -> None:
        if self.is_ending:
            self._end()
        else:
            super().stop(doing)

    def _end(self) -> None:
        if not self._is_enough:
            self._is_enough = True
            for limit in self._limits:
                limit.reschedule(asyncio.get_running_loop().time() + END_LIMIT)

    async def go_on(self, found: Found, fixes: tuple[str, ...]) -> list[Try]:
        """They are in `self.tries` from the start, to be shown while they run."""
        self.tries = [Try(fix) for fix in fixes]
        end = asyncio.get_running_loop().call_later(TRY_LIMIT, self._end)
        remove, point = self._machines.remove_point, None
        try:
            if self._is_enough:
                raise VmError("stopped, and nothing was changed")
            capture, name = self._machines.capture, f"{self._name}-search"
            point = await self._make_or_undo(remove, capture, found.machine, name)
            await self._call(self._machines.settle, point)
            async with asyncio.TaskGroup() as tasks:
                for each in self.tries:
                    tasks.create_task(self._go_on_with(each, point, found.lines))
        finally:
            end.cancel()
            await self._remove(self._machines.remove, found.machine)
            if point:
                await self._remove(remove, point)
        return self.tries

    async def _go_on_with(self, each: Try, point: str, at: int) -> None:
        copy = None
        try:
            copy = await self._start_copy(point)
            await copy.until("ready")
            async with asyncio.timeout(END_LIMIT if self._is_enough else None) as limit:
                self._limits.add(limit)
                try:
                    holds = await self._holds(each, copy, at)
                finally:
                    self._limits.remove(limit)
            if holds:
                each.machine = copy.machine
        except VmError as error:
            each.says = str(error)
        except TimeoutError:
            each.says = "does not stop"
        finally:
            if each.machine:
                copy.close()
            elif copy:
                await self._remove_copy(copy)

    async def _holds(self, each: Try, copy: Copy, at: int) -> bool:
        ends = False
        await copy.ask("go", at=at, hold=True, fix=each.fix)
        while True:
            said = await copy.ask("look")
            each.values, each.ran = said["values"], said["ran"]
            if again := said["found"]:
                each.values = again["values"]
                each.says = f"{self._condition} again, line {again['line']}"
                return False
            if said["trouble"]:
                each.says = said["trouble"]
                return False
            still = f"still {self._condition}" if said["true"] else ""
            if said["ended"]:
                break
            each.says = still or "runs"
            if self._is_enough and not ends:
                await copy.ask("end")
                ends = True
            await asyncio.sleep(LOOK_EVERY)
        if still:
            each.says = f"{still} at the end"
            return False
        await copy.rests()
        each.says = said["state"] if said["state"] == "stopped" else "ended"
        return True
