import time

import pytest
from helpers import reply_for, run, start
from test_proxy import eventually

from unrun import proxy as proxy_module
from unrun.vm import VmError


@pytest.fixture(autouse=True)
def soon(proxy, monkeypatch):
    proxy.idle_after = 0.3
    proxy.dead_after = 1.0
    monkeypatch.setattr(proxy_module, "ANSWER_LIMIT", 0.5)


def asleep(fake):
    names = [n for n in fake.names() if n in ("hibernate", "wake")]
    return bool(names) and names[-1] == "hibernate"


def test_an_idle_kernel_sleeps_until_the_next_cell(client, fake):
    run(client, "a = 1")
    eventually(lambda: asleep(fake))
    assert run(client, "a") == "1"
    assert "wake" in fake.names()
    eventually(lambda: asleep(fake))


def test_any_question_wakes_it(client, fake):
    run(client, "apple = 1")
    for ask, channel in (
        (lambda: client.complete("appl"), "shell"),
        (lambda: client.kernel_info(), "shell"),
    ):
        eventually(lambda: asleep(fake))
        assert reply_for(client, ask())["status"] == "ok"
    eventually(lambda: asleep(fake))
    client.control_channel.send(client.session.msg("kernel_info_request"))
    assert client.get_control_msg(timeout=10)["content"]["status"] == "ok"


def test_commands_wake_it(client, fake, tree):
    run(client, "a = 1")
    eventually(lambda: asleep(fake))
    assert run(client, "%branch try") == "on branch try, after cell 1"
    run(client, "a = 2")
    eventually(lambda: asleep(fake))
    assert run(client, "%switch main") == "on branch main, after cell 1"
    eventually(lambda: asleep(fake))
    assert run(client, "%unrun") == "back to before cell 1"


def test_a_running_cell_keeps_it_awake(client, fake):
    assert run(client, "import time; time.sleep(1.5); 'done'") == "'done'"
    assert "hibernate" not in fake.names()


def test_a_machine_that_works_on_its_own_stays_awake(client, fake):
    """A thread, or a process that a cell has started."""
    fake.is_busy = True
    run(client, "a = 1")
    eventually(lambda: fake.names().count("busy") >= 2)
    assert "hibernate" not in fake.names()
    fake.is_busy = False
    eventually(lambda: asleep(fake))


def test_a_widget_that_works_keeps_it_awake(client, fake):
    run(
        client,
        "import time\n"
        "def target(comm, msg): time.sleep(2.5); globals().update(done=1)\n"
        "get_ipython().kernel.comm_manager.register_target('t', target)",
    )
    content = {"comm_id": "c", "target_name": "t", "data": {}}
    client.shell_channel.send(client.session.msg("comm_open", content))
    time.sleep(2)
    assert "hibernate" not in fake.names()
    eventually(lambda: asleep(fake))
    assert run(client, "done") == "1"


def test_a_dead_kernel_is_not_put_to_sleep(client, fake):
    fake.is_busy = True
    run(client, "a = 1")
    fake.kill_kernel()
    fake.is_busy = False
    time.sleep(1.5)
    assert "hibernate" not in fake.names()


def test_a_kernel_that_cannot_sleep_goes_on(client, fake):
    fake.fail_next.add("hibernate")
    run(client, "a = 1")
    eventually(lambda: "hibernate" in fake.names())
    assert run(client, "a") == "1"


def test_a_kernel_that_does_not_wake_says_so_and_is_tried_again(client, fake):
    run(client, "a = 1")
    eventually(lambda: asleep(fake))
    fake.fail_next.add("wake")
    said = run(client, "a")
    assert "does not wake up: wake failed" in said and "retry" in said
    assert run(client, "a") == "1"


def test_a_sleeping_kernel_can_be_shut_down(client, proxy, fake):
    run(client, "a = 1")
    eventually(lambda: asleep(fake))
    client.control_channel.send(client.session.msg("shutdown_request"))
    assert client.get_control_msg(timeout=10)["msg_type"] == "shutdown_reply"
    assert "wake" not in fake.names()


def test_a_cell_sent_as_it_falls_asleep_runs(client, fake):
    """At many moments around the one at which it does."""
    for n in range(12):
        time.sleep(0.27 + n / 200)
        assert reply_for(client, start(client, f"a = {n}"))["status"] == "ok"
    assert run(client, "a") == "11"


def test_a_cell_after_a_failed_wake_by_a_completion_is_answered(
    client, proxy, fake, monkeypatch
):
    # Its timer goes off after the last cell, and would wake the machine here.
    monkeypatch.setattr(proxy_module, "LAST_WORD", 0.1)
    proxy.idle_after = 0.5
    run(client, "apple = 1")
    eventually(lambda: asleep(fake))
    fake.fail_next.add("wake")
    client.complete("appl")
    eventually(lambda: fake.names().count("wake") == 1)
    time.sleep(0.5)
    assert run(client, "apple", timeout=5) == "1"


def test_unrun_helps_when_the_machine_does_not_wake(client, proxy, fake, monkeypatch):
    run(client, "a = 1")
    proxy.idle_after = 0.3
    eventually(lambda: asleep(fake))

    def wake(machine):
        raise VmError("the machine is lost")

    monkeypatch.setattr(fake, "wake", wake)
    assert run(client, "%unrun") == "back to before cell 1"


def test_an_undo_that_fails_while_it_cannot_wake_can_be_tried_again(
    client, proxy, fake, monkeypatch
):
    run(client, "a = 1")
    eventually(lambda: asleep(fake))
    fake.fail_next |= {"wake", "start_from"}
    assert "start_from failed" in run(client, "%unrun")
    assert run(client, "a") == "1"


def test_a_machine_that_takes_too_long_to_wake_is_said(client, fake, monkeypatch):
    monkeypatch.setattr(proxy_module, "START_LIMIT", 0.5)
    run(client, "a = 1")
    eventually(lambda: asleep(fake))
    wake = fake.wake

    def slow(machine):
        monkeypatch.setattr(fake, "wake", wake)
        time.sleep(2)

    monkeypatch.setattr(fake, "wake", slow)
    assert "longer than" in run(client, "a")
    assert run(client, "a") == "1"
