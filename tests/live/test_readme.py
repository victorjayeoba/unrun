"""The commands in the README, as they are there, on a server that has nothing yet."""

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

from test_lab import chrome, run_cell, use_unrun

REPO = Path(__file__).parents[2]
README = (REPO / "README.md").read_text()
PICTURE = Path("results/readme.png")


def commands(heading):
    section = README.split(f"\n### {heading}\n", 1)[1].split("\n#", 1)[0]
    return "\n".join(re.findall(r"```bash\n(.*?)```", section, re.DOTALL))


def running_server(jupyter, process, seconds=900):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        assert process.poll() is None, "the commands ended"
        if jupyter.exists():
            listed = subprocess.run(
                [jupyter, "server", "list", "--json"], capture_output=True, text=True
            )
            if listed.stdout.strip():
                return json.loads(listed.stdout.splitlines()[0])
        time.sleep(2)
    raise AssertionError("JupyterLab did not start")


def test_a_fresh_server(tmp_path):
    # GitHub has this commit only once it is pushed to main.
    here = {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"url.file://{REPO}.insteadOf",
        "GIT_CONFIG_VALUE_0": "https://github.com/victorjayeoba/unrun",
    }
    following = subprocess.Popen(
        ["bash", "-ec", commands("On a fresh server")],
        cwd=tmp_path,
        env=os.environ | here,
        start_new_session=True,
    )
    try:
        server = running_server(tmp_path / "unrun/.venv/bin/jupyter", following)

        def url(path):
            return f"{server['url']}lab{path}?token={server['token']}"

        with chrome() as context:
            said = use_unrun(context, url, PICTURE)
            page = context.pages[-1]
            run_cell(page, "%pip install -q cowsay")
            assert run_cell(page, "import cowsay; cowsay.__name__") == "'cowsay'"
    finally:
        os.killpg(following.pid, signal.SIGTERM)
        following.wait(60)
    assert said[3:] == ["back to before cell 3", "2", "2", "back to before cell 4"]
