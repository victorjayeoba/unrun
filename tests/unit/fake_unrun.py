"""`python -m unrun`, with kernels on this computer in place of machines."""

import os
from pathlib import Path

from fakes import FakeMachines

from unrun.__main__ import main

main(FakeMachines(Path(os.environ["FAKE_MACHINES"])))
