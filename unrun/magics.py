import ast
import re
from dataclasses import dataclass

USAGE = {
    "unrun": "%unrun takes nothing, a cell number like 3, a time like 30s or 2m, or a "
    "condition like loss > 10",
    "branch": "%branch takes one name for the new branch, of at most 50 characters",
    "switch": "%switch takes the name of one branch",
    "tree": "%tree takes nothing",
}


@dataclass(frozen=True)
class Command:
    name: str
    cell: int | None = None
    seconds: float | None = None
    # What became true, in Python.
    until: str | None = None
    branch: str | None = None


def parse(code: str) -> Command | None:
    line = re.fullmatch(r"%(\w+)(?:[ \t]+(.+))?", code.strip())
    if not line or line[1] not in USAGE:
        return None
    name = line[1]
    match name, (line[2] or "").split():
        case "unrun" | "tree", []:
            return Command(name)
        case "branch" | "switch", [branch] if len(branch) <= 50:
            return Command(name, branch=branch)
        case "unrun", [when]:
            if re.fullmatch(r"[1-9]\d*", when):
                return Command(name, cell=int(when))
            if age := re.fullmatch(r"(\d+(?:\.\d+)?)([sm])", when):
                return Command(name, seconds=float(age[1]) * {"s": 1, "m": 60}[age[2]])
    if name == "unrun" and _is_condition(line[2]):
        return Command(name, until=line[2])
    raise ValueError(USAGE[name])


def _is_condition(text: str) -> bool:
    """A name alone is more likely a mistake."""
    try:
        compile(text, "<condition>", "eval")
        said = ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError):
        return False
    names = any(isinstance(part, ast.Name) for part in ast.walk(said))
    return names and not isinstance(said, ast.Name)
