"""Runs programs on real virtax that broke for the people who wrote them, and asks unrun for
the line. Their code is fetched from where they posted it, and bugs.json only names it: it
is theirs. Usage: bench/bugs.py PART OF_HOW_MANY"""

import hashlib
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from run import RESULTS, host, notebook, seconds

# It puts the folder of `helpers` on the path.
# isort: split
from helpers import run

HERE = Path(__file__).parent
# The longest takes ten seconds without unrun.
LONGEST = 900
SEED = "import random\nimport numpy as np\nrandom.seed(0)\nnp.random.seed(0)\n"
TORCH = "import torch\ntorch.manual_seed(0)\n"
# The same program in the same machine, without unrun.
PLAIN = """
import json, os, subprocess, sys
with open("traced.py", "w") as file:
    file.write({tracer!r})
with open("asked.json", "w") as file:
    json.dump({asked!r}, file)
plain = os.environ | {{"MPLBACKEND": "Agg"}}
subprocess.run([sys.executable, "traced.py"], env=plain, check=True, capture_output=True)
with open("traced.json") as file:
    print(file.read())
"""


def fetch(site: str, number: int, sha256: str) -> str:
    """The longest piece of code in the question, as it was when it was chosen."""
    url = f"https://api.stackexchange.com/2.3/questions/{number}?site={site}&filter=withbody"
    for wait in (5, 30, 60, 0):
        try:
            with urllib.request.urlopen(url, timeout=30) as reply:
                [question] = json.load(reply)["items"]
            break
        except urllib.error.HTTPError:
            if not wait:
                raise
            time.sleep(wait)
    found = re.findall(
        r"<pre[^>]*><code[^>]*>(.*?)</code></pre>", question["body"], re.S
    )
    code = max((html.unescape(re.sub(r"<[^>]+>", "", each)) for each in found), key=len)
    if hashlib.sha256(code.encode()).hexdigest() != sha256:
        raise ValueError("the question was changed since it was chosen")
    return code


def mistake(said: str, value: str, right: dict, still: str) -> str | None:
    lines, before, after = said.splitlines(), right["before"], right["after"]
    if not any(each.startswith(f"line {right['line']}: ") for each in lines):
        return f"not line {right['line']}"
    change = (
        f"{value}: {after}" if before is None else f"{value}: {before}, then {after}"
    )
    # Of an attribute it shows the object that has it.
    if value.isidentifier() and change not in lines:
        return f"not {change}"
    return "it is still true" if still == "True" else None


def ask(client, bug: dict, code: str, condition: str) -> dict:
    seed = SEED + TORCH * ("torch" in bug["needs"])
    run(client, seed)
    ran, _ = seconds(run, client, code, LONGEST)
    took, said = seconds(run, client, f"%unrun {condition}", LONGEST)
    is_global = bug["function"] == "<module>"
    still = run(client, f"print(bool({condition}))") if is_global else ""
    asked = {"code": code, "condition": condition, "seed": seed}
    asked |= {name: bug[name] for name in ("function", "value")}
    tracer = (HERE / "traced.py").read_text()
    shown = run(client, PLAIN.format(tracer=tracer, asked=asked), LONGEST)
    assert shown.endswith("}"), shown[-500:]
    right = json.loads(shown.splitlines()[-1])
    return {
        "ran": round(ran, 2),
        "took": round(took, 2),
        "answer": said,
        "right": right,
        "wrong": mistake(said, bug["value"], right, still),
    }


def main():
    part, parts = map(int, sys.argv[1:])
    bugs = json.loads((HERE / "bugs.json").read_text())[part - 1 :: parts]
    file = RESULTS / f"bugs/{part}.jsonl"
    file.parent.mkdir(parents=True, exist_ok=True)
    times, wrong = sum(len(bug["asked"]) for bug in bugs), 0
    with file.open("w") as results:
        head = {"times": times, "host": host()}
        print(json.dumps(head), file=results, flush=True)
        for bug in bugs:
            code = fetch(bug["site"], bug["id"], bug["sha256"])
            with notebook() as client:
                if bug["needs"]:
                    run(client, f"%pip install -q {bug['needs']}", LONGEST)
                for condition in bug["asked"]:
                    line = {"site": bug["site"], "id": bug["id"], "asked": condition}
                    try:
                        line |= ask(client, bug, code, condition)
                    except Exception as error:
                        line["wrong"] = f"{type(error).__name__}: {error}"
                    wrong += bool(line["wrong"])
                    print(json.dumps(line), file=results, flush=True)
                    print(line, flush=True)
    sys.exit(f"{wrong} of {times} were wrong" if wrong else 0)


if __name__ == "__main__":
    main()
