import subprocess
import sys
from pathlib import Path

import pytest

PORTS_OF_PROCESS_24 = """
import os
os.getpid = lambda: 24
from helpers import free_port
print(*[free_port() for _ in range(5)], flush=True)
input()
"""


def test_two_processes_at_once_do_not_get_the_same_ports():
    """A kernel would answer another test, and the kernel of that test would die."""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", PORTS_OF_PROCESS_24],
            cwd=Path(__file__).parent.parent,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(3)
    ]
    ports = [port for p in processes for port in p.stdout.readline().split()]
    for process in processes:
        process.communicate("\n")
    assert len(set(ports)) == 15


@pytest.mark.parametrize("script", ["run", "rewinds", "searches", "record_page"])
def test_a_bench_script_finds_what_it_needs_by_itself(script):
    bench = Path(__file__).parents[2] / "bench"
    subprocess.run([sys.executable, "-c", f"import {script}"], cwd=bench, check=True)
