import asyncio
import json
import logging
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Protocol

import virtax

log = logging.getLogger("unrun")

IMAGE = "docker.io/library/python:3.12-slim"
PACKAGES = "ipykernel numpy pandas"
BASE = "unrun-base"
CPUS = 2
MEMORY = 2 * 1024**3
LABEL = "unrun-kernel"
# What comes of an answer without the numbers that belong in it.
NONSENSE = (ArithmeticError, LookupError, ValueError)
# A machine in which nothing runs is at 0.0, and one busy thread makes it 1.0.
BUSY_LOAD = 0.1
# Every point leaves a layer in its machine's memory. virtax merges the layers of removed
# points, and so gives their room back, once there are as many as this.
LAYERS = 8
# A machine can stand still while it waits for its snapshot, and a kernel that is silent
# for 15 s counts as dead. The slowest of 1,700 snapshots that came took 1.4 s.
SNAPSHOT_LIMIT = 10
PORTS = {"shell": 5001, "iopub": 5002, "stdin": 5003, "control": 5004, "hb": 5005}

# A history on the disk would give each point a layer of the disk, and virtax keeps those
# until the machine goes: 150 small cells took 20 GiB. The tip in IPython's banner is a
# random one, so asking the kernel whether it is there would change the numbers that
# the user's own code draws next.
OPTIONS = "--HistoryManager.hist_file=:memory: --InteractiveShell.enable_tip=False"

# /run is in memory, so this too leaves the disk alone.
KERNEL = "import sys; sys.path.append('/run/unrun'); import guest; guest.main()"

# Held while making what all kernels share: JupyterLab can start two at once.
_shared = threading.Lock()

Endpoints = dict[str, str]


class VmError(Exception):
    """Something virtax could not do, in words for the user."""


class Machines(Protocol):
    def base(self) -> str: ...
    def create_kernel(self, name: str, key: str) -> str: ...
    def capture(self, machine: str, name: str) -> str: ...
    def settle(self, point: str) -> None: ...
    def start_from(self, point: str, name: str, quiet: bool = False) -> str: ...
    def let_out(self, machine: str) -> None: ...
    def connect(self, machine: str) -> Endpoints: ...
    def pool_used(self) -> float: ...
    def busy(self, machine: str) -> bool: ...
    def hibernate(self, machine: str) -> None: ...
    def wake(self, machine: str) -> None: ...
    def remove(self, machine: str) -> None: ...
    def remove_point(self, point: str) -> None: ...
    def remove_kernel(self, name: str) -> None: ...


@contextmanager
def _vm_errors():
    try:
        yield
    except (virtax.VirtaxError, OSError, *NONSENSE) as error:
        raise VmError(str(error) or type(error).__name__) from error


class VirtaxMachines:
    """Kernels in virtax machines. Reads VIRTAX_API and VIRTAX_API_KEY."""

    @_vm_errors()
    def __init__(self):
        self._client = virtax.Client()
        with _shared:
            networks = self._client.network.list(name="unrun")
            if not networks:
                networks = [self._client.network.create(name="unrun")]
        network = networks[0]
        self._nets = [virtax.NetDevice(name="eth0", network=network.id)]
        self._servers: dict[str, list[asyncio.Server]] = {}
        self._tunnels: virtax.AsyncClient | None = None
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()

    @_vm_errors()
    def base(self) -> str:
        """The point every kernel starts from. The first call on a cluster makes it."""
        with _shared:
            return self._find_base() or self._make_base()

    def _find_base(self) -> str | None:
        for point in self._client.point.list(name=BASE):
            if not point.failed:
                self.settle(point.id)
                return point.id
        return None

    def _make_base(self) -> str:
        machine = _arrived(
            self._client.machine.create(
                self._client.image.oci(IMAGE),
                name=BASE,
                cpus=CPUS,
                memory=MEMORY,
                command=["sleep"],
                args=["infinity"],
                devices=self._nets,
                wait=True,
            )
        )
        try:
            self._sh(machine, f"pip install -q --root-user-action=ignore {PACKAGES}")
            point = self._client.machine.capture(machine, name=BASE).id
            self.settle(point)
        finally:
            self.remove(machine)
        return point

    @_vm_errors()
    def create_kernel(self, name: str, key: str) -> str:
        # Points, their disks and the machines started from them inherit the label,
        # so remove_kernel finds them all, whatever stopped halfway.
        labels = {LABEL: name}
        base = self._client.point.get(self.base())
        disk = self._client.disk.copy(base.disks[0].disk, labels=labels, wait=True)
        start = self._client.image.point(base, disk=disk)
        machine = _arrived(
            self._client.machine.create(
                start, name=name, labels=labels, devices=self._nets, wait=True
            )
        )
        self._launch_kernel(machine, key)
        return machine

    @_vm_errors()
    def capture(self, machine: str, name: str) -> str:
        """Returns once the snapshot is taken, some time before the point is ready."""
        # Short of room, virtax would hold the machine still until there is some.
        if self._pool_share() >= 1:
            raise VmError(
                "the pool of virtax is full. Restarting a kernel frees what it holds"
            )
        point = self._client.machine.capture(machine, name=name)
        # The call answers before the worker takes the snapshot. The point's disk is
        # ready once it has, and only then may the machine go on to other work.
        disk = point.disks[0].disk
        try:
            _wait(
                lambda: _ready(self._client.disk.get(disk)),
                SNAPSHOT_LIMIT,
                "the snapshot",
            )
        except (VmError, virtax.VirtaxError) as error:
            waiting = None
            with suppress(virtax.VirtaxError):
                waiting = self._client.machine.get(machine).waiting
            # The machine stands still until it is gone.
            self._client.point.remove(point)
            if waiting and isinstance(error, VmError):
                raise VmError(f"{error}: {waiting}") from None
            raise
        return point.id

    @_vm_errors()
    def settle(self, point: str) -> None:
        """Waits until the point no longer needs the machine it was taken of."""
        _wait(lambda: _ready(self._client.point.get(point)), 300, "storing the point")

    @_vm_errors()
    def start_from(self, point: str, name: str, quiet: bool = False) -> str:
        """A quiet one reaches nothing outside until it is let out."""
        start = self._client.image.point(point)
        nets = [replace(net, egress=not quiet) for net in self._nets]
        return _arrived(
            self._client.machine.create(start, name=name, devices=nets, wait=True)
        )

    @_vm_errors()
    def let_out(self, machine: str) -> None:
        for net in self._nets:
            self._client.machine.egress(machine, net.name, True)

    @_vm_errors()
    def connect(self, machine: str) -> Endpoints:
        """Local ports that reach the kernel, for as long as the machine is there."""
        listening = asyncio.run_coroutine_threadsafe(self._listen(machine), self._loop)
        return listening.result(30)

    @_vm_errors()
    def pool_used(self) -> float:
        """How much points hold at most, as a share of the memory. Above half of the pool
        it can be that, on the way to 1 when the pool is full.

        The pool counts a small point as 64 MiB or more, so many of those hold far less
        memory than it says, and never more than is in use for everything together."""
        totals = self._client.cluster.totals()
        held = min(totals.pool_used, totals.memory_used)
        # All of it can be on one worker.
        in_memory = held * totals.workers / totals.memory
        return min(1, max(in_memory, 2 * self._pool_share() - 1))

    def _pool_share(self) -> float:
        """1 when a snapshot of all of a machine's memory may not fit any more, into what
        virtax does not keep for itself."""
        pool = self._client.cluster.pool()
        used = sum(volume.used for volume in pool.volumes)
        size = sum(volume.size for volume in pool.volumes)
        return used / max(1, size - pool.reserve - MEMORY)

    @_vm_errors()
    def busy(self, machine: str) -> bool:
        """Whether something in it has been computing during the last minute."""
        load = self._sh(machine, "cat /proc/loadavg", timeout=10)
        return float(load.split()[0]) > BUSY_LOAD

    @_vm_errors()
    def hibernate(self, machine: str) -> None:
        _arrived(self._client.machine.hibernate(machine, wait=True))

    @_vm_errors()
    def wake(self, machine: str) -> None:
        # One that did not fall asleep refuses to be woken.
        if self._client.machine.get(machine).wanted == "hibernated":
            _arrived(self._client.machine.wake(machine, wait=True))

    @_vm_errors()
    def remove(self, machine: str) -> None:
        self._remove(machine)

    def _remove(self, machine: str) -> None:
        for server in self._servers.pop(machine, []):
            self._loop.call_soon_threadsafe(server.close)
        self._client.machine.stop(machine, force=True, wait=True)
        for disk in _once_let_go(self._client.machine.remove, machine).left:
            _once_let_go(self._client.disk.remove, disk)

    @_vm_errors()
    def remove_point(self, point: str) -> None:
        self._client.point.remove(point)

    @_vm_errors()
    def remove_kernel(self, name: str) -> None:
        """Removes all there is of a kernel: its machines, points and disks."""
        kinds = (
            (self._client.machine, self._remove),
            (self._client.point, self._client.point.remove),
            (self._client.disk, partial(_once_let_go, self._client.disk.remove)),
        )
        # Again until nothing is left: the last call of a proxy that was stopped may
        # only now have its effect.
        found, failures = True, []
        while found and not failures:
            found = False
            for things, remove in kinds:
                for thing in things.list(labels={LABEL: name}):
                    found = True
                    try:
                        remove(thing.id)
                    except virtax.Missing:
                        pass
                    except virtax.VirtaxError as error:
                        failures.append(error)
        if failures:
            raise failures[0]

    def _launch_kernel(self, machine: str, key: str) -> None:
        connection = {
            "ip": "127.0.0.1",
            "transport": "tcp",
            "key": key,
            "signature_scheme": "hmac-sha256",
            **{f"{channel}_port": port for channel, port in PORTS.items()},
        }
        self._client.fs.write(
            machine, "/run/unrun/connection.json", json.dumps(connection).encode()
        )
        guest = Path(__file__).with_name("guest.py").read_bytes()
        self._client.fs.write(machine, "/run/unrun/guest.py", guest)
        options = f"-f /run/unrun/connection.json {OPTIONS}".split()
        self._client.inside.exec(
            machine, ["python", "-c", KERNEL, *options], keep=True, as_="kernel"
        ).close()
        listening = f"bash -c '</dev/tcp/127.0.0.1/{PORTS['iopub']}' 2>/dev/null"
        self._sh(machine, f"until {listening}; do sleep 0.05; done", timeout=60)

    def _sh(self, machine: str, script: str, timeout: float = 300) -> str:
        out = bytearray()
        command = self._client.inside.exec(
            machine, ["sh", "-c", script], timeout=timedelta(seconds=timeout)
        )
        with command:
            command.end()
            for event in command:
                if isinstance(event, (virtax.Output, virtax.Errors)):
                    out += event.bytes
                elif isinstance(event, virtax.Signalled):
                    raise VmError(f"{script[:40]!r} was killed by {event.signal}")
                elif isinstance(event, virtax.Exited) and event.code:
                    raise VmError(out.decode()[-500:].strip() or f"exit {event.code}")
        return out.decode()

    async def _listen(self, machine: str) -> Endpoints:
        self._tunnels = self._tunnels or virtax.AsyncClient()
        for server in self._servers.pop(machine, []):
            server.close()
        endpoints = {}
        for channel, port in PORTS.items():

            async def carry(reader, writer, port=port):
                await self._carry(machine, port, reader, writer)

            server = await asyncio.start_server(carry, "127.0.0.1", 0)
            self._servers.setdefault(machine, []).append(server)
            endpoints[channel] = f"tcp://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        return endpoints

    async def _carry(self, machine, port, reader, writer) -> None:
        try:
            async with (
                await self._tunnels.inside.tunnel(machine, port=port) as tunnel,
                asyncio.TaskGroup() as tasks,
            ):

                async def send():
                    while data := await reader.read(65536):
                        await tunnel.send(virtax.Chunk(bytes=data))
                    await tunnel.end()

                sending = tasks.create_task(send())
                async for chunk in tunnel:
                    writer.write(chunk.bytes)
                    await writer.drain()
                sending.cancel()
        except* (virtax.VirtaxError, ConnectionError) as errors:
            log.info("tunnel to port %s of %s: %s", port, machine, errors.exceptions)
        finally:
            writer.close()


def _arrived(arrival) -> str:
    if not isinstance(arrival, virtax.Arrived):
        raise VmError(f"the machine did not get there: {arrival}")
    return arrival.machine.id


def _ready(thing) -> bool:
    if thing.failed:
        raise VmError(thing.failed)
    return thing.ready


def _wait(done, seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            if done():
                return
        except virtax.Unavailable as error:
            # A connection can break, and what is waited for goes on without it.
            log.info("asking again about %s: %s", what, error)
        if time.monotonic() > deadline:
            raise VmError(f"{what} took longer than {seconds} s")
        time.sleep(0.02)


def _once_let_go(remove, thing, seconds: float = 10):
    """A machine's disks stay in use for a moment after it stops."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return remove(thing)
        except virtax.Conflict:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)
