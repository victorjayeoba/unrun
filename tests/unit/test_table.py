"""The numbers in the README are the ones that were measured."""

import json

import pytest
from table import TABLE, _said, comparison, fill, table

HOST = {
    "cpu": "AMD EPYC 7763",
    "cpus": 4,
    "memory_gib": 15.6,
    "nested": True,
    "virtax": "0.1.26",
    "run": "https://example.test/1",
}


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
    return tmp_path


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


def test_it_says_where_each_part_was_measured(results):
    said = table(results)
    assert said.count("https://example.test/1") == 1
    assert "cells on AMD EPYC 7763" in said
    assert "inside a virtual machine" in said


def test_it_does_not_call_a_real_server_a_virtual_machine(results):
    for file in results.iterdir():
        file.write_text(file.read_text().replace('"nested": true', '"nested": false'))
    assert "inside a virtual machine" not in table(results)


def test_only_what_is_between_the_marks_changes(results):
    page = (
        "before\n<!-- comparison -->\nold\n<!-- /comparison -->\n"
        "between\n<!-- numbers -->\nold\n<!-- /numbers -->\nafter\n"
    )
    filled = fill(page, results)
    assert filled.startswith("before\n<!-- comparison -->\n")
    assert "\n<!-- /comparison -->\nbetween\n<!-- numbers -->\n" in filled
    assert filled.endswith("\n<!-- /numbers -->\nafter\n")
    assert "old" not in filled
    assert fill(filled, results) == filled


def test_a_page_without_marks_is_an_error(results):
    with pytest.raises(ValueError, match="the page has no"):
        fill("no marks", results)
