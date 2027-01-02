import re
import time

import pytest
from helpers import connect_client, reply_for, run, start
from test_proxy import SLEEP, eventually, outputs

from unrun import proxy as proxy_module
from unrun.search import Found
from unrun.tries import Tries, Try
from unrun.vm import VmError

COUNT = "import time\nwhile True:\n    print('from the past'); time.sleep(0.01)"
STUBBORN = """
import time
while True:
    try:
        print('on'); time.sleep(1)
    except KeyboardInterrupt:
        pass
"""
DEAF_ONCE = """
import time
try:
    print('on'); time.sleep(300)
except KeyboardInterrupt:
    time.sleep(300)
"""
LOUD = """
import time
try:
    print('on'); time.sleep(300)
except KeyboardInterrupt:
    while True:
        print('on'); time.sleep(0.05)
"""
# It is asked to stop twice, and hears the second time when it has ended.
TALKS_AS_IT_ENDS = """
import asyncio, time
handlers = get_ipython().kernel.control_handlers
stop = handlers['interrupt_request']
async def late(*request):
    await asyncio.sleep(2.5)
    await stop(*request)
try:
    print('on'); time.sleep(300)
except KeyboardInterrupt:
    handlers['interrupt_request'] = late
    for n in range(26):
        print('on'); time.sleep(0.05)
"""
SAVES = """
import time
try:
    print('on'); time.sleep(300)
except KeyboardInterrupt:
    with open(FILE, 'w') as file:
        for n in range(10):
            time.sleep(0.3); file.write(str(n))
"""


@pytest.fixture(autouse=True)
def often(proxy):
    proxy.mid_cell_every = 0.2


def captures(fake):
    return [args[-1] for name, *args in fake.calls if name == "capture"]


def inside(tree):
    return [p for p in tree.points("main") if p.kind == "mid"]


def removed(fake):
    return [args[0] for name, *args in fake.calls if name == "remove_point"]


def went_back_to(fake):
    return [args[0] for name, *args in fake.calls if name == "start_from"]


def hold_much(client, fake, tree):
    """A cell whose points take more than an eighth of the room."""
    cell = start(client, "import time; time.sleep(3)")
    eventually(lambda: inside(tree))
    fake.used = 0.2
    return cell


def test_points_are_taken_inside_a_long_cell(client, fake):
    run(client, "import time; time.sleep(1.5)")
    assert captures(fake)[:4] == ["k-main-c0", *["k-main-c1-mid"] * 3]
    assert re.fullmatch(r"main: start, \d inside cell 1, cell 1", run(client, "%tree"))


def test_a_long_cell_draws_the_same_random_numbers(client, fake):
    seed = "import random, time; random.seed(0); "
    drawn = run(client, seed + "time.sleep(1.5); random.random()")
    assert captures(fake).count("k-main-c1-mid") > 1
    assert drawn == "0.8444218515250481"


def test_silent_code_gets_no_points_inside(client, fake):
    run(client, "import time; time.sleep(1)", silent=True)
    run(client, "a = 1")
    eventually(lambda: captures(fake) == ["k-main-c0", "k-main-c0", "k-main-c1"])


def test_unrun_goes_back_inside_the_running_cell(client, fake, tree):
    fake.goes_on = COUNT
    cell = start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 5)
    undo = start(client, "%unrun 0.5s")
    asked = time.time()
    msgs = outputs(client, undo)
    said = msgs[1]["content"]["text"]
    assert re.fullmatch(r"back to \d s earlier, inside cell 1\n", said)
    point = inside(tree)[-1]
    assert went_back_to(fake) == [point.id]
    assert 0.5 <= asked - point.at < 2
    ended = reply_for(client, cell)
    assert ended["ename"] == "Rewound" and "inside cell 1" in ended["evalue"]
    assert reply_for(client, undo)["status"] == "ok"
    assert run(client, "1 + 1") == "2"


def test_what_the_old_cell_still_says_is_not_shown(client, proxy, fake, tree):
    fake.goes_on = COUNT
    onlooker = connect_client(proxy.listen, key="k")
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    start(client, "%unrun 0.1s")
    last = start(client, "'the end'")
    said = []
    while not said or said[-1]["msg_type"] != "execute_result":
        said.append(onlooker.get_iopub_msg(timeout=10))
    onlooker.stop_channels()
    assert said[-1]["parent_header"]["msg_id"] == last
    assert "from the past" not in str(said)
    assert "KeyboardInterrupt" not in str(said)


def test_a_cell_that_does_not_stop_leaves_the_kernel_as_it_was(
    client, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "STOP_LIMIT", 1)
    fake.goes_on = STUBBORN
    cell = start(client, "a = 1; import time; time.sleep(300)")
    eventually(lambda: len(inside(tree)) >= 3)
    assert "does not stop" in run(client, "%unrun 0.1s")
    eventually(lambda: fake.machines() == ["m1"])
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert reply_for(client, cell)["ename"] == "KeyboardInterrupt"
    assert run(client, "a") == "1"


def test_a_stop_that_gets_lost_is_sent_again(client, fake, tree):
    fake.goes_on = DEAF_ONCE
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    assert "inside cell 1" in run(client, "%unrun 0.1s")


def test_a_loop_that_prints_on_is_soon_stopped_again(client, fake, tree):
    fake.goes_on = LOUD
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    asked = time.monotonic()
    assert "inside cell 1" in run(client, "%unrun 0.1s")
    assert time.monotonic() - asked < 4


def test_a_stop_that_comes_late_does_not_stop_the_next_cell(client, fake, tree):
    fake.goes_on = TALKS_AS_IT_ENDS
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    assert "inside cell 1" in run(client, "%unrun 0.1s")
    assert run(client, "import time; time.sleep(2); 'well'") == "'well'"


def test_time_stands_still_between_cells(client, fake, tree):
    run(client, "import time; time.sleep(1)")
    time.sleep(1)
    assert "inside cell 1" in run(client, "%unrun 0.3s")
    first = inside(tree)[-1]
    assert "inside cell 1" in run(client, "%unrun 0.3s")
    assert inside(tree)[-1].at <= first.at - 0.3


def test_unrun_after_going_back_inside_a_cell_takes_all_of_it_back(client, tree):
    run(client, "a = 1")
    run(client, "import time; time.sleep(1)")
    assert "inside cell 2" in run(client, "%unrun 0.3s")
    assert run(client, "%tree").endswith("inside cell 2, cell 2")
    assert run(client, "%unrun") == "back to before cell 2"


def test_looking_at_the_result_leaves_them(client, fake, tree):
    run(client, "import time; time.sleep(1)")
    middle = inside(tree)[-1]
    for _ in range(3):
        time.sleep(0.5)
        run(client, "1 + 1")
    assert "inside cell 1" in run(client, "%unrun 0.3s")
    assert went_back_to(fake)[0] in [p.id for p in (middle, *inside(tree))]


def test_only_the_last_long_cell_keeps_them(client, tree):
    for _ in range(2):
        run(client, "import time; time.sleep(0.7)")
        run(client, "1 + 1")
    assert {point.cell for point in inside(tree)} == {3}


def test_unrun_does_not_take_a_whole_cell_for_a_few_seconds(client, proxy, fake):
    """As it did when nothing was left of a cell but the point before it."""
    proxy.mid_cell_every = 100
    now, shift = time.time, []
    proxy_module.time.time = lambda: now() + sum(shift)
    try:
        cell = start(client, "import time; time.sleep(1)")
        time.sleep(0.5)
        shift.append(40)
        reply_for(client, cell)
        assert "%unrun 1 goes back to before it" in run(client, "%unrun 10s")
    finally:
        proxy_module.time.time = now
    assert went_back_to(fake) == []


def test_the_next_cell_gives_much_room_back(client, fake, tree):
    reply_for(client, hold_much(client, fake, tree))
    eventually(lambda: tree.points("main")[-1].kind == "cell")
    old = tree.points("main")[1:]
    time.sleep(0.5)
    assert "cannot go back into cell 1 any more" in run(client, "b = 2")
    assert {p.id for p in old} <= set(removed(fake))
    after = tree.points("main")[1]
    assert (after.kind, after.cell, after.at) == ("cell", 1, old[-1].at)
    assert run(client, "%tree") == "main: start, cell 1, cell 2"


def test_they_do_not_go_for_the_room_that_a_search_took(
    client, fake, tree, monkeypatch
):
    """On virtax they held 12% of it, three fixes 4% more, and the points went."""
    run(client, "import time; time.sleep(1)")
    points, start_from = inside(tree), fake.start_from

    def takes_room(*args, **more):
        fake.used = 0.2
        return start_from(*args, **more)

    monkeypatch.setattr(fake, "start_from", takes_room)
    run(client, "%unrun loss > 10", 60)
    assert points and fake.used == 0.2
    assert "any more" not in run(client, "b = 2")
    assert inside(tree) == points


def test_they_do_go_for_the_room_they_took_before_a_search(client, fake, tree):
    reply_for(client, hold_much(client, fake, tree))
    run(client, "%unrun loss > 10", 60)
    assert "cannot go back into cell 1 any more" in run(client, "b = 2")


@pytest.mark.parametrize("asked", ["%unrun loss > 10", "%%try n > 1\nn = 0"])
@pytest.mark.parametrize("theirs", [0.0, 0.2])
def test_a_search_in_a_running_cell_takes_room_of_its_own(
    client, fake, tree, monkeypatch, theirs, asked
):
    """Only what the points take themselves counts, as the next cell begins."""
    run(client, "import time\nn = 0")
    cell, start_from = start(client, "time.sleep(5)"), fake.start_from
    eventually(lambda: inside(tree))

    def takes_room(*args, **more):
        fake.used = 0.2
        return start_from(*args, **more)

    monkeypatch.setattr(fake, "start_from", takes_room)
    before = inside(tree)
    run(client, asked, 60)
    assert fake.used == 0.2
    eventually(lambda: len(inside(tree)) > len(before))
    assert inside(tree)[: len(before)] == before
    fake.used += theirs
    reply_for(client, cell)
    said = run(client, "b = 2")
    assert ("cannot go back into cell 2 any more" in said) == bool(theirs)


def test_the_room_of_the_branches_of_a_try_is_their_own(
    client, fake, tree, monkeypatch
):
    """virtax stores them after it has answered."""
    run(client, "import time; time.sleep(1)")
    before, settle = inside(tree), fake.settle
    assert before

    async def find(self, condition, stretches, now):
        return Found("m0", stretches[0], 1, 0.1, "line 1: x")

    async def go_on(self, found, fixes):
        start_from, point = fake.start_from, found.stretch.point.id
        self.tries = [Try(fixes[0], says="ended")]
        self.tries[0].machine = await self._make(start_from, point, "k-search", True)
        return self.tries

    def takes_room(point):
        time.sleep(0.5)
        fake.used = 0.2
        return settle(point)

    monkeypatch.setattr(Tries, "find", find)
    monkeypatch.setattr(Tries, "go_on", go_on)
    monkeypatch.setattr(fake, "settle", takes_room)
    run(client, "%%try loss > 10\na = 1", 60)
    eventually(lambda: fake.used)
    monkeypatch.setattr(fake, "settle", settle)
    assert "cannot go back" not in run(client, "b = 2")
    assert inside(tree) == before


def test_cells_sent_at_once_need_no_second_point(client, fake, tree):
    hold_much(client, fake, tree)
    assert "cannot go back into cell 1 any more" in run(client, "b = 2")
    assert run(client, "%tree") == "main: start, cell 1, cell 2"
    assert captures(fake).count("k-main-c1") == 1


def test_a_command_that_comes_as_the_cell_ends_still_finds_them(client, fake, tree):
    start(client, "import time; time.sleep(1)")
    eventually(lambda: len(inside(tree)) == 2)
    fake.capture_delay = 1.5
    time.sleep(0.3)
    assert "inside cell 1" in run(client, "%unrun 0.3s")


def test_silent_code_after_the_cell_leaves_them(client):
    start(client, "import time; time.sleep(1)")
    run(client, "a = 1", silent=True)
    assert "inside cell 1" in run(client, "%unrun 0.3s")


def test_a_point_is_not_removed_before_it_is_stored(client, fake, tree):
    fake.settle_delay = 0.7
    start(client, "import time; time.sleep(1.2)")
    eventually(lambda: inside(tree))
    fake.used = 0.2
    run(client, "b = 2")
    eventually(lambda: removed(fake))
    calls = [call for call in fake.calls if call[0] in ("settled", "remove_point")]
    for point in removed(fake):
        assert calls.index(("settled", point)) < calls.index(("remove_point", point))


def test_a_cell_sent_after_a_failure_runs(client, fake, tree):
    failed = start(client, "import time; time.sleep(1); 1 / 0")
    before = start(client, "a = 'not run'")
    eventually(lambda: len(inside(tree)) == 2)
    fake.capture_delay = 1.5
    assert reply_for(client, failed)["ename"] == "ZeroDivisionError"
    after = start(client, "a = 'run'")
    assert reply_for(client, before)["status"] == "aborted"
    assert reply_for(client, after)["status"] == "ok"
    assert run(client, "a") == "'run'"


def test_they_all_go_when_they_take_too_much_room(client, fake, tree):
    cell = start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    before = [p.id for p in tree.points("main")]
    fake.used = 0.3
    eventually(lambda: captures(fake).count("k-main-merge") == 8 - len(before))
    fake.used = 0.2
    assert set(before[1:]) <= set(removed(fake))
    # What is in use now is where the next count starts, so they are taken again.
    eventually(lambda: len(inside(tree)) >= 1)
    fake.used = 0.4
    eventually(lambda: len(inside(tree)) >= 2)
    first, second = inside(tree)[:2]
    assert second.at - first.at >= 0.35
    # The points that were only taken for virtax to merge are gone too.
    assert len(removed(fake)) == 7
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    reply_for(client, cell)


def test_unrun_does_not_wait_until_the_room_is_back(client, fake, tree):
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    fake.settle_delay, fake.used = 6, 0.3
    eventually(lambda: "k-main-merge" in captures(fake))
    asked = time.monotonic()
    run(client, "%unrun")
    assert time.monotonic() - asked < 4


def test_none_are_taken_while_the_server_is_half_full(client, fake, tree):
    fake.used = 0.6
    cell = start(client, SLEEP)
    eventually(lambda: fake.names().count("pool_used") >= 2)
    assert not inside(tree)
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    reply_for(client, cell)
    said = run(client, "a = 1")
    assert "inside cell 1" in said and "half" in said


def test_a_cell_that_began_with_room_enough_gets_its_points(client, fake, tree):
    fake.used = 0.49
    cell = start(client, "import time; time.sleep(1.5)")
    eventually(lambda: "pool_used" in fake.names())
    # The points after the last cells take some too, as they are stored.
    fake.used = 0.51
    eventually(lambda: len(inside(tree)) >= 2)
    assert reply_for(client, cell)["status"] == "ok"


def test_a_point_is_no_newer_than_its_time_says(client, proxy, fake, tree, monkeypatch):
    ends, capture = [], fake.capture

    def slow(*args):
        time.sleep(0.3)
        point = capture(*args)
        ends.append(proxy._now())
        return point

    monkeypatch.setattr(fake, "capture", slow)
    cell = start(client, "import time; time.sleep(1)")
    eventually(lambda: inside(tree))
    assert inside(tree)[0].at >= ends[-1]
    assert reply_for(client, cell)["status"] == "ok"


def test_they_come_again_once_there_is_room(client, fake, tree):
    fake.used = 0.6
    cell = start(client, SLEEP)
    eventually(lambda: fake.names().count("pool_used") >= 2)
    fake.used = 0.1
    eventually(lambda: inside(tree))
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    reply_for(client, cell)


def test_silent_code_does_not_hold_up_a_command(client, tree):
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    silent = client.execute("1", silent=True)
    assert "inside cell 1" in run(client, "%unrun 0.1s")
    assert reply_for(client, silent)["status"] == "ok"


def test_cells_sent_after_unrun_run_when_the_cell_fails_meanwhile(client, fake, tree):
    cell = start(client, "import time; time.sleep(1.5); 1 / 0")
    eventually(lambda: len(inside(tree)) >= 3)
    fake.start_delay = 2
    undo, after = start(client, "%unrun"), start(client, "a = 1")
    assert reply_for(client, cell)["ename"] == "ZeroDivisionError"
    assert reply_for(client, undo)["status"] == "ok"
    assert reply_for(client, after)["status"] == "ok"


def test_unrun_sent_before_the_cell_failed_runs(client, fake, tree):
    cell = start(client, "import time; time.sleep(1.5); 1 / 0")
    eventually(lambda: len(inside(tree)) >= 2)
    fake.capture_delay = 1.5
    time.sleep(0.3)
    tree_shown, undo, after = (start(client, c) for c in ("%tree", "%unrun", "a = 1"))
    assert reply_for(client, cell)["ename"] == "ZeroDivisionError"
    replies = [reply_for(client, sent)["status"] for sent in (tree_shown, undo, after)]
    assert replies == ["ok", "ok", "ok"]


def test_a_point_that_makes_room_is_taken_twice_if_need_be(client, fake, tree):
    reply_for(client, hold_much(client, fake, tree))
    eventually(lambda: tree.points("main")[-1].kind == "cell")
    fake.fail_next.add("capture")
    assert "missed" not in run(client, "a = 1")
    assert run(client, "%unrun") == "back to before cell 2"


def test_a_cell_says_that_the_point_before_it_is_missing(
    client, fake, tree, monkeypatch
):
    reply_for(client, hold_much(client, fake, tree))
    run(client, "%tree")
    capture, lost = fake.capture, []

    def fail_twice(machine, name):
        if name == "k-main-c1" and len(lost) < 2:
            lost.append(name)
            raise VmError("the pool is full")
        return capture(machine, name)

    monkeypatch.setattr(fake, "capture", fail_twice)
    assert "missed a point after cell 1" in run(client, "a = 1")
    assert run(client, "a") == "1"


def test_a_kernel_without_any_point_after_a_cell_goes_on(client, fake, tree):
    run(client, "import time; time.sleep(1)")
    run(client, "%tree")
    for point in [p for p in tree.points("main") if p.kind == "cell"]:
        tree.remove(point.id)
    assert run(client, "1 + 1") == "2"


def test_the_next_cell_does_not_wait_for_slow_storage(client, fake, tree):
    fake.settle_delay = 10
    reply_for(client, hold_much(client, fake, tree))
    asked = time.monotonic()
    assert run(client, "1 + 1") == "2"
    # STORE_LIMIT once, or twice when it was sent before the other cell was done.
    assert time.monotonic() - asked < 6


def test_a_cell_may_take_seconds_to_stop(client, fake, tree, tmp_path):
    file = tmp_path / "saved"
    fake.goes_on = SAVES.replace("FILE", repr(str(file)))
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    assert "inside cell 1" in run(client, "%unrun 0.1s")
    assert file.read_text() == "0123456789"


def test_time_stands_still_for_a_dead_kernel(client, proxy, fake, tree, monkeypatch):
    proxy.dead_after = 1.5
    cell = start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    fake.kill_kernel()
    assert "%unrun 10s" in reply_for(client, cell)["evalue"]
    now = time.time
    monkeypatch.setattr(proxy_module.time, "time", lambda: now() + 120)
    assert "KernelDied" in run(client, "a = 1")
    assert "inside cell 1" in run(client, "%unrun 0.1s")


def test_unrun_does_not_lose_much_more_than_it_was_asked_to(
    client, proxy, fake, monkeypatch
):
    monkeypatch.setattr(proxy_module, "MORE", 0.3)
    proxy.mid_cell_every = 100
    start(client, SLEEP)
    time.sleep(2)
    said = run(client, "%unrun 0.5s")
    assert "%unrun 1 " in said and "before it" in said
    assert went_back_to(fake) == []


def test_unrun_says_how_far_back_the_next_point_is(client, fake, tree, monkeypatch):
    monkeypatch.setattr(proxy_module, "MORE", 0.3)
    fake.settle_delay = 2
    start(client, SLEEP)
    eventually(lambda: len(inside(tree)) == 1)
    time.sleep(1.5)
    said = run(client, "%unrun 0.5s")
    assert re.search(r"%unrun [23]s goes there", said)
    assert went_back_to(fake) == []


def test_a_dead_kernel_gets_no_points_and_can_go_back_inside(
    client, proxy, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "ANSWER_LIMIT", 0.3)
    proxy.dead_after = 1.5
    cell = start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 2)
    fake.kill_kernel()
    died = time.time()
    reply = reply_for(client, cell)
    assert reply["ename"] == "KernelDied" and "%unrun 10s" in reply["evalue"]
    assert max(p.at for p in inside(tree)) < died + 0.1
    assert "inside cell 1" in run(client, "%unrun 0.1s")
    assert run(client, "1 + 1") == "2"


def test_a_point_from_just_before_a_kernel_died_is_passed_over(
    client, proxy, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "ANSWER_LIMIT", 0.3)
    monkeypatch.setattr(proxy_module, "KERNEL_LIMIT", 2)
    proxy.dead_after = 1.5
    cell = start(client, SLEEP)
    eventually(lambda: len(inside(tree)) >= 3)
    fake.kill_kernel()
    assert reply_for(client, cell)["ename"] == "KernelDied"
    *_, older, newest = inside(tree)
    fake.dying.add(newest.id)
    assert "inside cell 1" in run(client, "%unrun 0.1s")
    started = [args[0] for name, *args in fake.calls if name == "start_from"]
    assert started == [newest.id, older.id]
    assert run(client, "1 + 1") == "2"
    eventually(lambda: newest.id in removed(fake))


def test_a_cell_that_runs_is_not_given_up_for_an_older_point(
    client, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "KERNEL_LIMIT", 2)
    cell = start(client, "import time; time.sleep(6); print('done')")
    eventually(lambda: len(inside(tree)) >= 3)
    fake.dying |= {point.id for point in inside(tree)}
    undo = start(client, "%unrun 0s")
    assert "does not answer" in reply_for(client, undo)["evalue"]
    assert reply_for(client, cell)["status"] == "ok"


def test_a_kernel_that_died_after_a_long_cell_keeps_its_points(
    client, proxy, fake, tree, monkeypatch
):
    monkeypatch.setattr(proxy_module, "ANSWER_LIMIT", 0.3)
    proxy.dead_after = 1.0
    run(client, "import time; time.sleep(1)")
    eventually(lambda: tree.points("main")[-1].kind == "cell")
    points = tree.points("main")
    fake.kill_kernel()
    assert "KernelDied" in run(client, "a = 1")
    assert tree.points("main") == points
    assert removed(fake) == []


def test_a_failed_point_inside_a_cell_is_said_later(client, fake, tree):
    cell = start(client, "import time; time.sleep(1)")
    eventually(lambda: inside(tree))
    fake.fail_next.add("pool_used")
    assert reply_for(client, cell)["status"] == "ok"
    assert "inside cell 1: pool_used failed" in run(client, "a = 1")
