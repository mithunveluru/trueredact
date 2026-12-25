"""Plain geometry for the detector: painted regions, how much they cover, an index.

Pure Python with no PyMuPDF, so every rule here can be tested with bare numbers.
"""

from collections.abc import Iterable
from math import floor

BBox = tuple[float, float, float, float]
Point = tuple[float, float]

_MAX_ROWS = 64


def area(box: BBox) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def intersect(a: BBox, b: BBox) -> BBox | None:
    box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    if box[0] >= box[2] or box[1] >= box[3]:
        return None
    return box


def union(boxes: Iterable[BBox]) -> BBox:
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return (min(x0), min(y0), max(x1), max(y1))


def coverage(inner: BBox, outer: BBox) -> float:
    """Fraction of `inner` that lies inside `outer`, in 0..1. A box with no area
    has nothing to cover, so it returns 0.0."""
    size = area(inner)
    if size <= 0.0:
        return 0.0
    overlap = intersect(inner, outer)
    return area(overlap) / size if overlap else 0.0


class Region:
    """The inside of a filled path, holes included.

    Kept as edges sorted into rows, so asking about one point looks only at the
    edges beside it. A chart with thousands of bars in one path stays cheap.
    """

    __slots__ = ("_even_odd", "_height", "_polygons", "_rows", "bbox", "size")

    def __init__(self, polygons: list[list[Point]], even_odd: bool) -> None:
        self._polygons = polygons
        self._even_odd = even_odd
        self._rows: list[list[tuple[float, float, float, float, int]]] | None = None
        points = [p for polygon in polygons for p in polygon]
        self.size = len(points)
        self.bbox = union((x, y, x, y) for x, y in points)
        self._height = 0.0

    def _build(self) -> list[list[tuple[float, float, float, float, int]]]:
        count = max(1, min(_MAX_ROWS, self.size // 4))
        rows: list[list[tuple[float, float, float, float, int]]] = [
            [] for _ in range(count)
        ]
        top = self.bbox[1]
        self._height = max((self.bbox[3] - top) / count, 1e-9)
        for polygon in self._polygons:
            previous = polygon[-1]
            for point in polygon:
                (ax, ay), (bx, by) = previous, point
                previous = point
                if ay == by:
                    continue
                edge = (ax, ay, bx, by, 1) if ay < by else (bx, by, ax, ay, -1)
                first = min(count - 1, int((edge[1] - top) / self._height))
                last = min(count - 1, int((edge[3] - top) / self._height))
                for row in range(first, last + 1):
                    rows[row].append(edge)
        self._polygons = []
        self._rows = rows
        return rows

    def cost(self, y: float) -> int:
        rows = self._rows if self._rows is not None else self._build()
        return len(
            rows[max(0, min(len(rows) - 1, int((y - self.bbox[1]) / self._height)))]
        )

    def contains(self, x: float, y: float) -> bool:
        box = self.bbox
        if not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
            return False
        rows = self._rows if self._rows is not None else self._build()
        winding = crossings = 0
        for ax, ay, bx, by, step in rows[
            min(len(rows) - 1, int((y - box[1]) / self._height))
        ]:
            if ay <= y < by and ax + (y - ay) / (by - ay) * (bx - ax) > x:
                winding += step
                crossings += 1
        return bool(crossings % 2 if self._even_odd else winding)


class Grid:
    """Which boxes are near this one? Built once per page, asked once per character."""

    CELL = 24.0
    _MANY_CELLS = 64

    def __init__(self) -> None:
        self._cells: dict[tuple[int, int], list[int]] = {}
        self._large: list[int] = []

    def _range(self, box: BBox) -> tuple[int, int, int, int]:
        c = self.CELL
        return (
            floor(box[0] / c),
            floor(box[1] / c),
            floor(box[2] / c),
            floor(box[3] / c),
        )

    def add(self, index: int, box: BBox) -> None:
        x0, y0, x1, y1 = self._range(box)
        if (x1 - x0 + 1) * (y1 - y0 + 1) > self._MANY_CELLS:
            self._large.append(index)
            return
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                self._cells.setdefault((cx, cy), []).append(index)

    def lists(self, box: BBox) -> list[list[int]]:
        """The stored lists that may touch `box`. An index can appear in several."""
        x0, y0, x1, y1 = self._range(box)
        found = [self._large] if self._large else []
        if (x1 - x0 + 1) * (y1 - y0 + 1) > len(self._cells):
            return found + [
                v
                for (x, y), v in self._cells.items()
                if x0 <= x <= x1 and y0 <= y <= y1
            ]
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                cell = self._cells.get((cx, cy))
                if cell:
                    found.append(cell)
        return found
