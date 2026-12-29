import itertools
import json
import os
import signal
import subprocess
import sys
import time

from helpers import wait_until_listening
from jupyter_client.connect import write_connection_file

from unrun.vm import PORTS, VmError


class FakeMachines:
    """Real kernels on this computer in place of machines. What `start_from` starts
    is a fresh kernel, so restored memory is only tested on virtax. A machine is a file
    in the folder, so that several processes can share them."""

    def __init__(self, folder):
        self.calls = []
        self.capture_delay = 0.0
        self.settle_delay = 0.0
        self.start_delay = 0.0
        self.fail_next = set()
        self._folder = folder
        self._folder.mkdir(exist_ok=True)
        self._processes = {}
        self._ids = itertools.count(1)

    def names(self):
        return [name for name, *_ in self.calls]

    def machines(self):
        files = self._folder.glob("*.json")
        return sorted((f.stem for f in files), key=lambda name: int(name[1:]))

    def kill_kernel(self):
        """Kills the newest kernel, as running out of memory would."""
        self._kill(self.machines()[-1])

    def close(self):
        for machine in self.machines():
            self._kill(machine)

    def base(self):
        self._called("base")

    def create_kernel(self, name, key):
        self._called("create_kernel", name, key)
        time.sleep(self.start_delay)
        return self._launch(name, key)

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
        kernel = name.rsplit("-", 1)[0]
        return self._launch(name, self._info(self._machines_of(kernel)[0])["key"])

    def connect(self, machine):
        self._called("connect", machine)
        info = self._info(machine)
        return {name: f"tcp://127.0.0.1:{info[f'{name}_port']}" for name in PORTS}

    def remove(self, machine):
        self._called("remove", machine)
        self._kill(machine)
        (self._folder / f"{machine}.json").unlink()

    def remove_point(self, point):
        self._called("remove_point", point)

    def remove_kernel(self, name):
        self._called("remove_kernel", name)
        for machine in self._machines_of(name):
            self.remove(machine)

    def _info(self, machine):
        return json.loads((self._folder / f"{machine}.json").read_text())

    def _machines_of(self, kernel):
        names = {m: (self._folder / f"{m}.name").read_text() for m in self.machines()}
        return [m for m, name in names.items() if name.startswith(kernel)]

    def _called(self, name, *args):
        self.calls.append((name, *args))
        if name in self.fail_next:
            self.fail_next.remove(name)
            raise VmError(f"{name} failed")

    def _launch(self, name, key):
        taken = self.machines()
        machine = next(m for n in self._ids if (m := f"m{n}") not in taken)
        file = str(self._folder / f"{machine}.json")
        (self._folder / f"{machine}.name").write_text(name)
        _, info = write_connection_file(file, key=key.encode())
        environment = {k: v for k, v in os.environ.items() if k != "JPY_PARENT_PID"}
        process = subprocess.Popen(
            [sys.executable, "-m", "ipykernel_launcher", "-f", file],
            env=environment,
            start_new_session=True,  # a machine outlives the process that made it
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._processes[machine] = process
        (self._folder / f"{machine}.pid").write_text(str(process.pid))
        wait_until_listening(info[f"{channel}_port"] for channel in PORTS)
        return machine

    def _kill(self, machine):
        pid = self._folder / f"{machine}.pid"
        if pid.exists():
            os.kill(int(pid.read_text()), signal.SIGKILL)
            pid.unlink()
        if process := self._processes.pop(machine, None):
            process.wait()
