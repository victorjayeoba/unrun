import asyncio
import json
import queue
import subprocess
import threading
import time
from datetime import timedelta

import virtax
from jupyter_client import BlockingKernelClient

IMAGE = "docker.io/library/python:3.12-slim"
KEY = "unrun-spike"
PORTS = {"shell": 5001, "iopub": 5002, "stdin": 5003, "control": 5004, "hb": 5005}
CONNECTION = {
    "ip": "127.0.0.1",
    "transport": "tcp",
    "key": KEY,
    "signature_scheme": "hmac-sha256",
}

client = virtax.Client()
network = client.network.create(name="spikes")


def nets():
    return [virtax.NetDevice(name="eth0", network=network.id)]


def running(arrival):
    if not isinstance(arrival, virtax.Arrived):
        raise RuntimeError(f"machine did not start: {arrival}")
    return arrival.machine


def sh(machine, script, timeout=600):
    out = bytearray()
    command = client.inside.exec(
        machine, ["sh", "-c", script], timeout=timedelta(seconds=timeout)
    )
    with command:
        command.end()
        for event in command:
            if isinstance(event, (virtax.Output, virtax.Errors)):
                out += event.bytes
            elif isinstance(event, virtax.Exited) and event.code:
                raise RuntimeError(f"exit {event.code}: {out.decode()[-2000:]}")
    return out.decode().strip()


def boot(name, memory):
    machine = running(
        client.machine.create(
            client.image.oci(IMAGE),
            name=name,
            cpus=2,
            memory=memory,
            command=["sleep"],
            args=["infinity"],
            devices=nets(),
            wait=True,
        )
    )
    sh(machine, "pip install -q --root-user-action=ignore ipykernel numpy", 120)
    return machine


def launch_kernel(machine, options=""):
    info = CONNECTION | {f"{name}_port": port for name, port in PORTS.items()}
    client.fs.write(machine, "/run/unrun/connection.json", json.dumps(info).encode())
    script = (
        "echo $$ > /run/unrun/pid; "
        f"exec python -m ipykernel_launcher -f /run/unrun/connection.json {options}"
    )
    client.inside.exec(machine, ["sh", "-c", script], keep=True, as_="kernel").close()
    # A client that connects before the kernel listens takes it for dead.
    sh(
        machine,
        "until bash -c '</dev/tcp/127.0.0.1/5002' 2>/dev/null; do sleep 0.05; done",
        60,
    )


def interrupt(machine):
    sh(machine, "kill -INT $(cat /run/unrun/pid)")


def capture(machine, name, timeout=60):
    point = client.machine.capture(machine, name=name)
    return ready(point, timeout)


def ready(point, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        seen = client.point.get(point)
        if seen.failed:
            raise RuntimeError(f"point failed: {seen.failed}")
        if seen.ready:
            return seen
        time.sleep(0.02)
    waiting = client.machine.get(point.of).waiting
    raise TimeoutError(f"point not ready after {timeout}s: {waiting}")


def start_from(point, name):
    return running(
        client.machine.create(
            client.image.point(point), name=name, devices=nets(), wait=True
        )
    )


def remove(machine):
    client.machine.stop(machine, force=True, wait=True)
    for _ in range(100):
        try:
            client.machine.remove(machine, disks="all")
            return
        except virtax.Conflict:
            time.sleep(0.1)
        except virtax.Missing:
            return
    raise TimeoutError("the machine's disks were never let go")


class Forwards:
    """Local TCP ports that reach a machine's kernel through virtax tunnels."""

    def __init__(self, machine):
        self.machine = machine.id
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.ports = asyncio.run_coroutine_threadsafe(self.listen(), self.loop).result(
            30
        )

    async def listen(self):
        self.client = virtax.AsyncClient()
        self.servers = {}
        for name, port in PORTS.items():

            async def carry(reader, writer, port=port):
                await self.carry(reader, writer, port)

            self.servers[name] = await asyncio.start_server(carry, "127.0.0.1", 0)
        return {
            name: server.sockets[0].getsockname()[1]
            for name, server in self.servers.items()
        }

    async def carry(self, reader, writer, port):
        try:
            async with (
                await self.client.inside.tunnel(self.machine, port=port) as tunnel,
                asyncio.TaskGroup() as tasks,
            ):

                async def up():
                    while data := await reader.read(65536):
                        await tunnel.send(virtax.Chunk(bytes=data))
                    await tunnel.end()

                sending = tasks.create_task(up())
                async for chunk in tunnel:
                    writer.write(chunk.bytes)
                    await writer.drain()
                sending.cancel()
        except* (virtax.VirtaxError, ConnectionError) as errors:
            print(f"tunnel to {port}: {errors.exceptions}", flush=True)
        finally:
            writer.close()


def attach(machine, wait=True):
    forwards = Forwards(machine)
    kernel = BlockingKernelClient()
    kernel.load_connection_info(
        CONNECTION | {f"{name}_port": port for name, port in forwards.ports.items()}
    )
    kernel.start_channels()
    if wait:
        answers(kernel)
    return kernel


def answers(kernel, timeout=60):
    # jupyter_client's own wait takes a kernel for dead when its first heartbeat
    # needs more than a second.
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        kernel.kernel_info()
        try:
            kernel.get_shell_msg(timeout=1)
            kernel.get_iopub_msg(timeout=0.2)
            return
        except queue.Empty:
            pass
    raise TimeoutError(f"the kernel did not answer within {timeout}s")


def run(kernel, code, timeout=120):
    out = []

    def hook(msg):
        content = msg["content"]
        if msg["msg_type"] == "stream":
            out.append(content["text"])
        elif msg["msg_type"] == "execute_result":
            out.append(content["data"]["text/plain"])

    reply = kernel.execute_interactive(code, output_hook=hook, timeout=timeout)
    if reply["content"]["status"] != "ok":
        raise RuntimeError(reply["content"].get("evalue"))
    return "".join(out).strip()


def available_mib():
    with open("/proc/meminfo") as meminfo:
        for line in meminfo:
            if line.startswith("MemAvailable"):
                return int(line.split()[1]) // 1024


def vmm_pss_mib():
    script = (
        "for p in $(pgrep -f virtax-vmm); do "
        "awk '/^Pss:/ {print $2}' /proc/$p/smaps_rollup 2>/dev/null; done"
    )
    out = subprocess.run(["sudo", "sh", "-c", script], capture_output=True, text=True)
    return sum(map(int, out.stdout.split())) // 1024


def pool_used_mib():
    return sum(volume.used for volume in client.cluster.pool().volumes) // 1024**2
