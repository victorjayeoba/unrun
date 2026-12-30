"""Whether undo brings back what was there. Usage: bench/correct.py unrun|kishu

The same cells go through unrun and through Kishu, which saves the variables of a
notebook after each cell and is the closest thing to it that we know of."""

import json
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import nbformat
import requests
from jupyter_client import BlockingKernelClient, KernelManager
from jupyter_core.paths import jupyter_runtime_dir
from run import RESULTS, host

# It puts the folder of `helpers` on the path.
# isort: split
from helpers import free_port, run, start

SLEEP, DIE = "v = 2; import time; time.sleep(300)", "import os; os.kill(os.getpid(), 9)"
THREAD = """
import threading, time
ticks = []
def tick():
    while ticks is not None:
        ticks.append(1)
        time.sleep(0.1)
threading.Thread(target=tick, daemon=True).start()
"""
# What it is, a cell, the cell that is undone, a question and the right answer.
CASES = [
    ("A list", "rows = [1, 2]", "rows.append(3)", "rows", "[1, 2]"),
    (
        "A half-used generator",
        "gen = (n for n in range(10)); next(gen)",
        "next(gen); next(gen)",
        "next(gen)",
        "1",
    ),
    (
        "The next random number",
        "import random; random.seed(0); a = random.random()",
        "b = random.random()",
        "round(random.random(), 3)",
        "0.758",
    ),
    (
        "An environment variable",
        "import os; os.environ['MODE'] = 'a'",
        "os.environ['MODE'] = 'b'",
        "os.environ['MODE']",
        "'a'",
    ),
    (
        "An open file",
        "f = open('/tmp/unrun-open', 'w')",
        "f.close()",
        "f.closed",
        "False",
    ),
    (
        "A file on the disk",
        "import os, pathlib; pathlib.Path('/tmp/unrun-file').write_text('kept')",
        "os.remove('/tmp/unrun-file')",
        "open('/tmp/unrun-file').read()",
        "'kept'",
    ),
    (
        "A database in memory",
        "import sqlite3; db = sqlite3.connect(':memory:'); "
        "db.execute('create table t (x)'); db.execute('insert into t values (1)')",
        "db.execute('drop table t')",
        "db.execute('select x from t').fetchall()",
        "[(1,)]",
    ),
    (
        "A thread that still runs",
        THREAD,
        "ticks = None; time.sleep(0.5)",
        "n = len(ticks); time.sleep(1); len(ticks) > n",
        "True",
    ),
    ("A cell that still runs", "v = 1", SLEEP, "v", "1"),
    ("A kernel that died", "keep = 7", DIE, "keep", "7"),
]


class Unrun:
    @contextmanager
    def notebook(self):
        self.manager = KernelManager(kernel_name="unrun")
        self.manager.start_kernel()
        self.client = self.manager.client()
        self.client.start_channels()
        self.client.wait_for_ready(timeout=60)
        yield self.client
        self.client.stop_channels()
        self.manager.shutdown_kernel()

    def undo(self, cell):
        return run(self.client, "%unrun", 60)


class Kishu:
    """By the calls that its buttons in JupyterLab make."""

    def __init__(self):
        self.folder = Path(tempfile.mkdtemp())
        port, self.token = free_port(), "unrun"
        self.url = f"http://127.0.0.1:{port}/api"
        options = f"--no-browser --port={port} --IdentityProvider.token={self.token}"
        command = [sys.executable, "-m", "jupyter", "server", *options.split()]
        self.server = subprocess.Popen(command, cwd=self.folder)
        until = time.monotonic() + 30
        while True:
            try:
                self._ask("get", "status")
                break
            except requests.ConnectionError:
                if time.monotonic() > until:
                    raise
                time.sleep(0.2)

    def _ask(self, method, path, **options):
        headers = {"Authorization": f"token {self.token}"}
        answer = requests.request(
            method, f"{self.url}/{path}", headers=headers, timeout=60, **options
        )
        answer.raise_for_status()
        return answer.json() if answer.content else None

    @contextmanager
    def notebook(self):
        from kishu.commands import KishuCommand

        self.path = Path(tempfile.mkdtemp(dir=self.folder)) / "case.ipynb"
        nbformat.write(nbformat.v4.new_notebook(), self.path)
        where = str(self.path.relative_to(self.folder))
        session = {"path": where, "name": where, "type": "notebook"}
        session["kernel"] = {"name": "python3"}
        self.kernel = self._ask("post", "sessions", json=session)["kernel"]["id"]
        self.client = self._connect()
        begun = KishuCommand.init(self.path)
        assert begun.status == "ok", begun
        yield self.client
        self.client.stop_channels()
        self._ask("delete", f"kernels/{self.kernel}")

    def _connect(self):
        file = Path(jupyter_runtime_dir()) / f"kernel-{self.kernel}.json"
        client = BlockingKernelClient(connection_file=str(file))
        client.load_connection_file()
        client.start_channels()
        client.wait_for_ready(timeout=60)
        return client

    def undo(self, cell):
        from kishu.commands import KishuCommand

        if cell == DIE:
            # Jupyter starts a new kernel. The cell that died left nothing to undo.
            time.sleep(10)
            self.client.stop_channels()
            self.client = self._connect()
            last = KishuCommand.log_all(self.path).commit_graph[-1].commit_id
            return str(KishuCommand.checkout(self.path, last))
        if cell == SLEEP:
            self._ask("post", f"kernels/{self.kernel}/interrupt")
            time.sleep(2)
        return str(KishuCommand.undo(self.path))


def answer(tool, before, cell, question):
    with tool.notebook() as client:
        run(client, before)
        if cell in (SLEEP, DIE):
            start(client, cell)
            time.sleep(2)
        else:
            run(client, cell)
        print("  undo:", tool.undo(cell)[:300], flush=True)
        return run(tool.client, question).splitlines()[-1]


def main():
    name = sys.argv[1]
    tool, rows = {"unrun": Unrun, "kishu": Kishu}[name](), {}
    for what, before, cell, question, right in CASES:
        # An error in here is no wrong answer, and ends the run without a result.
        got = answer(tool, before, cell, question)
        rows[what] = {"right": got == right, "got": got}
        print(what, rows[what], flush=True)
    result = {"about": f"undo with {name}", "host": host(), "rows": rows}
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"correct-{name}.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
