import time

import pytest
from helpers import reply_for, run, start
from jupyter_client import KernelManager


def timed_undo(client, command="%unrun"):
    began = time.perf_counter()
    said = run(client, command)
    print(f"{command}: {said}, {(time.perf_counter() - began) * 1000:.0f} ms")
    return said


def test_unrun_brings_back_what_cannot_be_pickled(client):
    run(client, "gen = (i for i in range(10)); next(gen); f = open('/tmp/a', 'w')")
    run(client, "next(gen); next(gen); f.close(); import os; os.remove('/tmp/a')")
    assert timed_undo(client) == "back to before cell 2"
    assert run(client, "next(gen)") == "1"
    assert run(client, "import os; (f.closed, os.path.exists('/tmp/a'))") == (
        "(False, True)"
    )


def test_the_next_random_number_is_the_same_again(client):
    run(client, "import random; random.seed(0); a = random.random()")
    run(client, "b = random.random()")
    timed_undo(client)
    assert run(client, "random.random()") == "0.7579544029403025"


def test_every_cell_can_be_undone_in_turn(client):
    for n in range(1, 11):
        began = time.perf_counter()
        run(client, f"v = {n}; pad = b'1' * 2**24")
        run(client, "", silent=True)
        print(f"cell {n} and its point: {(time.perf_counter() - began) * 1000:.0f} ms")
    for n in range(10, 1, -1):
        assert timed_undo(client) == f"back to before cell {n}"
        assert run(client, "print(v)", silent=False, store_history=False) == str(n - 1)


def test_unrun_to_a_cell_number(client):
    for n in range(1, 5):
        run(client, f"v = {n}")
    assert timed_undo(client, "%unrun 3") == "back to before cell 3"
    assert run(client, "v") == "2"


def test_unrun_takes_back_a_running_cell(client):
    run(client, "v = 1")
    cell = start(client, "v = 2; import time; time.sleep(300)")
    time.sleep(2)
    undo = start(client, "%unrun")
    assert reply_for(client, cell)["ename"] == "Rewound"
    assert reply_for(client, undo)["status"] == "ok"
    assert run(client, "v") == "1"


def test_unrun_after_the_kernel_died(client):
    run(client, "keep = 7")
    cell = start(client, "import os; os.kill(os.getpid(), 9)")
    assert reply_for(client, cell)["ename"] == "KernelDied"
    assert timed_undo(client) == "back to before cell 2"
    assert run(client, "keep") == "7"


def test_unrun_brings_back_threads_and_c_objects(client):
    run(
        client,
        "import sqlite3, threading, time\n"
        "db = sqlite3.connect(':memory:', check_same_thread=False)\n"
        "db.execute('create table t (x)')\n"
        "ticks = []\n"
        "def tick():\n"
        "    while True: ticks.append(1); time.sleep(0.1)\n"
        "threading.Thread(target=tick, daemon=True).start()",
    )
    run(client, "db.execute('drop table t'); ticks = None")
    timed_undo(client)
    assert run(client, "db.execute('select count(*) from t').fetchone()") == "(0,)"
    assert run(client, "n = len(ticks); time.sleep(1); len(ticks) > n") == "True"


def test_unrun_keeps_what_a_thread_did_since_the_last_cell(client):
    run(
        client,
        "import threading, time\n"
        "results = []\n"
        "def work():\n"
        "    for n in range(30): time.sleep(0.05); results.append(n)\n"
        "threading.Thread(target=work).start()",
    )
    time.sleep(3)
    run(client, "harmless = 1")
    timed_undo(client)
    assert run(client, "len(results), 'harmless' in globals()") == "(30, False)"


def test_jupyters_stop_button_stops_the_cell(client):
    cell = start(client, "import time; time.sleep(300)")
    time.sleep(1)
    client.parent.interrupt_kernel()
    assert reply_for(client, cell)["ename"] == "KeyboardInterrupt"


def test_restart_gives_a_fresh_kernel(client):
    run(client, "a = 1")
    client.parent.restart_kernel()
    client.wait_for_ready(timeout=60)
    assert run(client, "%tree") == "main: start"
    assert run(client, "'a' in globals()") == "False"


@pytest.mark.parametrize("seconds", [0.05, 0.15, 0.3])
def test_stopping_in_the_middle_of_an_undo_leaves_nothing(client, seconds):
    run(client, "a = 1")
    start(client, "%unrun")
    time.sleep(seconds)
    client.parent.shutdown_kernel()


@pytest.mark.parametrize("seconds", [0.7, 1.0, 1.5])
def test_stopping_a_kernel_that_is_still_starting_leaves_nothing(
    leaves_nothing, seconds
):
    manager = KernelManager(kernel_name="unrun")
    manager.start_kernel()
    time.sleep(seconds)
    manager.shutdown_kernel()
