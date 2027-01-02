"""The bench that counts tries has to know how each fix goes on, and see a wrong one."""

import random

import pytest
import tries
from helpers import run
from replaying import ReplayingMachines

MACHINES = ReplayingMachines
pytestmark = pytest.mark.usefixtures("leaves_nothing")


@pytest.mark.parametrize("shape", tries.SHAPES)
@pytest.mark.parametrize("end", tries.ENDS)
def test_the_bench_and_the_tries_agree(client, monkeypatch, shape, end):
    code, state = tries.SHAPES[shape]
    faster = code.replace("sleep(0.01)", "sleep(0.003)")
    monkeypatch.setitem(tries.SHAPES, shape, (faster, state))
    run(client, tries.SET_UP)
    result = tries.try_fixes(client, shape, end, random.Random(shape + end))
    assert result["wrong"] is None, result
    assert len(result["tries"]) == 3


KNOWN = {"error": None, "became": [[7, "11.2"]], "high": False, "last": "2.5"}


def test_what_goes_on_otherwise_is_a_mistake():
    def wrong(says, loss="2.5", step=7, line=6, **known):
        row = ["try-1", "rate = 0", f"loss: {loss}", f"{says}, 2 s"]
        return tries.mistake(row, KNOWN | known, step, line)

    assert wrong("ended") is None
    assert wrong("ended", loss="2.6") == "loss: 2.6, and not 2.5"
    assert wrong("ended", high=True)
    assert wrong("ended", error="NameError: no")
    assert wrong("NameError: no", error="NameError: no") is None
    assert wrong("still loss > 10 at the end", high=True) is None
    assert wrong("still loss > 10 at the end")
    again = {"became": [[7, "11.2"], [20, "13.1"]]}
    assert wrong("ended", **again)
    assert wrong("loss > 10 again, line 6", loss="13.1", **again) is None
    assert wrong("loss > 10 again, line 6", loss="13.1", line=5, **again)
    assert wrong("loss > 10 again, line 6", loss="11.2", **again)
    assert wrong("loss > 10 again, line 6", loss="13.1", step=20, **again)
