import pytest
import virtax
from jupyter_client import KernelManager

from unrun.vm import BASE, VirtaxMachines


@pytest.fixture(scope="session")
def cluster():
    return virtax.Client()


@pytest.fixture(scope="session")
def shared_machines():
    return VirtaxMachines()


@pytest.fixture
def machines(shared_machines, cluster):
    """The machines, with everything a test made removed after it, and nothing left."""
    shared_machines.base()
    before = _ids(cluster)
    yield shared_machines
    for machine in cluster.machine.list():
        if machine.id not in before:
            shared_machines.remove(machine.id)
    for point in cluster.point.list():
        if point.id not in before and point.name != BASE:
            shared_machines.remove_point(point.id)
    assert _ids(cluster) - before == set()


@pytest.fixture
def client(machines, cluster):
    """A client of the kernel that Jupyter calls unrun. Stopping it leaves nothing."""
    before = _ids(cluster)
    manager = KernelManager(kernel_name="unrun")
    manager.start_kernel()
    client = manager.client()
    client.start_channels()
    client.wait_for_ready(timeout=60)
    yield client
    client.stop_channels()
    manager.shutdown_kernel()
    assert _ids(cluster) - before == set()


def _ids(cluster):
    lists = cluster.machine.list(), cluster.point.list(), cluster.disk.list()
    return {thing.id for things in lists for thing in things}
