import queue
import time

from jupyter_client import BlockingKernelClient


def connect_client(endpoints, key):
    ports = {
        f"{name}_port": int(url.rsplit(":", 1)[1]) for name, url in endpoints.items()
    }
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


def run(client, code, timeout=60, **options):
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


def reply_for(client, msg_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reply = client.get_shell_msg(timeout=timeout)
        if reply["parent_header"].get("msg_id") == msg_id:
            return reply["content"]
    raise TimeoutError(f"no reply within {timeout} s")
