"""The bench that counts searches has to know the right line itself."""

import random

import pytest
import searches
from helpers import run
from replaying import ReplayingMachines

MACHINES = ReplayingMachines
pytestmark = pytest.mark.usefixtures("leaves_nothing")


@pytest.mark.parametrize("shape", searches.SHAPES)
@pytest.mark.parametrize("end", searches.ENDS)
def test_the_bench_and_the_search_agree(client, monkeypatch, shape, end):
    monkeypatch.setattr(
        searches, "make_plan", lambda _: [20] * 9 + [0] * 30 + [20] * 12 + [0] * 5
    )
    run(client, searches.SET_UP)
    result = searches.search(client, shape, end, 7, random.Random(1))
    assert result["wrong"] is None, result
    assert result["right one"] == (50 if shape == "a list" else 39)


def test_another_step_or_line_is_a_mistake():
    line = "line 3: a = 1"
    assert searches.mistake(line, [1, 2], [1, 2], line) is None
    assert searches.mistake(line, [1], [1, 2], line) == "1 steps and not 2"
    assert searches.mistake(line, [1, 3], [1, 2], line)
    assert searches.mistake("line 4: a = 1", [1, 2], [1, 2], line) == "another line"
