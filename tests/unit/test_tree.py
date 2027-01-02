import pytest

from unrun.tree import Point, Tree


@pytest.fixture
def tree():
    return Tree()


def add_cells(tree, count, branch="main"):
    for n in range(count):
        tree.add(Point(f"p{n}", branch, "cell", n, float(n)))


def ids(points):
    return [p.id for p in points]


def test_before_cell(tree):
    add_cells(tree, 4)
    assert tree.before_cell("main", 3).id == "p2"
    assert tree.before_cell("main", 1).id == "p0"
    assert tree.before_cell("main", 9) is None


def test_before_cell_skips_points_inside_a_cell(tree):
    add_cells(tree, 3)
    tree.add(Point("m2", "main", "mid", 2, 5.0))
    assert tree.before_cell("main", 3).id == "p2"


def test_older_than_picks_newest_old_enough(tree):
    for i, at in enumerate([0.0, 10.0, 20.0, 30.0]):
        tree.add(Point(f"m{i}", "main", "mid", 5, at))
    assert tree.older_than("main", 15.0, now=40.0).id == "m2"
    assert tree.older_than("main", 100.0, now=40.0) is None


def test_the_last_20_cells_can_be_undone(tree):
    add_cells(tree, 31)
    gone = ids(tree.to_remove(now=30.0))
    assert tree.before_cell("main", 11).id not in gone
    assert tree.before_cell("main", 10).id in gone


def test_the_last_20_cells_of_each_branch_can_be_undone(tree):
    add_cells(tree, 20)
    tree.add_branch("try", started_from="p19")
    for n in range(20, 42):
        tree.add(Point(f"t{n}", "try", "cell", n, float(n)))
    assert ids(tree.to_remove(now=50.0)) == ["t20"]


def test_never_removes_a_branch_origin(tree):
    add_cells(tree, 30)
    tree.add_branch("try", started_from="p3")
    assert "p3" not in ids(tree.to_remove(now=30.0))


def test_mid_points_thin_by_age(tree):
    for i in range(10, 1800, 10):
        tree.add(Point(f"m{i}", "main", "mid", 7, float(i)))
    gone = tree.to_remove(now=1800.0)
    kept = [p for p in tree.points("main") if p not in gone]
    assert sum(1 for p in kept if p.at >= 1740) == 6
    assert sum(1 for p in kept if 1140 < p.at < 1740) == 10
    assert sum(1 for p in kept if p.at <= 1140) == 2


def test_mid_points_of_older_cells_go(tree):
    tree.add(Point("m1", "main", "mid", 4, 1.0))
    tree.add(Point("c4", "main", "cell", 4, 2.0))
    tree.add(Point("m2", "main", "mid", 5, 3.0))
    assert ids(tree.to_remove(now=4.0)) == ["m1"]


def test_mid_points_stay_for_as_long_as_the_cell_can_be_undone(tree):
    tree.add(Point("before", "main", "cell", 0, 0.0))
    tree.add(Point("m1", "main", "mid", 1, 1.0))
    for cell in range(1, 21):
        tree.add(Point(f"p{cell}", "main", "cell", cell, 1.0 + cell))
        assert "m1" not in ids(tree.to_remove(now=1.0 + cell))
    tree.add(Point("p21", "main", "cell", 21, 22.0))
    assert "m1" in ids(tree.to_remove(now=22.0))


def test_drop_mids_leaves_the_others_and_what_a_branch_started_from(tree):
    add_cells(tree, 2)
    for i in (1, 2, 3):
        tree.add(Point(f"m{i}", "main", "mid", 2, 2.0 + i))
    tree.add(Point("c2", "main", "cell", 2, 9.0))
    tree.add_branch("try", started_from="m2")
    assert ids(tree.drop("main", "mid")) == ["m1", "m3"]
    assert ids(tree.points("main")) == ["p0", "p1", "m2", "c2"]


def test_drop_all_leaves_what_a_branch_started_from(tree):
    add_cells(tree, 3)
    tree.add(Point("m1", "main", "mid", 3, 5.0))
    tree.add_branch("try", started_from="p1")
    assert ids(tree.drop("main")) == ["p0", "p2", "m1"]
    assert ids(tree.points("main")) == ["p1"]


def test_remove_forgets_the_point(tree):
    add_cells(tree, 3)
    tree.remove("p1")
    assert ids(tree.points("main")) == ["p0", "p2"]


def test_undo_forgets_the_abandoned_future(tree):
    add_cells(tree, 5)
    tree.add_branch("try", started_from="p3")
    assert ids(tree.drop_after("main", "p1")) == ["p2", "p4"]
    tree.add(Point("q2", "main", "cell", 2, 9.0))
    assert tree.before_cell("main", 3).id == "q2"


def test_an_abandoned_origin_leaves_the_branch_that_was_undone(tree):
    add_cells(tree, 5)
    tree.add_branch("try", started_from="p3")
    tree.add_branch("again", started_from="p3")
    tree.drop_after("main", "p1")
    tree.add(Point("m", "main", "mid", 2, 9.0))
    assert ids(tree.points("main")) == ["p0", "p1", "m"]
    assert tree.to_remove(now=9.0) == []
    assert ids(tree.points("try")) == ["p3"]
    assert ids(tree.points("again")) == ["p3"]


def test_first_undo_on_a_branch_goes_back_to_where_it_started(tree):
    add_cells(tree, 4)
    tree.add_branch("try", started_from="p3")
    tree.add(Point("t4", "try", "cell", 4, 9.0))
    assert tree.before_cell("try", 4).id == "p3"
    assert ids(tree.drop_after("try", "p3")) == ["t4"]
    assert tree.before_cell("try", 4).id == "p3"


def test_render(tree):
    tree.add_branch("main")
    add_cells(tree, 3)
    tree.add(Point("again", "main", "cell", 2, 4.0))
    tree.add(Point("m1", "main", "mid", 3, 5.0))
    tree.add(Point("m2", "main", "mid", 3, 6.0))
    assert tree.render("main") == "main: start, cell 1, cell 2, 2 inside cell 3"
    tree.add_branch("try", started_from="p2")
    tree.add_branch("new", started_from="p2")
    tree.add(Point("t3", "try", "cell", 3, 9.0))
    assert tree.render("try") == (
        "  main: start, cell 1, cell 2, 2 inside cell 3\n"
        "* try, from cell 2 of main: cell 3\n"
        "  new, from cell 2 of main"
    )


def test_render_a_branch_whose_start_was_undone(tree):
    tree.add_branch("main")
    add_cells(tree, 3)
    tree.add_branch("try", started_from="p2")
    tree.drop_after("main", "p1")
    assert tree.render("main") == "* main: start, cell 1\n  try, from cell 2"


def test_thinning_keeps_the_newest_point_of_a_left_branch():
    tree = Tree()
    tree.add_branch("main")
    tree.add(Point("p", "main", "cell", 1, 0))
    tree.add_branch("try", started_from="p")
    for n in range(1, 6):
        tree.add(Point(f"m{n}", "try", "mid", 2, n * 10))
    assert "m5" not in [p.id for p in tree.to_remove(now=300)]
