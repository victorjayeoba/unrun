"""Puts what the benchmarks measured into the README. Usage: table.py [--check]"""

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
MARKS = "<!-- numbers -->\n", "<!-- /numbers -->"
# What it says, the benchmark, the row there and the unit.
TABLE = [
    (
        "A small cell, in the same machine without unrun",
        "cells",
        "a small cell without unrun",
        "s",
    ),
    ("A small cell", "cells", "a small cell", "s"),
    (
        "A small cell behind one that made 500 MiB of data",
        "cells",
        "a small cell behind 500 MiB of new data",
        "s",
    ),
    (
        "Rewriting 500 MiB, without unrun",
        "cells",
        "rewriting 500 MiB without unrun",
        "s",
    ),
    ("Rewriting 500 MiB", "cells", "rewriting 500 MiB", "s"),
    ("`%unrun`", "undo", "%unrun", "s"),
    ("`%unrun` with 1 GiB of data", "undo", "%unrun with 1 GiB held", "s"),
    (
        "`%unrun` of a cell that still runs",
        "undo",
        "%unrun of a cell that still runs",
        "s",
    ),
    (
        "`%unrun 1s` into a cell that still runs",
        "inside",
        "%unrun into a cell that still runs",
        "s",
    ),
    ("`%branch`", "branch", "%branch", "s"),
    ("`%switch`", "branch", "%switch", "s"),
    (
        "The first cell after the machine slept, with 1 GiB of data",
        "sleep",
        "the first cell after sleep",
        "s",
    ),
]


def table(results: Path) -> str:
    lines = ["| | Median | Slowest | Times |", "| --- | --- | --- | --- |"]
    hosts = {}
    for what, bench, row, unit in TABLE:
        measured = json.loads((results / f"{bench}.json").read_text())
        hosts.setdefault(bench, measured["host"])
        samples = measured["rows"][row]
        median, worst = statistics.median(samples), max(samples)
        lines.append(
            f"| {what} | {_said(median, unit)} | {_said(worst, unit)} | {len(samples)} |"
        )
    places = [
        f"{bench} on [{host['cpu']}]({host['run']})" for bench, host in hosts.items()
    ]
    some = next(iter(hosts.values()))
    nested = ", which is itself inside a virtual machine" if some["nested"] else ""
    lines += [
        "",
        f"virtax {some['virtax']} on one server with {some['cpus']} CPUs and "
        f"{some['memory_gib']:.0f} GiB{nested}: {', '.join(places)}.",
    ]
    return "\n".join(lines) + "\n"


def _said(value: float, unit: str) -> str:
    return f"{value:.{0 if value >= 100 else 1 if value >= 10 else 2}f} {unit}"


def fill(page: str, results: Path) -> str:
    start, end = MARKS
    if start not in page or end not in page:
        raise ValueError(f"the page has no {start.strip()} and {end}")
    before, rest = page.split(start, 1)
    return before + start + table(results) + end + rest.split(end, 1)[1]


def main():
    readme = ROOT / "README.md"
    page = readme.read_text()
    filled = fill(page, ROOT / "bench/results")
    if "--check" not in sys.argv:
        readme.write_text(filled)
    elif filled != page:
        sys.exit("The numbers in README.md are not those in bench/results.")


if __name__ == "__main__":
    main()
