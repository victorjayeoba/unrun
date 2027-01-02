import ast
import re
from dataclasses import dataclass

# As many copies run side by side.
MOST_FIXES = 8
USAGE = {
    "unrun": "%unrun takes nothing, a cell number like 3, a time like 30s or 2m, or a "
    "condition like loss > 10",
    "branch": "%branch takes one name for the new branch, of at most 50 characters",
    "switch": "%switch takes the name of one branch",
    "tree": "%tree takes nothing",
    "try": "%%try takes a condition like loss > 10, and on the lines below it up to "
    f"{MOST_FIXES} fixes like lr = lr / 10",
}


@dataclass(frozen=True)
class Command:
    name: str
    cell: int | None = None
    seconds: float | None = None
    # What became true, in Python.
    until: str | None = None
    branch: str | None = None
    fixes: tuple[str, ...] = ()


def parse(code: str) -> Command | None:
    first, _, rest = code.strip().partition("\n")
    if line := re.fullmatch(r"%%try(?:\s+(.+))?", first):
        fixes = _statements(rest)
        if line[1] and _is_condition(line[1]) and 0 < len(fixes) <= MOST_FIXES:
            return Command("try", until=line[1], fixes=fixes)
        raise ValueError(USAGE["try"])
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


def _statements(code: str) -> tuple[str, ...]:
    """Each with all of its lines. Those that share a line stay together."""
    try:
        parts = ast.parse(code).body
    except (SyntaxError, ValueError):
        return ()
    places: list[list[int]] = []
    for part in parts:
        above = [each.lineno for each in getattr(part, "decorator_list", [])]
        start = min([part.lineno, *above])
        if places and start <= places[-1][1]:
            places[-1][1] = part.end_lineno
        else:
            places.append([start, part.end_lineno])
    lines = code.splitlines()
    return tuple("\n".join(lines[start - 1 : end]) for start, end in places)


def _is_condition(text: str) -> bool:
    """A name alone is more likely a mistake."""
    try:
        compile(text, "<condition>", "eval")
        said = ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError):
        return False
    names = any(isinstance(part, ast.Name) for part in ast.walk(said))
    return names and not isinstance(said, ast.Name)
