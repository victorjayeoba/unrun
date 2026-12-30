import asyncio
import base64
import threading
import time

import pytest
import zmq
from helpers import connect_client, free_endpoints, reply_for, run, running, start
from jupyter_client.session import Session

from unrun import proxy as proxy_module
from unrun.proxy import Proxy

SLEEP = "import time; time.sleep(300)"


def eventually(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def outputs(client, msg_id, timeout=10):
    """The messages a request led to, up to its idle status."""
    msgs = []
    while True:
        msg = client.get_iopub_msg(timeout=timeout)
        if msg["parent_header"].get("msg_id") == msg_id:
            msgs.append(msg)
            if msg["content"].get("execution_state") == "idle":
                return msgs


def test_cells_run_through_the_proxy(client):
    assert run(client, "1 + 1") == "2"


def test_jupyters_own_client_takes_the_proxy_for_a_kernel(client):
    client.wait_for_ready(timeout=20)


def test_the_log_does_not_show_the_key(fake, caplog):
    with caplog.at_level("DEBUG", logger="unrun"):
        with proxy_module._clocked(fake.create_kernel, ("the-name", "the-key")):
            pass
    assert "the-name" in caplog.text and "the-key" not in caplog.text


def test_point_at_start_and_after_each_cell(client, fake):
    run(client, "a = 1")
    run(client, "b = 2")
    eventually(lambda: fake.names().count("capture") == 3)
    names = [args[-1] for name, *args in fake.calls if name == "capture"]
    assert names == ["k-main-c0", "k-main-c1", "k-main-c2"]


def test_silent_code_gets_no_point(client, fake):
    run(client, "a = 1")
    run(client, "a = 2", silent=True)
    run(client, "a = 3", store_history=False)
    assert run(client, "a") == "3"
    eventually(lambda: fake.names().count("capture") == 4)
    names = [args[-1] for name, *args in fake.calls if name == "capture"]
    # What it changed belongs to the state before the next cell.
    assert names == ["k-main-c0", "k-main-c1", "k-main-c1", "k-main-c2"]


@pytest.mark.parametrize(
    "work",
    [
        "threading.Thread(target=time.sleep, args=[1.5]).start()",
        "asyncio.create_task(asyncio.sleep(1.5))",
        "p = subprocess.Popen(['sleep', '1.5'])",
    ],
)
def test_the_state_before_a_cell_has_what_went_on_since_the_last(client, fake, work):
    def taken():
        return [args[-1] for name, *args in fake.calls if name == "capture"]

    run(client, "import asyncio, subprocess, threading, time")
    run(client, work)
    eventually(lambda: len(taken()) == 3)
    run(client, "a = 1")
    eventually(lambda: len(taken()) == 5)
    assert taken()[3:] == ["k-main-c2", "k-main-c3"]
    # Only the newer of the two is of use.
    assert run(client, "%tree") == "main: start, cell 1, cell 2, cell 3"
    time.sleep(1.5)
    run(client, "a = 2")
    run(client, "a = 3")
    # It ended after cell 3, so the state before cell 4 is a new one. Then all is quiet.
    eventually(lambda: len(taken()) == 8)
    assert taken()[5:] == ["k-main-c3", "k-main-c4", "k-main-c5"]


def test_a_widget_can_change_the_state_between_cells(client, fake):
    run(client, "a = 1")
    client.shell_channel.send(client.session.msg("comm_msg", {"comm_id": "x"}))
    time.sleep(0.3)
    run(client, "a = 2")
    names = [args[-1] for name, *args in fake.calls if name == "capture"]
    assert names[:3] == ["k-main-c0", "k-main-c1", "k-main-c1"]


def test_a_cell_sent_during_a_capture_waits_for_it(client, fake):
    fake.capture_delay = 1.0
    start(client, "import time; ended = time.time()")
    began = float(run(client, "time.time() - ended"))
    assert began >= 1.0


def test_cells_sent_at_once_keep_their_order(client):
    start(client, "order = [1]")
    start(client, "order.append(2)")
    start(client, "order.append(3)")
    assert run(client, "order") == "[1, 2, 3]"


def test_a_failed_cell_stops_the_cells_sent_after_it(client):
    failed = start(client, "import time; time.sleep(0.5); 1 / 0")
    after = start(client, "ran = True")
    assert reply_for(client, failed)["status"] == "error"
    assert reply_for(client, after)["status"] == "aborted"


def test_silent_code_that_fails_aborts_nothing(client):
    client.execute("import time; time.sleep(0.5); 1 / 0", silent=True)
    after = start(client, "1 + 1")
    assert reply_for(client, after)["status"] == "ok"
    assert run(client, "'ran' in globals()") == "False"


def test_a_widget_message_reaches_a_running_cell(client):
    run(
        client,
        "import asyncio; heard = asyncio.Event()\n"
        "def target(comm, msg): comm.on_msg(lambda msg: heard.set())\n"
        "get_ipython().kernel.comm_manager.register_target('t', target)",
    )
    content = {"comm_id": "c", "target_name": "t", "data": {}}
    client.shell_channel.send(client.session.msg("comm_open", content))
    cell = start(client, "await asyncio.wait_for(heard.wait(), 5)")
    start(client, "'a cell that waits'")
    time.sleep(0.5)
    client.shell_channel.send(
        client.session.msg("comm_msg", {"comm_id": "c", "data": {}})
    )
    assert reply_for(client, cell)["status"] == "ok"


def test_unrun_goes_back_before_the_last_cell(client, fake, tree):
    run(client, "a = 1")
    run(client, "a = 2")
    assert run(client, "%unrun") == "back to before cell 2"
    assert run(client, "%unrun") == "back to before cell 1"
    points = [args[0] for name, *args in fake.calls if name == "start_from"]
    captured = [p.id for p in tree.points("main")]
    assert points[1:] == captured
    assert run(client, "'a' in globals()") == "False"


def test_unrun_moves_to_the_new_machine_and_removes_the_old(client, fake, tree):
    run(client, "a = 1")
    run(client, "%unrun")
    eventually(lambda: "remove_point" in fake.names())
    old, new = [args[0] for name, *args in fake.calls if name == "connect"]
    assert fake.machines() == [new]
    assert [args for name, *args in fake.calls if name == "remove"] == [[old]]


def test_undo_waits_until_its_point_is_stored(client, fake, tree):
    fake.settle_delay = 1.0
    run(client, "a = 1")
    run(client, "a = 2")
    target = tree.before_cell("main", 2).id
    assert run(client, "%unrun") == "back to before cell 2"
    steps = [call[:2] for call in fake.calls]
    assert steps.index(("settled", target)) < steps.index(("start_from", target))


def test_the_old_machine_stays_until_its_points_are_stored(client, fake, tree):
    run(client, "a = 1")
    eventually(lambda: fake.names().count("settled") == 2)
    fake.settle_delay = 3.0
    run(client, "a = 2")
    eventually(lambda: fake.names().count("settle") == 3)
    last = tree.points("main")[-1].id
    assert run(client, "%unrun") == "back to before cell 2"
    assert ("settled", last) not in fake.calls
    eventually(lambda: "remove" in fake.names())
    assert fake.calls.index(("settled", last)) < fake.calls.index(("remove", "m1"))


def test_unrun_to_a_cell_number(client, tree):
    for n in range(1, 4):
        run(client, f"v = {n}")
    assert run(client, "%unrun 2") == "back to before cell 2"
    assert [p.cell for p in tree.points("main")] == [0, 1]


def test_unrun_with_nothing_to_go_back_to(client, fake):
    assert "nothing to undo" in run(client, "%unrun")
    assert "no point before cell 99" in run(client, "%unrun 99")
    assert "no point that is 60 s old" in run(client, "%unrun 1m")
    assert "%unrun takes" in run(client, "%unrun banana")
    assert "start_from" not in fake.names()
    assert run(client, "1 + 1") == "2"


def test_a_refused_command_is_an_error_like_any_other(client, fake):
    fake.capture_delay = 1.0
    run(client, "a = 1")
    refused = start(client, "%unrun 99")
    after = start(client, "ran = True")
    reply = reply_for(client, refused)
    assert (reply["status"], reply["evalue"]) == ("error", "no point before cell 99")
    assert reply_for(client, after)["status"] == "aborted"


def test_unrun_takes_back_a_running_cell(client, fake, tree):
    run(client, "a = 1")
    running = start(client, SLEEP)
    time.sleep(0.5)
    undo = start(client, "%unrun")
    assert reply_for(client, running)["ename"] == "Rewound"
    assert reply_for(client, undo)["status"] == "ok"
    assert run(client, "1 + 1") == "2"
    run(client, "%tree")
    # The start, cell 1, and the cell after the undo, which a fresh kernel counts as 1.
    assert [p.cell for p in tree.points("main")] == [0, 1, 1]


def test_unrun_waits_its_turn_behind_other_cells(client):
    first = start(client, "import time; time.sleep(0.5); a = 1")
    second = start(client, "b = 2")
    undo = start(client, "%unrun")
    assert reply_for(client, first)["status"] == "ok"
    assert reply_for(client, second)["status"] == "ok"
    msgs = outputs(client, undo)
    assert msgs[1]["content"]["text"] == "back to before cell 2\n"


def test_a_failed_undo_leaves_the_kernel_as_it_was(client, fake):
    run(client, "a = 1")
    for step in ("start_from", "connect"):
        fake.fail_next.add(step)
        assert f"{step} failed" in run(client, "%unrun")
        assert run(client, "a") == "1"
    eventually(lambda: "remove" in fake.names())
    first, never_used = [args[0] for name, *args in fake.calls if name == "connect"]
    assert [args for name, *args in fake.calls if name == "remove"] == [[never_used]]


def test_a_failed_capture_warns_and_does_not_block(client, fake):
    fake.fail_next.add("capture")
    assert run(client, "a = 1") == ""
    shown = run(client, "a")
    assert "after cell 1" in shown and "capture failed" in shown
    assert shown.endswith("1")
    assert run(client, "a") == "1"


def test_a_point_that_could_not_be_stored_is_forgotten(client, fake, tree):
    run(client, "a = 1")
    eventually(lambda: fake.names().count("settle") == 2)
    fake.fail_next.add("settle")
    run(client, "a = 2")
    eventually(lambda: fake.names().count("settle") == 3)
    run(client, "a = 3")
    assert "no point before cell 3" in run(client, "%unrun")


def test_a_dead_kernel_ends_the_cell_and_unrun_recovers(client, proxy, fake):
    proxy.dead_after = 1.0
    run(client, "a = 1")
    stuck = start(client, SLEEP)
    time.sleep(0.5)
    fake.kill_kernel()
    reply = reply_for(client, stuck)
    assert reply["ename"] == "KernelDied"
    assert "%unrun" in reply["evalue"]
    assert run(client, "%unrun") == "back to before cell 2"
    assert run(client, "1 + 1") == "2"


def test_a_busy_kernel_is_not_dead(client, proxy):
    proxy.dead_after = 1.0
    busy = "import time; end = time.time() + 3\nwhile time.time() < end: pass\n'done'"
    assert run(client, busy) == "'done'"


def test_interrupt_request_stops_the_cell(client):
    cell = start(client, SLEEP)
    time.sleep(0.5)
    client.control_channel.send(client.session.msg("interrupt_request"))
    assert reply_for(client, cell, timeout=10)["ename"] == "KeyboardInterrupt"


def test_a_cell_can_ask_for_input(client):
    def answer(msg):
        client.input("Victor")

    assert (
        run(client, "input('name? ')", allow_stdin=True, stdin_hook=answer)
        == "'Victor'"
    )


def test_binary_output_passes_through(client):
    cell = start(
        client,
        "from IPython.display import Image, display\n"
        "display(Image(data=bytes(range(256)) * 64, format='png'))",
    )
    shown = [m for m in outputs(client, cell) if m["msg_type"] == "display_data"]
    image = base64.b64decode(shown[0]["content"]["data"]["image/png"])
    assert image == bytes(range(256)) * 64


def test_thousands_of_messages_reach_a_slow_client(client):
    cell = start(client, "for n in range(8000): display(n)")
    assert reply_for(client, cell)["status"] == "ok"
    time.sleep(1)
    shown = [m for m in outputs(client, cell) if m["msg_type"] == "display_data"]
    numbers = [int(m["content"]["data"]["text/plain"]) for m in shown]
    assert numbers == list(range(8000))


def test_unsigned_messages_are_dropped(client, proxy, fake):
    run(client, "a = 1")
    stranger = Session(key=b"wrong")
    with zmq.Context() as context, context.socket(zmq.DEALER) as shell:
        shell.linger = 1000
        shell.connect(proxy.listen["shell"])
        shell.send_multipart([b"garbage"])
        for code in ("%unrun", "a = 2"):
            request = stranger.msg("execute_request", {"code": code})
            shell.send_multipart(stranger.serialize(request))
        with context.socket(zmq.DEALER) as control:
            control.linger = 1000
            control.connect(proxy.listen["control"])
            request = stranger.msg("shutdown_request", {"restart": False})
            control.send_multipart(stranger.serialize(request))
            time.sleep(0.5)
    assert run(client, "a") == "1"
    assert "start_from" not in fake.names()


def test_tree_shows_the_points(client):
    run(client, "a = 1")
    assert run(client, "%tree") == "main: start, cell 1"


def test_two_clients_share_the_kernel(client, proxy):
    run(client, "a = 1")
    other = connect_client(proxy.listen, key="k")
    assert run(other, "a") == "1"
    other.stop_channels()


def test_unrun_right_after_a_cell_takes_back_that_cell(client, fake):
    run(client, "a = 1")
    fake.capture_delay = 1.0
    run(client, "a = 2")
    cell = start(client, SLEEP)
    undo = start(client, "%unrun")
    assert reply_for(client, cell)["ename"] == "Rewound"
    assert outputs(client, undo)[1]["content"]["text"] == "back to before cell 3\n"


def test_a_kernel_that_died_between_cells_loses_none_of_them(client, proxy, fake):
    run(client, "a = 1")
    run(client, "a = 2")
    fake.kill_kernel()
    proxy.dead_after = 1.0
    for _ in range(2):
        assert reply_for(client, start(client, "a = 3"))["ename"] == "KernelDied"
    assert run(client, "%unrun") == "back to before cell 3"


def test_a_kernel_long_dead_is_still_noticed(client, proxy, fake):
    run(client, "a = 1")
    fake.kill_kernel()
    proxy.dead_after = 0.003
    time.sleep(6)
    assert reply_for(client, start(client, "a = 2"), 10)["ename"] == "KernelDied"


def test_output_that_is_not_utf_8_is_passed_on(client):
    run(client, "print('caf\\udce9.csv')")
    assert run(client, "1 + 1") == "2"


def test_a_request_without_code_is_the_kernels_to_refuse(client, monkeypatch):
    monkeypatch.setattr(proxy_module, "LAST_WORD", 0.5)
    client.shell_channel.send(client.session.msg("execute_request", {}))
    assert run(client, "1 + 1") == "2"


def test_a_lost_idle_message_does_not_hold_up_later_cells(client, monkeypatch):
    monkeypatch.setattr(proxy_module, "LAST_WORD", 0.5)
    quiet = "get_ipython().kernel._publish_status_and_flush = lambda *args: None"
    assert reply_for(client, start(client, quiet))["status"] == "ok"
    assert reply_for(client, start(client, "a = 1"), 10)["status"] == "ok"


def test_a_client_can_come_back_under_its_old_name(client, proxy):
    session = Session(key=b"k")
    with zmq.Context() as context:
        pages = [context.socket(zmq.DEALER) for _ in range(2)]
        for shell in pages:
            shell.linger = 0
            shell.identity = b"the same page"
            shell.connect(proxy.listen["shell"])
            session.send(shell, "kernel_info_request")
            assert shell.poll(5000), "no answer"
            shell.recv_multipart()
        context.destroy()


def test_an_undo_that_takes_too_long_is_given_up(client, fake, monkeypatch):
    monkeypatch.setattr(proxy_module, "START_LIMIT", 0.5)
    run(client, "a = 1")
    fake.start_delay = 2.0
    assert "took longer than" in run(client, "%unrun")
    assert run(client, "a") == "1"
    eventually(lambda: "remove" in fake.names())
    assert ("remove", "m1") not in fake.calls


def test_a_point_that_could_not_be_stored_is_removed(client, fake):
    eventually(lambda: "settled" in fake.names())
    fake.fail_next.add("settle")
    run(client, "a = 1")
    eventually(lambda: "remove_point" in fake.names())
    settled = [args[0] for name, *args in fake.calls if name == "settle"]
    assert ("remove_point", settled[1]) in fake.calls


def test_a_shutdown_request_is_answered(client):
    reply = client.shutdown(restart=True, reply=True, timeout=5)
    assert reply["msg_type"] == "shutdown_reply"
    assert reply["content"] == {"status": "ok", "restart": True}


def test_the_proxy_ends_after_the_calls_that_make_something(fake, tree):
    """What virtax is still making cannot be removed yet."""
    proxy = Proxy(fake, tree, b"k", free_endpoints(), kernel="k")
    left = []

    def serve():
        asyncio.new_event_loop().run_until_complete(proxy.run())
        left.extend(fake.machines())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    client = connect_client(proxy.listen, key="k")
    run(client, "a = 1")
    fake.start_delay = 1
    start(client, "%unrun")
    time.sleep(0.2)
    client.shutdown()
    thread.join(5)
    client.stop_channels()
    assert len(left) == 2


def test_the_proxy_ends_when_it_is_told_to_shut_down(client, proxy):
    start(client, SLEEP)
    client.shutdown(reply=True, timeout=5)
    time.sleep(1)
    with pytest.raises(TimeoutError):
        client.kernel_info(reply=True, timeout=1)


def test_a_machine_that_does_not_start_is_explained_under_the_cell(fake, tree):
    fake.fail_next.add("create_kernel")
    proxy = Proxy(fake, tree, b"k", free_endpoints(), kernel="k")
    with running(proxy):
        client = connect_client(proxy.listen, key="k")
        info = client.kernel_info(reply=True, timeout=5)["content"]
        assert info["language_info"]["name"] == "python"
        for code in ("a = 1", "%unrun"):
            assert run(client, code) == (
                "UnrunError: create_kernel failed. Restart the kernel to try again."
            )
        client.stop_channels()


# As in a machine that was started a moment ago, whose memory is still being read.
SEND_SLOWLY = """
import threading, time, zmq
whole = zmq.Socket.send_multipart
def send(self, parts, flags=0, **options):
    if threading.current_thread() is not threading.main_thread():
        return whole(self, parts, flags, **options)
    for part in parts[:-1]:
        self.send(part, zmq.SNDMORE | flags, **options)
        time.sleep(0.002)
    return self.send(parts[-1], flags, **options)
zmq.Socket.send_multipart = send
"""


def test_a_second_stop_while_the_kernel_replies(client, monkeypatch):
    monkeypatch.setattr(proxy_module, "LAST_WORD", 0.5)
    run(client, SEND_SLOWLY)
    for n in range(25):
        cell = start(client, "import time\nwhile True: time.sleep(0.001)")
        behind = start(client, "1 / 0")
        time.sleep(0.05)
        for pause in (0.002 + n / 1000, 0):
            client.control_channel.send(client.session.msg("interrupt_request"))
            time.sleep(pause)
        assert reply_for(client, cell)["status"] == "error"
        assert reply_for(client, behind)["status"] == "aborted"
        assert run(client, f"{n}") == f"{n}"


def test_what_is_no_message_does_not_end_the_proxy(client):
    send = "get_ipython().kernel.iopub_socket.send_multipart"
    run(client, f"{send}([b'x', b'<IDS|MSG>', b'not signed', b'no json'])")
    run(client, f"{send}([b'x'])")
    assert run(client, "1 + 1") == "2"


def test_a_silent_request_does_not_swallow_the_warning(client, fake, tree):
    run(client, "a = 1")
    eventually(lambda: len(tree.points("main")) == 2)
    fake.fail_next.add("capture")
    run(client, "a = 2")
    reply_for(client, client.execute("1", silent=True))
    assert "missed a point after cell 2" in run(client, "a = 3")


@pytest.fixture
def late_heartbeat(fake, monkeypatch):
    """One that answers each ping after the next one was sent, as after a freeze."""
    socket = zmq.Context.instance().socket(zmq.ROUTER)
    port = socket.bind_to_random_port("tcp://127.0.0.1")
    stop, connect = threading.Event(), fake.connect
    monkeypatch.setattr(
        fake,
        "connect",
        lambda machine: connect(machine) | {"hb": f"tcp://127.0.0.1:{port}"},
    )

    def answer():
        late = []
        while not stop.is_set():
            if socket.poll(20):
                late.append((time.monotonic() + 0.5, socket.recv_multipart()))
            while late and late[0][0] < time.monotonic():
                socket.send_multipart(late.pop(0)[1])
        socket.close(0)

    answering = threading.Thread(target=answer)
    answering.start()
    yield
    stop.set()
    answering.join()


def test_an_answer_to_an_older_ping_is_a_sign_of_life(fake, tree, late_heartbeat):
    proxy = Proxy(fake, tree, b"k", free_endpoints(), dead_after=1.0, kernel="k")
    with running(proxy):
        client = connect_client(proxy.listen, key="k")
        assert run(client, "import time; time.sleep(2); 'alive'") == "'alive'"
        client.stop_channels()
