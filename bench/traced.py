"""Says which line of a program made a condition true the last time, as Python's own tracer
sees it. bench/bugs.py runs it in a plain Python, and compares what unrun says with it."""

import copy
import json
import sys
from pathlib import Path

PROGRAM = "program.py"


def trace(code: str, function: str, value: str, condition: str, names: dict) -> dict:
    """The line in that function, and the value before and after it. Nothing when it never
    became true."""
    asked, what = (compile(each, "<asked>", "eval") for each in (condition, value))
    found, was, lines, before = {}, False, {}, {}

    def see(frame, event, _):
        nonlocal found, was
        here, now = id(frame), _eval(what, frame)
        true = _eval(asked, frame)
        if true is not None:
            if true and not was and here in lines:
                texts = [
                    None if each is None else text(each) for each in (before[here], now)
                ]
                found = {"line": lines[here], "before": texts[0], "after": texts[1]}
            was = bool(true)
        lines[here], before[here] = frame.f_lineno, _copy(now)
        return see

    def enter(frame, event, _):
        if (frame.f_code.co_filename, frame.f_code.co_name) != (PROGRAM, function):
            return None
        lines.pop(id(frame), None)
        return see

    program = compile(code, PROGRAM, "exec")
    sys.settrace(enter)
    try:
        exec(program, names)
    except Exception as error:
        found["error"] = f"{type(error).__name__}: {error}"
    finally:
        sys.settrace(None)
    return found


def _eval(what, frame):
    try:
        return eval(what, frame.f_globals, frame.f_locals)
    except Exception:
        return None


def _copy(value):
    """What the next line changes in place has to stay as it is now."""
    return value.detach().clone() if hasattr(value, "detach") else copy.deepcopy(value)


def text(value) -> str:
    """As unrun writes it."""
    if getattr(value, "shape", None) == ():
        value = value.item()
    said = f"{value:.4g}" if isinstance(value, float) else " ".join(str(value).split())
    return said if len(said) <= 60 else f"{said[:57]}..."


if __name__ == "__main__":
    asked = json.loads(Path("asked.json").read_text())
    names = {"__name__": "__main__"}
    exec(asked.pop("seed"), names)
    with open("traced.json", "w") as file:
        json.dump(trace(**asked, names=names), file)
