"""What happens when the points after cells hold too much of the server's memory."""

import pytest
from helpers import run
from test_proxy import eventually
from test_rewind import captures, removed

from unrun import proxy as proxy_module


@pytest.fixture(autouse=True)
def no_wait_for_a_merge(monkeypatch):
    monkeypatch.setattr(proxy_module, "MERGE_LIMIT", 0.3)


def fill(client, fake, tree, cells=3):
    """Runs some cells, whose points then hold more than half of the memory."""
    fake.used = 0.1
    for n in range(cells):
        run(client, f"a = {n}")
    eventually(lambda: len(tree.points("main")) == cells + 1)
    fake.used = 0.6


def test_the_way_back_to_earlier_cells_is_given_up(client, fake, tree):
    fill(client, fake, tree)
    old = [point.id for point in tree.points("main")]
    before = len(captures(fake))
    said = run(client, "a = 3")
    assert "back to before cell 3 any more" in said and "half" in said
    assert set(old) <= set(removed(fake))
    made = captures(fake)[before:]
    # As many as virtax needs for a merge, and then the state after cell 3 again.
    assert made[:5] == ["k-main-merge"] * 4 + ["k-main-c3"]
    fake.used = 0.2
    assert run(client, "%tree") == "main: cell 3, cell 4"
    assert run(client, "%unrun") == "back to before cell 4"


def test_the_point_is_taken_again_only_after_the_merge(client, fake, tree, monkeypatch):
    """Before that it would hold all that is to be merged."""
    monkeypatch.setattr(proxy_module, "MERGE_LIMIT", 10)
    fill(client, fake, tree)
    looks = iter([0.6, 0.6, 0.65, 0.65])
    monkeypatch.setattr(fake, "pool_used", lambda: _next(fake, looks))
    run(client, "a = 3")
    calls = [name if name != "capture" else args[-1] for name, *args in fake.calls]
    assert calls.index("k-main-c3", calls.index("k-main-merge")) > calls.index("low")


def _next(fake, looks):
    used = next(looks, 0.2)
    fake.calls.append(("low" if used == 0.2 else "high",))
    return used


def test_it_is_not_given_up_for_what_others_hold(client, fake, tree):
    fake.used = 0.6
    for n in range(3):
        assert run(client, f"a = {n}") == ""
    assert run(client, "%tree") == "main: start, cell 1, cell 2, cell 3"


def test_a_branch_stays_when_the_others_points_go(client, fake, tree):
    fill(client, fake, tree)
    fake.used = 0.1
    run(client, "%branch try")
    start = tree.points("try")[0].id
    run(client, "%switch main")
    left = tree.points("try")[-1].id
    fake.used = 0.6
    run(client, "a = 3")
    assert not {start, left} & set(removed(fake))
    assert run(client, "%switch try") == "on branch try, after cell 3"


def test_a_point_that_fails_after_that_is_taken_again(client, fake, tree):
    fill(client, fake, tree, cells=8)
    fake.fail_next.add("capture")
    run(client, "a = 8")
    assert run(client, "%unrun") == "back to before cell 9"


def test_without_a_number_from_virtax_all_stays(client, fake, tree):
    fill(client, fake, tree)
    fake.fail_next.add("pool_used")
    assert run(client, "a = 3") == ""
    assert run(client, "%unrun 1") == "back to before cell 1"
