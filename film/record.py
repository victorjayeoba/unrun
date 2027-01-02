"""Records the film: a notebook on a real virtax, beside what virtax runs.
Usage: film/record.py take|search|tries"""

import base64
import json
import re
import sys
import tempfile
import time
from pathlib import Path

from test_lab import jupyterlab, open_notebook, playwright, shown_below, wait_until_idle

HERE = Path(__file__).parent
OUT = Path("results/film")
WINDOW = ["--force-device-scale-factor=2", "--window-size=1440,897"]
# A terminal at the right of the notebook.
SPLIT = """async () => {
    const app = window.jupyterapp
    const notebook = app.shell.currentWidget
    const terminal = await app.commands.execute('terminal:create-new')
    app.shell.add(terminal, 'main', { ref: notebook.id, mode: 'split-right' })
    app.shell.collapseLeft()
    app.shell.activateById(terminal.id)
}"""


class Camera:
    """Every frame Chrome draws, with the time it was drawn at."""

    def __init__(self, page):
        self.page = page
        self.frames, self.marks = [], []
        self._session = page.context.new_cdp_session(page)
        self._session.on("Page.screencastFrame", self._keep)

    def start(self):
        size = {"maxWidth": 2880, "maxHeight": 1620}
        self._session.send(
            "Page.startScreencast", {"format": "jpeg", "quality": 95, **size}
        )

    def _keep(self, frame):
        name = f"{len(self.frames):06}.jpg"
        (OUT / name).write_bytes(base64.b64decode(frame["data"]))
        self.frames.append([name, frame["metadata"]["timestamp"]])
        self._session.send("Page.screencastFrameAck", {"sessionId": frame["sessionId"]})

    def mark(self, name):
        print(f"{time.time():.2f} {name}", flush=True)
        self.marks.append([name, time.time()])

    def stop(self):
        self.mark("end")
        self._session.send("Page.stopScreencast")
        kept = {"frames": self.frames, "marks": self.marks}
        (OUT / "take.json").write_text(json.dumps(kept))


def cells(page):
    return page.locator(".jp-Notebook .jp-CodeCell")


def enter(page, code, scroll=True):
    """Types code into the last cell as a person would, and runs it."""
    cell = cells(page).last
    number = cells(page).count() - 1
    cell.locator(".cm-content").click()
    page.keyboard.type(code, delay=45)
    page.wait_for_timeout(500)
    page.keyboard.press("Shift+Enter")
    page.wait_for_timeout(300)
    if scroll:
        show(page, number)
    return cells(page).nth(number)


def show(page, number):
    """Brings the cell before this one to the top, softly."""
    top = cells(page).nth(max(0, number - 1))
    top.evaluate("cell => cell.scrollIntoView({ behavior: 'smooth', block: 'start' })")


def say(page, code, scroll=True):
    return shown_below(enter(page, code, scroll))


def take(page, camera):
    mark, wait = camera.mark, page.wait_for_timeout
    mark("train")
    training, began = enter(page, "train(rate=0.02, grow=1.002)"), time.time()
    playwright.expect(training).to_contain_text("loss nan", timeout=180_000)
    mark("nan")
    # The first point inside the cell comes after 10 s, and this goes back 20.
    wait(1000 * max(4, began + 31 - time.time()))
    said = say(page, "%unrun 20s", scroll=False)
    mark("back")
    assert re.fullmatch(r"back to \d+ s earlier, inside cell 2", said), said
    wait(2_500)
    step, loss = say(page, "step, float(loss)", scroll=False).strip("()").split(", ")
    mark("state")
    assert int(step) >= 100 and float(loss) < 1, (step, loss)
    wait(2_500)
    assert "nan" not in say(page, "train(rate=0.1, steps=300)", scroll=False)
    mark("went on")
    wait(12_000)

    mark("branch")
    assert "on branch bold" in say(page, "%branch bold")
    wait(1_000)
    assert "nan" not in say(page, "train(rate=0.15, steps=300)")
    wait(1_000)
    assert "on branch main" in say(page, "%switch main")
    wait(1_000)
    assert "nan" not in say(page, "train(rate=0.05, steps=300)")
    wait(1_000)
    assert "bold, from" in say(page, "%tree")
    mark("tree")
    wait(4_000)

    mark("file")
    say(page, 'np.save("model.npy", c)\n!ls')
    wait(800)
    enter(page, "!rm model.npy")
    wait_until_idle(page)
    wait(1_200)
    assert "back to before cell" in say(page, "%unrun")
    wait(800)
    assert "model.npy" in say(page, "!ls")
    mark("file is back")
    wait(2_500)

    dead = enter(page, "import os; os.kill(os.getpid(), 9)")
    playwright.expect(dead).to_contain_text("KernelDied", timeout=60_000)
    mark("died")
    wait(2_000)
    assert "back to before cell" in say(page, "%unrun")
    wait(800)
    assert "nan" not in say(page, "step, float(loss)")
    mark("alive")
    wait(4_000)


def search(page, camera):
    mark, wait = camera.mark, page.wait_for_timeout
    mark("train")
    training = enter(page, "train(rate=0.02, grow=1.002)")
    playwright.expect(training).to_contain_text("loss nan", timeout=180_000)
    mark("nan")
    wait(3_000)
    found = enter(page, "%unrun loss > 10", scroll=False)
    playwright.expect(found).to_contain_text("looking for the line")
    mark("looking")
    playwright.expect(found).to_contain_text(", then ", timeout=300_000)
    mark("found")
    wait(5_000)
    said = say(page, "step, float(loss)", scroll=False)
    mark("before")
    step, loss = said.split("(")[-1].strip(")").split(", ")
    # The last healthy line of the training says where to look.
    printed = re.findall(r"step +(\d+) +loss (\S+)", training.inner_text())
    healthy = max(int(n) for n, value in printed if float(value) < 10)
    assert healthy <= int(step) < healthy + 100 and float(loss) < 10, (healthy, said)
    wait(2_500)
    assert "nan" not in say(page, "train(rate=0.1, steps=300)", scroll=False)
    mark("went on")
    wait(4_000)


def tries(page, camera):
    mark, wait = camera.mark, page.wait_for_timeout
    mark("train")
    training = enter(page, "train(rate=0.02, grow=1.002, steps=1800)")
    playwright.expect(training).to_contain_text("loss nan", timeout=180_000)
    wait_until_idle(page)
    mark("nan")
    wait(3_000)
    fixes = "rate = rate / 2", "rate = rate / 10", "grow = 0.99"
    tried = enter(page, "\n".join(["%%try loss > 10", *fixes]), scroll=False)
    playwright.expect(tried).to_contain_text("looking for the line")
    mark("looking")
    playwright.expect(tried).to_contain_text("try-3", timeout=300_000)
    mark("trying")
    playwright.expect(tried).to_contain_text("%switch try-2", timeout=300_000)
    mark("tried")
    said = tried.inner_text()
    assert "loss > 10 again, line 21" in said and "still loss > 10 at the end" in said
    wait(6_000)
    assert "on branch try-2" in say(page, "%switch try-2", scroll=False)
    step, loss = say(page, "step, float(loss)", scroll=False).strip("()").split(", ")
    mark("switched")
    assert step == "1800" and float(loss) < 1, (step, loss)
    wait(4_000)


def main(scene):
    OUT.mkdir(parents=True, exist_ok=True)
    command = (sys.executable, "-m", "jupyterlab", "--expose-app-in-browser")
    with (
        tempfile.TemporaryDirectory() as folder,
        jupyterlab(folder, command) as url,
        playwright.sync_playwright() as p,
    ):
        browser = p.chromium.launch(channel="chrome", args=WINDOW)
        context = browser.new_context(no_viewport=True)
        context.set_default_timeout(60_000)
        page = open_notebook(context, url)
        try:
            page.evaluate(SPLIT)
            page.locator(".xterm-helper-textarea").wait_for(state="attached")
            page.wait_for_timeout(1_500)
            page.keyboard.type(f"clear; exec bash {HERE}/watch.sh")
            page.keyboard.press("Enter")
            handle = page.locator(".lm-DockPanel-handle:not(.lm-mod-hidden)").last
            box = handle.bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, 400)
            page.mouse.down()
            page.mouse.move(850, 400, steps=5)
            page.mouse.up()
            cells(page).last.locator(".cm-content").click()
            page.keyboard.insert_text((HERE / "model.py").read_text().strip())
            page.keyboard.press("Shift+Enter")
            assert shown_below(cells(page).first) == ""
            page.wait_for_timeout(3_000)
            camera = Camera(page)
            camera.start()
            page.wait_for_timeout(2_000)
            scene(page, camera)
            camera.stop()
        finally:
            page.screenshot(path=OUT / "last.png")
            browser.close()


if __name__ == "__main__":
    main({"take": take, "search": search, "tries": tries}[sys.argv[1]])
