"""Puts what the benchmarks measured into the README. Usage: table.py [--check]"""

import json
import statistics
import sys
from collections import Counter
from itertools import chain
from pathlib import Path

ROOT = Path(__file__).parent.parent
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
    (
        "Making 500 MiB of new data, without unrun",
        "cells",
        "making 500 MiB of new data without unrun",
        "s",
    ),
    (
        "Making 500 MiB of new data",
        "cells",
        "making 500 MiB of new data",
        "s",
    ),
    ("A training loop, without unrun", "inside", "steps/s without unrun", "steps/s"),
    ("A training loop", "inside", "steps/s", "steps/s"),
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
        "A cell that reads one number of 1 GiB, after the machine slept",
        "sleep",
        "the first cell after sleep",
        "s",
    ),
    ("Memory that sleep gave back", "sleep", "MiB given back", "MiB"),
    (
        "Memory of 8 more kernels that read one array of 512 MiB",
        "forks",
        "MiB for 8 more, one array of 512 MiB",
        "MiB",
    ),
    (
        "Memory of 8 more kernels that read 512 MiB of Python objects",
        "forks",
        "MiB for 8 more, 512 MiB of Python objects",
        "MiB",
    ),
]

# What the table of a %%try says, and what that means.
BECAME = {
    "ended, ": "held",
    " again, ": "broke again",
    "still ": "never recovered",
    "": "failed",
}


def table(results: Path) -> str:
    lines = ["| | Median | Worst | Times |", "| --- | --- | --- | --- |"]
    hosts = {}
    for what, bench, row, unit in TABLE:
        measured = json.loads((results / f"{bench}.json").read_text())
        hosts.setdefault(bench, measured["host"])
        samples = measured["rows"][row]
        median = statistics.median(samples)
        worst = max(samples) if unit == "s" else min(samples)
        lines.append(
            f"| {what} | {_said(median, unit)} | {_said(worst, unit)} | {len(samples)} |"
        )
    some = next(iter(hosts.values()))
    one = all(host["run"] == some["run"] for host in hosts.values())
    places = [
        f"{bench} on " + (host["cpu"] if one else f"[{host['cpu']}]({host['run']})")
        for bench, host in hosts.items()
    ]
    where = f", in [this run]({some['run']})" if one else ""
    nested = ", which is itself inside a virtual machine" if some["nested"] else ""
    lines += [
        "",
        f"virtax {some['virtax']} on one server with {some['cpus']} CPUs and "
        f"{some['memory_gib']:.0f} GiB{nested}{where}: {', '.join(places)}.",
    ]
    return "\n".join(lines) + "\n"


def comparison(results: Path) -> str:
    tools = {
        name: json.loads((results / f"correct-{name.lower()}.json").read_text())
        for name in ("unrun", "Kishu")
    }
    lines = [f"| | {' | '.join(tools)} |", "| --- | --- | --- |"]
    for case in tools["unrun"]["rows"]:
        right = [tool["rows"][case]["right"] for tool in tools.values()]
        lines.append(f"| {case} | {' | '.join('yes' if r else 'no' for r in right)} |")
    unrun, kishu = (tool["host"]["run"] for tool in tools.values())
    where = f"Every answer is in [this run]({unrun})."
    if unrun != kishu:
        where = f"The answers of [unrun]({unrun}) and of [Kishu]({kishu})."
    return "\n".join([*lines, "", where]) + "\n"


def count(folder: Path, what: str) -> list[str]:
    cells, right, times, runs = {}, 0, 0, set()
    counted = _counted(folder)
    for head, lines in counted:
        # One that never came is in no line, and counts as wrong.
        times += head["times"]
        runs.add((head["in one notebook"], head["host"]["run"]))
        for line in lines:
            took = cells.setdefault(line["the cell"], [])
            took.append(None if line["wrong"] else line["took"])
            right += not line["wrong"]
    [(in_one, run)] = runs
    lines = [
        f"**{right:,} of {times:,} were right**, on {len(counted)} servers with "
        f"{in_one} in each notebook, in [this run]({run}).",
        "",
        f"| The cell | {what} | Right | Half took less than | Slowest |",
        "| --- | --- | --- | --- | --- |",
    ]
    for cell, all_took in sorted(cells.items(), key=lambda item: -len(item[1])):
        took = [seconds for seconds in all_took if seconds is not None]
        times_said = f"{_said(statistics.median(took), 's')} | {_said(max(took), 's')}"
        lines.append(f"| {cell} | {len(all_took)} | {len(took)} | {times_said} |")
    return lines


def searches(results: Path) -> str:
    return "\n".join(_and_unseen(results, "searches", "unseen")) + "\n"


def _and_unseen(results: Path, name: str, unseen: str) -> list[str]:
    lines, (first, *_) = (count(results / n, name.title()) for n in (name, unseen))
    return [*lines, "", f"In programs that no earlier round had seen, {first}"]


def bugs(results: Path) -> str:
    """One row for each program, with the line that it named for both questions."""
    counted, answers, ran, took = _counted(results / "bugs"), {}, [], []
    for line in chain(*(lines for _, lines in counted)):
        which = "1e6" in line["asked"]
        said = "**wrong**" if line["wrong"] else f"line {line['right']['line']}"
        answers.setdefault(line["id"], {})[which] = said
        if "ran" in line:
            ran.append(line["ran"])
            took.append(line["took"])
    times = sum(head["times"] for head, _ in counted)
    right = sum(not line["wrong"] for _, lines in counted for line in lines)
    [run] = {head["host"]["run"] for head, _ in counted}
    lines = [
        f"**{right} of {times} answers were right**, in [this run]({run}). The programs "
        f"ran for {_said(min(ran), 's')} to {_said(max(ran), 's')}, half of the answers "
        f"took less than {_said(statistics.median(took), 's')}, and the slowest "
        f"{_said(max(took), 's')}.",
        "",
        "| Program | Over a million | `nan` or `inf` | The cause, as answered there |",
        "| --- | --- | --- | --- |",
    ]
    for each in json.loads((ROOT / "bench/bugs.json").read_text()):
        if said := answers.get(each["id"]):
            site = each["site"].replace("stackoverflow", "stackoverflow.com")
            site += "" if site.endswith(".com") else ".stackexchange.com"
            link = f"[{each['what']}](https://{site}/questions/{each['id']})"
            cells = said.get(True, "never"), said.get(False, "never"), each["cause"]
            lines.append(f"| {link} | {' | '.join(cells)} |")
    return "\n".join(lines) + "\n"


def tries(results: Path) -> str:
    lines, became = _and_unseen(results, "tries", "unseen-tries"), Counter()
    both = (_counted(results / name) for name in ("tries", "unseen-tries"))
    for _, counted in chain(*both):
        for each in (each for line in counted for each in line.get("tries", [])):
            became[next(BECAME[part] for part in BECAME if part in each["says"])] += 1
    *parts, last = [f"{became[what]} {what}" for what in BECAME.values()]
    lines += [
        "",
        f"All of them together had {sum(became.values())} fixes: {', '.join(parts)} and {last}.",
    ]
    return "\n".join(lines) + "\n"


def rewinds(results: Path) -> str:
    lines = count(results / "rewinds", "Rewinds")
    long = _counted(results / "one-notebook")
    [often] = {head["times"] for head, _ in long}
    misses = [line["number"] for _, lines in long for line in lines if line["wrong"]]
    lines += [
        "",
        f"We rewound {len(long)} more notebooks {often} times each. In all of them the "
        f"first {min(misses, default=often + 1) - 1} were right.",
    ]
    return "\n".join(lines) + "\n"


def _counted(folder: Path) -> list[tuple[dict, list[dict]]]:
    files = [file.read_text().splitlines() for file in folder.glob("*.jsonl")]
    return [(head, lines) for head, *lines in (map(json.loads, f) for f in files)]


def _said(value: float, unit: str) -> str:
    digits = 0 if value >= 100 else 1 if value >= 10 else 2 if value >= 0.1 else 3
    return f"{value:.{digits}f} {unit}"


def fill(page: str, results: Path) -> str:
    parts = (
        ("bugs", bugs),
        ("searches", searches),
        ("tries", tries),
        ("rewinds", rewinds),
        ("comparison", comparison),
        ("numbers", table),
    )
    for name, write in parts:
        start, end = f"<!-- {name} -->\n", f"<!-- /{name} -->"
        if start not in page or end not in page:
            raise ValueError(f"the page has no {start.strip()} and {end}")
        before, rest = page.split(start, 1)
        page = before + start + write(results) + end + rest.split(end, 1)[1]
    return page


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
