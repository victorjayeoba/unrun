import re
import secrets
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from helpers import wait_until_listening

playwright = pytest.importorskip("playwright.sync_api")

PICTURE = Path("results/jupyterlab.png")


@contextmanager
def jupyterlab(folder, command=(sys.executable, "-m", "jupyterlab")):
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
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
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.set_default_timeout(60_000)
        try:
            yield context
        except Exception:
            context.pages[-1].screenshot(path="results/failed.png")
            raise
        finally:
            browser.close()


def run_cell(page, code):
    """Runs code in the notebook's last cell, and returns what shows below it."""
    cell = page.locator(".jp-Notebook .jp-CodeCell").last
    cell.locator(".cm-content").click()
    page.keyboard.insert_text(code)
    number = page.locator(".jp-Notebook .jp-CodeCell").count() - 1
    page.keyboard.press("Shift+Enter")
    cell = page.locator(".jp-Notebook .jp-CodeCell").nth(number)
    prompt = cell.locator(".jp-InputPrompt")
    playwright.expect(prompt).to_have_text(re.compile(r"\[\d+\]"), timeout=60_000)
    return "\n".join(cell.locator(".jp-OutputArea-output").all_inner_texts()).strip()


def wait_until_idle(page):
    # The icon next to the kernel's name says idle before there is a kernel, too.
    page.get_by_text("Python 3 (unrun) | Idle").wait_for()


def use_unrun(context, url, picture):
    page = context.new_page()
    page.goto(url(""))
    page.locator('.jp-LauncherCard[data-category="Notebook"][title*="unrun"]').click()
    wait_until_idle(page)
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
