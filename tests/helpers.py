import asyncio
import itertools
import os
import queue
import socket
import threading
import time
from contextlib import contextmanager

from jupyter_client import BlockingKernelClient

from unrun.vm import PORTS


def connect_client(endpoints, key):
    ports = {
        f"{name}_port": int(url.rsplit(":", 1)[1]) for name, url in endpoints.items()
    }
    wait_until_listening(ports.values())
    client = BlockingKernelClient()
    client.load_connection_info(
        {"ip": "127.0.0.1", "transport": "tcp", "key": key, **ports}
    )
    client.start_channels()
    # jupyter_client's own wait gives up when the first heartbeat takes over a second.
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        client.kernel_info()
        try:
            client.get_shell_msg(timeout=1)
            client.get_iopub_msg(timeout=1)
            return client
        except queue.Empty:
            pass
    raise TimeoutError("the kernel did not answer")


def run(client, code, timeout=30, **options):
    """What the cell showed: its output, its result and its error."""
    shown, places = [], {}

    def show(msg):
        content = msg["content"]
        if msg["msg_type"] == "stream":
            shown.append(content["text"])
        elif msg["msg_type"] == "update_display_data":
            place = places[content["transient"]["display_id"]]
            shown[place] = content["data"]["text/plain"] + "\n"
        elif msg["msg_type"] in ("execute_result", "display_data"):
            places[content.get("transient", {}).get("display_id")] = len(shown)
            shown.append(content["data"]["text/plain"] + "\n")
        elif msg["msg_type"] == "error":
            shown.append(f"{content['ename']}: {content['evalue']}")

    client.execute_interactive(code, output_hook=show, timeout=timeout, **options)
    return "".join(shown).strip()


def start(client, code):
    return client.execute(code)


def reply_for(client, msg_id, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reply = client.get_shell_msg(timeout=timeout)
        if reply["parent_header"].get("msg_id") == msg_id:
            return reply["content"]
    raise TimeoutError(f"no reply within {timeout} s")


@contextmanager
def running(proxy):
    """The proxy on a thread of its own, as it will be a process of its own."""
    failure = []
    loop = asyncio.new_event_loop()
    task = loop.create_task(proxy.run())

    def serve():
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass
        except BaseException as error:
            failure.append(error)
        finally:
            loop.run_until_complete(loop.shutdown_default_executor())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield
    loop.call_soon_threadsafe(task.cancel)
    thread.join(60)
    assert not failure, failure
    assert not thread.is_alive()


def free_endpoints():
    return {name: f"tcp://127.0.0.1:{free_port()}" for name in PORTS}


def own_ports():
    """Below the ports a system hands out by itself, and others for each process, so that
    no other test takes one before it is listened on. The first is held until the process
    ends, to tell the others."""
    for block in range(24):
        first = 20000 + (os.getpid() + block) % 24 * 500
        held = socket.socket()
        try:
            held.bind(("127.0.0.1", first))
            return held, itertools.cycle(range(first + 1, first + 500))
        except OSError:
            held.close()
    raise OSError("other tests hold all the ports")


held_port, some_ports = own_ports()


def free_port():
    for port in some_ports:
        with socket.socket() as found:
            try:
                found.bind(("127.0.0.1", port))
                return port
            except OSError:
                pass


def wait_until_listening(ports, seconds=20):
    """A socket that connects too early retries later, and input() fails until then."""
    deadline = time.monotonic() + seconds
    for port in ports:
        while True:
            try:
                socket.create_connection(("127.0.0.1", port)).close()
                break
            except OSError:
                assert time.monotonic() < deadline, f"nothing listens on {port}"
                time.sleep(0.02)
