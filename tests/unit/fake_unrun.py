"""`python -m unrun`, with kernels on this computer in place of machines."""

import os
from pathlib import Path

from fakes import FakeMachines

from unrun.__main__ import main

fake = FakeMachines(Path(os.environ["FAKE_MACHINES"]))
fake.start_delay = float(os.environ.get("FAKE_START_DELAY", 0))
if "FAKE_CRASH" in os.environ:
    fake.connect = None
main(fake)
