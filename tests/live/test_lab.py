import re
import secrets
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from helpers import free_port, wait_until_listening

playwright = pytest.importorskip("playwright.sync_api")

PICTURE = Path("results/jupyterlab.png")
REWIND_PICTURE = Path("results/rewind.png")
BRANCH_PICTURE = Path("results/branch.png")
TRAINING = """\
import time
loss, step = 1.0, 0
while True:
    step += 1
    loss = loss * 0.999 if step < 1500 else float("nan")
    if step % 100 == 0:
        print(step, round(loss, 3), end="   ")
    time.sleep(0.01)"""
LEARN = """\
loss, tried = 1.0, []
def train(rate):
    global loss
    for step in range(100):
        loss *= 1 - rate
    tried.append(rate)
    return round(loss, 3)
train(0.005)"""


@contextmanager
def jupyterlab(folder, command=(sys.executable, "-m", "jupyterlab")):
    port = free_port()
    token = secrets.token_hex()
    options = [f"--port={port}", "--no-browser", f"--ServerApp.root_dir={folder}"]
    options += [f"--IdentityProvider.token={token}"]
    server = subprocess.Popen([*command, *options])
    try:
        wait_until_listening([port], seconds=60)
        yield lambda path: f"http://127.0.0.1:{port}/lab{path}?token={token}"
    finally:
        server.terminate()
        server.wait(60)


@contextmanager
def chrome():
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        size = {"width": 1280, "height": 800}
        context = browser.new_context(viewport=size, device_scale_factor=2)
        context.set_default_timeout(60_000)
        try:
            yield context
        except Exception:
            context.pages[-1].screenshot(path="results/failed.png")
            raise
        finally:
            browser.close()


def start_cell(page, code):
    """Runs code in the notebook's last cell, and returns the cell."""
    cell = page.locator(".jp-Notebook .jp-CodeCell").last
    cell.locator(".cm-content").click()
    page.keyboard.insert_text(code)
    number = page.locator(".jp-Notebook .jp-CodeCell").count() - 1
    page.keyboard.press("Shift+Enter")
    return page.locator(".jp-Notebook .jp-CodeCell").nth(number)


def shown_below(cell):
    prompt = cell.locator(".jp-InputPrompt")
    playwright.expect(prompt).to_have_text(re.compile(r"\[\d+\]"), timeout=60_000)
    # The number can come before the output does, and idle comes after both.
    wait_until_idle(cell.page)
    for _ in range(10):
        shown = cell.locator(".jp-OutputArea-output").all_inner_texts()
        if text := "\n".join(shown).strip():
            return text
        # It is drawn a moment after it has come.
        cell.page.wait_for_timeout(100)
    return ""


def run_cell(page, code):
    return shown_below(start_cell(page, code))


def open_notebook(context, url):
    page = context.new_page()
    page.goto(url(""))
    page.locator('.jp-LauncherCard[data-category="Notebook"][title*="unrun"]').click()
    wait_until_idle(page)
    return page


def wait_until_idle(page):
    # The icon next to the kernel's name says idle before there is a kernel, too.
    page.get_by_text("Python 3 (unrun) | Idle").wait_for()


def use_unrun(context, url, picture):
    page = open_notebook(context, url)
    said = [run_cell(page, code) for code in ("x = 1", "x = 2", "x = 3", "%unrun")]
    said.append(run_cell(page, "x"))
    page.screenshot(path=picture)
    page.close()

    page = context.new_page()
    page.goto(url("/tree/Untitled.ipynb"))
    wait_until_idle(page)
    said.append(run_cell(page, "x"))
    said.append(run_cell(page, "%unrun"))
    return said


def test_undo_in_jupyterlab(leaves_nothing, tmp_path):
    with jupyterlab(tmp_path) as url, chrome() as context:
        said = use_unrun(context, url, PICTURE)
    assert said[3:] == ["back to before cell 3", "2", "2", "back to before cell 4"]


def test_rewind_in_jupyterlab(leaves_nothing, tmp_path):
    with jupyterlab(tmp_path) as url, chrome() as context:
        page = open_notebook(context, url)
        cell = start_cell(page, TRAINING)
        page.wait_for_timeout(23_000)
        said = run_cell(page, "%unrun 10s")
        cell_says = shown_below(cell)
        state = run_cell(page, "step, round(loss, 3)")
        page.screenshot(path=REWIND_PICTURE)
    assert re.fullmatch(r"back to \d+ s earlier, inside cell 1", said)
    assert "nan" in cell_says and "Rewound: %unrun went back" in cell_says
    assert "KeyboardInterrupt" not in cell_says
    step, loss = re.fullmatch(r"\((\d+), (0\.\d+)\)", state).groups()
    assert 500 < int(step) < 1500


def test_branches_in_jupyterlab(leaves_nothing, tmp_path):
    cells = (
        LEARN,
        "%branch fast",
        "train(0.05), tried",
        "%switch main",
        "train(0.01), tried",
        "%tree",
    )
    with jupyterlab(tmp_path) as url, chrome() as context:
        page = open_notebook(context, url)
        said = [run_cell(page, code) for code in cells]
        page.screenshot(path=BRANCH_PICTURE)
    assert said == [
        "0.606",
        "on branch fast, after cell 1",
        "(0.004, [0.005, 0.05])",
        "on branch main, after cell 1",
        "(0.222, [0.005, 0.01])",
        "* main: start, cell 1, cell 2\n  fast, from cell 1 of main: cell 2",
    ]
