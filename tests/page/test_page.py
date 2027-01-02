"""docs/index.html in Chrome, compared with the recording that it plays."""

import base64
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
SMALL = {"width": 320, "height": 640}
IS_LIVE = "document.documentElement.classList.contains('live')"
IS_DAY = "document.documentElement.classList.contains('day')"
NO_WEBGL = "HTMLCanvasElement.prototype.getContext = () => null"
# The page has no 3D where that is slow, and the machines of GitHub have no graphics card.
SLOW_IS_FINE = """const real = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (kind, options) {
  const allowed = { ...options, failIfMajorPerformanceCaveat: false };
  return real.call(this, kind, allowed);
};"""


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
        args = ["--enable-unsafe-swiftshader"]
        browser = p.chromium.launch(channel="chrome", args=args)
        yield browser
        browser.close()


def opened(chrome, address, size, webgl=True):
    context = chrome.new_context(viewport=size, reduced_motion="reduce")
    page, errors = context.new_page(), []
    page.on("pageerror", errors.append)
    page.on("console", lambda said: said.type == "error" and errors.append(said.text))
    page.add_init_script(SLOW_IS_FINE if webgl else NO_WEBGL)
    page.goto(address)
    page.locator("html.ready").wait_for()
    assert page.evaluate(IS_LIVE) == webgl
    yield page
    assert not errors
    wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
    assert wide <= 0, "the page can be moved sideways"
    context.close()


@pytest.fixture(params=[DESKTOP, PHONE, SMALL], ids=["desktop", "phone", "small"])
def stage(request, chrome, address):
    """The page with its 3D."""
    yield from opened(chrome, address, request.param)


@pytest.fixture(
    params=[(DESKTOP, True), (PHONE, True), (DESKTOP, False), (PHONE, False)],
    ids=["desktop", "phone", "desktop-flat", "phone-flat"],
)
def page(request, chrome, address):
    yield from opened(chrome, address, *request.param)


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
    page.add_init_script(NO_WEBGL)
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
    page.locator("#back [data-take='10']").click()
    page.wait_for_timeout(900)
    codes, _ = press(page, "back", "20")
    assert len(codes) == 3 and codes[0] == "%unrun 20s"
    pressed = page.locator("#back [aria-pressed='true']")
    assert pressed.text_content() == "20 s ago"
    page.close()


def test_a_recording_that_does_not_load_is_said(chrome, address):
    page = chrome.new_page()
    page.route("**/recording.json", lambda route: route.abort())
    page.goto(address)
    playwright.expect(page.locator("#story")).to_contain_text("did not load")
    playwright.expect(page.locator("#notebook")).to_be_hidden()
    page.close()


def moments(page):
    return page.locator("#back button")


@pytest.mark.parametrize("seconds", RECORDING["back"])
def test_it_gets_light_when_the_training_can_go_on(stage, seconds):
    assert not stage.evaluate(IS_DAY)
    press(stage, "back", seconds)
    verdict = stage.locator("#back-cells .verdict").text_content()
    assert stage.evaluate(IS_DAY) == ("Not far enough" not in verdict)


def test_the_moments_stand_on_the_rail(stage):
    """Each of them can be seen at once and pressed, and none is on top of another."""
    places = [each.bounding_box() for each in moments(stage).all()]
    size = stage.viewport_size
    story = stage.locator("#story").bounding_box()
    assert len(places) == len(RECORDING["back"])
    for place in places:
        assert place["x"] >= 0 and place["x"] + place["width"] <= size["width"]
        assert place["y"] >= story["y"] + story["height"]
        assert place["y"] + place["height"] <= size["height"]
        assert place["height"] >= 40
    for i, one in enumerate(places):
        for other in places[i + 1 :]:
            beside = (
                one["x"] + one["width"] <= other["x"]
                or other["x"] + other["width"] <= one["x"]
            )
            above = (
                one["y"] + one["height"] <= other["y"]
                or other["y"] + other["height"] <= one["y"]
            )
            assert beside or above


def orange(page):
    """How many pixels of the stage are orange, in the light or in the shade."""
    picture = base64.b64encode(page.locator(".stage").screenshot()).decode()
    return page.evaluate(
        """async (picture) => {
          const image = new Image();
          image.src = `data:image/png;base64,${picture}`;
          await image.decode();
          const paper = document.createElement("canvas");
          [paper.width, paper.height] = [image.width, image.height];
          const pen = paper.getContext("2d");
          pen.drawImage(image, 0, 0);
          const { data } = pen.getImageData(0, 0, image.width, image.height);
          let found = 0;
          for (let i = 0; i < data.length; i += 4)
            found += data[i] > 100 && data[i] > 1.5 * Math.max(data[i + 1], data[i + 2]);
          return found;
        }""",
        picture,
    )


def test_the_balls_are_drawn(stage):
    assert orange(stage) > 200


def test_moments_after_the_one_gone_back_to_are_no_more(stage):
    press(stage, "back", "20")
    left = [each.text_content() for each in moments(stage).all() if each.is_visible()]
    assert left == ["40 s ago", "30 s ago", "20 s ago"]


def test_it_can_be_broken_again(stage):
    press(stage, "back", "30")
    playwright.expect(stage.locator("#back [data-take='20']")).to_be_hidden()
    stage.locator("#again").click()
    playwright.expect(stage.locator("#back [data-take='20']")).to_be_visible()
    playwright.expect(stage.locator("#back-cells .cell")).to_have_count(0)
    assert not stage.evaluate(IS_DAY)
    press(stage, "back", "40")


def test_the_fixes_are_named_and_the_moments_come_back(stage):
    press(stage, "find", "fixes")
    playwright.expect(moments(stage).first).to_be_hidden()
    names = stage.locator("#tries span").all_text_contents()
    assert [name.split("   ")[0] for name in names] == [
        "rate = rate / 2",
        "rate = rate / 10",
        "grow = 1",
    ]
    for name in stage.locator("#tries span").all():
        place = name.bounding_box()
        assert place["x"] >= 0 and place["y"] >= 0
        assert place["x"] + place["width"] <= stage.viewport_size["width"]
    stage.evaluate("scrollTo(0, 0)")
    playwright.expect(moments(stage)).to_have_count(4)
    playwright.expect(moments(stage).first).to_be_visible()
    playwright.expect(stage.locator("#tries span").first).to_be_hidden()
    press(stage, "back", "30")


def test_nothing_is_drawn_while_nothing_moves(chrome, address):
    page = chrome.new_page(viewport=DESKTOP)
    page.add_init_script(
        """const real = window.requestAnimationFrame;
        window.frames_asked = 0;
        window.requestAnimationFrame = (then) => {
          window.frames_asked++;
          return real(then);
        };"""
    )
    page.goto(address)
    moments(page).first.wait_for(timeout=60_000)
    page.wait_for_timeout(4_000)
    before = page.evaluate("window.frames_asked")
    page.wait_for_timeout(500)
    assert before > 10 and page.evaluate("window.frames_asked") == before
    page.close()


def test_the_chart_stands_in_without_a_graphics_card(chrome, address):
    """The 3D would be drawn all the same, at five pictures a second."""
    args = ["--disable-gpu"]
    with chrome.browser_type.launch(channel="chrome", args=args) as browser:
        page = browser.new_page(viewport=DESKTOP, reduced_motion="reduce")
        page.goto(address)
        page.locator("html.ready").wait_for()
        assert not page.evaluate(IS_LIVE)
        playwright.expect(page.locator("#chart polyline").first).to_be_visible()


def test_the_chart_stands_in_when_the_3d_does_not_load(chrome, address):
    page = chrome.new_page(viewport=DESKTOP, reduced_motion="reduce")
    page.add_init_script(SLOW_IS_FINE)
    page.route("**/three.module.min.js", lambda route: route.abort())
    page.goto(address)
    page.locator("html.ready").wait_for()
    assert not page.evaluate(IS_LIVE)
    playwright.expect(page.locator("#chart polyline").first).to_be_visible()
    press(page, "back", "30")
    press(page, "find", "fixes")
    page.close()


def test_the_chart_is_one_click_away(stage):
    playwright.expect(stage.locator("#chart")).to_be_hidden()
    stage.locator("#chart-box summary").click()
    playwright.expect(stage.locator("#chart polyline").first).to_be_visible()


def test_the_chart_takes_over_when_the_graphics_card_is_lost(stage):
    press(stage, "find", "line")
    stage.evaluate(
        """document.getElementById("scene").getContext("webgl2")
          .getExtension("WEBGL_lose_context").loseContext()"""
    )
    playwright.expect(stage.locator("#chart")).to_be_visible()
    stage.evaluate("scrollTo(0, 0)")
    stage.wait_for_timeout(200)
    press(stage, "find", "fixes")
    press(stage, "back", "30")
    assert not stage.evaluate(IS_LIVE)
