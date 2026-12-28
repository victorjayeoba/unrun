import pytest

from unrun.tree import Point, Tree


@pytest.fixture
def tree(tmp_path):
    return Tree(tmp_path / "t.json")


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


def test_keeps_last_20_cell_points(tree):
    add_cells(tree, 30)
    assert ids(tree.to_remove(now=30.0)) == [f"p{n}" for n in range(10)]


def test_keeps_last_20_cell_points_of_each_branch(tree):
    add_cells(tree, 20)
    tree.set_branch("try", "m2", started_from="p19")
    for n in range(20, 41):
        tree.add(Point(f"t{n}", "try", "cell", n, float(n)))
    assert ids(tree.to_remove(now=50.0)) == ["t20"]


def test_never_removes_a_branch_origin(tree):
    add_cells(tree, 30)
    tree.set_branch("try", "m2", started_from="p3")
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


def test_remove_forgets_the_point(tree):
    add_cells(tree, 3)
    tree.remove("p1")
    assert ids(tree.points("main")) == ["p0", "p2"]


def test_undo_forgets_the_abandoned_future(tree):
    add_cells(tree, 5)
    tree.set_branch("try", "m2", started_from="p3")
    assert ids(tree.drop_after("main", "p1")) == ["p2", "p4"]
    tree.add(Point("q2", "main", "cell", 2, 9.0))
    assert tree.before_cell("main", 3).id == "q2"


def test_an_abandoned_origin_leaves_the_branch_that_was_undone(tree):
    add_cells(tree, 5)
    tree.set_branch("try", "m2", started_from="p3")
    tree.set_branch("again", "m3", started_from="p3")
    tree.drop_after("main", "p1")
    tree.add(Point("m", "main", "mid", 2, 9.0))
    assert ids(tree.points("main")) == ["p0", "p1", "m"]
    assert tree.to_remove(now=9.0) == []
    assert ids(tree.points("try")) == ["p3"]
    assert ids(tree.points("again")) == ["p3"]


def test_first_undo_on_a_branch_goes_back_to_where_it_started(tree):
    add_cells(tree, 4)
    tree.set_branch("try", "m2", started_from="p3")
    tree.add(Point("t4", "try", "cell", 4, 9.0))
    assert tree.before_cell("try", 4).id == "p3"
    assert ids(tree.drop_after("try", "p3")) == ["t4"]
    tree.set_branch("try", "m3")
    assert tree.before_cell("try", 4).id == "p3"
    assert tree.branches() == {"try": "m3"}


def test_render(tree):
    add_cells(tree, 3)
    tree.add(Point("m1", "main", "mid", 3, 5.0))
    tree.add(Point("m2", "main", "mid", 3, 6.0))
    tree.set_branch("main", "m1")
    tree.set_branch("try", "m2", started_from="p2")
    tree.set_branch("new", "m3", started_from="p2")
    tree.add(Point("t3", "try", "cell", 3, 9.0))
    assert tree.render() == (
        "main: start, cell 1, cell 2, 2 inside cell 3\n"
        "try, from cell 2: cell 3\n"
        "new, from cell 2"
    )


def test_survives_reload(tmp_path):
    tree = Tree(tmp_path / "t.json")
    add_cells(tree, 2)
    tree.set_branch("main", "m1")
    tree.set_branch("try", "m2", started_from="p1")
    again = Tree(tmp_path / "t.json")
    assert again.points("main") == tree.points("main")
    assert again.branches() == {"main": "m1", "try": "m2"}
    assert ids(again.points("try")) == ["p1"]


def test_a_tree_that_cannot_be_saved_still_works(tmp_path):
    tree = Tree(tmp_path / "missing" / "t.json")
    add_cells(tree, 2)
    assert ids(tree.points("main")) == ["p0", "p1"]
