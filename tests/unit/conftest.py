import pytest
from fakes import FakeMachines
from helpers import connect_client, free_endpoints, running

from unrun.proxy import Proxy
from unrun.tree import Tree


@pytest.fixture
def fake(tmp_path):
    fake = FakeMachines(tmp_path)
    yield fake
    fake.close()


@pytest.fixture
def tree(tmp_path):
    return Tree(tmp_path / "tree.json")


@pytest.fixture
def proxy(fake, tree):
    machine = fake.create_kernel("k", key="k")
    proxy = Proxy(fake, tree, b"k", free_endpoints(), machine, kernel="k")
    with running(proxy):
        yield proxy


@pytest.fixture
def client(proxy):
    client = connect_client(proxy.listen, key="k")
    yield client
    client.stop_channels()
