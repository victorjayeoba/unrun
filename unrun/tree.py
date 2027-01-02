from dataclasses import dataclass
from itertools import groupby

CELL_POINTS_KEPT = 21  # The last is the state now, so undo reaches back 20 cells.


@dataclass
class Point:
    id: str
    branch: str
    kind: str
    cell: int
    at: float


class Tree:
    def __init__(self):
        self._points: list[Point] = []
        # The point that each branch started from. The first one has none.
        self._branches: dict[str, str | None] = {}
        # What is said of a branch, next to its name.
        self._notes: dict[str, str] = {}

    def add(self, point: Point) -> None:
        self._points.append(point)

    def remove(self, point_id: str) -> None:
        self._points = [p for p in self._points if p.id != point_id]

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
            cells = [p for p in points if p.kind == "cell"]
            mids = [p for p in points if p.kind == "mid"]
            latest = max((p.cell for p in mids), default=0)
            kept = _thin([p for p in mids if p.cell == latest], now)
            if sum(p.cell >= latest for p in cells) >= CELL_POINTS_KEPT:
                kept = []
            gone += cells[:-CELL_POINTS_KEPT]
            # The newest is all there is of a branch that was left.
            gone += [p for p in mids if p not in kept and p is not points[-1]]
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
        return dropped

    def drop(self, branch: str, kind: str | None = None) -> list[Point]:
        """Forgets the branch's points, of one kind or all, but no branch's start."""
        origins = self._origins()
        points = [p for p in self.points(branch) if kind in (None, p.kind)]
        dropped = [p for p in points if p.id not in origins]
        self._points = [p for p in self._points if p not in dropped]
        return dropped

    def add_branch(
        self, name: str, started_from: str | None = None, note: str = ""
    ) -> None:
        self._branches[name], self._notes[name] = started_from, note

    def remove_branch(self, name: str) -> list[Point]:
        """Only one that no other started from."""
        del self._branches[name], self._notes[name]
        gone = [p for p in self._points if p.branch == name]
        self._points = [p for p in self._points if p.branch != name]
        return gone

    def branches(self) -> list[str]:
        return list(self._branches)

    def starts_a_branch(self, point_id: str) -> bool:
        return point_id in self._origins()

    def render(self, current: str) -> str:
        lines = []
        for name in self._branches:
            points, line = self.points(name), name
            if self._notes[name]:
                line += f" ({self._notes[name]})"
            if self._origin(name):
                origin, *points = points
                line += f", from {_labels([origin])}"
                if origin.branch != name:
                    line += f" of {origin.branch}"
            if len(self._branches) > 1:
                line = f"{'*' if name == current else ' '} {line}"
            lines.append(f"{line}: {_labels(points)}" if points else line)
        return "\n".join(lines)

    def _origin(self, branch: str) -> str | None:
        return self._branches.get(branch)

    def _origins(self) -> dict[str | None, str]:
        return {self._origin(name): name for name in self._branches}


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
