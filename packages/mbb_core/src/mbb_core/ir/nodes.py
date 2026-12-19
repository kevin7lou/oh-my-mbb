"""Canonical Scene-Graph IR node model.

Every dataclass knows how to serialize to (and rehydrate from) the exact shape
described by ``schemas/scene-graph-ir.schema.json``.  Builder helpers emit the
native OpenXML-friendly node kinds used by the downstream targets.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from ..contracts import merkle_sha256, validate

__all__ = [
    "SCHEMA_VERSION",
    "FRAME_PT",
    "Canvas",
    "FramePt",
    "DualScriptRun",
    "Paragraph",
    "PathCommand",
    "ChartSeries",
    "NativeChartPayload",
    "SceneNode",
    "SceneSlide",
    "SceneDeck",
    "rect",
    "round_tile",
    "hairline_rule",
    "oval",
    "block_arc",
    "bezier_path",
    "textbox",
    "native_chart_slot",
    "group",
    "paragraph",
]

SCHEMA_VERSION = "oh-my-mbb.scene-graph.v1"
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

_FRAME_ASPECT_PT: dict[str, tuple[float, float]] = {
    "16:9": (960.0, 540.0),
    "4:3": (720.0, 540.0),
    "1:1": (540.0, 540.0),
}


def _hex(value: str | None, *, allow_none: bool = True) -> str | None:
    if value is None:
        if allow_none:
            return None
        raise ValueError("Hex colour is required")
    if not _HEX_RE.match(value):
        raise ValueError(f"Invalid hex colour {value!r}; expected #rrggbb")
    return value


# --------------------------------------------------------------------------
# Value objects
# --------------------------------------------------------------------------


@dataclass
class FramePt:
    x: float
    y: float
    w: float
    h: float

    def __post_init__(self) -> None:
        self.x = float(self.x)
        self.y = float(self.y)
        self.w = max(0.0, float(self.w))
        self.h = max(0.0, float(self.h))

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def to_dict(self) -> dict[str, float]:
        # FramePt has additionalProperties:false in the schema -> no extra keys.
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FramePt":
        return cls(data["x"], data["y"], data["w"], data["h"])


@dataclass
class DualScriptRun:
    text: str
    script: str
    latin_font: str
    ea_font: str
    size_pt: float
    color_hex: str
    bold: bool = False
    italic: bool = False
    tracking_em: float = 0.0

    def __post_init__(self) -> None:
        if self.script not in ("LATIN_NUMERAL", "CJK"):
            raise ValueError(f"Invalid script {self.script!r}")
        # Constitution §4.2 + schema allOf: CJK faux-italic is an absolute ban.
        if self.script == "CJK":
            self.italic = False
        self.size_pt = max(6.5, float(self.size_pt))
        self.color_hex = str(_hex(self.color_hex, allow_none=False))
        self.tracking_em = float(self.tracking_em)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "script": self.script,
            "latin_font": self.latin_font,
            "ea_font": self.ea_font,
            "size_pt": self.size_pt,
            "bold": bool(self.bold),
            "italic": bool(self.italic),
            "color_hex": self.color_hex,
            "tracking_em": self.tracking_em,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DualScriptRun":
        return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})


@dataclass
class Paragraph:
    runs: list[DualScriptRun] = field(default_factory=list)
    align: str = "LEFT"
    leading_mult: float = 1.35
    space_before_pt: float = 0.0

    def __post_init__(self) -> None:
        if self.align not in ("LEFT", "CENTER", "RIGHT"):
            raise ValueError(f"Invalid paragraph alignment {self.align!r}")
        self.runs = [to_run(r) for r in self.runs]

    def to_dict(self) -> dict[str, Any]:
        return {
            "align": self.align,
            "leading_mult": self.leading_mult,
            "space_before_pt": self.space_before_pt,
            "runs": [run.to_dict() for run in self.runs],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Paragraph":
        return cls(
            runs=[DualScriptRun.from_dict(r) for r in data.get("runs", [])],
            align=data.get("align", "LEFT"),
            leading_mult=data.get("leading_mult", 1.35),
            space_before_pt=data.get("space_before_pt", 0.0),
        )


@dataclass
class PathCommand:
    cmd: str
    pts: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.cmd not in ("M", "L", "C", "Z"):
            raise ValueError(f"Invalid path command {self.cmd!r}")
        if self.cmd == "M" and len(self.pts) < 2:
            raise ValueError("M command needs at least an (x, y) pair")
        if self.cmd == "L" and len(self.pts) < 2:
            raise ValueError("L command needs at least an (x, y) pair")
        if self.cmd == "C" and len(self.pts) < 6:
            raise ValueError("C command needs 6 coordinates")
        self.pts = [float(p) for p in self.pts]

    def to_dict(self) -> dict[str, Any]:
        return {"cmd": self.cmd, "pts": list(self.pts)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PathCommand":
        return cls(data["cmd"], list(data.get("pts", [])))


@dataclass
class ChartSeries:
    name: str
    values: list[float | None]
    color_hex: str
    number_format: str | None = None

    def __post_init__(self) -> None:
        self.color_hex = str(_hex(self.color_hex, allow_none=False))
        self.values = [None if v is None else float(v) for v in self.values]

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "values": list(self.values),
            "color_hex": self.color_hex,
        }
        if self.number_format is not None:
            out["number_format"] = self.number_format
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChartSeries":
        return cls(
            name=data["name"],
            values=list(data["values"]),
            color_hex=data["color_hex"],
            number_format=data.get("number_format"),
        )


@dataclass
class NativeChartPayload:
    chart_kind: str
    categories: list[str]
    series: list[ChartSeries] = field(default_factory=list)

    _KINDS = (
        "bar_clustered",
        "column_clustered",
        "column_stacked_100",
        "line",
        "xy_scatter",
    )

    def __post_init__(self) -> None:
        if self.chart_kind not in self._KINDS:
            raise ValueError(f"Invalid chart kind {self.chart_kind!r}")
        self.series = [to_series(s) for s in self.series]

    def to_dict(self) -> dict[str, Any]:
        return {
            "chart_kind": self.chart_kind,
            "categories": list(self.categories),
            "series": [s.to_dict() for s in self.series],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NativeChartPayload":
        return cls(
            chart_kind=data["chart_kind"],
            categories=list(data.get("categories", [])),
            series=[ChartSeries.from_dict(s) for s in data.get("series", [])],
        )


def to_run(value: DualScriptRun | dict[str, Any]) -> DualScriptRun:
    return value if isinstance(value, DualScriptRun) else DualScriptRun.from_dict(value)


def to_series(value: ChartSeries | dict[str, Any]) -> ChartSeries:
    return value if isinstance(value, ChartSeries) else ChartSeries.from_dict(value)


def to_command(value: PathCommand | dict[str, Any]) -> PathCommand:
    return value if isinstance(value, PathCommand) else PathCommand.from_dict(value)


def to_paragraph(value: Paragraph | dict[str, Any]) -> Paragraph:
    return value if isinstance(value, Paragraph) else Paragraph.from_dict(value)


def to_node(value: "SceneNode | dict[str, Any]") -> "SceneNode":
    return value if isinstance(value, SceneNode) else SceneNode.from_dict(value)


# --------------------------------------------------------------------------
# SceneNode
# --------------------------------------------------------------------------


@dataclass
class SceneNode:
    name: str
    kind: str
    frame: FramePt
    fill_hex: str | None = None
    fill_opacity: float = 1.0
    stroke_hex: str | None = None
    stroke_width_pt: float = 0.0
    stroke_dash: str = "solid"
    corner_radius_pt: float | None = None
    ooxml_round_adj: int | None = None
    arc_params: dict[str, float] | None = None
    path_commands: list[PathCommand] | None = None
    arrow_end: str = "none"
    paragraphs: list[Paragraph] | None = None
    valign: str = "TOP"
    word_wrap: bool = True
    native_chart: NativeChartPayload | None = None
    children: list["SceneNode"] | None = None
    arrow_start: str = "none"
    rotation_deg: float = 0.0
    data_metric: dict[str, Any] | None = None

    _KINDS = (
        "group",
        "rect",
        "round_tile",
        "hairline_rule",
        "oval",
        "block_arc",
        "bezier_path",
        "textbox",
        "native_chart_slot",
        "svg_icon",
    )

    def __post_init__(self) -> None:
        if self.kind not in self._KINDS:
            raise ValueError(f"Invalid node kind {self.kind!r}")
        self.frame = as_frame(self.frame)
        self.fill_hex = _hex(self.fill_hex)
        self.stroke_hex = _hex(self.stroke_hex)
        self.fill_opacity = max(0.0, min(1.0, float(self.fill_opacity)))
        self.stroke_width_pt = max(0.0, float(self.stroke_width_pt))
        if self.stroke_dash not in ("solid", "dashed", "dotted"):
            raise ValueError(f"Invalid stroke dash {self.stroke_dash!r}")
        if self.arrow_end not in ("none", "triangle", "open"):
            raise ValueError(f"Invalid arrow end {self.arrow_end!r}")
        if self.arrow_start not in ("none", "triangle", "open"):
            raise ValueError(f"Invalid arrow start {self.arrow_start!r}")
        self.rotation_deg = float(self.rotation_deg)
        if self.data_metric is not None:
            self.data_metric = dict(self.data_metric)
            if "raw_value" not in self.data_metric or "axis" not in self.data_metric:
                raise ValueError("data_metric requires raw_value and axis")
            if self.data_metric["axis"] not in ("width", "height", "area", "x", "y"):
                raise ValueError(f"Invalid data_metric axis {self.data_metric['axis']!r}")
            if "scale_span" in self.data_metric and self.data_metric["scale_span"] <= 0:
                raise ValueError("data_metric scale_span must be positive")
        if self.corner_radius_pt is not None:
            self.corner_radius_pt = max(0.0, float(self.corner_radius_pt))
        if self.ooxml_round_adj is not None:
            self.ooxml_round_adj = max(0, min(50000, int(self.ooxml_round_adj)))
        if self.arc_params is not None:
            self.arc_params = dict(self.arc_params)
            self.arc_params["inner_ratio"] = max(
                0.0, min(0.95, float(self.arc_params.get("inner_ratio", 0.6)))
            )
            self.arc_params["start_deg"] = float(self.arc_params.get("start_deg", 0.0))
            self.arc_params["end_deg"] = float(self.arc_params.get("end_deg", 360.0))
        if self.path_commands is not None:
            self.path_commands = [to_command(c) for c in self.path_commands]
        if self.paragraphs is not None:
            self.paragraphs = [to_paragraph(p) for p in self.paragraphs]
        if self.valign not in ("TOP", "MIDDLE", "BOTTOM"):
            raise ValueError(f"Invalid vertical alignment {self.valign!r}")
        self.word_wrap = bool(self.word_wrap)
        self.native_chart = (
            self.native_chart
            if isinstance(self.native_chart, NativeChartPayload) or self.native_chart is None
            else NativeChartPayload.from_dict(self.native_chart)
        )
        if self.children is not None:
            self.children = [to_node(c) for c in self.children]

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "frame": self.frame.to_dict(),
            "fill_opacity": self.fill_opacity,
            "stroke_width_pt": self.stroke_width_pt,
            "stroke_dash": self.stroke_dash,
            "arrow_end": self.arrow_end,
            "arrow_start": self.arrow_start,
            "rotation_deg": self.rotation_deg,
            "valign": self.valign,
            "word_wrap": self.word_wrap,
        }
        if self.data_metric is not None:
            out["data_metric"] = dict(self.data_metric)
        if self.fill_hex is not None:
            out["fill_hex"] = self.fill_hex
        if self.stroke_hex is not None:
            out["stroke_hex"] = self.stroke_hex
        if self.corner_radius_pt is not None:
            out["corner_radius_pt"] = self.corner_radius_pt
        if self.ooxml_round_adj is not None:
            out["ooxml_round_adj"] = self.ooxml_round_adj
        if self.arc_params is not None:
            out["arc_params"] = dict(self.arc_params)
        if self.path_commands is not None:
            out["path_commands"] = [c.to_dict() for c in self.path_commands]
        if self.paragraphs is not None:
            out["paragraphs"] = [p.to_dict() for p in self.paragraphs]
        if self.native_chart is not None:
            out["native_chart"] = self.native_chart.to_dict()
        if self.children is not None:
            out["children"] = [c.to_dict() for c in self.children]
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SceneNode":
        kwargs: dict[str, Any] = {
            "name": data["name"],
            "kind": data["kind"],
            "frame": FramePt.from_dict(data["frame"]),
        }
        if "fill_hex" in data:
            kwargs["fill_hex"] = data["fill_hex"]
        if "stroke_hex" in data:
            kwargs["stroke_hex"] = data["stroke_hex"]
        for key in (
            "fill_opacity",
            "stroke_width_pt",
            "stroke_dash",
            "corner_radius_pt",
            "ooxml_round_adj",
            "arc_params",
            "arrow_end",
            "arrow_start",
            "rotation_deg",
            "data_metric",
            "valign",
            "word_wrap",
        ):
            if key in data:
                kwargs[key] = data[key]
        if "path_commands" in data:
            kwargs["path_commands"] = [PathCommand.from_dict(c) for c in data["path_commands"]]
        if "paragraphs" in data:
            kwargs["paragraphs"] = [Paragraph.from_dict(p) for p in data["paragraphs"]]
        if "native_chart" in data:
            kwargs["native_chart"] = NativeChartPayload.from_dict(data["native_chart"])
        if "children" in data:
            kwargs["children"] = [cls.from_dict(c) for c in data["children"]]
        return cls(**kwargs)

    # -- convenience classmethods -----------------------------------------
    @classmethod
    def rect(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return rect(*args, **kwargs)

    @classmethod
    def round_tile(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return round_tile(*args, **kwargs)

    @classmethod
    def hairline_rule(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return hairline_rule(*args, **kwargs)

    @classmethod
    def oval(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return oval(*args, **kwargs)

    @classmethod
    def block_arc(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return block_arc(*args, **kwargs)

    @classmethod
    def bezier_path(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return bezier_path(*args, **kwargs)

    @classmethod
    def textbox(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return textbox(*args, **kwargs)

    @classmethod
    def native_chart_slot(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return native_chart_slot(*args, **kwargs)

    @classmethod
    def group(cls, *args: Any, **kwargs: Any) -> "SceneNode":
        return group(*args, **kwargs)


# --------------------------------------------------------------------------
# Canvas / Slide / Deck
# --------------------------------------------------------------------------


@dataclass
class Canvas:
    aspect_ratio: str
    width_pt: float
    height_pt: float
    ground_hex: str = "#FFFFFF"

    def __post_init__(self) -> None:
        if self.aspect_ratio not in _FRAME_ASPECT_PT:
            raise ValueError(f"Unsupported aspect ratio {self.aspect_ratio!r}")
        self.width_pt = float(self.width_pt)
        self.height_pt = float(self.height_pt)
        if self.width_pt <= 0 or self.height_pt <= 0:
            raise ValueError("Canvas dimensions must be positive")
        self.ground_hex = str(_hex(self.ground_hex, allow_none=False))

    @classmethod
    def from_aspect(cls, aspect_ratio: str, ground_hex: str = "#FFFFFF") -> "Canvas":
        w, h = _FRAME_ASPECT_PT[aspect_ratio]
        return cls(aspect_ratio, w, h, ground_hex)

    def to_dict(self) -> dict[str, Any]:
        return {
            "aspect_ratio": self.aspect_ratio,
            "width_pt": self.width_pt,
            "height_pt": self.height_pt,
            "ground_hex": self.ground_hex,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Canvas":
        return cls(
            data["aspect_ratio"],
            data["width_pt"],
            data["height_pt"],
            data["ground_hex"],
        )


FRAME_PT = _FRAME_ASPECT_PT  # backwards-friendly alias for aspect frame sizes


@dataclass
class SceneSlide:
    slide_id: str
    slide_number: int
    nodes: list[SceneNode] = field(default_factory=list)
    background_hex: str | None = None
    speaker_notes: str | None = None
    merkle_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.slide_number < 1:
            raise ValueError("slide_number must be >= 1")
        self.background_hex = _hex(self.background_hex)
        self.nodes = [to_node(n) for n in self.nodes]

    def _merkle_payload(self) -> dict[str, Any]:
        return {
            "slide_id": self.slide_id,
            "slide_number": self.slide_number,
            "background_hex": self.background_hex,
            "speaker_notes": self.speaker_notes,
            "nodes": [n.to_dict() for n in self.nodes],
        }

    def compute_merkle(self) -> str:
        return merkle_sha256(self._merkle_payload())

    def finalize(self) -> "SceneSlide":
        self.merkle_sha256 = self.compute_merkle()
        return self

    def to_dict(self) -> dict[str, Any]:
        digest = self.merkle_sha256 or self.compute_merkle()
        if not re.match(r"^[0-9a-f]{64}$", digest):
            raise ValueError("merkle_sha256 must be a 64-char lowercase hex digest")
        out: dict[str, Any] = {
            "slide_id": self.slide_id,
            "slide_number": self.slide_number,
            "merkle_sha256": digest,
            "nodes": [n.to_dict() for n in self.nodes],
        }
        if self.background_hex is not None:
            out["background_hex"] = self.background_hex
        if self.speaker_notes is not None:
            out["speaker_notes"] = self.speaker_notes
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SceneSlide":
        return cls(
            slide_id=data["slide_id"],
            slide_number=data["slide_number"],
            nodes=[SceneNode.from_dict(n) for n in data.get("nodes", [])],
            background_hex=data.get("background_hex"),
            speaker_notes=data.get("speaker_notes"),
            merkle_sha256=data.get("merkle_sha256"),
        )


@dataclass
class SceneDeck:
    deck_id: str
    canvas: Canvas
    style_fingerprint: str
    slides: list[SceneSlide] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version {self.schema_version!r}")
        self.canvas = (
            self.canvas if isinstance(self.canvas, Canvas) else Canvas.from_dict(self.canvas)
        )
        self.slides = [to_slide(s) for s in self.slides]

    def add_slide(self, slide: SceneSlide | dict[str, Any]) -> "SceneDeck":
        self.slides.append(to_slide(slide))
        return self

    def finalize(self) -> "SceneDeck":
        for slide in self.slides:
            slide.finalize()
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "deck_id": self.deck_id,
            "canvas": self.canvas.to_dict(),
            "style_fingerprint": self.style_fingerprint,
            "slides": [s.to_dict() for s in self.slides],
        }

    def validate(self) -> None:
        validate(self.to_dict(), "scene-graph-ir")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SceneDeck":
        return cls(
            deck_id=data["deck_id"],
            canvas=Canvas.from_dict(data["canvas"]),
            style_fingerprint=data["style_fingerprint"],
            slides=[SceneSlide.from_dict(s) for s in data.get("slides", [])],
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )


def to_slide(value: SceneSlide | dict[str, Any]) -> SceneSlide:
    return value if isinstance(value, SceneSlide) else SceneSlide.from_dict(value)


# --------------------------------------------------------------------------
# Builders
# --------------------------------------------------------------------------


def rect(
    name: str,
    frame: FramePt | Sequence[float],
    fill_hex: str | None = None,
    *,
    stroke_hex: str | None = None,
    stroke_width_pt: float = 0.0,
    fill_opacity: float = 1.0,
    rotation_deg: float = 0.0,
    data_metric: dict[str, Any] | None = None,
) -> SceneNode:
    return SceneNode(
        name=name,
        kind="rect",
        frame=as_frame(frame),
        fill_hex=fill_hex,
        stroke_hex=stroke_hex,
        stroke_width_pt=stroke_width_pt,
        fill_opacity=fill_opacity,
        rotation_deg=rotation_deg,
        data_metric=data_metric,
    )


def round_tile(
    name: str,
    frame: FramePt | Sequence[float],
    fill_hex: str | None = None,
    *,
    corner_radius_pt: float = 3.0,
    ooxml_round_adj: int = 5500,
    stroke_hex: str | None = None,
    stroke_width_pt: float = 0.0,
) -> SceneNode:
    return SceneNode(
        name=name,
        kind="round_tile",
        frame=as_frame(frame),
        fill_hex=fill_hex,
        stroke_hex=stroke_hex,
        stroke_width_pt=stroke_width_pt,
        corner_radius_pt=corner_radius_pt,
        ooxml_round_adj=ooxml_round_adj,
    )


def hairline_rule(
    name: str,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color_hex: str,
    *,
    width_pt: float = 0.65,
    dash: str = "solid",
) -> SceneNode:
    """Borderless flat-rectangle hairline (or a custGeom line for diagonals)."""
    if abs(y1 - y2) < 1e-9:
        thickness = max(width_pt, 0.4)
        frame = FramePt(min(x1, x2), y1 - thickness / 2.0, abs(x2 - x1), thickness)
        return SceneNode(name=name, kind="hairline_rule", frame=frame, fill_hex=color_hex)
    if abs(x1 - x2) < 1e-9:
        thickness = max(width_pt, 0.4)
        frame = FramePt(x1 - thickness / 2.0, min(y1, y2), thickness, abs(y2 - y1))
        return SceneNode(name=name, kind="hairline_rule", frame=frame, fill_hex=color_hex)
    min_x, min_y = min(x1, x2), min(y1, y2)
    frame = FramePt(min_x, min_y, abs(x2 - x1), abs(y2 - y1))
    return SceneNode(
        name=name,
        kind="hairline_rule",
        frame=frame,
        stroke_hex=color_hex,
        stroke_width_pt=width_pt,
        stroke_dash=dash,
        path_commands=[
            PathCommand("M", [x1 - min_x, y1 - min_y]),
            PathCommand("L", [x2 - min_x, y2 - min_y]),
        ],
    )


def oval(
    name: str,
    frame: FramePt | Sequence[float],
    fill_hex: str | None = None,
    *,
    stroke_hex: str | None = None,
    stroke_width_pt: float = 0.75,
    fill_opacity: float = 1.0,
    rotation_deg: float = 0.0,
    data_metric: dict[str, Any] | None = None,
) -> SceneNode:
    return SceneNode(
        name=name,
        kind="oval",
        frame=as_frame(frame),
        fill_hex=fill_hex,
        stroke_hex=stroke_hex,
        stroke_width_pt=stroke_width_pt,
        fill_opacity=fill_opacity,
        rotation_deg=rotation_deg,
        data_metric=data_metric,
    )


def block_arc(
    name: str,
    frame: FramePt | Sequence[float],
    start_deg: float,
    end_deg: float,
    inner_ratio: float = 0.72,
    *,
    fill_hex: str | None = None,
) -> SceneNode:
    return SceneNode(
        name=name,
        kind="block_arc",
        frame=as_frame(frame),
        fill_hex=fill_hex,
        arc_params={
            "start_deg": float(start_deg),
            "end_deg": float(end_deg),
            "inner_ratio": float(inner_ratio),
        },
    )


def bezier_path(
    name: str,
    frame: FramePt | Sequence[float],
    path_commands: Iterable[PathCommand | dict[str, Any]],
    *,
    stroke_hex: str | None = None,
    stroke_width_pt: float = 1.0,
    fill_hex: str | None = None,
    fill_opacity: float = 1.0,
    arrow_end: str = "none",
    arrow_start: str = "none",
    rotation_deg: float = 0.0,
    data_metric: dict[str, Any] | None = None,
) -> SceneNode:
    return SceneNode(
        name=name,
        kind="bezier_path",
        frame=as_frame(frame),
        path_commands=[to_command(c) for c in path_commands],
        stroke_hex=stroke_hex,
        stroke_width_pt=stroke_width_pt,
        fill_hex=fill_hex,
        fill_opacity=fill_opacity,
        arrow_end=arrow_end,
        arrow_start=arrow_start,
        rotation_deg=rotation_deg,
        data_metric=data_metric,
    )


def paragraph(
    runs: Iterable[DualScriptRun | dict[str, Any]],
    *,
    align: str = "LEFT",
    leading_mult: float = 1.35,
    space_before_pt: float = 0.0,
) -> Paragraph:
    return Paragraph(
        runs=list(runs),
        align=align,
        leading_mult=leading_mult,
        space_before_pt=space_before_pt,
    )


def textbox(
    name: str,
    frame: FramePt | Sequence[float],
    *,
    paragraphs: Iterable[Paragraph | dict[str, Any]] | None = None,
    runs: Iterable[DualScriptRun | dict[str, Any]] | None = None,
    text: str | None = None,
    size_pt: float = 10.0,
    color_hex: str = "#051C2C",
    latin_font: str = "Arial",
    ea_font: str = "PingFang SC",
    bold: bool = False,
    align: str = "LEFT",
    leading_mult: float = 1.35,
    valign: str = "TOP",
    word_wrap: bool = True,
    rotation_deg: float = 0.0,
    data_metric: dict[str, Any] | None = None,
) -> SceneNode:
    para_list: list[Paragraph] = []
    if paragraphs is not None:
        para_list = [to_paragraph(p) for p in paragraphs]
    else:
        run_list: list[DualScriptRun] = []
        if runs is not None:
            run_list = [to_run(r) for r in runs]
        elif text is not None:
            run_list = _runs_from_text(
                text, size_pt, color_hex, latin_font, ea_font, bold
            )
        para_list = [
            Paragraph(
                runs=run_list,
                align=align,
                leading_mult=leading_mult,
            )
        ]
    return SceneNode(
        name=name,
        kind="textbox",
        frame=as_frame(frame),
        paragraphs=para_list,
        valign=valign,
        word_wrap=word_wrap,
        rotation_deg=rotation_deg,
        data_metric=data_metric,
    )


def _runs_from_text(
    text: str,
    size_pt: float,
    color_hex: str,
    latin_font: str,
    ea_font: str,
    bold: bool,
) -> list[DualScriptRun]:
    """Minimal script splitter for the ``text=`` convenience path."""
    from ..tokens.font_atlas import is_cjk_char

    runs: list[DualScriptRun] = []
    buf: list[str] = []
    current: str | None = None
    for ch in text:
        script = "CJK" if is_cjk_char(ch) else "LATIN_NUMERAL"
        if current is None:
            current = script
        elif script != current:
            runs.append(
                DualScriptRun(
                    "".join(buf),
                    current,  # type: ignore[arg-type]
                    latin_font,
                    ea_font,
                    size_pt,
                    color_hex,
                    bold=bold,
                    italic=False,
                )
            )
            buf.clear()
            current = script
        buf.append(ch)
    if buf:
        runs.append(
            DualScriptRun(
                "".join(buf),
                current or "LATIN_NUMERAL",  # type: ignore[arg-type]
                latin_font,
                ea_font,
                size_pt,
                color_hex,
                bold=bold,
                italic=False,
            )
        )
    return runs


def native_chart_slot(
    name: str,
    frame: FramePt | Sequence[float],
    chart_kind: str,
    categories: Sequence[str],
    series: Iterable[ChartSeries | dict[str, Any]],
) -> SceneNode:
    return SceneNode(
        name=name,
        kind="native_chart_slot",
        frame=as_frame(frame),
        native_chart=NativeChartPayload(
            chart_kind=chart_kind,
            categories=list(categories),
            series=[to_series(s) for s in series],
        ),
    )


def group(
    name: str,
    frame: FramePt | Sequence[float],
    children: Iterable[SceneNode | dict[str, Any]],
) -> SceneNode:
    return SceneNode(
        name=name,
        kind="group",
        frame=as_frame(frame),
        children=[to_node(c) for c in children],
    )


def as_frame(value: FramePt | Sequence[float]) -> FramePt:
    if isinstance(value, FramePt):
        return value
    seq = list(value)
    if len(seq) != 4:
        raise ValueError("frame must be an (x, y, w, h) sequence or FramePt")
    return FramePt(seq[0], seq[1], seq[2], seq[3])
