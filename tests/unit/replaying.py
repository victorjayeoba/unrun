"""Kernels that do again what the one before them did, in place of restored ones."""

from contextlib import contextmanager
from pathlib import Path

from fakes import FakeMachines
from helpers import reply_for, start
from jupyter_client import BlockingKernelClient
from test_guest import ask, until

TELLING = Path(__file__).with_name("telling.py")


class ReplayingMachines(FakeMachines):
    """A machine from a point runs the same cells. One from a point of a held program
    is held at the first line of the last one."""

    kernel = f"import runpy; runpy.run_path({str(TELLING)!r}, run_name='__main__')"

    def __init__(self, folder):
        super().__init__(folder)
        self.did = {}

    def capture(self, machine, name):
        point = super().capture(machine, name)
        with self._talk(machine) as client:
            self.did[point] = ask(client, "tell")
        return point

    def start_from(self, point, name, quiet=False):
        assert ("remove_point", point) not in self.calls
        machine = super().start_from(point, name)
        if quiet:
            self.calls.append(("quiet", machine))
        asked = self.did[point]["asked"]
        with self._talk(machine) as client:
            for number, cell in enumerate(self.did[point]["cells"], 1):
                if watch_and_more := asked.get(str(number)):
                    self._ask_again(client, cell, *watch_and_more)
                elif cell:
                    reply_for(client, start(client, cell))
        return machine

    def _ask_again(self, client, cell, watch, *more):
        ask(client, **watch)
        start(client, cell)
        until(client, "held")
        for go in more:
            ask(client, **go)
            until(client, "ready" if go.get("stay") else "over")

    @contextmanager
    def _talk(self, machine):
        client = BlockingKernelClient()
        client.load_connection_file(str(self._folder / f"{machine}.json"))
        # A heartbeat that is stopped before it began never ends, and takes all ports.
        client.start_channels(hb=False)
        try:
            yield client
        finally:
            client.stop_channels()
