import pytest

from unrun import magics
from unrun.magics import Command


@pytest.mark.parametrize(
    "code, command",
    [
        ("%unrun", Command("unrun")),
        ("  %unrun\n", Command("unrun")),
        ("%unrun 3", Command("unrun", cell=3)),
        ("%unrun 30s", Command("unrun", seconds=30.0)),
        ("%unrun 0.5s", Command("unrun", seconds=0.5)),
        ("%unrun 2m", Command("unrun", seconds=120.0)),
        ("%unrun loss > 10", Command("unrun", until="loss > 10")),
        ("%unrun  np.isnan(loss)", Command("unrun", until="np.isnan(loss)")),
        ("%unrun not loss < 10", Command("unrun", until="not loss < 10")),
        ("%branch lr-low", Command("branch", branch="lr-low")),
        ("%switch main", Command("switch", branch="main")),
        ("%tree", Command("tree")),
    ],
)
def test_parse(code, command):
    assert magics.parse(code) == command


@pytest.mark.parametrize(
    "code",
    ["", "x = 1", "x = 1\n%unrun", "%unrun\nx = 1", "%timeit f()", "%unrunning"],
)
def test_leaves_other_cells_to_the_kernel(code):
    assert magics.parse(code) is None


@pytest.mark.parametrize(
    "code, message",
    [
        ("%unrun banana", "%unrun takes"),
        ("%unrun 0", "%unrun takes"),
        ("%unrun -1", "%unrun takes"),
        ("%unrun 3 4", "%unrun takes"),
        ("%unrun 30 s", "%unrun takes"),
        ("%unrun loss >", "%unrun takes"),
        ("%unrun loss = 3", "%unrun takes"),
        ("%unrun 1 > 0", "%unrun takes"),
        ("%branch", "%branch takes"),
        ("%branch two words", "%branch takes"),
        ("%branch " + 51 * "a", "%branch takes"),
        ("%switch", "%switch takes"),
        ("%tree main", "%tree takes"),
    ],
)
def test_bad_argument(code, message):
    with pytest.raises(ValueError, match=message):
        magics.parse(code)
