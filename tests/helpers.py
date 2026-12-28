import asyncio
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
    shown = []

    def show(msg):
        content = msg["content"]
        if msg["msg_type"] == "stream":
            shown.append(content["text"])
        elif msg["msg_type"] in ("execute_result", "display_data"):
            shown.append(content["data"]["text/plain"])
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
    sockets = {name: socket.create_server(("127.0.0.1", 0)) for name in PORTS}
    ports = {name: s.getsockname()[1] for name, s in sockets.items()}
    for s in sockets.values():
        s.close()
    return {name: f"tcp://127.0.0.1:{port}" for name, port in ports.items()}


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
