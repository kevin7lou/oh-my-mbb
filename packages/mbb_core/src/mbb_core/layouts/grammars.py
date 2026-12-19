"""Seven coordinate-locked spatial page grammars + real exhibit dispatch.

The v1.0 dummy-bar renderer has been purged: every grammar partitions the
``content_frame`` into real sub-frames and dispatches the slide plan's
``exhibits[]`` to the quantitative solver registry (``A*`` / ``B*``) or to the
conceptual-framework compiler (``F1..F8`` presets).  When a legacy spec carries
no exhibits, a structural empty-state skeleton is drawn — never fake numbers.

Grammars
--------
``full-exhibit`` · ``y-synced-table`` · ``x-synced-strip`` ·
``small-multiples`` · ``numbered-takeaway-rail`` ·
``co-aligned-commentary`` (v2.0) · ``multi-chart-2x2`` (v2.0)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import yaml

from ..ir.nodes import (
    Canvas,
    FramePt,
    Paragraph,
    SceneDeck,
    SceneNode,
    SceneSlide,
    hairline_rule,
    oval,
    rect,
    round_tile,
    textbox,
)
from ..tokens.profiles import TYPE_SCALE, StyleProfile, get_profile, profile_fingerprint
from .chrome import build_chrome, speaker_notes, split_script_runs

__all__ = [
    "GRAMMAR_IDS",
    "SPATIAL_GRAMMAR_IDS",
    "ALL_GRAMMAR_IDS",
    "ExhibitResolutionError",
    "AppearanceLedger",
    "resolve_exhibit",
    "load_exhibit_data",
    "compile_grammar",
    "compile_deck_from_specs",
]

#: Legacy v1.0 five-grammar tuple.
GRAMMAR_IDS = (
    "full-exhibit",
    "y-synced-table",
    "x-synced-strip",
    "small-multiples",
    "numbered-takeaway-rail",
)

#: All seven v2.0 spatial grammars.
SPATIAL_GRAMMAR_IDS = GRAMMAR_IDS + (
    "co-aligned-commentary",
    "multi-chart-2x2",
)
ALL_GRAMMAR_IDS = SPATIAL_GRAMMAR_IDS

#: ``F1..F8`` topology aliases used by slide plans.
TOPOLOGY_ALIASES: dict[str, str] = {
    "F1": "temple-house",
    "F2": "matrix-grid",
    "F3": "cyclic-flywheel",
    "F4": "hub-and-network",
    "F5": "stage-chain-chevron",
    "F6": "cascade-tree",
    "F7": "comparison-scorecard",
    "F8": "structured-bento-canvas",
}

_CIRCLED = ("①", "②", "③", "④", "⑤", "⑥")

MUTED_SLATE = "#758D99"


class ExhibitResolutionError(ValueError):
    """Raised when an exhibit's archetype / data_ref cannot be resolved."""


def _size(profile: StyleProfile, key: str) -> float:
    low, high = TYPE_SCALE[key]
    return (low + high) / 2.0


def _text(
    name: str,
    frame: FramePt | Sequence[float],
    content: str,
    profile: StyleProfile,
    size_pt: float,
    *,
    color: str | None = None,
    bold: bool = False,
    align: str = "LEFT",
    valign: str = "MIDDLE",
    tracking: float = 0.0,
    leading: float = 1.12,
) -> SceneNode:
    """Dual-script, word-wrapped text box (copy is never truncated)."""
    size_pt = max(6.5, float(size_pt))
    runs = split_script_runs(
        content, size_pt=size_pt,
        color_hex=color or profile.primary_ink_hex,
        latin_font=profile.fonts.body_latin_primary,
        ea_font=profile.fonts.body_ea_primary,
        bold=bold, tracking_em=tracking,
    )
    if not runs:
        runs = split_script_runs(
            " ", size_pt=size_pt, color_hex=color or profile.primary_ink_hex,
            latin_font=profile.fonts.body_latin_primary,
            ea_font=profile.fonts.body_ea_primary,
        )
    return textbox(
        name, frame,
        paragraphs=[Paragraph(runs=runs, align=align, leading_mult=leading)],
        valign=valign, word_wrap=True,
        latin_font=profile.fonts.body_latin_primary,
        ea_font=profile.fonts.body_ea_primary,
    )


def _rule(
    name: str, x1: float, y1: float, x2: float, y2: float,
    color: str, width_pt: float = 0.5,
) -> SceneNode:
    return hairline_rule(name, x1, y1, x2, y2, color, width_pt=width_pt, dash="solid")


def _fmt_num(value: float) -> str:
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if abs(value) >= 100:
        return f"{value:,.0f}"
    return f"{value:,.1f}".rstrip("0").rstrip(".")


def _fmt_signed(value: float, unit: str = "") -> str:
    if value > 0:
        return f"+{_fmt_num(value)}{unit}"
    if value < 0:
        return f"−{_fmt_num(abs(value))}{unit}"
    return f"0{unit}"


# --------------------------------------------------------------------------
# Exhibit data & resolution (real solvers + frameworks; zero fake bars)
# --------------------------------------------------------------------------


def _repo_ancestors() -> list[Path]:
    here = Path(__file__).resolve()
    out: list[Path] = []
    for base in (here.parent, *here.parents):
        out.append(base)
        if (base / "knowledge" / "frameworks").is_dir() or (base / "schemas").is_dir():
            break
    return out


def _search_dirs(base_dir: str | Path | None) -> list[Path]:
    dirs: list[Path] = []
    if base_dir is not None:
        b = Path(base_dir).expanduser().resolve()
        dirs.append(b)
        dirs.extend(b.parents[:3])
    dirs.append(Path.cwd())
    dirs.extend(_repo_ancestors())
    seen: set[Path] = set()
    ordered: list[Path] = []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            ordered.append(d)
    return ordered


def _locate(ref: str | None, base_dir: str | Path | None) -> Path | None:
    if not ref:
        return None
    p = Path(str(ref)).expanduser()
    if p.is_absolute():
        return p if p.is_file() else None
    for d in _search_dirs(base_dir):
        cand = d / p
        if cand.is_file():
            return cand.resolve()
    return None


def load_exhibit_data(data_ref: str | None, base_dir: str | Path | None = None) -> Any:
    """Load a JSON / YAML ``data_ref`` (raises :class:`ExhibitResolutionError`)."""
    path = _locate(data_ref, base_dir)
    if path is None:
        raise ExhibitResolutionError(f"Exhibit data_ref not found: {data_ref!r} (base_dir={base_dir!r})")
    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() in (".yaml", ".yml"):
            return yaml.safe_load(text)
        return __import__("json").loads(text)
    except Exception as exc:  # noqa: BLE001 - surfaced as a domain error
        raise ExhibitResolutionError(f"Failed to parse exhibit data_ref {path.name}: {exc}") from exc


def _preset_index() -> dict[str, Any]:
    """Lazily load ``knowledge/frameworks`` presets keyed by preset id."""
    from ..frameworks import load_all_presets

    global _PRESET_CACHE
    if _PRESET_CACHE is not None:
        return _PRESET_CACHE
    index: dict[str, Any] = {}
    try:
        for preset in load_all_presets():
            index[preset.id] = preset
    except (FileNotFoundError, OSError):
        index = {}
    _PRESET_CACHE = index
    return index


_PRESET_CACHE: dict[str, Any] | None = None


def _views_from_slots_payload(doc: Mapping[str, Any]) -> list[Any]:
    from ..frameworks.topologies import SlotView

    raw_slots = doc.get("slots")
    views: list[SlotView] = []
    if isinstance(raw_slots, list):
        for s in raw_slots:
            if not isinstance(s, Mapping):
                continue
            views.append(
                SlotView(
                    slot_id=str(s.get("slot_id", "")),
                    role=str(s.get("role", "")),
                    label=str(s.get("label", "")),
                    detail=(str(s["detail"]) if s.get("detail") not in (None, "") else None),
                    emphasis=bool(s.get("emphasis", False)),
                    items=tuple(s.get("items") or ()),
                    style=(str(s["style"]) if s.get("style") not in (None, "") else None),
                    parent_id=(str(s["parent_id"]) if s.get("parent_id") not in (None, "") else None),
                )
            )
    elif isinstance(raw_slots, Mapping):
        for sid, v in raw_slots.items():
            if isinstance(v, str):
                views.append(SlotView(str(sid), "", v))
            elif isinstance(v, Mapping):
                views.append(
                    SlotView(
                        slot_id=str(sid),
                        role=str(v.get("role", "")),
                        label=str(v.get("label", "")),
                        detail=(str(v["detail"]) if v.get("detail") not in (None, "") else None),
                        emphasis=bool(v.get("emphasis", False)),
                        items=tuple(v.get("items") or ()),
                        style=(str(v["style"]) if v.get("style") not in (None, "") else None),
                        parent_id=(str(v["parent_id"]) if v.get("parent_id") not in (None, "") else None),
                    )
                )
    return views


def _resolve_framework(exhibit: Mapping[str, Any], frame: FramePt, profile: StyleProfile, base_dir: str | Path | None) -> list[SceneNode]:
    from ..frameworks.loader import compile_preset, load_preset
    from ..frameworks.topologies import compile_topology

    arch = str(exhibit.get("archetype_id") or "")
    ref = exhibit.get("data_ref")
    exhibit_id = str(exhibit.get("exhibit_id") or "fw")
    path = _locate(str(ref) if ref not in (None, "") else None, base_dir)
    doc: Any = None
    if path is not None:
        if path.suffix.lower() in (".yaml", ".yml"):
            preset = load_preset(path)
            return [compile_preset(preset, None, profile, frame)]
        doc = load_exhibit_data(str(path), base_dir)

    topology = TOPOLOGY_ALIASES.get(arch) or (arch if arch in TOPOLOGY_ALIASES.values() else None)
    if isinstance(doc, Mapping) and (doc.get("topology_id") or topology) and doc.get("slots") is not None:
        topo_id = str(doc.get("topology_id") or topology)
        views = _views_from_slots_payload(doc)
        title = doc.get("title") or exhibit.get("title")
        return [
            compile_topology(
                topo_id, views, profile, frame,
                title=(str(title) if title else None),
                name=f"{exhibit_id}.framework",
            )
        ]

    presets = _preset_index()
    preset = None
    if isinstance(doc, Mapping):
        for key in ("preset", "preset_id", "framework_id"):
            cand = doc.get(key)
            if cand and str(cand) in presets:
                preset = presets[str(cand)]
                break
    if preset is None and arch in presets:
        preset = presets[arch]
    if preset is not None:
        payload: Mapping[str, Any] | None = None
        if isinstance(doc, Mapping):
            inner = doc.get("content") if isinstance(doc.get("content"), Mapping) else doc.get("payload")
            payload = inner if isinstance(inner, Mapping) else {
                k: v for k, v in doc.items()
                if k not in ("preset", "preset_id", "framework_id", "content", "payload", "title")
            }
        return [compile_preset(preset, payload, profile, frame)]

    raise ExhibitResolutionError(
        f"Cannot resolve conceptual-framework exhibit {exhibit_id!r}: archetype_id={arch!r}, "
        f"data_ref={ref!r}. Provide a preset id from knowledge/frameworks, an F1..F8 alias with "
        f"a JSON topology payload, or a .yaml preset path."
    )


def resolve_exhibit(
    exhibit: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    base_dir: str | Path | None = None,
    node_prefix: str = "exhibit",
) -> list[SceneNode]:
    """Dispatch one exhibit to its quantitative solver or framework compiler."""
    kind = str(exhibit.get("kind") or "")
    arch = str(exhibit.get("archetype_id") or "")
    ref = exhibit.get("data_ref")

    if kind == "quantitative-chart":
        raw = load_exhibit_data(str(ref) if ref not in (None, "") else None, base_dir)
        if not isinstance(raw, Mapping):
            raise ExhibitResolutionError(f"quantitative-chart data_ref must be a JSON object: {ref!r}")
        data = raw.get("data") if isinstance(raw.get("data"), Mapping) else raw
        annotations: list[Any] = []
        if isinstance(raw.get("annotations"), list):
            annotations.extend(raw["annotations"])
        if isinstance(exhibit.get("annotations"), list):
            annotations.extend(exhibit["annotations"])
        from ..solvers import solve_chart

        nodes = solve_chart(
            arch, data, frame, profile,
            annotations=annotations or None,
            node_prefix=node_prefix,
        )
        return list(nodes)

    if kind == "conceptual-framework" or arch in TOPOLOGY_ALIASES or arch in TOPOLOGY_ALIASES.values():
        return _resolve_framework(exhibit, frame, profile, base_dir)

    raise ExhibitResolutionError(
        f"Unknown exhibit kind {kind!r} / archetype {arch!r} for exhibit {exhibit.get('exhibit_id')!r}"
    )


# --------------------------------------------------------------------------
# Data introspection for synced grammars (row Y-centers / column X-centers)
# --------------------------------------------------------------------------


def _sync_data(data: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return data if isinstance(data, Mapping) else {}


def row_count(data: Mapping[str, Any] | None) -> int:
    """Number of visual rows a row-oriented solver will draw for *data*."""
    d = _sync_data(data)
    for key in ("rows", "items", "categories", "steps"):
        v = d.get(key)
        if isinstance(v, list) and v:
            return len(v)
    series = [s for s in (d.get("series") or []) if isinstance(s, Mapping)]
    if series:
        vals = [v for v in (series[0].get("values") or []) if v is not None]
        if vals:
            return len(vals)
    x = d.get("x")
    if isinstance(x, list) and x:
        return len(x)
    return 0


def col_count(data: Mapping[str, Any] | None) -> int:
    """Number of visual columns a column-oriented solver will draw."""
    d = _sync_data(data)
    for key in ("x_labels", "categories", "x", "columns"):
        v = d.get(key)
        if isinstance(v, list) and v:
            return len(v)
    series = [s for s in (d.get("series") or []) if isinstance(s, Mapping)]
    if series and isinstance(series[0].get("values"), list):
        return len(series[0]["values"])
    return row_count(d)


def _row_table(data: Mapping[str, Any] | None) -> tuple[list[str], list[tuple[str, ...]]]:
    """Derive a metric table ``(headers, rows)`` from exhibit data (no fake values)."""
    d = _sync_data(data)
    rows = d.get("rows") or d.get("items") or []
    if isinstance(rows, list) and rows and isinstance(rows[0], Mapping):
        metrics_present = any(isinstance(r.get("metrics"), list) for r in rows if isinstance(r, Mapping))
        if metrics_present:
            k = max(len(r.get("metrics") or []) for r in rows)
            cols = [str(c) for c in (d.get("columns") or [])][:k]
            while len(cols) < k:
                cols.append(f"Metric {len(cols) + 1}")
            out: list[tuple[str, ...]] = []
            for r in rows:
                cells: list[str] = []
                ms = r.get("metrics") or []
                for i in range(k):
                    m = ms[i] if i < len(ms) else None
                    if isinstance(m, Mapping):
                        kind = str(m.get("kind") or "value")
                        if kind == "delta":
                            try:
                                cells.append(_fmt_signed(float(m.get("value", 0.0))))
                            except (TypeError, ValueError):
                                cells.append(str(m.get("text") or "—"))
                        elif kind == "harvey":
                            try:
                                score = int(round(float(m.get("value", 0))))
                                total = int(m.get("out_of", 4))
                                cells.append("●" * max(0, score) + "○" * max(0, total - score))
                            except (TypeError, ValueError):
                                cells.append("—")
                        else:
                            cells.append(str(m.get("text", m.get("value", "—"))))
                    elif m is None:
                        cells.append("—")
                    else:
                        cells.append(str(m))
                out.append((str(r.get("label", r.get("name", ""))), *cells))
            return cols, out

        has_delta = any(r.get("delta", r.get("cagr")) not in (None, "") for r in rows)
        cols = ["Value", "Δ / CAGR"] if has_delta else ["Value"]
        out = []
        for r in rows:
            v = r.get("value")
            if r.get("value_label") not in (None, ""):
                vtxt = str(r["value_label"])
            elif isinstance(v, (int, float)):
                vtxt = _fmt_num(float(v))
            else:
                vtxt = "—"
            if has_delta:
                dv = r.get("delta", r.get("cagr"))
                if isinstance(dv, (int, float)):
                    dtxt = _fmt_signed(float(dv))
                elif dv not in (None, ""):
                    dtxt = str(dv)
                else:
                    dtxt = "—"
                out.append((str(r.get("label", r.get("name", ""))), vtxt, dtxt))
            else:
                out.append((str(r.get("label", r.get("name", ""))), vtxt))
        return cols, out

    cats = d.get("categories") or d.get("x_labels") or []
    series = [s for s in (d.get("series") or []) if isinstance(s, Mapping)]
    if isinstance(cats, list) and cats and series:
        vals = series[0].get("values") or []
        out = []
        for i, cat in enumerate(cats):
            v = vals[i] if i < len(vals) else None
            if not isinstance(v, (int, float)):
                out.append((str(cat), "—", "—"))
                continue
            prev = vals[i - 1] if i > 0 and isinstance(vals[i - 1], (int, float)) else None
            d_txt = _fmt_signed(float(v) - float(prev)) if prev is not None else "—"
            out.append((str(cat), _fmt_num(float(v)), d_txt))
        return ["Value", "Δ vs prior"], out
    return [], []


def _column_cards(data: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Derive per-column KPI delta cards aligned to the exhibit's X centers."""
    d = _sync_data(data)
    labels: list[str] = []
    raw_labels = d.get("x_labels") or d.get("categories") or d.get("x") or []
    if isinstance(raw_labels, list):
        labels = [str(x) for x in raw_labels]
    series = [s for s in (d.get("series") or []) if isinstance(s, Mapping)]
    if not labels and isinstance(d.get("columns"), list):
        for c in d["columns"]:
            labels.append(str(c.get("label", "")) if isinstance(c, Mapping) else str(c))
    items = d.get("items") or d.get("rows") or []
    if not labels and isinstance(items, list):
        labels = [str(it.get("label", "")) for it in items if isinstance(it, Mapping)]
    focal = next((s for s in series if str(s.get("role") or "") == "focal"), series[0] if series else None)
    vals = focal.get("values") if focal else None
    n = len(labels) if labels else (len(vals) if isinstance(vals, list) else 0)
    cards: list[dict[str, Any]] = []
    for i in range(n):
        label = labels[i] if i < len(labels) else str(i + 1)
        value_txt, delta_txt, direction = "—", "—", 0
        if isinstance(vals, list) and i < len(vals) and isinstance(vals[i], (int, float)):
            v = float(vals[i])
            value_txt = _fmt_num(v)
            prev = vals[i - 1] if i > 0 and isinstance(vals[i - 1], (int, float)) else None
            if prev is not None:
                delta = v - float(prev)
                delta_txt = _fmt_signed(delta)
                direction = 1 if delta > 0 else (-1 if delta < 0 else 0)
        elif isinstance(items, list) and i < len(items) and isinstance(items[i], Mapping):
            v = items[i].get("value")
            if isinstance(v, (int, float)):
                value_txt = _fmt_num(float(v))
        cards.append({"label": label, "value": value_txt, "delta": delta_txt, "direction": direction})
    return cards


def _delta_color(profile: StyleProfile, direction: int) -> str:
    # Fixed semantic hues (de-conflicted from the brand accent).
    if direction > 0:
        return "#0F766E"
    if direction < 0:
        return "#B4232A"
    return MUTED_SLATE


@dataclass
class _Ctx:
    spec: Mapping[str, Any]
    profile: StyleProfile
    frame: FramePt
    base_dir: str | Path | None = None
    resolver: Callable[..., list[SceneNode]] | None = None

    @property
    def exhibits(self) -> list[Mapping[str, Any]]:
        return [e for e in (self.spec.get("exhibits") or []) if isinstance(e, Mapping)]

    @property
    def takeaways(self) -> list[Mapping[str, Any]]:
        return [t for t in (self.spec.get("takeaways") or []) if isinstance(t, Mapping)]

    def data_of(self, exhibit: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
        if not isinstance(exhibit, Mapping) or str(exhibit.get("kind")) != "quantitative-chart":
            return None
        try:
            raw = load_exhibit_data(str(exhibit.get("data_ref")), self.base_dir)
        except ExhibitResolutionError:
            return None
        if not isinstance(raw, Mapping):
            return None
        inner = raw.get("data")
        return inner if isinstance(inner, Mapping) else raw

    def resolve(self, exhibit: Mapping[str, Any], frame: FramePt, prefix: str) -> list[SceneNode]:
        if self.resolver is not None:
            return list(self.resolver(exhibit, frame, prefix))
        return resolve_exhibit(exhibit, frame, self.profile, base_dir=self.base_dir, node_prefix=prefix)


def _empty_panel(name: str, frame: FramePt, profile: StyleProfile, message: str = "Exhibit data not bound") -> list[SceneNode]:
    """Honest structural placeholder — never fabricated bars or numbers."""
    nodes: list[SceneNode] = [rect(f"{name}.panel", frame, profile.recessed_surface_hex)]
    nodes.append(
        _text(
            f"{name}.placeholder", (frame.x + 8.0, frame.y + frame.h / 2.0 - 8.0, max(10.0, frame.w - 16.0), 16.0),
            message, profile, 9.0, color=MUTED_SLATE, align="CENTER", valign="MIDDLE",
        )
    )
    return nodes


# --------------------------------------------------------------------------
# Grammar builders (7 real spatial grammars)
# --------------------------------------------------------------------------


def _full_exhibit(ctx: _Ctx) -> list[SceneNode]:
    """100 % drawable frame -> ``exhibits[0]`` (solver or framework)."""
    exs = ctx.exhibits
    if exs:
        return ctx.resolve(exs[0], ctx.frame, "exhibit")
    return _empty_panel("exhibit", ctx.frame, ctx.profile)


_ROW_ANCHOR_PATTERNS = ("rowlabel_", "row_hdr_lbl_", "cat_lbl_", "rowlbl_", "row_label_", "period_hdr_")


def _extract_row_centers(ex_nodes: Sequence[SceneNode], n_rows: int, ex_frame: FramePt) -> list[float]:
    """Read the actual row label Y-centers a solver drew, else fall back to even slots."""
    for pat in _ROW_ANCHOR_PATTERNS:
        cys = sorted(
            round(float(nd.frame.cy), 2)
            for nd in ex_nodes
            if nd.kind == "textbox" and pat in nd.name
        )
        if not cys:
            continue
        clusters: list[list[float]] = []
        for y in cys:
            if clusters and abs(y - clusters[-1][-1]) <= 4.0:
                clusters[-1].append(y)
            else:
                clusters.append([y])
        centers = [sum(c) / len(c) for c in clusters]
        if len(centers) == n_rows:
            return centers
    return [ex_frame.y + ex_frame.h * (i + 0.5) / max(1, n_rows) for i in range(n_rows)]


def _y_synced_table(ctx: _Ctx) -> list[SceneNode]:
    """Left 66 % exhibit + right ~32 % metric table sharing exact row Y-centers."""
    cf, profile = ctx.frame, ctx.profile
    gap = max(8.0, cf.w * 0.012)
    left_w = cf.w * 0.66
    table_x = cf.x + left_w + gap
    table_w = cf.w - left_w - gap

    ex0 = ctx.exhibits[0] if ctx.exhibits else None
    data = ctx.data_of(ex0)
    cols, rows = _row_table(data)
    if not rows:
        takeaways = ctx.takeaways
        if cols:
            rows = [(str(t.get("lead_in_bold", "")), *(["—"] * len(cols))) for t in takeaways]
        elif takeaways:
            cols = ["Value", "Δ / CAGR"]
            rows = [(str(t.get("lead_in_bold", "")), "—", "—") for t in takeaways]
        else:
            cols = ["Value", "Δ / CAGR"]
            rows = [(f"Row {i + 1}", "—", "—") for i in range(4)]

    n = len(rows)
    header_h = 16.0
    ex_top = cf.y + header_h + 4.0
    avail = max(40.0, cf.h - header_h - 4.0)
    # natural content-driven row height: 22..36pt, never rubber-stretched to full height
    row_h = min(36.0, max(22.0, avail / max(1, n)))
    if n * row_h > avail:
        row_h = avail / n
    ex_frame = FramePt(cf.x, ex_top, left_w, n * row_h)

    nodes: list[SceneNode] = []
    if ex0 is not None:
        ex_nodes = ctx.resolve(ex0, ex_frame, "exhibit")
        nodes.extend(ex_nodes)
        centers = _extract_row_centers(ex_nodes, n, ex_frame)
    else:
        nodes.extend(_empty_panel("exhibit", FramePt(cf.x, cf.y, left_w, cf.h), profile))
        centers = [ex_frame.y + row_h * (i + 0.5) for i in range(n)]

    # table geometry: label column + one column per metric
    label_w = table_w * (0.42 if len(cols) >= 2 else 0.52)
    cell_w = (table_w - label_w) / max(1, len(cols))
    muted = MUTED_SLATE
    nodes.append(
        _text("table.head_label", (table_x, cf.y, label_w - 4.0, header_h), "Metric", profile, 8.5, color=muted, bold=True, valign="BOTTOM")
    )
    for ci, cname in enumerate(cols):
        cxp = table_x + label_w + ci * cell_w
        nodes.append(
            _text(f"table.head_{ci}", (cxp + 2.0, cf.y, cell_w - 4.0, header_h), str(cname), profile, 8.5, color=muted, bold=True, align="RIGHT", valign="BOTTOM")
        )
    nodes.append(_rule("table.header_rule", table_x, cf.y + header_h, table_x + table_w, cf.y + header_h, profile.primary_ink_hex, 0.5))

    # row band height = the solver's actual row pitch (bounded by free height)
    if n >= 2:
        spacings = [centers[i + 1] - centers[i] for i in range(n - 1)]
        spacings.sort()
        pitch = spacings[len(spacings) // 2]
    else:
        pitch = row_h
    pitch = max(12.0, min(pitch, (cf.y + cf.h - max(cf.y + header_h + 2.0, centers[0] - 6.0)) / max(1, n)))

    for ri, row in enumerate(rows):
        cy = centers[ri] if ri < len(centers) else centers[-1]
        ry_top = max(cf.y + header_h + 2.0, cy - pitch / 2.0 + 0.5)
        ry_end = min(cf.y + cf.h, cy + pitch / 2.0 - 0.5)
        band_h = max(8.0, ry_end - ry_top)
        label = str(row[0]) if row else ""
        nodes.append(
            _text(f"table.row_label_{ri}", (table_x, ry_top, label_w - 4.0, band_h), label, profile, 8.5, valign="MIDDLE")
        )
        for ci in range(len(cols)):
            raw = str(row[ci + 1]) if ci + 1 < len(row) else "—"
            cxp = table_x + label_w + ci * cell_w
            color = profile.primary_ink_hex
            if raw.startswith("+"):
                color = "#0F766E"
            elif raw.startswith(("−", "-")):
                color = "#B4232A"
            nodes.append(
                _text(f"table.cell_{ri}_{ci}", (cxp + 2.0, ry_top, cell_w - 4.0, band_h), raw, profile, 8.5, color=color, bold=True, align="RIGHT", valign="MIDDLE")
            )
        nodes.append(_rule(f"table.row_rule_{ri}", table_x, ry_end, table_x + table_w, ry_end, "#E2E5E9", 0.4))
    return nodes


def _x_synced_strip(ctx: _Ctx) -> list[SceneNode]:
    """Top 76 % exhibit + bottom 21 % KPI delta cards aligned to column X-centers."""
    cf, profile = ctx.frame, ctx.profile
    gap = cf.h * 0.02
    top_h = cf.h * 0.76
    bottom_y = cf.y + top_h + gap
    bottom_h = max(20.0, cf.y + cf.h - bottom_y)

    ex0 = ctx.exhibits[0] if ctx.exhibits else None
    data = ctx.data_of(ex0)
    cards = _column_cards(data)
    if not cards:
        labels = [str(t.get("lead_in_bold", "")) for t in ctx.takeaways][:4] or ["", "", ""]
        cards = [{"label": lab, "value": "—", "delta": "—", "direction": 0} for lab in labels]
    cards = cards[:8]
    n = max(1, len(cards))

    nodes: list[SceneNode] = []
    ex_frame = FramePt(cf.x, cf.y, cf.w, top_h)
    if ex0 is not None:
        nodes.extend(ctx.resolve(ex0, ex_frame, "exhibit"))
    else:
        nodes.extend(_empty_panel("exhibit", ex_frame, profile))

    nodes.append(
        _rule("strip.sync_rule", cf.x, bottom_y - gap * 0.35, cf.x + cf.w, bottom_y - gap * 0.35, profile.muted_fill_hex, 0.65)
    )
    slot_w = cf.w / n
    card_w = min(slot_w * 0.90, 140.0)
    lab_h = min(13.0, bottom_h * 0.18)
    val_h = min(26.0, bottom_h * 0.34)
    del_h = min(15.0, max(8.0, bottom_h - lab_h - val_h - 10.0))
    for i, card in enumerate(cards):
        cx = cf.x + slot_w * (i + 0.5)
        fx = cx - card_w / 2.0
        nodes.append(
            round_tile(f"strip.card_{i}", (fx, bottom_y, card_w, bottom_h), profile.recessed_surface_hex, corner_radius_pt=3.0)
        )
        y = bottom_y + 4.0
        nodes.append(_text(f"strip.card_label_{i}", (fx + 4.0, y, card_w - 8.0, lab_h), str(card["label"]), profile, 8.0, color=MUTED_SLATE, align="CENTER", valign="TOP"))
        y += lab_h
        nodes.append(_text(f"strip.card_value_{i}", (fx + 4.0, y, card_w - 8.0, val_h), str(card["value"]), profile, 13.0, bold=True, align="CENTER", valign="MIDDLE"))
        y += val_h
        nodes.append(
            _text(
                f"strip.card_delta_{i}", (fx + 4.0, y, card_w - 8.0, del_h), str(card["delta"]), profile, 9.0,
                color=_delta_color(profile, int(card["direction"])), bold=True, align="CENTER", valign="MIDDLE",
            )
        )
    return nodes


def _small_multiples(ctx: _Ctx) -> list[SceneNode]:
    """1x2 / 1x3 / 2x2 shared-scale facet grid dispatching exhibits[0..k]."""
    cf, profile = ctx.frame, ctx.profile
    exs = ctx.exhibits[:4]
    k = len(exs)
    nodes: list[SceneNode] = []
    top = cf.y

    entries: list[tuple[str, str]] = []
    for ex in exs:
        d = ctx.data_of(ex) or {}
        for s in d.get("series") or []:
            if isinstance(s, Mapping):
                nm = str(s.get("name") or "").strip()
                if nm and nm not in [e[0] for e in entries]:
                    entries.append((nm, str(s.get("role") or "context")))
    if entries:
        entries = entries[:5]
        slot_w = min(cf.w / len(entries), 190.0)
        for idx, (nm, role) in enumerate(entries):
            swatch = profile.focal_accent_hex if role == "focal" else profile.sequential_ramp[min(idx, len(profile.sequential_ramp) - 1)]
            sx = cf.x + idx * slot_w
            nodes.append(rect(f"small.legend_swatch_{idx}", (sx, top + 3.5, 9.0, 9.0), swatch))
            nodes.append(_text(f"small.legend_label_{idx}", (sx + 13.0, top, slot_w - 16.0, 16.0), nm, profile, 8.5, valign="MIDDLE"))
        top = cf.y + 20.0

    if k == 0:
        rows_n, cols_n = 2, 2
    elif k == 1:
        rows_n, cols_n = 1, 1
    elif k == 2:
        rows_n, cols_n = 1, 2
    elif k == 3:
        rows_n, cols_n = 1, 3
    else:
        rows_n, cols_n = 2, 2
    gap = 10.0
    grid_h = cf.y + cf.h - top
    tile_w = (cf.w - gap * (cols_n - 1)) / cols_n
    tile_h = (grid_h - gap * (rows_n - 1)) / rows_n
    count = k if k else 4
    for i in range(count):
        r, c = divmod(i, cols_n)
        tile = FramePt(cf.x + c * (tile_w + gap), top + r * (tile_h + gap), tile_w, tile_h)
        ex = exs[i] if i < k else None
        title = str((ex or {}).get("title") or (ex or {}).get("exhibit_id") or f"Panel {i + 1}")
        if ex is None:
            title = f"Panel {i + 1}"
        nodes.append(_text(f"small.kicker_{i}", (tile.x, tile.y, tile.w, 13.0), title, profile, 9.0, bold=True, valign="BOTTOM"))
        nodes.append(_rule(f"small.kicker_rule_{i}", tile.x, tile.y + 15.0, tile.x + tile.w, tile.y + 15.0, profile.muted_fill_hex, 0.5))
        sub = FramePt(tile.x, tile.y + 19.0, tile.w, max(16.0, tile.h - 19.0))
        if ex is not None:
            nodes.extend(ctx.resolve(ex, sub, f"exhibit_{i}"))
        else:
            nodes.extend(_empty_panel(f"small.empty_{i}", sub, profile))
    return nodes


def _numbered_rail(ctx: _Ctx) -> list[SceneNode]:
    """Left 68 % exhibit with circled focal stamps + right 30 % recessed insight cards."""
    cf, profile = ctx.frame, ctx.profile
    gap = cf.w * 0.02
    exhibit_w = cf.w * 0.68
    ex_frame = FramePt(cf.x, cf.y, exhibit_w, cf.h)
    nodes: list[SceneNode] = []
    ex0 = ctx.exhibits[0] if ctx.exhibits else None
    if ex0 is not None:
        nodes.extend(ctx.resolve(ex0, ex_frame, "exhibit"))
    else:
        nodes.extend(_empty_panel("exhibit", ex_frame, profile))

    takeaways = ctx.takeaways[:4]
    for i, t in enumerate(takeaways):
        num = int(t.get("anchor_badge") or (i + 1))
        pos = t.get("badge_position") or t.get("anchor_xy")
        bx = cf.x + exhibit_w - 18.0 - 20.0 * i
        by = cf.y + cf.h - 18.0
        if isinstance(pos, Mapping) and "x" in pos and "y" in pos:
            bx = cf.x + float(pos["x"]) * exhibit_w
            by = cf.y + float(pos["y"]) * cf.h
        elif isinstance(pos, (list, tuple)) and len(pos) == 2:
            bx = cf.x + float(pos[0]) * exhibit_w
            by = cf.y + float(pos[1]) * cf.h
        d = 16.0
        nodes.append(
            oval(
                f"rail.badge_{i}", (bx - d / 2.0, by - d / 2.0, d, d), profile.focal_accent_hex,
                stroke_hex=profile.canvas_ground_hex, stroke_width_pt=1.0,
            )
        )
        nodes.append(
            _text(f"rail.badge_num_{i}", (bx - d / 2.0, by - d / 2.0, d, d), str(num), profile, 8.5, color=profile.canvas_ground_hex, bold=True, align="CENTER")
        )

    rail_x = cf.x + exhibit_w + gap
    rail_w = cf.w - exhibit_w - gap
    nodes.append(rect("rail.surface", (rail_x, cf.y, rail_w, cf.h), profile.recessed_surface_hex))
    items: list[Mapping[str, Any]] = list(takeaways)
    if not items:
        items = [{"lead_in_bold": "Key driver", "interpretation": "Attach a takeaway to anchor this insight."}]
    n = len(items)
    pad = 8.0
    card_gap = 8.0
    inner_h = max(20.0, cf.h - 2.0 * pad)
    card_h = (inner_h - card_gap * (n - 1)) / n
    for i, t in enumerate(items):
        cy = cf.y + pad + i * (card_h + card_gap)
        card = FramePt(rail_x + pad, cy, rail_w - 2.0 * pad, card_h)
        nodes.append(rect(f"rail.card_{i}", card, profile.canvas_ground_hex))
        num = int(t.get("anchor_badge") or (i + 1))
        bd = 18.0
        bx = card.x + 8.0
        by = card.y + min(8.0, max(2.0, (card.h - bd) / 2.0)) if card.h < 44.0 else card.y + 8.0
        nodes.append(oval(f"rail.card_badge_{i}", (bx, by, bd, bd), profile.focal_accent_hex))
        nodes.append(
            _text(f"rail.card_badge_num_{i}", (bx, by, bd, bd), str(num), profile, 8.5, color=profile.canvas_ground_hex, bold=True, align="CENTER")
        )
        claim = str(t.get("lead_in_bold", ""))
        interp = str(t.get("interpretation", ""))
        tx = bx + bd + 6.0
        tw = max(10.0, card.x + card.w - tx - 6.0)
        if interp and card.h >= 46.0:
            claim_h = min(30.0, max(14.0, card.h * 0.44 - 6.0))
            nodes.append(_text(f"rail.claim_{i}", (tx, card.y + 5.0, tw, claim_h), claim, profile, 10.0, bold=True, valign="TOP"))
            nodes.append(
                _text(f"rail.detail_{i}", (tx, card.y + 5.0 + claim_h + 3.0, tw, max(8.0, card.h - claim_h - 12.0)), interp, profile, 9.0, valign="TOP")
            )
        else:
            nodes.append(_text(f"rail.claim_{i}", (tx, card.y + 4.0, tw, max(8.0, card.h - 8.0)), claim, profile, 10.0, bold=True, valign="TOP"))
    return nodes


def _co_aligned_commentary(ctx: _Ctx) -> list[SceneNode]:
    """Left 67 % exhibit + right 30 % commentary, co-aligned 0.75pt header rules."""
    cf, profile = ctx.frame, ctx.profile
    gap = cf.w * 0.03
    left_w = cf.w * 0.67
    right_x = cf.x + left_w + gap
    right_w = cf.w - left_w - gap
    head_y = cf.y
    head_h = 12.0
    rule_y = cf.y + 15.0

    ex0 = ctx.exhibits[0] if ctx.exhibits else None
    line = ctx.spec.get("unit_line") if isinstance(ctx.spec.get("unit_line"), Mapping) else {}
    ex_title = str((ex0 or {}).get("title") or "").strip()
    if not ex_title and line:
        parts = [str(line.get("metric_bold") or "").strip(), str(line.get("unit") or "").strip()]
        ex_title = "  ·  ".join(p for p in parts if p)
    if not ex_title:
        ex_title = str(ctx.spec.get("action_title") or "Exhibit")

    nodes: list[SceneNode] = [
        _text("coalign.left_header", (cf.x, head_y, left_w, head_h), ex_title, profile, 9.5, bold=True, valign="BOTTOM"),
        _text("coalign.right_header", (right_x, head_y, right_w, head_h), "Comments / Key Takeaways", profile, 9.5, bold=True, valign="BOTTOM"),
        _rule("coalign.rule_left", cf.x, rule_y, cf.x + left_w, rule_y, profile.primary_ink_hex, 0.75),
        _rule("coalign.rule_right", right_x, rule_y, right_x + right_w, rule_y, profile.primary_ink_hex, 0.75),
    ]
    body_y = rule_y + 8.0
    body_h = max(20.0, cf.y + cf.h - body_y)
    ex_frame = FramePt(cf.x, body_y, left_w, body_h)
    if ex0 is not None:
        nodes.extend(ctx.resolve(ex0, ex_frame, "exhibit"))
    else:
        nodes.extend(_empty_panel("exhibit", ex_frame, profile))

    items: list[Mapping[str, Any]] = list(ctx.takeaways[:4])
    if not items:
        items = [{"lead_in_bold": "Commentary", "interpretation": "Attach takeaways to this slide."}]
    n = len(items)
    cg = 8.0
    card_h = (body_h - cg * (n - 1)) / n
    for i, t in enumerate(items):
        cy = body_y + i * (card_h + cg)
        card = FramePt(right_x, cy, right_w, card_h)
        nodes.append(round_tile(f"coalign.card_{i}", card, profile.recessed_surface_hex, corner_radius_pt=3.0))
        claim = str(t.get("lead_in_bold", ""))
        interp = str(t.get("interpretation", ""))
        inner = FramePt(card.x + 8.0, card.y + 6.0, max(10.0, card.w - 16.0), max(10.0, card.h - 12.0))
        if interp and inner.h >= 30.0:
            ch = min(30.0, max(14.0, inner.h * 0.42))
            nodes.append(_text(f"coalign.claim_{i}", (inner.x, inner.y, inner.w, ch), claim, profile, 10.0, bold=True, valign="TOP"))
            nodes.append(
                _text(f"coalign.detail_{i}", (inner.x, inner.y + ch + 2.0, inner.w, max(8.0, inner.h - ch - 2.0)), interp, profile, 9.0, valign="TOP")
            )
        else:
            nodes.append(_text(f"coalign.claim_{i}", inner, claim, profile, 10.0, bold=True, valign="TOP"))
    return nodes


def _multi_chart_2x2(ctx: _Ctx) -> list[SceneNode]:
    """2x2 synchronized mini-exhibit dashboard, each panel with kicker + 0.5pt rule."""
    cf, profile = ctx.frame, ctx.profile
    gap_x = max(10.0, cf.w * 0.013)
    gap_y = 10.0
    pw = (cf.w - gap_x) / 2.0
    ph = (cf.h - gap_y) / 2.0
    exs = ctx.exhibits[:4]
    nodes: list[SceneNode] = []
    for i in range(4):
        r, c = divmod(i, 2)
        x = cf.x + c * (pw + gap_x)
        y = cf.y + r * (ph + gap_y)
        ex = exs[i] if i < len(exs) else None
        title = str((ex or {}).get("title") or (ex or {}).get("exhibit_id") or f"Panel {chr(65 + i)}")
        if ex is None:
            title = f"Panel {chr(65 + i)}"
        nodes.append(_text(f"grid2x2.kicker_{i}", (x, y, pw, 13.0), title, profile, 9.0, bold=True, valign="BOTTOM"))
        nodes.append(_rule(f"grid2x2.rule_{i}", x, y + 15.0, x + pw, y + 15.0, profile.primary_ink_hex, 0.5))
        sub = FramePt(x, y + 19.0, pw, max(16.0, ph - 19.0))
        if ex is not None:
            nodes.extend(ctx.resolve(ex, sub, f"exhibit_{i}"))
        else:
            nodes.extend(_empty_panel(f"grid2x2.empty_{i}", sub, profile, message="Panel not bound"))
    return nodes


_BUILDERS: dict[str, Callable[[_Ctx], list[SceneNode]]] = {
    "full-exhibit": _full_exhibit,
    "y-synced-table": _y_synced_table,
    "x-synced-strip": _x_synced_strip,
    "small-multiples": _small_multiples,
    "numbered-takeaway-rail": _numbered_rail,
    "co-aligned-commentary": _co_aligned_commentary,
    "multi-chart-2x2": _multi_chart_2x2,
}


# --------------------------------------------------------------------------
# Appearance ledger + slide / deck compilation
# --------------------------------------------------------------------------


@dataclass
class AppearanceLedger:
    """Tracks visual-mark diversity across compiled slides."""

    signatures: list[str] = field(default_factory=list)

    def record(self, slide: SceneSlide) -> None:
        signature = "|".join(
            sorted({f"{node.kind}:{node.fill_hex}:{node.corner_radius_pt}" for _n in [slide] for node in _n.nodes})
        )
        self.signatures.append(signature)

    @property
    def diversity_score(self) -> float:
        if not self.signatures:
            return 1.0
        return len(set(self.signatures)) / len(self.signatures)

    def assert_diverse(self, min_score: float = 0.6) -> None:
        if self.diversity_score < min_score:
            raise AssertionError(
                f"AppearanceLedger diversity {self.diversity_score:.2f} < {min_score:.2f}"
            )


def compile_grammar(
    grammar_id: str,
    spec: Mapping[str, Any],
    profile: StyleProfile,
    *,
    canvas: Canvas | None = None,
    slide_number: int = 1,
    ledger: AppearanceLedger | None = None,
    resolver: Callable[..., list[SceneNode]] | None = None,
    base_dir: str | Path | None = None,
) -> SceneSlide:
    """Compile one semantic slide spec through its spatial grammar."""
    if grammar_id not in _BUILDERS:
        raise ValueError(f"Unknown spatial grammar {grammar_id!r}; expected {SPATIAL_GRAMMAR_IDS}")
    canvas = canvas or Canvas.from_aspect(
        str(spec.get("aspect_ratio") or profile.default_aspect_ratio),
        profile.canvas_ground_hex,
    )
    line = spec.get("unit_line") if isinstance(spec.get("unit_line"), Mapping) else {}
    chrome = build_chrome(
        profile, canvas,
        section_tracker=str(spec.get("section_breadcrumb") or ""),
        action_title=str(spec.get("action_title") or ""),
        metric=str(line.get("metric_bold") or ""),
        unit=str(line.get("unit") or ""),
        period=str(line.get("period") or ""),
        provenance=str(spec.get("provenance_footer") or ""),
        slide_number=slide_number,
        status_sticker=str(spec.get("status_sticker") or ""),
        english_subtitle=str(spec.get("english_subtitle") or ""),
        so_what=str(spec.get("so_what_strip") or ""),
    )
    ctx = _Ctx(
        spec=spec,
        profile=profile,
        frame=chrome.content_frame,
        base_dir=base_dir,
        resolver=resolver,
    )
    body = _BUILDERS[grammar_id](ctx)
    nodes: list[SceneNode] = [*chrome.header, *body, *chrome.footer]
    pitch = spec.get("speaker_pitch_30s") if isinstance(spec.get("speaker_pitch_30s"), Mapping) else {}
    notes = speaker_notes(
        str(pitch.get("script") or f"{spec.get('action_title', 'Exhibit')} — 30s summary."),
        str(pitch.get("transition") or "Next: implication and decision ask."),
    )
    slide = SceneSlide(
        slide_id=str(spec.get("slide_id") or f"s{slide_number:02d}"),
        slide_number=slide_number,
        nodes=nodes,
        background_hex=canvas.ground_hex,
        speaker_notes=notes,
    ).finalize()
    if ledger is not None:
        ledger.record(slide)
    return slide


def compile_deck_from_specs(
    specs: Sequence[Mapping[str, Any]],
    profile_id: str,
    *,
    aspect_ratio: str | None = None,
    ledger: AppearanceLedger | None = None,
    base_dir: str | Path | None = None,
    resolver: Callable[..., list[SceneNode]] | None = None,
) -> SceneDeck:
    """Compile a list of slide specs into a finalized ``SceneDeck``."""
    profile = get_profile(profile_id)
    canvas = Canvas.from_aspect(
        aspect_ratio or profile.default_aspect_ratio, profile.canvas_ground_hex
    )
    slides = [
        compile_grammar(
            str(spec.get("spatial_grammar") or "full-exhibit"), spec, profile,
            canvas=canvas, slide_number=idx, ledger=ledger,
            resolver=resolver, base_dir=base_dir,
        )
        for idx, spec in enumerate(specs, start=1)
    ]
    return SceneDeck(
        deck_id=f"deck-{profile_id}", canvas=canvas,
        style_fingerprint=profile_fingerprint(profile), slides=slides,
    )
