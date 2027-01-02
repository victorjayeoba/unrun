import pytest
from fakes import FakeMachines
from helpers import connect_client, free_endpoints, running
from test_proxy import eventually

from unrun.proxy import Proxy
from unrun.tree import Tree


@pytest.fixture
def fake(request, tmp_path):
    fake = getattr(request.module, "MACHINES", FakeMachines)(tmp_path)
    yield fake
    fake.close()


@pytest.fixture
def tree():
    return Tree()


@pytest.fixture
def proxy(fake, tree):
    proxy = Proxy(fake, tree, b"k", free_endpoints(), kernel="k")
    with running(proxy):
        yield proxy


@pytest.fixture
def client(proxy):
    client = connect_client(proxy.listen, key="k")
    yield client
    client.stop_channels()


@pytest.fixture
def leaves_nothing(fake, tree, proxy, client):
    """Only the notebook's machine and the points of its tree stay."""
    # A point inside a cell cannot be done again by cells alone.
    proxy.mid_cell_every = 1000
    yield

    def left():
        """Machines and points nobody needs."""
        removed = {args[0] for name, *args in fake.calls if name == "remove_point"}
        points = {p.id for branch in tree.branches() for p in tree.points(branch)}
        return fake.machines()[:-1], set(fake.did) - removed - points

    try:
        eventually(lambda: left() == ([], set()))
    except AssertionError:
        assert left() == ([], set())
