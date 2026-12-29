import asyncio
import json
import multiprocessing
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fakes import FakeMachines
from helpers import free_port, reply_for, run, start
from jupyter_client import KernelManager
from jupyter_client.kernelspec import KernelSpecManager

from unrun import provisioner
from unrun.vm import PORTS, VmError


def jupyter(folder):
    """What Jupyter uses to run a kernel, with fake machines behind the kernel."""
    fake = FakeMachines(folder / "machines")
    provisioner._machines = lambda: fake
    os.environ["FAKE_MACHINES"] = str(folder / "machines")
    os.environ["PYTHONPATH"] = str(Path(__file__).parent.parent)
    spec = KernelSpecManager().get_kernel_spec("unrun").to_dict()
    fake_unrun = str(Path(__file__).with_name("fake_unrun.py"))
    spec["argv"] = [sys.executable, fake_unrun, "{connection_file}"]
    kernel = folder / "kernels" / "unrun"
    kernel.mkdir(parents=True)
    (kernel / "kernel.json").write_text(json.dumps(spec))
    specs = KernelSpecManager(kernel_dirs=[str(kernel.parent)])
    ports = {f"{channel}_port": free_port() for channel in PORTS}
    manager = KernelManager(
        kernel_name="unrun", kernel_spec_manager=specs, cache_ports=False, **ports
    )
    return manager, fake


def connect(manager):
    client = manager.client()
    client.start_channels()
    client.wait_for_ready(timeout=20)
    return client


@pytest.fixture
def manager_and_fake(tmp_path, monkeypatch):
    monkeypatch.setattr(provisioner, "_machines", None)
    monkeypatch.setenv("FAKE_MACHINES", "")
    monkeypatch.setenv("PYTHONPATH", "")
    manager, fake = jupyter(tmp_path)
    yield manager, fake
    if manager.has_kernel:
        manager.shutdown_kernel(now=True)
    fake.close()


def test_installing_unrun_installs_the_kernel():
    spec = KernelSpecManager().get_kernel_spec("unrun")
    assert spec.display_name == "Python 3 (unrun)"
    assert spec.argv[-3:] == ["-m", "unrun", "{connection_file}"]


def test_a_file_next_to_the_notebook_does_not_get_in_the_way(tmp_path):
    (tmp_path / "queue.py").write_text("raise SystemExit('not that queue')")
    argv = KernelSpecManager().get_kernel_spec("unrun").argv
    options = argv[1 : argv.index("-m")]
    subprocess.run(
        [sys.executable, *options, "-c", "import queue"], cwd=tmp_path, check=True
    )


def test_jupyter_starts_it_and_stops_it(manager_and_fake):
    manager, fake = manager_and_fake
    manager.start_kernel()
    client = connect(manager)
    run(client, "a = 1")
    assert run(client, "%unrun") == "back to before cell 1"
    began = time.monotonic()
    manager.shutdown_kernel()
    # Jupyter gives a kernel 2.5 s to stop by itself, then ends it.
    assert time.monotonic() - began < 2
    assert fake.machines() == []


def test_restart_gives_a_fresh_kernel_on_the_same_connection(manager_and_fake):
    manager, fake = manager_and_fake
    manager.start_kernel()
    client = connect(manager)
    run(client, "a = 1")
    manager.restart_kernel()
    client.wait_for_ready(timeout=20)
    assert run(client, "%tree") == "main: start"
    assert run(client, "'a' in globals()") == "False"
    assert len(fake.machines()) == 1


def test_two_restarts_at_once_leave_one_kernel(manager_and_fake):
    """Jupyter restarts a kernel that died, while its user presses restart."""
    manager, fake = manager_and_fake
    manager.start_kernel()
    client = connect(manager)

    async def restart_twice():
        restarts = [manager._async_restart_kernel(now=True) for _ in range(2)]
        await asyncio.gather(*restarts, return_exceptions=True)

    asyncio.run(restart_twice())
    client.wait_for_ready(timeout=10)
    assert run(client, "%tree") == "main: start"
    assert len(fake.machines()) == 1


def test_a_cleanup_ends_what_another_restart_has_started(manager_and_fake):
    manager, fake = manager_and_fake
    manager.start_kernel()
    connect(manager)
    asyncio.run(manager.provisioner.cleanup(restart=True))
    assert not manager.is_alive()
    assert fake.machines() == []


def test_jupyters_stop_button_stops_the_cell(manager_and_fake):
    manager, _ = manager_and_fake
    manager.start_kernel()
    client = connect(manager)
    cell = start(client, "import time; time.sleep(300)")
    time.sleep(0.5)
    manager.interrupt_kernel()
    assert reply_for(client, cell, timeout=10)["ename"] == "KeyboardInterrupt"


def test_jupyter_does_not_wait_for_the_machine(manager_and_fake, monkeypatch):
    manager, fake = manager_and_fake
    fake.start_delay = 2
    monkeypatch.setenv("FAKE_START_DELAY", "2")
    began = time.monotonic()
    manager.start_kernel()
    assert time.monotonic() - began < 1
    client = manager.client()
    client.start_channels()
    assert reply_for(client, start(client, "a = 1"), timeout=20)["status"] == "ok"


def test_stopping_a_kernel_that_is_still_starting(manager_and_fake, monkeypatch):
    manager, fake = manager_and_fake
    fake.start_delay = 5
    monkeypatch.setenv("FAKE_START_DELAY", "5")
    manager.start_kernel()
    time.sleep(1)
    began = time.monotonic()
    manager.shutdown_kernel()
    # Jupyter gives it 2.5 s to stop by itself.
    assert time.monotonic() - began < 2.5
    assert "remove_kernel" in fake.names()


def test_a_crash_leaves_no_machine(manager_and_fake, monkeypatch):
    """Jupyter gives up on a kernel that keeps crashing, without a cleanup."""
    monkeypatch.setenv("FAKE_CRASH", "1")
    manager, fake = manager_and_fake
    manager.start_kernel()
    deadline = time.monotonic() + 20
    while manager.is_alive():
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert fake.machines() == []


def test_without_virtax_jupyter_says_why(manager_and_fake):
    manager, fake = manager_and_fake
    fake.fail_next.add("base")
    with pytest.raises(VmError, match="base failed"):
        manager.start_kernel()


def test_a_failed_cleanup_does_not_keep_jupyter_from_stopping(manager_and_fake):
    manager, fake = manager_and_fake
    manager.start_kernel()
    fake.fail_next.add("remove_kernel")
    manager.shutdown_kernel()
    assert not manager.has_kernel


def serve_until_killed(folder):
    manager, _ = jupyter(folder)
    manager.start_kernel()
    connect(manager)
    (folder / "up").touch()
    time.sleep(60)


def test_nothing_is_left_when_jupyter_is_killed(tmp_path):
    context = multiprocessing.get_context("spawn")
    server = context.Process(target=serve_until_killed, args=(tmp_path,))
    server.start()
    fake = FakeMachines(tmp_path / "machines")
    deadline = time.monotonic() + 20
    while not (tmp_path / "up").exists():
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert fake.machines() == ["m1"]
    server.kill()
    while fake.machines():
        assert time.monotonic() < deadline + 10
        time.sleep(0.1)
