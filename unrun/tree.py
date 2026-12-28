import json
import logging
from dataclasses import asdict, dataclass
from itertools import groupby
from pathlib import Path

log = logging.getLogger("unrun")

CELL_POINTS_KEPT = 20


@dataclass
class Point:
    id: str
    branch: str
    kind: str
    cell: int
    at: float


class Tree:
    def __init__(self, path: Path):
        self._path = path
        self._points: list[Point] = []
        self._branches: dict[str, dict] = {}
        if path.exists():
            saved = json.loads(path.read_text())
            self._points = [Point(**point) for point in saved["points"]]
            self._branches = saved["branches"]

    def add(self, point: Point) -> None:
        self._points.append(point)
        self._save()

    def remove(self, point_id: str) -> None:
        self._points = [p for p in self._points if p.id != point_id]
        self._save()

    def points(self, branch: str) -> list[Point]:
        """The branch's points, oldest first, from the point it started from."""
        origin = self._origin(branch)
        return [p for p in self._points if p.branch == branch or p.id == origin]

    def before_cell(self, branch: str, cell: int) -> Point | None:
        points = reversed(self.points(branch))
        return next((p for p in points if (p.kind, p.cell) == ("cell", cell - 1)), None)

    def older_than(self, branch: str, seconds: float, now: float) -> Point | None:
        points = reversed(self.points(branch))
        return next((p for p in points if p.at <= now - seconds), None)

    def to_remove(self, now: float) -> list[Point]:
        gone = []
        for branch in {p.branch: None for p in self._points}:
            points = self.points(branch)
            latest = max(p.cell for p in points)
            mids = [p for p in points if p.kind == "mid"]
            kept = _thin([p for p in mids if p.cell == latest], now)
            gone += [p for p in points if p.kind == "cell"][:-CELL_POINTS_KEPT]
            gone += [p for p in mids if p not in kept]
        origins = self._origins()
        return [p for p in gone if p.id not in origins]

    def drop_after(self, branch: str, point_id: str) -> list[Point]:
        points = self.points(branch)
        later = points[[p.id for p in points].index(point_id) + 1 :]
        origins = self._origins()
        for point in later:
            if point.id in origins:
                point.branch = origins[point.id]
        dropped = [p for p in later if p.id not in origins]
        self._points = [p for p in self._points if p not in dropped]
        self._save()
        return dropped

    def set_branch(
        self, name: str, machine: str, started_from: str | None = None
    ) -> None:
        """Without `started_from`, a branch keeps the one it has."""
        origin = started_from or self._origin(name)
        self._branches[name] = {"machine": machine, "started_from": origin}
        self._save()

    def branches(self) -> dict[str, str]:
        return {name: branch["machine"] for name, branch in self._branches.items()}

    def render(self) -> str:
        lines = []
        for name in self._branches:
            points = self.points(name)
            if self._origin(name):
                origin, *points = points
                name += f", from {_labels([origin])}"
            lines.append(f"{name}: {_labels(points)}" if points else name)
        return "\n".join(lines)

    def _origin(self, branch: str) -> str | None:
        return self._branches.get(branch, {}).get("started_from")

    def _origins(self) -> dict[str | None, str]:
        return {self._origin(name): name for name in self._branches}

    def _save(self) -> None:
        saved = {
            "points": [asdict(p) for p in self._points],
            "branches": self._branches,
        }
        # Written aside first, so a crash halfway cannot lose the whole tree.
        new = self._path.with_suffix(".new")
        try:
            new.write_text(json.dumps(saved))
            new.replace(self._path)
        except OSError as error:
            log.warning("could not save the points: %s", error)


def _thin(points: list[Point], now: float) -> list[Point]:
    kept: dict = {}
    for point in points:
        age = now - point.at
        if age <= 60:
            slot = point.id
        elif age < 660:
            slot = ("minute", point.at // 60)
        else:
            slot = ("ten minutes", point.at // 600)
        kept.setdefault(slot, point)
    return list(kept.values())


def _labels(points: list[Point]) -> str:
    labels = []
    for (kind, cell), group in groupby(points, key=lambda p: (p.kind, p.cell)):
        if kind == "mid":
            labels.append(f"{len(list(group))} inside cell {cell}")
        else:
            labels.append(f"cell {cell}" if cell else "start")
    return ", ".join(labels)
