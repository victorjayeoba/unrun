"""The bench that asks for the line in other people's programs has to know the right one,
and see a wrong one."""

import bugs
import numpy as np
import pytest
from traced import trace

LOOP = """
loss = 0
for step in range(6):
    loss = [1, 20, 1, 30.5, 40, 50][step]
"""
FUNCTION = """
def train(w, rate):
    for _ in range(3):
        w -= rate
    return w
def show(w):
    return w * 100
for rate in (1, 7, 6):
    w = show(train(np.zeros(2), rate))
"""
RETURNS = """
def measure(step):
    loss = step * 8
    return loss
for step in range(3):
    measure(step)
"""
FAILS = """
loss = 1
loss *= 20
loss / 0
"""


@pytest.mark.parametrize(
    "code, function, value, condition, right",
    [
        (LOOP, "<module>", "loss", "loss > 10", [4, "1", "30.5"]),
        (FUNCTION, "train", "w", "w.min() < -15", [4, "[-12. -12.]", "[-18. -18.]"]),
        (RETURNS, "measure", "loss", "loss > 10", [3, None, "16"]),
        (FAILS, "<module>", "loss", "loss > 10", [3, "1", "20"]),
    ],
)
def test_the_tracer_knows_the_line(code, function, value, condition, right):
    found = trace(code, function, value, condition, {"np": np})
    assert [found[name] for name in ("line", "before", "after")] == right
    assert ("error" in found) == (code is FAILS)


def test_what_never_became_true_has_no_line():
    assert trace(LOOP, "<module>", "loss", "loss > 100", {}) == {}


SAID = "back to before loss > 10, inside cell 2, 1 s earlier\nline 4: loss = a\nloss: 1, then 30.5"
RIGHT = {"line": 4, "before": "1", "after": "30.5"}


def test_another_line_or_value_is_a_mistake():
    assert bugs.mistake(SAID, "loss", RIGHT, "False") is None
    assert bugs.mistake(SAID, "self.loss", RIGHT, "") is None
    assert bugs.mistake(SAID, "loss", RIGHT | {"line": 14}, "False")
    assert bugs.mistake(SAID, "loss", RIGHT | {"before": "2"}, "False")
    assert bugs.mistake(SAID, "loss", RIGHT | {"after": "30.6"}, "False")
    assert bugs.mistake(SAID, "loss", RIGHT, "True")
    assert bugs.mistake("loss > 10 never became true", "loss", RIGHT, "False")
