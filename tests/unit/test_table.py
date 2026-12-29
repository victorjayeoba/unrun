"""The numbers in the README are the ones that were measured."""

import json

import pytest
from table import TABLE, fill, table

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
    return tmp_path


def test_each_row_has_the_median_the_worst_and_how_often_it_ran(results):
    seconds = next(what for what, *_, unit in TABLE if unit == "s")
    assert f"| {seconds} | 0.50 s | 12.0 s | 3 |" in table(results).splitlines()


def test_it_says_where_each_part_was_measured(results):
    said = table(results)
    assert "[AMD EPYC 7763](https://example.test/1)" in said
    assert "inside a virtual machine" in said


def test_it_does_not_call_a_real_server_a_virtual_machine(results):
    for file in results.iterdir():
        file.write_text(file.read_text().replace('"nested": true', '"nested": false'))
    assert "inside a virtual machine" not in table(results)


def test_only_what_is_between_the_marks_changes(results):
    page = "before\n<!-- numbers -->\nold\n<!-- /numbers -->\nafter\n"
    filled = fill(page, results)
    assert filled.startswith("before\n<!-- numbers -->\n")
    assert filled.endswith("\n<!-- /numbers -->\nafter\n")
    assert "old" not in filled
    assert fill(filled, results) == filled


def test_a_page_without_marks_is_an_error(results):
    with pytest.raises(ValueError, match="numbers"):
        fill("no marks", results)
