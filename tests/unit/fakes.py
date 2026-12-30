import itertools
import json
import os
import signal
import subprocess
import sys
import time
from contextlib import suppress

from helpers import free_port, start, wait_until_listening
from jupyter_client import BlockingKernelClient
from jupyter_client.connect import write_connection_file

from unrun.vm import OPTIONS, PORTS, VmError


class FakeMachines:
    """Real kernels on this computer in place of machines. What `start_from` starts
    is a fresh kernel, so restored memory is only tested on virtax. A machine is a file
    in the folder, so that several processes can share them."""

    kernel = "from unrun.guest import main; main()"

    def __init__(self, folder):
        self.calls = []
        self.capture_delay = 0.0
        self.settle_delay = 0.0
        self.start_delay = 0.0
        self.fail_next = set()
        # What a kernel that `start_from` starts is in the middle of. It has to print.
        self.goes_on = ""
        # Points of which the kernel dies again at once.
        self.dying = set()
        self.used = 0.0
        self.is_busy = False
        self._folder = folder
        self._folder.mkdir(exist_ok=True)
        self._processes = {}
        self._asleep = set()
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
        self._key = key
        return self._launch(name)

    def capture(self, machine, name):
        self._called("capture", machine, name)
        assert machine not in self._asleep
        if self.used >= 1:
            raise VmError("the pool is full")
        time.sleep(self.capture_delay)
        return f"p{next(self._ids)}"

    def settle(self, point):
        self._called("settle", point)
        time.sleep(self.settle_delay)
        self.calls.append(("settled", point))

    def start_from(self, point, name, quiet=False):
        self._called("start_from", point, name)
        time.sleep(self.start_delay)
        machine = self._launch(name)
        if point in self.dying:
            self._kill(machine)
        elif self.goes_on:
            client = BlockingKernelClient()
            client.load_connection_file(str(self._folder / f"{machine}.json"))
            client.start_channels()
            start(client, self.goes_on)
            while client.get_iopub_msg(timeout=20)["msg_type"] != "stream":
                pass
            # Not in the middle of its first print, which would swallow the stop.
            time.sleep(0.2)
        return machine

    def let_out(self, machine):
        self._called("let_out", machine)

    def pool_used(self):
        self._called("pool_used")
        return self.used

    def connect(self, machine):
        self._called("connect", machine)
        info = json.loads((self._folder / f"{machine}.json").read_text())
        return {name: f"tcp://127.0.0.1:{info[f'{name}_port']}" for name in PORTS}

    def busy(self, machine):
        self._called("busy", machine)
        return self.is_busy

    def hibernate(self, machine):
        self._called("hibernate", machine)
        self._signal(machine, signal.SIGSTOP)
        self._asleep.add(machine)

    def wake(self, machine):
        self._called("wake", machine)
        self._signal(machine, signal.SIGCONT)
        self._asleep.discard(machine)

    def remove(self, machine):
        self._called("remove", machine)
        self._kill(machine)
        (self._folder / f"{machine}.json").unlink(missing_ok=True)

    def remove_point(self, point):
        self._called("remove_point", point)

    def remove_kernel(self, name):
        self._called("remove_kernel", name)
        for machine in self._machines_of(name):
            self.remove(machine)

    def _machines_of(self, kernel):
        names = {m: (self._folder / f"{m}.name").read_text() for m in self.machines()}
        return [m for m, name in names.items() if name.startswith(kernel)]

    def _called(self, name, *args):
        self.calls.append((name, *args))
        if name in self.fail_next:
            self.fail_next.remove(name)
            raise VmError(f"{name} failed")

    def _launch(self, name):
        taken = self.machines()
        machine = next(m for n in self._ids if (m := f"m{n}") not in taken)
        file = str(self._folder / f"{machine}.json")
        (self._folder / f"{machine}.name").write_text(name)
        ports = {f"{channel}_port": free_port() for channel in PORTS}
        write_connection_file(file, key=self._key.encode(), **ports)
        environment = {k: v for k, v in os.environ.items() if k != "JPY_PARENT_PID"}
        process = subprocess.Popen(
            [sys.executable, "-c", self.kernel, "-f", file, *OPTIONS.split()],
            env=environment,
            start_new_session=True,  # a machine outlives the process that made it
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._processes[machine] = process
        (self._folder / f"{machine}.pid").write_text(str(process.pid))
        wait_until_listening(ports.values())
        return machine

    def _signal(self, machine, number):
        os.kill(int((self._folder / f"{machine}.pid").read_text()), number)

    def _kill(self, machine):
        with suppress(FileNotFoundError, ProcessLookupError):
            self._signal(machine, signal.SIGKILL)
            (self._folder / f"{machine}.pid").unlink()
        if process := self._processes.pop(machine, None):
            process.wait()
