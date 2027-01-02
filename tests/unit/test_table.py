"""The numbers in the README are the ones that were measured."""

import json

import pytest
from table import TABLE, _said, bugs, comparison, fill, rewinds, searches, table, tries

HOST = {
    "cpu": "AMD EPYC 7763",
    "cpus": 4,
    "memory_gib": 15.6,
    "nested": True,
    "virtax": "0.1.26",
    "run": "https://example.test/1",
}
BUGS = [
    {"id": 46494984, "asked": "cost > 1e6", "ran": 0.5, "right": {"line": 29}},
    {"id": 46494984, "asked": "np.isnan(cost)", "ran": 2.0, "right": {"line": 28}},
]


@pytest.fixture
def results(tmp_path):
    rows = {}
    for _, bench, row, _ in TABLE:
        rows.setdefault(bench, {})[row] = [0.25, 0.5, 12.0]
    for bench, samples in rows.items():
        file = tmp_path / f"{bench}.json"
        file.write_text(json.dumps({"host": HOST, "rows": samples}))
    for tool, right in (("unrun", True), ("kishu", False)):
        file = tmp_path / f"correct-{tool}.json"
        case = {"A thread that still runs": {"right": right, "got": "it"}}
        file.write_text(json.dumps({"host": HOST, "rows": case}))
    for seed, missed in ((8, 5), (9, 4)):
        ends = [("still ran", "no" if n >= missed else None) for n in range(1, 7)]
        write_rewinds(tmp_path, seed, ends, 6, "one-notebook")
    for seed in (1, 2):
        still, killed = "still ran", "killed the kernel"
        ends = [(still, None), (still, None), (killed, None), (killed, None)]
        write_rewinds(tmp_path, seed, ends)
    write_rewinds(tmp_path, 3, [("ended", None)] * 3 + [("ended", "no")], 4, "searches")
    write_rewinds(tmp_path, 4, [("ended", None)] * 4, 4, "unseen")
    says = ["ended, 9 s", "loss > 10 again, line 4, 2 s"], ["NameError: no, 0 s"]
    says += ["ended, 3 s", "still loss > 10 at the end, 8 s"], ["ended, 1 s"]
    more = [{"tries": [{"says": each} for each in some]} for some in says]
    write_rewinds(tmp_path, 5, [("ended", None)] * 4, 4, "tries", more)
    write_rewinds(tmp_path, 6, [("ended", None)] * 4, 4, "unseen-tries", more[:1])
    write_rewinds(tmp_path, 7, [(None, None), (None, "not line 9")], 3, "bugs", BUGS)
    return tmp_path


def write_rewinds(results, seed, ends, times=4, name="rewinds", more=()):
    lines = [{"times": times, "in one notebook": times // 2, "host": HOST}]
    lines += [
        {"number": n, "the cell": end, "wrong": wrong, "took": n / 2}
        for n, (end, wrong) in enumerate(ends, 1)
    ]
    for line, each in zip(lines[1:], more, strict=False):
        line |= each
    file = results / f"{name}/{seed}.jsonl"
    file.parent.mkdir(exist_ok=True)
    file.write_text("".join(json.dumps(line) + "\n" for line in lines))


def test_each_row_has_the_median_the_worst_and_how_often_it_ran(results):
    seconds = next(what for what, *_, unit in TABLE if unit == "s")
    assert f"| {seconds} | 0.50 s | 12.0 s | 3 |" in table(results).splitlines()


def test_a_short_time_is_not_shown_as_none():
    assert _said(0.0043, "s") == "0.004 s"


def test_the_worst_of_what_should_be_high_is_the_lowest(results):
    speed = next(what for what, *_, unit in TABLE if unit == "steps/s")
    assert f"| {speed} | 0.50 steps/s | 0.25 steps/s | 3 |" in table(results)


def test_the_comparison_says_who_was_right(results):
    lines = comparison(results).splitlines()
    assert "| A thread that still runs | yes | no |" in lines
    assert lines[-1] == "Every answer is in [this run](https://example.test/1)."


def test_the_comparison_names_each_run_when_there_are_two(results):
    kishu = results / "correct-kishu.json"
    kishu.write_text(kishu.read_text().replace("test/1", "test/2"))
    last = comparison(results).splitlines()[-1]
    assert "[unrun](https://example.test/1)" in last
    assert "[Kishu](https://example.test/2)" in last


def test_the_rewinds_are_counted_over_all_servers(results):
    said = rewinds(results)
    assert "**8 of 8 were right**" in said
    assert "2 servers" in said and "2 in each notebook" in said
    assert "https://example.test/1" in said
    assert "| still ran | 4 | 4 | 0.75 s | 1.00 s |" in said.splitlines()
    assert "| killed the kernel | 4 | 4 | 1.75 s | 2.00 s |" in said.splitlines()


def test_a_wrong_rewind_is_not_right(results):
    write_rewinds(results, 2, [("still ran", None)] * 3 + [("still ran", "no")])
    said = rewinds(results)
    assert "**7 of 8 were right**" in said
    assert "| still ran | 6 | 5 | 1.00 s | 1.50 s |" in said.splitlines()


def test_a_rewind_that_never_came_is_not_right(results):
    write_rewinds(results, 2, [("still ran", None)] * 2)
    assert "**6 of 8 were right**" in rewinds(results)


def test_the_searches_are_counted_the_same_way(results):
    said = searches(results)
    assert "**3 of 4 were right**" in said
    assert "| ended | 4 | 3 | 1.00 s | 1.50 s |" in said.splitlines()
    assert "no earlier round had seen, **4 of 4 were right**" in said.splitlines()[-1]


def test_the_fixes_are_counted_by_what_became_of_them(results):
    said = tries(results)
    assert "**4 of 4 were right**" in said
    *_, unseen, _, fixes = said.splitlines()
    assert "no earlier round had seen, **4 of 4 were right**" in unseen
    assert fixes == (
        "All of them together had 8 fixes: 4 held, 2 broke again, 1 never recovered "
        "and 1 failed."
    )


def test_each_program_of_others_is_told_with_its_misses(results):
    first, *_, row = bugs(results).splitlines()
    assert first.startswith("**1 of 3 answers were right**, in [this run](https://ex")
    assert "ran for 0.50 s to 2.00 s" in first
    assert "half of the answers took less than 0.75 s, and the slowest 1.00 s" in first
    assert "[A network that learns XOR](https://stackoverflow.com/questions/4649" in row
    assert "| line 29 | **wrong** | The gradient of the loss is wrong |" in row


def test_it_says_how_often_one_notebook_can_be_rewound(results):
    last = rewinds(results).splitlines()[-1]
    assert "2 more notebooks 6 times each" in last
    assert "first 3 were right" in last


def test_it_says_where_each_part_was_measured(results):
    said = table(results)
    assert said.count("https://example.test/1") == 1
    assert "cells on AMD EPYC 7763" in said
    assert "inside a virtual machine" in said


def test_it_does_not_call_a_real_server_a_virtual_machine(results):
    for file in results.glob("*.json"):
        file.write_text(file.read_text().replace('"nested": true', '"nested": false'))
    assert "inside a virtual machine" not in table(results)


def test_only_what_is_between_the_marks_changes(results):
    page = (
        "<!-- bugs -->\nold\n<!-- /bugs -->\n"
        "<!-- searches -->\nold\n<!-- /searches -->\n"
        "<!-- tries -->\nold\n<!-- /tries -->\n"
        "<!-- rewinds -->\nold\n<!-- /rewinds -->\n"
        "before\n<!-- comparison -->\nold\n<!-- /comparison -->\n"
        "between\n<!-- numbers -->\nold\n<!-- /numbers -->\nafter\n"
    )
    filled = fill(page, results)
    assert "\n<!-- /rewinds -->\nbefore\n<!-- comparison -->\n" in filled
    assert "\n<!-- /comparison -->\nbetween\n<!-- numbers -->\n" in filled
    assert filled.endswith("\n<!-- /numbers -->\nafter\n")
    assert "old" not in filled
    assert fill(filled, results) == filled


def test_a_page_without_marks_is_an_error(results):
    with pytest.raises(ValueError, match="the page has no"):
        fill("no marks", results)
