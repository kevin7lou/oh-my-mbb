"""Hot-pluggable conceptual-framework loader & compiler.

Reads ``knowledge/frameworks/*.yaml`` (validated against
``schemas/extension-manifest.schema.json``), binds an optional content payload
to the preset's semantic slots, and compiles the result through one of the
eight parametric topology solvers in :mod:`mbb_core.frameworks.topologies`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

from ..contracts import validation_errors
from ..ir import FramePt, SceneNode
from ..tokens.profiles import StyleProfile, get_profile
from .topologies import TOPOLOGY_IDS, SlotView, compile_topology

__all__ = [
    "FrameworkLoadError",
    "FrameworkCapacityError",
    "FrameworkSlot",
    "FrameworkCapacity",
    "FrameworkPreset",
    "discover_frameworks_dir",
    "parse_preset",
    "load_preset",
    "load_presets",
    "load_all_presets",
    "bind_content",
    "compile_preset",
    "compile_all",
    "load_and_compile_all",
]

_DEFAULT_FRAME = FramePt(0.0, 0.0, 960.0, 540.0)


class FrameworkLoadError(ValueError):
    """Raised when a YAML preset fails schema or structural validation."""


class FrameworkCapacityError(FrameworkLoadError):
    """Raised when slot count falls outside the preset's declared capacity."""


@dataclass(frozen=True)
class FrameworkSlot:
    slot_id: str
    role: str
    default_label: str
    emphasis: bool = False


@dataclass(frozen=True)
class FrameworkCapacity:
    min_nodes: int
    max_nodes: int
    max_chars_per_node: int


@dataclass(frozen=True)
class FrameworkPreset:
    id: str
    title: str
    topology_id: str
    slots: tuple[FrameworkSlot, ...]
    capacity: FrameworkCapacity
    tags: tuple[str, ...] = ()
    version: str = "1.0.0"
    reporting_chapter: str | None = None
    focal_slot_rule: str | None = None
    source_path: str | None = None

    @property
    def slot_map(self) -> dict[str, FrameworkSlot]:
        return {s.slot_id: s for s in self.slots}


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------


def discover_frameworks_dir() -> Path:
    """Locate the repository's ``knowledge/frameworks`` directory (offline)."""
    env = os.environ.get("MBB_FRAMEWORKS_DIR")
    if env:
        p = Path(env).expanduser()
        if p.is_dir():
            return p.resolve()
        raise FileNotFoundError(f"MBB_FRAMEWORKS_DIR={env!r} is not a directory")
    here = Path(__file__).resolve()
    for base in (here.parent, *here.parents):
        cand = base / "knowledge" / "frameworks"
        if cand.is_dir():
            return cand.resolve()
    raise FileNotFoundError(
        "Could not locate knowledge/frameworks/. Set MBB_FRAMEWORKS_DIR to the "
        "directory containing *.yaml framework presets."
    )


# --------------------------------------------------------------------------
# Parsing & validation
# --------------------------------------------------------------------------


def _schema_errors(doc: Any) -> list[Any]:
    return validation_errors(doc, "extension-manifest")


def parse_preset(doc: Any, *, source: str | None = None) -> FrameworkPreset:
    """Validate a parsed YAML mapping and build a :class:`FrameworkPreset`."""
    where = f" ({source})" if source else ""
    errors = _schema_errors(doc)
    if errors:
        first = errors[0]
        loc = "/".join(str(p) for p in first.absolute_path) or "<root>"
        raise FrameworkLoadError(
            f"Invalid framework manifest{where}: {len(errors)} schema error(s); "
            f"first at {loc}: {first.message}"
        )
    if not isinstance(doc, Mapping):
        raise FrameworkLoadError(f"Framework manifest{where} must be a mapping")
    if doc.get("extension_kind") != "conceptual-framework":
        raise FrameworkLoadError(
            f"{where.strip() or 'Manifest'}: extension_kind must be "
            f"'conceptual-framework', got {doc.get('extension_kind')!r}"
        )
    spec = doc.get("framework_spec")
    if not isinstance(spec, Mapping):
        raise FrameworkLoadError(f"Framework manifest{where} is missing framework_spec")
    topology_id = str(spec.get("topology_id", ""))
    if topology_id not in TOPOLOGY_IDS:
        raise FrameworkLoadError(
            f"Unknown topology_id {topology_id!r}{where}; expected one of {sorted(TOPOLOGY_IDS)}"
        )

    raw_slots = spec.get("slots")
    if not isinstance(raw_slots, list) or not raw_slots:
        raise FrameworkLoadError(f"framework_spec.slots must be a non-empty list{where}")
    seen: set[str] = set()
    slots: list[FrameworkSlot] = []
    for idx, raw in enumerate(raw_slots):
        if not isinstance(raw, Mapping):
            raise FrameworkLoadError(f"slot #{idx} must be a mapping{where}")
        sid = raw.get("slot_id")
        role = raw.get("role")
        label = raw.get("default_label")
        if not isinstance(sid, str) or not sid:
            raise FrameworkLoadError(f"slot #{idx} is missing slot_id{where}")
        if sid in seen:
            raise FrameworkLoadError(f"duplicate slot_id {sid!r}{where}")
        seen.add(sid)
        if not isinstance(role, str) or not role:
            raise FrameworkLoadError(f"slot {sid!r} is missing role{where}")
        if not isinstance(label, str):
            raise FrameworkLoadError(f"slot {sid!r} is missing default_label{where}")
        slots.append(FrameworkSlot(slot_id=sid, role=role, default_label=label, emphasis=bool(raw.get("emphasis", False))))

    cap_raw = spec.get("capacity") or {}
    capacity = FrameworkCapacity(
        min_nodes=int(cap_raw.get("min_nodes", 2)),
        max_nodes=int(cap_raw.get("max_nodes", 24)),
        max_chars_per_node=int(cap_raw.get("max_chars_per_node", 48)),
    )
    if capacity.min_nodes < 2 or capacity.max_nodes > 24 or capacity.min_nodes > capacity.max_nodes:
        raise FrameworkCapacityError(f"Invalid capacity bounds {capacity}{where}")
    if capacity.max_chars_per_node < 1:
        raise FrameworkCapacityError(f"max_chars_per_node must be >= 1{where}")
    if not (capacity.min_nodes <= len(slots) <= capacity.max_nodes):
        raise FrameworkCapacityError(
            f"Preset defines {len(slots)} slots, outside declared capacity "
            f"[{capacity.min_nodes}, {capacity.max_nodes}]{where}"
        )

    tags = doc.get("tags") or []
    if not isinstance(tags, Sequence) or isinstance(tags, (str, bytes)):
        tags = []
    return FrameworkPreset(
        id=str(doc["id"]),
        title=str(doc["title"]),
        topology_id=topology_id,
        slots=tuple(slots),
        capacity=capacity,
        tags=tuple(str(t) for t in tags),
        version=str(doc.get("version", "1.0.0")),
        reporting_chapter=(str(spec["reporting_chapter"]) if spec.get("reporting_chapter") is not None else None),
        focal_slot_rule=(str(spec["focal_slot_rule"]) if spec.get("focal_slot_rule") is not None else None),
        source_path=source,
    )


def load_preset(path: str | os.PathLike[str]) -> FrameworkPreset:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise FrameworkLoadError(f"Cannot read framework preset {p}: {exc}") from exc
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise FrameworkLoadError(f"Invalid YAML in {p.name}: {exc}") from exc
    return parse_preset(doc, source=str(p))


def load_presets(paths: Iterable[str | os.PathLike[str]]) -> list[FrameworkPreset]:
    return [load_preset(p) for p in paths]


def _yaml_paths(directory: Path) -> list[Path]:
    return sorted(
        p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in (".yaml", ".yml") and not p.name.startswith(".")
    )


def load_all_presets(directory: str | os.PathLike[str] | None = None) -> list[FrameworkPreset]:
    """Load every framework YAML under *directory* (default: knowledge/frameworks)."""
    d = Path(directory).expanduser() if directory is not None else discover_frameworks_dir()
    if not d.is_dir():
        raise FrameworkLoadError(f"Framework directory does not exist: {d}")
    paths = _yaml_paths(d)
    out: list[FrameworkPreset] = []
    seen_ids: dict[str, str] = {}
    for p in paths:
        preset = load_preset(p)
        if preset.id in seen_ids:
            raise FrameworkLoadError(
                f"Duplicate framework id {preset.id!r} in {p.name} and {seen_ids[preset.id]}"
            )
        seen_ids[preset.id] = p.name
        out.append(preset)
    return out


# --------------------------------------------------------------------------
# Content binding
# --------------------------------------------------------------------------


def _cap_node_chars(text: str, limit: int) -> str:
    """Enforce the preset's declared ``capacity.max_chars_per_node`` contract.

    This is a hard capacity guard on the *bound payload* only — topology
    renderers never chop copy: every label inside ``F1..F8`` is wrapped with
    word/CJK-aware line breaking and harmonised via ``PeerFontHarmonizer``.
    """
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _normalise_payload(payload: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if payload is None:
        return {}
    if not isinstance(payload, Mapping):
        raise FrameworkLoadError("Content payload must be a mapping keyed by slot_id")
    if set(payload.keys()) == {"slots"} and isinstance(payload.get("slots"), Mapping):
        return payload["slots"]  # type: ignore[return-value]
    return payload


def bind_content(preset: FrameworkPreset, payload: Mapping[str, Any] | None = None) -> list[SlotView]:
    """Bind optional content to every preset slot, returning display views.

    Besides ``label`` / ``detail`` / ``emphasis``, a slot payload may carry
    structured v2.0 fields: ``items`` (F1 pillar sub-cards, F5 lane tasks),
    ``style`` (``pediment``, ``funnel``, ``staircase``, ``value-curve``) and
    ``parent_id`` (F6 explicit cascade edges).
    """
    content = _normalise_payload(payload)
    slot_ids = {s.slot_id for s in preset.slots}
    unknown = sorted(set(content.keys()) - slot_ids)
    if unknown:
        raise FrameworkLoadError(
            f"Unknown slot_id(s) {unknown} for preset {preset.id!r}; expected {sorted(slot_ids)}"
        )
    limit = preset.capacity.max_chars_per_node
    views: list[SlotView] = []
    for slot in preset.slots:
        raw = content.get(slot.slot_id)
        detail: str | None = None
        emphasis = slot.emphasis
        label = slot.default_label
        items: tuple[Any, ...] = ()
        style: str | None = None
        parent_id: str | None = None
        if isinstance(raw, str):
            label = raw
        elif isinstance(raw, Mapping):
            if raw.get("label") not in (None, ""):
                label = str(raw["label"])
            d = raw.get("detail", raw.get("description"))
            if d not in (None, ""):
                detail = _cap_node_chars(str(d), max(8, limit * 3))
            if "emphasis" in raw:
                emphasis = bool(raw["emphasis"])
            raw_items = raw.get("items")
            if isinstance(raw_items, (list, tuple)):
                items = tuple(raw_items)
            if raw.get("style") not in (None, ""):
                style = str(raw["style"])
            if raw.get("parent_id") not in (None, ""):
                parent_id = str(raw["parent_id"])
        elif raw is not None:
            raise FrameworkLoadError(
                f"Slot {slot.slot_id!r} content must be a string or mapping, got {type(raw).__name__}"
            )
        views.append(
            SlotView(
                slot_id=slot.slot_id,
                role=slot.role,
                label=_cap_node_chars(label, limit),
                detail=detail,
                emphasis=emphasis,
                items=items,
                style=style,
                parent_id=parent_id,
            )
        )
    return views


# --------------------------------------------------------------------------
# Compilation
# --------------------------------------------------------------------------


def compile_preset(
    preset: FrameworkPreset,
    payload: Mapping[str, Any] | None = None,
    tokens: StyleProfile | None = None,
    frame: FramePt | Sequence[float] | None = None,
    *,
    font_atlas: Any | None = None,
) -> SceneNode:
    """Bind content and compile a preset into a validated-ready ``SceneNode``."""
    style = tokens if tokens is not None else get_profile()
    views = bind_content(preset, payload)
    if not (preset.capacity.min_nodes <= len(views) <= preset.capacity.max_nodes):
        raise FrameworkCapacityError(
            f"Preset {preset.id!r} has {len(views)} nodes, outside "
            f"[{preset.capacity.min_nodes}, {preset.capacity.max_nodes}]"
        )
    return compile_topology(
        preset.topology_id,
        views,
        style,
        _DEFAULT_FRAME if frame is None else frame,
        title=preset.title,
        name=f"fw.{preset.id}",
        font_atlas=font_atlas,
    )


def compile_all(
    presets: Iterable[FrameworkPreset],
    payloads: Mapping[str, Mapping[str, Any]] | None = None,
    tokens: StyleProfile | None = None,
    frame: FramePt | Sequence[float] | None = None,
    *,
    font_atlas: Any | None = None,
) -> dict[str, SceneNode]:
    out: dict[str, SceneNode] = {}
    style = tokens if tokens is not None else get_profile()
    for preset in presets:
        payload = payloads.get(preset.id) if payloads else None
        out[preset.id] = compile_preset(preset, payload, style, frame, font_atlas=font_atlas)
    return out


def load_and_compile_all(
    directory: str | os.PathLike[str] | None = None,
    tokens: StyleProfile | None = None,
    frame: FramePt | Sequence[float] | None = None,
    *,
    font_atlas: Any | None = None,
) -> dict[str, SceneNode]:
    """Convenience: discover, load, bind defaults and compile every preset."""
    return compile_all(load_all_presets(directory), None, tokens, frame, font_atlas=font_atlas)
