"""Records what docs/index.html plays: one notebook on real virtax for each of its
buttons. Usage: bench/record_page.py"""

import json
import queue
import time

import virtax
from run import ROOT, host, notebook

MODEL = """
import numpy as np

np.seterr(all="ignore")
x = np.linspace(-3, 3, 50_000)[:, None]
y = np.sin(3 * x)
rng = np.random.default_rng(0)
a, b, c = 2 * rng.normal(size=(1, 32)), rng.normal(size=32), np.zeros((32, 1))
step, loss = 0, 1.0


def train(rate, grow=1, steps=None):
    global a, b, c, step, loss
    until = steps and step + steps
    while step != until:
        h = np.tanh(x @ a + b)
        wrong = h @ c - y
        back = wrong @ c.T * (1 - h**2)
        a -= rate * x.T @ back / len(x)
        b -= rate * back.mean(0)
        c -= rate * h.T @ wrong / len(x)
        loss, step, rate = np.mean(wrong**2), step + 1, rate * grow
        if step % 20 == 0:
            print(f"step {step:4}   loss {loss:.3g}")
""".strip()
BACK = (10, 20, 30, 40)
# How long nobody looks after the loss is gone.
AWAY = 25
# What finds the line in a training that is over, and what is run after it.
FIND = {
    "line": ("%unrun loss > 10", "step, float(loss)"),
    "fixes": (
        "%%try loss > 10\nrate = rate / 2\nrate = rate / 10\ngrow = 1",
        "%switch try-2",
        "step, float(loss)",
    ),
}
# A cell that shows something, one that breaks it, and the first once more after an undo.
BREAK = {
    "file": ('np.save("model.npy", c)\n!ls', "!rm model.npy\n!ls", "!ls"),
    "kernel": (
        "step, float(loss)",
        "import os\nos.kill(os.getpid(), 9)",
        "step, float(loss)",
    ),
    "variable": ("c[:3].ravel()", "c *= 1e9\nc[:3].ravel()", "c[:3].ravel()"),
}


class Take:
    """The cells of a notebook, and all they show with the second it came at."""

    def __init__(self, client):
        self._client, self._began, self._cells = client, time.time(), {}
        self.snapshots = []

    def now(self):
        return round(time.time() - self._began, 2)

    def start(self, code):
        cell = self._client.execute(code)
        self._cells[cell] = {"code": code, "at": self.now(), "shown": []}
        return cell

    def run(self, code, seconds=60):
        cell = self.start(code)
        self.listen(seconds, cell)
        return "".join(text for _, _, text in self._cells[cell]["shown"]).strip()

    def listen(self, seconds, cell=None, word=None):
        """For so long, or until the cell is over or has shown the word."""
        end = time.time() + seconds
        while (left := end - time.time()) > 0:
            try:
                msg = self._client.get_iopub_msg(timeout=left)
            except queue.Empty:
                break
            parent = msg["parent_header"].get("msg_id")
            if parent not in self._cells:
                continue
            of, content, text = self._cells[parent], msg["content"], None
            match msg["msg_type"]:
                case "execute_input":
                    of["number"] = content["execution_count"]
                case "stream":
                    text = content["text"]
                case "execute_result":
                    text = content["data"]["text/plain"]
                case "display_data" | "update_display_data":
                    text = content["data"]["text/plain"] + "\n"
                case "error":
                    text = f"{content['ename']}: {content['evalue']}"
                case "status" if content["execution_state"] == "idle":
                    of["ended"] = self.now()
                    if parent == cell:
                        return
            if text is not None:
                of["shown"].append([self.now(), msg["msg_type"], text])
                if parent == cell and word and word in text:
                    return
        if cell:
            raise TimeoutError(f"{seconds} s were not enough for {self._cells[cell]}")

    def look_for_snapshots(self):
        """Those inside the cell that runs."""
        points = virtax.Client().point.list()
        made = [
            p.made.timestamp() - self._began for p in points if "-mid" in (p.name or "")
        ]
        self.snapshots = sorted(round(at, 2) for at in made)

    def kept(self):
        return {"cells": [*self._cells.values()], "snapshots": self.snapshots}


def go_back(seconds):
    with notebook() as client:
        take = Take(client)
        assert take.run(MODEL) == ""
        training = take.start("train(rate=0.02, grow=1.002)")
        take.listen(180, training, "nan")
        take.listen(AWAY)
        take.look_for_snapshots()
        print(take.now(), take.snapshots, take.run(f"%unrun {seconds}s"))
        print(take.run("step, float(loss)"))
        print(take.run("train(rate=0.1, steps=300)")[-30:], flush=True)
        return take.kept()


def find(ask, *after):
    with notebook() as client:
        take = Take(client)
        assert take.run(MODEL) == ""
        assert "nan" in take.run("train(rate=0.02, grow=1.002, steps=1800)", 180)
        print(take.run(ask, 300))
        *_, state = [take.run(code) for code in after]
        print(state, flush=True)
        # It may come after a word about room.
        step, loss = eval(state.splitlines()[-1])
        assert step <= 1800 and loss < 10
        return take.kept()


def break_and_undo(show, spoil, show_again):
    with notebook() as client:
        take = Take(client)
        assert take.run(MODEL) == ""
        assert "nan" not in take.run("train(rate=0.1, steps=300)")
        before, spoiled = take.run(show), take.run(spoil)
        undone, after = take.run("%unrun"), take.run(show_again)
        print(before, spoiled, undone, after, sep="\n", flush=True)
        assert before == after != spoiled
        return take.kept()


def main():
    recording = {"host": host(), "away": AWAY}
    recording["back"] = {seconds: go_back(seconds) for seconds in BACK}
    recording["find"] = {what: find(*FIND[what]) for what in FIND}
    recording["break"] = {what: break_and_undo(*BREAK[what]) for what in BREAK}
    (ROOT / "docs/recording.json").write_text(json.dumps(recording) + "\n")


if __name__ == "__main__":
    main()
