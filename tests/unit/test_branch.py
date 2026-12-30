import re
import time

import pytest
from helpers import reply_for, run, start
from test_proxy import eventually
from test_rewind import STUBBORN, captures, removed, went_back_to

from unrun import proxy as proxy_module

SHORT = "import time; time.sleep(0.7)"
SLEEP = "import time; time.sleep(300)"


@pytest.fixture(autouse=True)
def soon_dead(proxy):
    proxy.dead_after = 1.0


def last(tree, branch):
    return tree.points(branch)[-1].id


def test_a_branch_goes_on_with_the_same_kernel(client, fake, tree):
    run(client, "a = 1")
    assert run(client, "%branch try") == "on branch try, after cell 1"
    assert run(client, "a") == "1"
    assert went_back_to(fake) == []
    eventually(lambda: captures(fake)[-1] == "k-try-c2")
    assert run(client, "%tree") == (
        "main: start, cell 1\n* try, from cell 1 of main: cell 2"
    )


def test_switch_goes_to_where_the_branch_was_left(client, fake, tree):
    run(client, "a = 1")
    run(client, "%branch try")
    run(client, "a = 2")
    run(client, "a = 3")
    left = fake.machines()
    assert run(client, "%switch main") == "on branch main, after cell 1"
    assert went_back_to(fake) == [last(tree, "main")]
    eventually(lambda: fake.machines() and fake.machines() != left)
    eventually(lambda: len(fake.machines()) == 1)
    assert run(client, "%switch try") == "on branch try, after cell 3"
    assert went_back_to(fake)[-1] == last(tree, "try")


def test_what_silent_code_changed_is_not_left_behind(client, fake, tree):
    run(client, "a = 1")
    run(client, "%branch try")
    run(client, "a = 2", silent=True)
    before = len(captures(fake))
    run(client, "%switch main")
    assert captures(fake)[before:] == ["k-try-c1"]


def test_going_back_and_forth_leaves_the_points_of_the_cells(client, fake, tree):
    run(client, "a = 1")
    run(client, "%branch try")
    origin = last(tree, "try")
    for _ in range(3):
        run(client, "%switch main")
        run(client, "%switch try")
    assert [p.cell for p in tree.points("main")] == [0, 1, 1]
    assert [p.cell for p in tree.points("try")] == [1, 1]
    assert origin not in removed(fake)


def test_a_branch_is_left_only_once_its_point_is_stored(client, fake, tree):
    run(client, "a = 1")
    run(client, "%branch try")
    run(client, "a = 2")
    fake.settle_delay = 0.7
    run(client, "%switch main")
    steps = [call[:2] for call in fake.calls]
    stored = steps.index(("settled", last(tree, "try")))
    assert stored < steps.index(("start_from", last(tree, "main")))


@pytest.mark.parametrize("fails", ["capture", "settle", "start_from"])
def test_a_switch_that_fails_leaves_everything_as_it_was(client, fake, tree, fails):
    run(client, "a = 1")
    run(client, "%branch try")
    run(client, "a = 2")
    eventually(lambda: fake.names().count("settled") == 4)
    fake.fail_next.add(fails)
    assert "UnrunError" in run(client, "%switch main")
    assert run(client, "a") == "2"
    assert "* try" in run(client, "%tree")
    assert "remove" not in fake.names()
    assert run(client, "%switch main") == "on branch main, after cell 1"


@pytest.mark.parametrize("fails", ["capture", "settle"])
def test_a_branch_that_cannot_be_stored_is_not_made(client, fake, tree, fails):
    run(client, "a = 1")
    eventually(lambda: fake.names().count("settled") == 2)
    fake.fail_next.add(fails)
    assert "UnrunError" in run(client, "%branch try")
    assert tree.branches() == ["main"]
    assert run(client, "a") == "1"
    assert run(client, "%branch try") == "on branch try, after cell 2"


def test_names_that_do_not_fit(client, tree):
    run(client, "%branch try")
    assert "try is already a branch" in run(client, "%branch try")
    assert "no branch tri, only main and try" in run(client, "%switch tri")
    assert run(client, "%switch try") == "on branch try, at the start"


def test_branch_waits_for_the_cell_before_it(client, tree):
    """As it has to when all cells are run at once."""
    start(client, SHORT)
    branch = start(client, "%branch try")
    after = start(client, "a = 1")
    assert reply_for(client, branch)["status"] == "ok"
    assert reply_for(client, after)["status"] == "ok"
    assert [p.cell for p in tree.points("main")] == [0, 1]
    eventually(lambda: [p.cell for p in tree.points("try")] == [1, 2])


def test_branch_is_not_made_when_the_cell_before_it_fails(client, tree):
    start(client, SHORT + "; 1 / 0")
    branch = start(client, "%branch try")
    assert reply_for(client, branch)["status"] == "aborted"
    assert tree.branches() == ["main"]


def test_unrun_stops_where_the_branch_starts(client, fake, tree):
    run(client, "a = 1")
    run(client, "a = 2")
    run(client, "%branch try")
    run(client, "a = 3")
    assert run(client, "%unrun") == "back to before cell 3"
    assert "no point before cell 2 on branch try" in run(client, "%unrun")


def test_an_undo_on_main_leaves_the_branch(client, fake, tree):
    run(client, "a = 1")
    run(client, "a = 2")
    run(client, "%branch try")
    origin = last(tree, "try")
    run(client, "%switch main")
    assert run(client, "%unrun 1") == "back to before cell 1"
    run(client, "b = 1")
    assert origin not in removed(fake)
    assert run(client, "%switch try") == "on branch try, after cell 2"


def test_a_branch_after_a_long_cell_drops_the_points_inside_it(
    client, proxy, fake, tree
):
    proxy.mid_cell_every = 0.2
    cell = start(client, SHORT)
    eventually(lambda: any(p.kind == "mid" for p in tree.points("main")))
    fake.used = 0.2
    reply_for(client, cell)
    eventually(lambda: tree.points("main")[-1].kind == "cell")
    before = len(captures(fake))
    run(client, "%branch try")
    assert captures(fake)[before:] == ["k-main-merge", "k-main-c1"]
    assert [p.kind for p in tree.points("main")] == ["cell", "cell"]


def test_making_room_leaves_what_a_branch_started_from(client, proxy, fake, tree):
    run(client, "a = 1")
    run(client, "%branch try")
    origin = last(tree, "try")
    proxy.mid_cell_every = 0.2
    cell = start(client, "import time; time.sleep(300)")
    eventually(lambda: len(tree.points("try")) >= 3)
    proxy.mid_cell_every = 10
    fake.kill_kernel()
    assert reply_for(client, cell)["ename"] == "KernelDied"
    run(client, "%unrun 0.1s")
    run(client, "a = 2")
    assert origin not in removed(fake)
    assert run(client, "%switch main") == "on branch main, after cell 1"


def test_a_dead_kernel_can_be_left_but_not_branched(client, fake, tree):
    run(client, "a = 1")
    run(client, "%branch try")
    cell = start(client, "import time; time.sleep(300)")
    time.sleep(0.3)
    fake.kill_kernel()
    assert reply_for(client, cell)["ename"] == "KernelDied"
    assert "does not answer" in run(client, "%branch more")
    assert run(client, "%switch main") == "on branch main, after cell 1"
    assert run(client, "%switch try") == "on branch try, after cell 1"


def test_each_branch_has_its_own_times(client, monkeypatch):
    monkeypatch.setattr(proxy_module, "MORE", 0)
    run(client, "a = 1")
    run(client, "%branch try")
    run(client, "import time; time.sleep(1.2)")
    run(client, "%switch main")
    run(client, "a = 2")
    run(client, "%switch try")
    assert "cell 2 was running at that time" in run(client, "%unrun 0.3s")


def die_in_a_long_cell(client, proxy, fake, tree, branch, points=3):
    proxy.dead_after, proxy.mid_cell_every = 1.0, 0.2
    cell = start(client, SLEEP)
    eventually(lambda: sum(p.kind == "mid" for p in tree.points(branch)) >= points)
    proxy.mid_cell_every = 100
    fake.kill_kernel()
    assert reply_for(client, cell)["ename"] == "KernelDied"


def test_a_dead_branch_whose_last_point_dies_again_goes_back_to_a_cell(
    client, proxy, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "KERNEL_LIMIT", 2)
    run(client, "a = 1")
    run(client, "%branch try")
    run(client, "a = 2")
    die_in_a_long_cell(client, proxy, fake, tree, "try")
    fake.dying.add(tree.points("try")[-1].id)
    run(client, "%switch main")
    said = run(client, "%switch try")
    assert said == "on branch try, after cell 2, because the kernel does not answer"
    assert run(client, "1 + 1") == "2"


def test_a_left_dead_branch_keeps_its_newest_point(
    client, proxy, fake, tree, monkeypatch
):
    run(client, "a = 1")
    run(client, "%branch try")
    die_in_a_long_cell(client, proxy, fake, tree, "try")
    newest = tree.points("try")[-1]
    assert newest.kind == "mid"
    run(client, "%switch main")
    now = time.time
    monkeypatch.setattr(proxy_module.time, "time", lambda: now() + 300)
    run(client, "b = 1")
    assert newest in tree.points("try") and newest.id not in removed(fake)


def test_a_branch_whose_newest_point_does_not_stop_can_be_reached(
    client, proxy, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "STOP_LIMIT", 1)
    run(client, "%branch try")
    run(client, "a = 1")
    die_in_a_long_cell(client, proxy, fake, tree, "try", points=1)
    run(client, "%switch main")
    fake.goes_on = STUBBORN
    said = [run(client, "%switch try") for _ in range(2)]
    assert "on branch try" in said[-1], said


def test_a_switch_does_not_lose_what_a_slow_kernel_holds(
    client, fake, tree, monkeypatch
):
    """A widget's callback that holds Python for longer than the answer limit."""
    monkeypatch.setattr(proxy_module, "ANSWER_LIMIT", 0.5)
    run(
        client,
        "import re\n"
        "def target(comm, msg):\n"
        "    global done; done = 1; re.match('(a*)*b', 'a' * 27)\n"
        "get_ipython().kernel.comm_manager.register_target('t', target)",
    )
    run(client, "%branch try")
    run(client, "b = 1")
    content = {"comm_id": "c", "target_name": "t", "data": {}}
    client.shell_channel.send(client.session.msg("comm_open", content))
    time.sleep(0.3)
    before = len(captures(fake))
    said = run(client, "%switch main")
    saved = captures(fake)[before:]
    assert saved or "UnrunError" in said or "answer" in said, said


def test_cells_behind_a_switch_that_fails_do_not_run(client, fake, tree):
    """Also when something else that is no cell was sent between them."""
    run(client, "a = 'main'")
    run(client, "%branch try")
    run(client, "a = 'try'")
    fake.start_delay = 1.5
    fake.fail_next.add("connect")
    switch = start(client, "%switch main")
    eventually(lambda: went_back_to(fake))
    client.complete("a")
    after = start(client, "a = 'changed by a cell meant for main'")
    assert reply_for(client, switch)["status"] == "error"
    assert reply_for(client, after)["status"] == "aborted"


def test_the_advice_for_a_dead_kernel_keeps_the_last_cell(client, proxy, fake, tree):
    proxy.dead_after = 1.0
    run(client, "a = 1")
    run(client, "a = 2")
    eventually(lambda: len(tree.points("main")) == 3)
    fake.kill_kernel()
    advice = re.search(r"%unrun( \d+)?", run(client, "%branch try"))[0]
    run(client, advice)
    assert tree.points("main")[-1].cell == 2


def test_switch_to_where_you_are_says_when_the_kernel_is_dead(client, proxy, fake):
    proxy.dead_after = 1.0
    run(client, "a = 1")
    fake.kill_kernel()
    assert "KernelDied" in run(client, "a = 2")
    assert run(client, "%switch main") != "on branch main, after cell 1"


def test_a_switch_that_fails_for_now_does_not_give_up_the_newest_point(
    client, proxy, fake, tree
):
    run(client, "%branch try")
    die_in_a_long_cell(client, proxy, fake, tree, "try", points=1)
    newest = tree.points("try")[-1]
    run(client, "%switch main")
    fake.fail_next.add("start_from")
    assert "start_from failed" in run(client, "%switch try")
    assert "inside cell 1" in run(client, "%switch try")
    assert newest in tree.points("try")
