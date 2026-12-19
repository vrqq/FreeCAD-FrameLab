"""Place constraint labels in logical screen pixels, independently of the document."""
from collections import defaultdict
from math import floor, hypot

from PySide6 import QtCore, QtGui

from .. import constraints, slvs as s
from . import constraint_view

_OPERANDS = ("ptA", "ptB", "entityA", "entityB", "entityC", "entityD")


class _Occupied:
    """Index nearby rectangles so a dense sketch doesn't scan all prior labels."""
    def __init__(self):
        self.cells = defaultdict(list)

    @staticmethod
    def _cells(rect):
        for x in range(floor(rect.left()/80), floor(rect.right()/80)+1):
            for y in range(floor(rect.top()/80), floor(rect.bottom()/80)+1):
                yield x, y

    def add(self, rect):
        for cell in self._cells(rect):
            self.cells[cell].append(rect)

    def intersects(self, rect):
        return any(rect.intersects(other) for cell in self._cells(rect)
                   for other in self.cells.get(cell, ()))


def _spans(data, paths):
    """Projected feature size accounts for zoom, foreshortening and perspective."""
    spans = {}
    for h, path in paths.items():
        if len(path) == 2:
            delta = path[1] - path[0]
            spans[h] = hypot(delta.x(), delta.y())
        else:
            bounds = QtGui.QPolygonF(path).boundingRect()
            spans[h] = max(bounds.width(), bounds.height())
    for item in data["items"]:
        if item["h"] in spans:
            for child in item["owned"]:
                spans[child] = spans[item["h"]]
    for key, helper in data.get("dimension_axes", {}).items():
        lengths = [spans[h] for h in helper["refs"] if h in spans]
        if lengths:
            spans[int(key)] = min(lengths)
    return spans


def _geometry(points, paths):
    """Keep editable vertices and edge strokes clear, including inside closed curves."""
    geometry = QtGui.QPainterPath()
    for point in points.values():
        geometry.addRect(point.x()-4, point.y()-4, 8, 8)
    for path in paths.values():
        for a, b in zip(path, path[1:]):
            geometry.moveTo(a)
            geometry.lineTo(b)
    return geometry


def arrange(labels, data, points, paths, selected, failed, overrides, previous, mode, camera_motion=False):
    """Accept a relation's badges together. Unchecked types compete for space."""
    pinned = constraint_view.KINDS.get(mode)
    show_all = mode == constraint_view.ALL
    protected = set(selected) | set(failed)
    protected.update(key[0] if isinstance(key, tuple) else key for key in overrides)
    records = {c["h"]: c for c in data["constraints"]}
    groups = defaultdict(list)
    for key in labels:
        groups[key[0] if isinstance(key, tuple) else key].append(key)

    def priority(h):
        if h in protected:
            return 0
        if show_all:
            return 1
        c = records.get(h)
        if c and c["type"] == pinned:
            return 1
        if not c or constraints.dimension_type(c["type"]):
            return 2
        return 4 if c["type"] == s.SLVS_C_POINTS_COINCIDENT else 3

    spans = {} if show_all else _spans(data, paths)
    owners = {child: item["h"] for item in data["items"] for child in item["owned"]}
    crowded_features = set()
    geometry = None if show_all or len(groups) <= 2 else _geometry(points, paths)
    occupied = _Occupied()
    accepted = {}
    markers = set()
    for h in sorted(groups, key=priority):
        rank = priority(h)
        # Even in a two-label sketch an automatic dot must yield to the
        # other relation. Explicit pins, selections and failures still win.
        automatic_dot = rank == 4
        required = rank <= 1 or (len(groups) <= 2 and not automatic_dot)
        keys = groups[h]
        c = records[h] if h in records else data["measurements"][h]["fields"]
        operands = [c[k] for k in _OPERANDS if c.get(k)]
        features = {owners.get(p, p) for p in operands}
        if automatic_dot and not features.isdisjoint(crowded_features):
            continue
        # A short post can be crowded even when the adjacent rails are long.
        sizes = [spans[p] for p in operands if p in spans]
        span = min(sizes, default=float("inf"))
        placed = []
        marker = None
        for key in keys:
            rect, _, _, anchor, _ = labels[key]
            old = previous.get(key) if camera_motion or h in protected else None
            # Use separate entry/exit thresholds to avoid blinking near a cutoff.
            minimum = max(rect.width(), (5 if automatic_dot else 2)*rect.height())
            if not required and rank > 2 and span < minimum * (1 if old else 1.25):
                break
            manual = key in overrides or str(h) in data["offsets"]
            if isinstance(key, tuple):
                manual |= str(key[1]) in data.get("operand_offsets", {}).get(str(h), {})
            if isinstance(h, str):
                manual |= bool(data["measurements"][h].get("offset"))
            if c.get("type") in (s.SLVS_C_POINTS_COINCIDENT, s.SLVS_C_AT_MIDPOINT):
                # Three edges at a corner can yield two identical coincidence
                # markers. Keep one even if alternate quadrants are available.
                marker = c["type"], round(anchor.x()), round(anchor.y())
                if not required and not manual and marker in markers:
                    break
            offset = rect.center() - anchor
            if old and not manual:
                offset = old[0].center() - old[3]
            rect.moveCenter(anchor + offset)
            gap = 2 if required else (5 if old else 9)
            if automatic_dot:
                gap += rect.height()
            if not required and rank > 2 and span < 4*rect.height():
                gap += 5

            def busy():
                area = rect.adjusted(-gap, -gap, gap, gap)
                return occupied.intersects(area) or any(area.intersects(other) for other in placed)

            crowded = busy()
            obscures = geometry is not None and not manual and geometry.intersects(rect)
            if (crowded or obscures) and not (required and manual):
                # Give an isolated marker another quadrant when an edge runs
                # behind it. Repeated incidence marks can share one visual cue.
                if manual or (crowded and not required and (
                        len(keys) == 1 or span < rect.width() * (2.5 if old else 3))):
                    break
                x, y = rect.width()/2 + gap + 5, rect.height()/2 + gap + 5
                fallback = None if crowded else rect.center()
                for dx, dy in ((-x, -y), (x, y), (-x, y), (x, -y)):
                    rect.moveCenter(anchor + QtCore.QPointF(dx, dy))
                    if busy():
                        continue
                    if geometry is None or not geometry.intersects(rect):
                        break
                    if fallback is None:
                        fallback = rect.center()
                else:
                    if fallback is not None and (required or rank == 2):
                        rect.moveCenter(fallback)
                    elif not required:
                        break
                    else:
                        while busy():
                            rect.translate(0, -rect.height()-3)
            placed.append(rect)
        if len(placed) == len(keys):
            if marker is not None:
                markers.add(marker)
            for key, rect in zip(keys, placed):
                occupied.add(rect)
                accepted[key] = labels[key]
        elif not automatic_dot:
            crowded_features.update(features)
    return accepted
