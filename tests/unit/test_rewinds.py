"""The check that counts rewinds has to see everything that could be wrong."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import work
from rewinds import mistake

NOW = time.time()


def state(tmp_path, steps=20, seed=7):
    made = work.Work(seed, tmp_path / "work.bin")
    for _ in range(steps):
        made.step()
    # As if each took a second, and the last was 5 seconds ago.
    made.at = [NOW - 5 - n for n in reversed(range(steps))]
    return made


def judged(made, rounds=(7,), asked=NOW, age=1):
    said = json.dumps({"at": made.at, "parts": made.parts(), "rounds": [*rounds]})
    return mistake(json.loads(said), 7, [7], asked, asked - age)


def test_what_the_steps_made_is_right(tmp_path):
    assert judged(state(tmp_path)) is None


def spoil_memory(made):
    made.memory[123_456] ^= 1


def spoil_objects(made):
    made.objects[3][4] += "0"


def spoil_file(made):
    work.os.pwrite(made.file, b"x", 100)


def spoil_database(made):
    made.rows.execute("update steps set name = '' where n = 9")


def spoil_chain(made):
    made.chain = made.chain[::-1]


@pytest.mark.parametrize(
    "spoil", [spoil_memory, spoil_objects, spoil_file, spoil_database, spoil_chain]
)
def test_one_spoiled_value_is_found(tmp_path, spoil):
    made = state(tmp_path)
    spoil(made)
    part = spoil.__name__.removeprefix("spoil_")
    assert judged(made) == f"{part} is not what 20 steps make"


@pytest.mark.parametrize("done", range(6))
def test_only_the_last_step_may_be_half_done_and_in_its_order(tmp_path, done):
    behind, made = state(tmp_path, steps=19).parts(), state(tmp_path)
    after, names = made.parts(), [*behind]

    def judged_with(first, others):
        parts = {n: (first if i < done else others)[n] for i, n in enumerate(names)}
        said = {"at": made.at, "parts": parts, "rounds": [7]}
        return mistake(said, 7, [7], NOW, NOW - 1)

    assert judged_with(after, behind) is None
    if 0 < done < 5:
        assert "is not what 20 steps make" in judged_with(behind, after)


def test_two_steps_behind_is_wrong(tmp_path):
    said = {"at": state(tmp_path).at, "parts": state(tmp_path, 18).parts()}
    assert mistake(said | {"rounds": [7]}, 7, [7], NOW, NOW - 1)


def test_a_cell_that_was_not_rewound_is_wrong(tmp_path):
    assert judged(state(tmp_path), age=8) == "it is 3.00 s newer than asked for"


def test_steps_after_the_rewind_do_not_make_it_newer(tmp_path):
    made = state(tmp_path)
    made.step()
    assert made.at[-1] >= NOW
    assert judged(made) is None


def test_a_cell_that_began_after_the_rewind_is_wrong(tmp_path):
    made = state(tmp_path)
    assert judged(made, asked=made.at[0] - 1) == "the cell had not begun"


def test_what_earlier_cells_left_has_to_be_there(tmp_path):
    assert judged(state(tmp_path), rounds=()) == "the cells before it left []"


STOPPED = """
import json, signal, sys
sys.path.insert(0, sys.argv[1])
from work import Work
made = Work(7, sys.argv[2])
# As ipykernel does. A shell's background job would ignore it.
signal.signal(signal.SIGINT, signal.default_int_handler)
try:
    print("on", flush=True)
    while True:
        made.step()
except KeyboardInterrupt:
    print(json.dumps({"at": made.at, "parts": made.parts(), "rounds": [7]}))
"""


def test_a_real_stop_leaves_what_is_accepted(tmp_path):
    for n in range(20):
        arguments = [Path(work.__file__).parent, tmp_path / "work.bin"]
        cell = subprocess.Popen(
            [sys.executable, "-c", STOPPED, *arguments], stdout=subprocess.PIPE
        )
        cell.stdout.readline()
        time.sleep(0.02 + n * 0.0007)
        cell.send_signal(signal.SIGINT)
        said = json.loads(cell.communicate()[0])
        assert mistake(said, 7, [7], time.time(), time.time()) is None


def test_the_time_that_a_snapshot_slept_is_no_work(tmp_path, monkeypatch):
    """Or a cell would be at its end as soon as it is gone back into."""
    clock = iter([10.0, 10.5, 110.5, 111.0])
    monkeypatch.setattr(work, "time", SimpleNamespace(time=lambda: next(clock)))
    working = work.Work(1, tmp_path / "work.bin")
    for _ in range(4):
        working.step()
    assert working.went == 2
