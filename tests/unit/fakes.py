import itertools
import subprocess
import sys
import time

from helpers import wait_until_listening
from jupyter_client.connect import write_connection_file

from unrun.vm import PORTS, VmError


class FakeMachines:
    """Real kernels on this computer in place of machines. What `start_from` starts
    is a fresh kernel, so restored memory is only tested on virtax."""

    def __init__(self, folder):
        self.calls = []
        self.capture_delay = 0.0
        self.settle_delay = 0.0
        self.start_delay = 0.0
        self.fail_next = set()
        self._folder = folder
        self._kernels = {}
        self._ids = itertools.count(1)

    def names(self):
        return [name for name, *_ in self.calls]

    def kill_kernel(self):
        """Kills the newest kernel, as running out of memory would."""
        process, _ = list(self._kernels.values())[-1]
        process.kill()
        process.wait()

    def close(self):
        for process, _ in self._kernels.values():
            process.kill()
            process.wait()

    def create_kernel(self, name, key):
        self._called("create_kernel", name, key)
        self._key = key
        return self._launch()

    def capture(self, machine, name):
        self._called("capture", machine, name)
        time.sleep(self.capture_delay)
        return f"p{next(self._ids)}"

    def settle(self, point):
        self._called("settle", point)
        time.sleep(self.settle_delay)
        self.calls.append(("settled", point))

    def start_from(self, point, name):
        self._called("start_from", point, name)
        time.sleep(self.start_delay)
        return self._launch()

    def connect(self, machine):
        self._called("connect", machine)
        _, info = self._kernels[machine]
        return {name: f"tcp://127.0.0.1:{info[f'{name}_port']}" for name in PORTS}

    def remove(self, machine):
        self._called("remove", machine)
        process, _ = self._kernels.pop(machine)
        process.kill()
        process.wait()

    def remove_point(self, point):
        self._called("remove_point", point)

    def _called(self, name, *args):
        self.calls.append((name, *args))
        if name in self.fail_next:
            self.fail_next.remove(name)
            raise VmError(f"{name} failed")

    def _launch(self):
        machine = f"m{next(self._ids)}"
        file = str(self._folder / f"{machine}.json")
        _, info = write_connection_file(file, key=self._key.encode())
        process = subprocess.Popen(
            [sys.executable, "-m", "ipykernel_launcher", "-f", file],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._kernels[machine] = process, info
        wait_until_listening(info[f"{channel}_port"] for channel in PORTS)
        return machine
