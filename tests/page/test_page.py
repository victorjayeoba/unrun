"""docs/index.html in Chrome, compared with the recording that it plays."""

import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright import sync_api as playwright

DOCS = Path(__file__).parents[2] / "docs"
RECORDING = json.loads((DOCS / "recording.json").read_text())
DESKTOP, PHONE = {"width": 1280, "height": 900}, {"width": 375, "height": 812}


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def address():
    handler = partial(Quiet, directory=DOCS)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}/"
        server.shutdown()


@pytest.fixture(scope="module")
def chrome():
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        yield browser
        browser.close()


@pytest.fixture(params=[DESKTOP, PHONE], ids=["desktop", "phone"])
def page(request, chrome, address):
    context = chrome.new_context(viewport=request.param, reduced_motion="reduce")
    page, errors = context.new_page(), []
    page.on("pageerror", errors.append)
    page.on("console", lambda said: said.type == "error" and errors.append(said.text))
    page.goto(address)
    yield page
    assert not errors
    wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
    assert wide <= 0, "the page can be moved sideways"
    context.close()


def last_lines(cell):
    tables = [text for _, kind, text in cell["shown"] if "display_data" in kind]
    texts = [text for _, _, text in cell["shown"] if text not in tables[:-1]]
    return "\n".join("".join(texts).strip().split("\n")[0 if tables else -4 :])


def press(page, group, take):
    page.locator(f"#{group} [data-take='{take}']").click()
    page.locator(f"#{group}-cells .verdict").wait_for(timeout=20_000)
    cells = page.locator(f"#{group}-cells .cell")
    codes = cells.locator(".code").all_text_contents()
    return codes, cells.locator(".shown").all_text_contents()


@pytest.mark.parametrize("seconds", RECORDING["back"])
def test_going_back_shows_what_the_machine_answered(page, seconds):
    cells = RECORDING["back"][seconds]["cells"][2:]
    codes, shown = press(page, "back", seconds)
    assert codes == [cell["code"] for cell in cells]
    assert shown == [last_lines(cell) for cell in cells]
    assert f"%unrun {seconds}s" == codes[0]
    verdict = page.locator("#back-cells .verdict").text_content()
    assert ("Not far enough" in verdict) == ("nan" in shown[1])
    assert "Rewound" in page.locator("#training-shown .error").text_content()


@pytest.mark.parametrize("what", RECORDING["find"])
def test_the_line_is_found_and_fixes_are_tried_from_there(page, what):
    cells = RECORDING["find"][what]["cells"][1:]
    codes, shown = press(page, "find", what)
    assert codes == [cell["code"] for cell in cells]
    assert shown == [last_lines(cell) for cell in cells]
    assert "line 21: loss, step, rate" in shown[1] or "\nloss, step, rate" in shown[1]
    step, loss = eval(shown[-1].split("\n")[-1])
    verdict = page.locator("#find-cells .verdict").text_content()
    assert f"step {step}" in verdict and f"{loss:#.3g}" in verdict


def test_the_table_of_fixes_fills_as_it_did(chrome, address):
    """With motion: half-way a fix still runs that has an end in the last table."""
    page = chrome.new_page(viewport=DESKTOP)
    page.goto(address)
    page.locator("#find [data-take='fixes']").click()
    table = page.locator("#find-cells .table")
    playwright.expect(table).to_contain_text("runs, ", timeout=15_000)
    playwright.expect(table).to_contain_text("%switch try-2", timeout=15_000)
    assert "runs, " not in table.text_content()
    page.close()


@pytest.mark.parametrize("what", RECORDING["break"])
def test_what_is_broken_comes_back(page, what):
    cells = RECORDING["break"][what]["cells"][2:]
    codes, shown = press(page, "break", what)
    assert codes == [cell["code"] for cell in cells]
    assert shown == [last_lines(cell) for cell in cells]
    assert shown[0] == shown[3] != shown[1]
    times = page.locator("#break-cells .took").all_text_contents()
    assert [text == "" for text in shown] == ["no output" in time for time in times]


def test_a_loss_that_is_not_nan_yet_may_be_lost_too(chrome, address):
    """As in a take that came back at a loss of 1.18e+62, from where it only grew."""
    recording = json.loads((DOCS / "recording.json").read_text())
    *_, state, going_on = recording["back"]["30"]["cells"]
    state["shown"][0][2] = "(1269, 1.18e+62)"
    going_on["shown"][-1][2] = "step 1560   loss 2.93e+188\n"
    page = chrome.new_page(reduced_motion="reduce")
    page.route("**/recording.json", lambda route: route.fulfill(json=recording))
    page.goto(address)
    press(page, "back", "30")
    verdict = page.locator("#back-cells .verdict").text_content()
    assert "Not far enough: the loss was already 1.18e+62" in verdict
    page.close()


def test_it_leads_to_the_run_it_was_recorded_in(page):
    link = page.locator("#run")
    playwright.expect(link).to_have_attribute("href", RECORDING["host"]["run"])


def test_another_button_while_it_still_plays(chrome, address):
    """With motion, so that the first one is in the middle when the second is pressed."""
    page = chrome.new_page(viewport=DESKTOP)
    page.goto(address)
    page.locator("#back [data-take='30']").click()
    page.wait_for_timeout(900)
    codes, _ = press(page, "back", "20")
    assert len(codes) == 3 and codes[0] == "%unrun 20s"
    pressed = page.locator("#back [aria-pressed='true']")
    assert pressed.text_content() == "20 seconds"
    page.close()


def test_a_recording_that_does_not_load_is_said(chrome, address):
    page = chrome.new_page()
    page.route("**/recording.json", lambda route: route.abort())
    page.goto(address)
    playwright.expect(page.locator("#story")).to_contain_text("did not load")
    playwright.expect(page.locator("#notebook")).to_be_hidden()
    page.close()
