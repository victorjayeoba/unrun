"""Whatever is next to it, the line that did it is found, no cut changes that, and each
fix is said to do what it does."""

import subprocess
import sys

import mixes
import pytest


@pytest.mark.parametrize("around", mixes.AROUND)
def test_nothing_next_to_it_is_taken_for_the_line(around):
    """In a Python of its own, which has no other lines to watch."""
    asked = [sys.executable, mixes.__file__, around, "1"]
    done = subprocess.run(asked, capture_output=True, text=True, timeout=300)
    assert not done.returncode, done.stdout[-2000:] + done.stderr[-2000:]
