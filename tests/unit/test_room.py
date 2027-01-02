"""What happens when the points after cells hold too much of the server's memory."""

import time

import pytest
from helpers import reply_for, run, start
from test_proxy import eventually
from test_rewind import captures, removed

from unrun import proxy as proxy_module
from unrun.vm import VmError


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


def test_points_stay_while_there_is_no_room_for_a_new_one(
    client, fake, tree, monkeypatch
):
    """Others have filled the server, and what is given up now has no successor."""
    fill(client, fake, tree)

    def refuse(machine, name):
        raise VmError("the pool is full")

    monkeypatch.setattr(fake, "capture", refuse)
    assert run(client, "a = 3") == ""
    said = run(client, "a = 4")
    assert "missed a point after cell 4: the pool is full" in said
    assert run(client, "%unrun 3") == "back to before cell 3"


def test_the_points_of_a_long_cell_stay_too(client, proxy, fake, tree):
    run(client, "a = 1")
    proxy.mid_cell_every = 0.2
    run(client, "import time; time.sleep(1)")
    eventually(lambda: tree.points("main")[-1].kind == "cell")
    run(client, "%tree")
    before = [(point.kind, point.cell) for point in tree.points("main")]
    assert ("mid", 2) in before and before[-1] == ("cell", 2)
    fake.used = 1
    assert run(client, "a = 3") == ""
    assert [(point.kind, point.cell) for point in tree.points("main")] == before
    assert "missed a point after cell 3: the pool is full" in run(client, "a = 4")
    assert run(client, "%unrun 3") == "back to before cell 3"


@pytest.fixture
def trained(client, proxy, fake, tree):
    """Half of the room gets full by the end of a cell that has points inside."""
    fake.used = 0.1
    run(client, "a = 1")
    fake.used = 0.45
    proxy.mid_cell_every = 0.2
    run(client, "import time\nfor step in range(20): time.sleep(0.05)")
    eventually(lambda: tree.points("main")[-1].kind == "cell")
    fake.used = 0.55


def test_a_look_at_the_result_leaves_the_way_back_into_the_cell(client, trained):
    assert run(client, "step") == "19"
    assert "inside cell 2" in run(client, "%unrun 0.3s")


def test_the_cell_after_that_look_gives_it_up(client, trained):
    run(client, "step")
    assert "back to before cell 3 any more" in run(client, "a = 2")


def test_a_cell_right_after_it_has_points_inside_too(client, trained, tree):
    run(client, "for step in range(20): time.sleep(0.05)")
    assert {p.cell for p in tree.points("main") if p.kind == "mid"} >= {3}


def test_who_went_back_into_it_does_not_keep_it_longer(client, trained, fake):
    fake.used = 0.1
    assert "inside cell 2" in run(client, "%unrun 0.3s")
    fake.used = 0.55
    assert "back to before cell 2 any more" in run(client, "a = 2")


def test_a_look_does_not_leave_it_when_the_room_gets_scarce(client, trained, fake):
    fake.used = 0.65
    assert "any more" in run(client, "step")


def test_the_points_of_a_long_cell_stay_while_virtax_takes_none(
    client, proxy, fake, tree, monkeypatch
):
    proxy.mid_cell_every = 0.2
    run(client, "import time; time.sleep(1)")
    eventually(lambda: tree.points("main")[-1].kind == "cell")
    before = [(point.kind, point.cell) for point in tree.points("main")]

    def fail(machine, name):
        raise VmError("virtax does not answer")

    monkeypatch.setattr(fake, "capture", fail)
    run(client, "a = 2")
    assert [(point.kind, point.cell) for point in tree.points("main")] == before
    assert run(client, "%unrun 2") == "back to before cell 2"


def test_they_stay_too_when_the_next_cell_was_sent_already(
    client, proxy, fake, tree, monkeypatch
):
    proxy.mid_cell_every = 0.2
    long = start(client, "import time; time.sleep(1.5)")
    eventually(lambda: len(tree.points("main")) >= 3)

    def fail(machine, name):
        raise VmError("virtax does not answer")

    monkeypatch.setattr(fake, "capture", fail)
    before = [point.id for point in tree.points("main")]
    queued = start(client, "a = 2")
    assert reply_for(client, long)["status"] == "ok"
    assert reply_for(client, queued)["status"] == "ok"
    assert [point.id for point in tree.points("main")] == before


def test_they_are_given_up_in_time_on_a_server_that_was_nearly_full(client, fake, tree):
    fake.used = 0.8
    for n in range(3):
        assert run(client, f"a = {n}") == ""
    fake.used = 0.88
    assert run(client, "a = 3") == ""
    # Half of what was left, which leaves enough for the merge.
    fake.used = 0.92
    assert "back to before cell 4 any more" in run(client, "a = 4")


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


def test_a_point_that_fails_after_that_is_taken_again(client, fake, tree, monkeypatch):
    fill(client, fake, tree, cells=8)
    capture, failed = fake.capture, []

    def fail_once(machine, name):
        if name == "k-main-c8" and not failed:
            failed.append(name)
            raise VmError("virtax was away")
        return capture(machine, name)

    monkeypatch.setattr(fake, "capture", fail_once)
    run(client, "a = 8")
    assert failed
    assert run(client, "%unrun") == "back to before cell 9"


def test_without_a_number_from_virtax_all_stays(client, fake, tree):
    fill(client, fake, tree)
    fake.fail_next.add("pool_used")
    assert run(client, "a = 3") == ""
    assert run(client, "%unrun 1") == "back to before cell 1"


def test_it_is_said_when_a_command_gave_up_the_points(client, fake, tree, monkeypatch):
    monkeypatch.setattr(proxy_module, "MERGE_LIMIT", 0.3)
    fill(client, fake, tree)
    said = run(client, "%branch try")
    assert [p.cell for p in tree.points("main")] == [3]
    fake.used = 0.1
    said += run(client, "%switch main") + run(client, "a = 1") + run(client, "a = 2")
    assert "any more" in said, said


def test_the_stop_button_works_while_room_is_made(client, fake, tree, monkeypatch):
    monkeypatch.setattr(proxy_module, "MERGE_LIMIT", 4)
    fill(client, fake, tree)
    cell = start(client, "import time; time.sleep(8)")
    eventually(lambda: "k-main-merge" in captures(fake))
    time.sleep(0.5)
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert reply_for(client, cell)["status"] == "error"


def test_a_cell_does_not_wait_long_for_slow_storage_when_full(
    client, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "MERGE_LIMIT", 0.3)
    fill(client, fake, tree, cells=2)
    fake.used, fake.settle_delay = 0.1, 15
    run(client, "a = 3")
    fake.used = 0.6
    asked = time.monotonic()
    run(client, "a = 4")
    assert time.monotonic() - asked < 10


def test_a_point_that_storage_loses_after_the_others_went_is_told(
    client, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "MERGE_LIMIT", 0.3)
    fill(client, fake, tree)
    capture, settle, again = fake.capture, fake.settle, []

    def note(machine, name):
        point = capture(machine, name)
        if name == "k-main-c3":
            again.append(point)
        return point

    def lose(point):
        settle(point)
        if point in again:
            raise VmError("the pool is full")

    monkeypatch.setattr(fake, "capture", note)
    monkeypatch.setattr(fake, "settle", lose)
    said = run(client, "a = 4")
    assert "before cell 3 any more" in said
    said = run(client, "a = 5")
    undone = run(client, "%unrun 4")
    assert "back to" in undone or "cell 3" in said, (said, undone)


def test_it_is_said_on_which_branch_the_points_were(client, fake, tree):
    fill(client, fake, tree)
    fake.used = 0.1
    run(client, "%branch try")
    run(client, "a = 3")
    fake.used = 0.6
    said = run(client, "%switch main")
    assert "back to before cell 4 on branch try any more" in said


def test_a_point_missed_after_an_undone_cell_is_not_told(client, fake, tree):
    run(client, "a = 1")
    eventually(lambda: len(tree.points("main")) == 2)
    fake.fail_next.add("capture")
    run(client, "a = 2")
    assert run(client, "%unrun") == "back to before cell 2"
    assert run(client, "a = 3") == ""
