"""Deterministic label collision solvers.

* 1D interval packer for right-edge direct labels (quadratic lane stagger).
* 2D eight-octant bubble-label router with deterministic repulsion.
* PeerFontHarmonizer enforcing ``min(peer_sizes)`` across sibling labels.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

__all__ = [
    "Label1D",
    "PlacedLabel1D",
    "Bubble",
    "LabelBox",
    "PlacedLabel2D",
    "pack_1d_intervals",
    "pack_labels_1d",
    "route_labels_2d",
    "count_overlaps_2d",
    "PeerFontHarmonizer",
]

_OCTANTS: tuple[tuple[str, float, float], ...] = (
    ("N", 0.0, -1.0),
    ("NE", 0.7071, -0.7071),
    ("E", 1.0, 0.0),
    ("SE", 0.7071, 0.7071),
    ("S", 0.0, 1.0),
    ("SW", -0.7071, 0.7071),
    ("W", -1.0, 0.0),
    ("NW", -0.7071, -0.7071),
)


@dataclass
class Label1D:
    x: float
    width: float
    text: str = ""
    priority: int = 0


@dataclass
class PlacedLabel1D:
    label: Label1D
    x: float
    y: float
    width: float
    height: float
    lane: int


@dataclass
class Bubble:
    cx: float
    cy: float
    r: float
    name: str = ""


@dataclass
class LabelBox:
    w: float
    h: float
    text: str = ""
    preferred_octant: str | None = None


@dataclass
class PlacedLabel2D:
    cx: float
    cy: float
    w: float
    h: float
    octant: str
    bubble_index: int
    text: str = ""


# --------------------------------------------------------------------------
# 1D interval packer
# --------------------------------------------------------------------------


def pack_1d_intervals(
    labels: Sequence[Label1D],
    *,
    gap: float = 3.0,
    lane_step: float = 12.0,
    curvature: float = 2.5,
    y0: float = 0.0,
    above: bool = True,
    height: float | None = None,
) -> list[PlacedLabel1D]:
    """Greedy interval-graph colouring with a quadratic lane offset.

    All labels sharing a lane have disjoint x-intervals (by construction);
    different lanes are separated vertically by ``lane_step + curvature*lane``.
    """
    if not labels:
        return []
    row_height = height if height is not None else lane_step - gap
    lane_right: list[float] = []
    assignments: list[tuple[int, PlacedLabel1D]] = []
    sign = -1.0 if above else 1.0

    ordered = sorted(enumerate(labels), key=lambda pair: (pair[1].x, -pair[1].priority))
    for original_index, label in ordered:
        left = label.x - label.width / 2.0
        right = label.x + label.width / 2.0
        lane = next(
            (i for i, occupied in enumerate(lane_right) if left >= occupied + gap),
            None,
        )
        if lane is None:
            lane = len(lane_right)
            lane_right.append(right)
        else:
            lane_right[lane] = right
        offset = (lane + 1) * lane_step + curvature * lane * lane
        placed = PlacedLabel1D(
            label=label,
            x=label.x,
            y=y0 + sign * offset,
            width=label.width,
            height=row_height,
            lane=lane,
        )
        assignments.append((original_index, placed))

    assignments.sort(key=lambda pair: pair[0])
    return [placed for _, placed in assignments]


pack_labels_1d = pack_1d_intervals


# --------------------------------------------------------------------------
# 2D eight-octant router
# --------------------------------------------------------------------------


def _rect_overlap_area(
    ax: float, ay: float, aw: float, ah: float,
    bx: float, by: float, bw: float, bh: float,
) -> float:
    dx = (aw + bw) / 2.0 - abs(ax - bx)
    dy = (ah + bh) / 2.0 - abs(ay - by)
    if dx <= 0 or dy <= 0:
        return 0.0
    return dx * dy


def _clamp_center(
    cx: float, cy: float, w: float, h: float, canvas: tuple[float, float, float, float]
) -> tuple[float, float]:
    x0, y0, x1, y1 = canvas
    return (
        max(x0 + w / 2.0, min(x1 - w / 2.0, cx)),
        max(y0 + h / 2.0, min(y1 - h / 2.0, cy)),
    )


def route_labels_2d(
    bubbles: Sequence[Bubble],
    labels: Sequence[LabelBox],
    *,
    canvas: tuple[float, float, float, float] = (0.0, 0.0, 960.0, 540.0),
    gap: float = 6.0,
    iterations: int = 200,
) -> list[PlacedLabel2D]:
    """Route one label per bubble into the least-colliding of 8 octants."""
    count = min(len(bubbles), len(labels))
    if count == 0:
        return []

    placed: list[PlacedLabel2D] = []
    order = sorted(range(count), key=lambda i: -bubbles[i].r)
    for i in order:
        bubble, box = bubbles[i], labels[i]
        pref = box.preferred_octant
        best: PlacedLabel2D | None = None
        best_penalty = float("inf")
        for octant, dx, dy in _OCTANTS:
            distance = bubble.r + gap + max(box.w, box.h) / 2.0
            cx, cy = _clamp_center(
                bubble.cx + dx * distance,
                bubble.cy + dy * distance,
                box.w,
                box.h,
                canvas,
            )
            penalty = 0.0
            for other in bubbles:
                if other.cx == bubble.cx and other.cy == bubble.cy:
                    continue
                d = math.hypot(cx - other.cx, cy - other.cy)
                penalty += max(0.0, other.r + max(box.w, box.h) / 2.0 + gap - d) * 4.0
            for other in placed:
                penalty += _rect_overlap_area(
                    cx, cy, box.w, box.h, other.cx, other.cy, other.w, other.h
                ) * 3.0
            if pref and octant != pref:
                penalty += 3.0
            penalty += abs(cx - (bubble.cx + dx * distance)) * 0.01
            penalty += abs(cy - (bubble.cy + dy * distance)) * 0.01
            if penalty < best_penalty:
                best_penalty = penalty
                best = PlacedLabel2D(
                    cx, cy, box.w, box.h, octant, i, box.text
                )
        assert best is not None
        placed.append(best)

    # Deterministic repulsion: push overlapping labels / labels-in-bubbles apart.
    for _ in range(iterations):
        moved = False
        for a in range(len(placed)):
            for b in range(a + 1, len(placed)):
                p, q = placed[a], placed[b]
                if _rect_overlap_area(p.cx, p.cy, p.w, p.h, q.cx, q.cy, q.w, q.h) <= 0:
                    continue
                dx, dy = q.cx - p.cx, q.cy - p.cy
                if abs(dx) < 1e-9 and abs(dy) < 1e-9:
                    dx, dy = 1.0, 0.0
                overlap_x = (p.w + q.w) / 2.0 - abs(dx)
                overlap_y = (p.h + q.h) / 2.0 - abs(dy)
                push = (min(overlap_x, overlap_y) / 2.0) + gap / 2.0
                if overlap_x <= overlap_y:
                    nx, ny = math.copysign(1.0, dx), 0.0
                else:
                    nx, ny = 0.0, math.copysign(1.0, dy)
                p.cx -= nx * push
                p.cy -= ny * push
                q.cx += nx * push
                q.cy += ny * push
                p.cx, p.cy = _clamp_center(p.cx, p.cy, p.w, p.h, canvas)
                q.cx, q.cy = _clamp_center(q.cx, q.cy, q.w, q.h, canvas)
                moved = True
        for idx, label in enumerate(placed):
            bubble = bubbles[label.bubble_index]
            d = math.hypot(label.cx - bubble.cx, label.cy - bubble.cy)
            needed = bubble.r + max(label.w, label.h) / 2.0 + gap
            if d < needed:
                nx, ny = (
                    (label.cx - bubble.cx) / d,
                    (label.cy - bubble.cy) / d,
                ) if d > 1e-9 else (1.0, 0.0)
                label.cx = bubble.cx + nx * needed
                label.cy = bubble.cy + ny * needed
                label.cx, label.cy = _clamp_center(
                    label.cx, label.cy, label.w, label.h, canvas
                )
                moved = True
        if not moved:
            break

    # Restore input order (router processed bubbles largest-first).
    by_index = {p.bubble_index: p for p in placed}
    return [by_index[i] for i in range(count)]


def count_overlaps_2d(placed: Sequence[PlacedLabel2D]) -> int:
    count = 0
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            p, q = placed[i], placed[j]
            if _rect_overlap_area(p.cx, p.cy, p.w, p.h, q.cx, q.cy, q.w, q.h) > 0:
                count += 1
    return count


# --------------------------------------------------------------------------
# Peer font harmonization
# --------------------------------------------------------------------------


class PeerFontHarmonizer:
    """Clamp every peer label to ``min(peer_sizes)`` (schema floor 6.5pt)."""

    HARD_FLOOR_PT = 6.5

    @classmethod
    def harmonize(cls, sizes: Sequence[float]) -> list[float]:
        if not sizes:
            return []
        target = max(cls.HARD_FLOOR_PT, min(float(s) for s in sizes))
        return [target for _ in sizes]

    @classmethod
    def harmonize_groups(
        cls, groups: Sequence[Sequence[Any]]
    ) -> list[list[Any]]:
        """Harmonize groups of ``DualScriptRun``-like objects via ``size_pt``."""
        result: list[list[Any]] = []
        all_sizes = [r.size_pt for group in groups for r in group]
        target = cls.harmonize(all_sizes)[0] if all_sizes else cls.HARD_FLOOR_PT
        for group in groups:
            for run in group:
                run.size_pt = max(cls.HARD_FLOOR_PT, float(target))
                if getattr(run, "script", None) == "CJK":
                    run.italic = False
            result.append(list(group))
        return result

    @classmethod
    def harmonize_nodes(cls, nodes: Sequence[Any]) -> list[Any]:
        """Harmonize all runs inside peer ``SceneNode`` textboxes."""
        runs: list[Any] = []
        for node in nodes:
            for para in getattr(node, "paragraphs", None) or []:
                runs.extend(para.runs)
        target = cls.harmonize([r.size_pt for r in runs])[0] if runs else cls.HARD_FLOOR_PT
        for run in runs:
            run.size_pt = max(cls.HARD_FLOOR_PT, float(target))
            if getattr(run, "script", None) == "CJK":
                run.italic = False
        return list(nodes)
