"""Gate 1 · Epistemic, Arithmetic & Editorial Copy Gate.

Hard, deterministic, 100% local checks on semantic slide specs:

* **T8 entity traceability** — every numeric token in titles, callouts,
  sidebars, takeaways, and notes must bind to a valid ``evidence_id`` in the
  Evidence Ledger (or be explicitly marked ``ILLUSTRATIVE — DATA NEEDED``).
* **B-05 anti-redundancy** — takeaway rails / so-what bars may not repeat raw
  numbers already printed on the exhibit or state trivial ``100% - X%``
  remainders.
* **Unit-line completeness & unit discipline** — analytical/framework slides
  require a non-empty ``unit_line`` (metric, unit, period), and bare
  ``points`` is rejected in favour of ``percentage points`` / ``pp``.
* **Meta / placeholder leak scan** — blocks ``TODO``, ``TBD``, ``Lorem
  ipsum``, ``[insert``, ``AI-generated`` and other LLM prompt artifacts.

The gate never mutates slide data and never suppresses failures through any
whitelist.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field as dataclass_field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "T8_ENTITY_TYPES",
    "META_LEAK_PATTERNS",
    "GateIssue",
    "GateResult",
    "check_number_traceability",
    "check_b05_redundancy",
    "check_unit_line",
    "check_meta_leaks",
    "check_formula_arithmetic",
    "check_epistemic_slide",
    "run_epistemic_gate",
    "run_gate1",
    "gate1",
    "epistemic_gate",
    "EpistemicGate",
    "parse_ledger",
]

T8_ENTITY_TYPES: tuple[str, ...] = (
    "metric_name",
    "metric_value",
    "delta_value",
    "ratio_value",
    "contribute_ratio",
    "multiple",
    "cagr",
    "rank",
    "benchmark",
    "anomaly",
    "time_period",
)

# (label, regex, case_sensitive)
META_LEAK_PATTERNS: tuple[tuple[str, str, bool], ...] = (
    ("TODO", r"\bTODO\b", True),
    ("TBD", r"\bTBD\b", True),
    ("Lorem ipsum", r"lorem\s+ipsum", False),
    ("[insert", r"\[insert\b", False),
    ("AI-generated", r"\bai[-_ ]generated\b", False),
    ("As an AI", r"\bas an ai\b", False),
    ("思考过程", r"思考过程", False),
    ("作为AI", r"作为\s*ai", False),
    ("target_language", r"target_language", False),
    ("[必填]", r"\[必填\]", False),
    ("placeholder", r"\bplaceholder\b", False),
    ("待补充", r"待补充", False),
    ("待定", r"待定", False),
    ("{{template}}", r"\{\{[^{}]+\}\}", False),
    ("XXX", r"\bXXX\b", True),
)

_NUMBER_RE = re.compile(
    r"(?<![\w%])"
    r"(?P<token>[+\-−–]?\s*(?:[$¥€£]\s*)?\d[\d,]*(?:\.\d+)?"
    r"(?:\s*(?:%|％|pp|bps|×|x|倍|percentage\s+points?|percent|亿|万|bn|mn|[KMB](?![A-Za-z])))?)"
)
_UNIT_POINTS_RE = re.compile(r"(?<!percentage\s)\bpoints\b", re.IGNORECASE)
_B05_TRIVIAL_REMAINDER_RE = re.compile(
    r"100\s*(?:%|percent)?\s*(?:-|−|–|minus)\s*\d", re.IGNORECASE
)
_B05_REMAINDER_WORD_RE = re.compile(r"(remainder|remaining|其余|剩余|剩下)", re.IGNORECASE)

_SKIP_EXHIBIT_NUMERIC_KEYS = frozenset(
    {
        "slide_id",
        "exhibit_id",
        "archetype_id",
        "kind",
        "data_ref",
        "type",
        "evidence_id",
        "source_id",
        "schema_version",
        "color_hex",
        "fill_hex",
        "stroke_hex",
        "x",
        "y",
        "w",
        "h",
        "left",
        "top",
        "width",
        "height",
        "font_size",
        "size_pt",
        "opacity",
        "z",
        "zorder",
        "id",
        "rank",
        "frame",
        "bbox",
    }
)
_EXHIBIT_TEXT_KEYS = frozenset(
    {
        "label",
        "text",
        "value_label",
        "formatted_text",
        "values",
        "value",
        "data",
        "series",
        "points",
        "categories",
        "numbers",
        "ticks",
        "display",
    }
)


@dataclass
class GateIssue:
    """One deterministic QA finding tied to a gate/slide/field."""

    code: str
    message: str
    severity: str = "error"
    slide_id: str | None = None
    field: str | None = None
    details: dict[str, Any] = dataclass_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
        }
        if self.slide_id is not None:
            out["slide_id"] = self.slide_id
        if self.field is not None:
            out["field"] = self.field
        if self.details:
            out["details"] = self.details
        return out


@dataclass
class GateResult:
    """Common result envelope shared by Gates 1–3."""

    gate: str
    passed: bool
    issues: list[GateIssue] = dataclass_field(default_factory=list)
    checked_slides: int = 0
    metrics: dict[str, Any] = dataclass_field(default_factory=dict)

    @property
    def errors(self) -> list[GateIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def issue_codes(self) -> list[str]:
        return [i.code for i in self.issues]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "oh-my-mbb.qa-gate-result.v1",
            "gate": self.gate,
            "passed": self.passed,
            "checked_slides": self.checked_slides,
            "issue_count": len(self.issues),
            "issues": [issue.to_dict() for issue in self.issues],
            "metrics": self.metrics,
        }


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------


def _norm_ws(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value))
    return re.sub(r"\s+", " ", text).strip()


def _norm_compact(value: Any) -> str:
    return _norm_ws(value).replace(" ", "").replace(",", "").lower()


def _normalize_core(value: str) -> str:
    core = value.replace(",", "").strip()
    if core.startswith("+"):
        core = core[1:]
    core = core.replace("−", "-").replace("–", "-")
    if "." in core:
        core = core.rstrip("0").rstrip(".")
    if core in ("-0", ""):
        core = "0"
    return core


def _iter_numeric_tokens(text: str) -> Iterable[dict[str, str]]:
    """Yield numeric claim tokens with normalized full/core forms."""
    if not text:
        return
    normalized_text = _norm_ws(text)
    for match in _NUMBER_RE.finditer(normalized_text):
        raw = match.group("token").strip()
        end = match.end()
        # Skip identifiers such as B-05 / EV-001 (a hyphen after a letter),
        # while still allowing ordinary ranges like 2024-2026.
        start = match.start()
        if (
            start >= 2
            and normalized_text[start - 1] == "-"
            and normalized_text[start - 2].isalpha()
        ):
            continue
        # Ignore alphanumeric identifiers such as 30s, 3D, Q1, B-05 unless a
        # recognized suffix/currency was consumed by the token itself.
        stripped = raw
        has_suffix = bool(
            re.search(
                r"(%|％|pp|bps|×|x|倍|percentage\s+points?|percent|亿|万|bn|mn|[KMB])$",
                stripped,
            )
        )
        has_currency = stripped[0] in "$¥€£" or "$" in stripped or "¥" in stripped or "€" in stripped
        if end < len(normalized_text) and normalized_text[end].isascii() and normalized_text[end].isalpha():
            if not (has_suffix or has_currency):
                continue
        if raw.startswith("(") or not re.search(r"\d", raw):
            continue
        # Extract the numeric core (digits + decimal + optional sign).
        sign = "-" if raw.lstrip().startswith(("-", "−", "–")) else ""
        digit_match = re.search(r"\d[\d,]*(?:\.\d+)?", raw)
        if not digit_match:
            continue
        core = _normalize_core(sign + digit_match.group(0))
        yield {
            "token": raw,
            "compact": _norm_compact(raw).replace("−", "-").replace("–", "-"),
            "core": core,
        }


def _cores_from_value(value: Any) -> set[str]:
    cores: set[str] = set()
    if value is None:
        return cores
    if isinstance(value, bool):
        return cores
    if isinstance(value, (int, float)):
        cores.add(_normalize_core(str(value)))
        return cores
    if isinstance(value, str):
        for token in _iter_numeric_tokens(value):
            cores.add(token["core"])
    return cores


def _parse_json_if_path(value: Any) -> Any:
    if isinstance(value, (str, Path)):
        path = Path(value).expanduser()
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return value


def _normalize_slides(slides_or_deck: Any) -> list[dict[str, Any]]:
    data = _parse_json_if_path(slides_or_deck)
    if data is None:
        return []
    if isinstance(data, list):
        return [s for s in data if isinstance(s, dict)]
    if isinstance(data, dict):
        if "slides" in data and isinstance(data["slides"], list):
            return [s for s in data["slides"] if isinstance(s, dict)]
        if "nodes" in data or "action_title" in data or "role" in data:
            return [data]
    return []


def parse_ledger(ledger: Any) -> tuple[set[str], list[dict[str, Any]]]:
    """Parse an Evidence Ledger (or engagement-state envelope) to valid IDs."""
    data = _parse_json_if_path(ledger)
    items: list[dict[str, Any]] = []
    if data is None:
        return set(), items
    if isinstance(data, dict):
        if isinstance(data.get("evidence"), dict):
            data = data["evidence"]
        raw_items = data.get("items")
        if isinstance(raw_items, list):
            items = [item for item in raw_items if isinstance(item, dict)]
    elif isinstance(data, list):
        items = [item for item in data if isinstance(item, dict)]
    valid_ids = {
        str(item["evidence_id"])
        for item in items
        if isinstance(item.get("evidence_id"), str)
        and re.fullmatch(r"EV-[0-9]{3,5}", str(item.get("evidence_id")))
    }
    return valid_ids, items


# ---------------------------------------------------------------------------
# Field extraction
# ---------------------------------------------------------------------------


def _iter_strings(value: Any, path: str = "") -> Iterable[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            yield from _iter_strings(child, child_path)
    elif isinstance(value, (list, tuple)):
        for idx, child in enumerate(value):
            yield from _iter_strings(child, f"{path}[{idx}]")


def _claim_text_fields(slide: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Visible narrative fields that require T8 numeric traceability."""
    fields: list[tuple[str, str]] = []
    for key in (
        "action_title",
        "title",
        "headline",
        "callout",
        "sidebar",
        "notes",
        "speaker_notes",
        "so_what_strip",
    ):
        value = slide.get(key)
        if isinstance(value, str) and value.strip():
            fields.append((key, value))
        elif isinstance(value, list):
            for idx, item in enumerate(value):
                if isinstance(item, str) and item.strip():
                    fields.append((f"{key}[{idx}]", item))
                elif isinstance(item, dict):
                    for sub_key, sub_val in item.items():
                        if isinstance(sub_val, str) and sub_val.strip():
                            fields.append((f"{key}[{idx}].{sub_key}", sub_val))
    takeaways = slide.get("takeaways")
    if isinstance(takeaways, list):
        for idx, takeaway in enumerate(takeaways):
            if not isinstance(takeaway, dict):
                continue
            for key in ("lead_in_bold", "interpretation"):
                val = takeaway.get(key)
                if isinstance(val, str) and val.strip():
                    fields.append((f"takeaways[{idx}].{key}", val))
    exhibits = slide.get("exhibits")
    if isinstance(exhibits, list):
        for idx, exhibit in enumerate(exhibits):
            if not isinstance(exhibit, dict):
                continue
            annotations = exhibit.get("annotations")
            if isinstance(annotations, list):
                for jdx, annotation in enumerate(annotations):
                    if isinstance(annotation, dict):
                        label = annotation.get("label")
                        if isinstance(label, str) and label.strip():
                            fields.append((f"exhibits[{idx}].annotations[{jdx}].label", label))
    # Speaker pitch script/transition are visible in the presenter notes.
    pitch = slide.get("speaker_pitch_30s")
    if isinstance(pitch, dict):
        for key in ("script", "transition"):
            val = pitch.get(key)
            if isinstance(val, str) and val.strip():
                fields.append((f"speaker_pitch_30s.{key}", val))
    return fields


def _has_illustrative_sticker(slide: Mapping[str, Any]) -> bool:
    combined = " ".join(text for _, text in _iter_strings(slide))
    return bool(
        re.search(r"illustrative\s*[—\-–:]*\s*data\s+needed", combined, re.IGNORECASE)
    )


# ---------------------------------------------------------------------------
# Gate 1 checks
# ---------------------------------------------------------------------------


def check_number_traceability(
    slide: Mapping[str, Any],
    ledger: Any = None,
    *,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Check T8 entity coverage, evidence linkage, and unlinked numeric claims."""
    issues: list[GateIssue] = []
    sid = slide_id or str(slide.get("slide_id") or slide.get("id") or "slide")
    valid_ids, _ = parse_ledger(ledger)
    sticker = _has_illustrative_sticker(slide)
    linked_cores: set[str] = set()
    illustrative_cores: set[str] = set()

    entities = slide.get("inline_entities")
    if entities is None:
        entities = []
    if not isinstance(entities, list):
        issues.append(
            GateIssue(
                "T8_INVALID_ENTITIES",
                "inline_entities must be a list of T8 narrative entities",
                slide_id=sid,
                field="inline_entities",
            )
        )
        entities = []

    for idx, entity in enumerate(entities):
        field_name = f"inline_entities[{idx}]"
        if not isinstance(entity, dict):
            issues.append(
                GateIssue(
                    "T8_INVALID_ENTITY",
                    "T8 entity must be a mapping",
                    slide_id=sid,
                    field=field_name,
                )
            )
            continue
        entity_type = entity.get("entity_type")
        if entity_type not in T8_ENTITY_TYPES:
            issues.append(
                GateIssue(
                    "T8_INVALID_ENTITY_TYPE",
                    f"unsupported T8 entity_type {entity_type!r}",
                    slide_id=sid,
                    field=f"{field_name}.entity_type",
                    details={"entity_type": entity_type},
                )
            )
        if "formatted_text" not in entity or "raw_value" not in entity:
            issues.append(
                GateIssue(
                    "T8_INVALID_ENTITY",
                    "T8 entity requires raw_value and formatted_text",
                    slide_id=sid,
                    field=field_name,
                )
            )
        formatted = entity.get("formatted_text", "")
        raw_value = entity.get("raw_value", "")
        cores = _cores_from_value(formatted) | _cores_from_value(raw_value)
        evidence_id = entity.get("evidence_id")
        if evidence_id == "ILLUSTRATIVE":
            if not sticker:
                issues.append(
                    GateIssue(
                        "ILLUSTRATIVE_STICKER_MISSING",
                        "ILLUSTRATIVE evidence requires explicit 'ILLUSTRATIVE — DATA NEEDED' sticker",
                        slide_id=sid,
                        field=f"{field_name}.evidence_id",
                    )
                )
            else:
                illustrative_cores |= cores
            continue
        if not isinstance(evidence_id, str) or evidence_id not in valid_ids:
            issues.append(
                GateIssue(
                    "T8_UNLINKED_EVIDENCE_ID",
                    f"T8 entity evidence_id {evidence_id!r} is not present in the Evidence Ledger",
                    slide_id=sid,
                    field=f"{field_name}.evidence_id",
                    details={"evidence_id": evidence_id, "formatted_text": formatted},
                )
            )
            continue
        linked_cores |= cores

    allowed_cores = linked_cores | illustrative_cores
    for field_name, text in _claim_text_fields(slide):
        for token in _iter_numeric_tokens(text):
            if token["core"] in allowed_cores:
                continue
            # Also accept a compact string match inside an entity's formatted_text,
            # which covers edge cases such as signed deltas or compound units.
            if any(
                token["compact"]
                and token["compact"]
                in _norm_compact(ent.get("formatted_text", ""))
                for ent in entities
                if isinstance(ent, dict)
                and (
                    ent.get("evidence_id") in valid_ids
                    or (ent.get("evidence_id") == "ILLUSTRATIVE" and sticker)
                )
            ):
                continue
            issues.append(
                GateIssue(
                    "UNLINKED_NUMERIC_TOKEN",
                    f"numeric claim {token['token']!r} in {field_name} is not linked to a valid T8 evidence_id",
                    slide_id=sid,
                    field=field_name,
                    details={"token": token["token"], "core": token["core"]},
                )
            )
    return issues


def _collect_exhibit_numbers(
    slide: Mapping[str, Any], exhibit_data: Any = None
) -> set[str]:
    cores: set[str] = set()

    def walk(value: Any, key: str = "") -> None:
        if isinstance(value, dict):
            for child_key, child in value.items():
                if child_key in _SKIP_EXHIBIT_NUMERIC_KEYS:
                    continue
                walk(child, str(child_key))
        elif isinstance(value, (list, tuple)):
            for child in value:
                walk(child, key)
        elif isinstance(value, bool):
            return
        elif isinstance(value, (int, float)):
            if key not in _SKIP_EXHIBIT_NUMERIC_KEYS:
                cores.add(_normalize_core(str(value)))
        elif isinstance(value, str):
            if key in _EXHIBIT_TEXT_KEYS or key == "":
                for token in _iter_numeric_tokens(value):
                    cores.add(token["core"])

    explicit = slide.get("exhibit_numbers")
    if isinstance(explicit, (list, tuple)):
        for item in explicit:
            cores |= _cores_from_value(item)
    elif explicit is not None:
        cores |= _cores_from_value(explicit)
    exhibits = slide.get("exhibits")
    if isinstance(exhibits, list):
        for exhibit in exhibits:
            if isinstance(exhibit, dict):
                walk(exhibit)
    if exhibit_data is not None:
        walk(exhibit_data)
    return cores


def check_b05_redundancy(
    slide: Mapping[str, Any],
    *,
    exhibit_data: Any = None,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Rule B-05: takeaways/so-what may not repeat raw exhibit values or trivial remainders."""
    issues: list[GateIssue] = []
    sid = slide_id or str(slide.get("slide_id") or slide.get("id") or "slide")
    exhibit_cores = _collect_exhibit_numbers(slide, exhibit_data)
    # B-05 also applies between the action title/body and the takeaway rail:
    # repeating a title figure verbatim adds no so-what value.
    title_cores: set[str] = set()
    for key in ("action_title", "title", "headline"):
        value = slide.get(key)
        if isinstance(value, str):
            title_cores |= {
                core
                for core in _cores_from_value(value)
                # Bare calendar years in a title are context, not raw data values.
                if not re.fullmatch(r"(?:19|20|21)\d{2}", core)
            }
    exhibit_cores |= title_cores

    narrative_fields: list[tuple[str, str]] = []
    takeaways = slide.get("takeaways")
    if isinstance(takeaways, list):
        for idx, takeaway in enumerate(takeaways):
            if not isinstance(takeaway, dict):
                continue
            for key in ("lead_in_bold", "interpretation"):
                text = takeaway.get(key)
                if isinstance(text, str) and text.strip():
                    narrative_fields.append((f"takeaways[{idx}].{key}", text))
    so_what = slide.get("so_what_strip")
    if isinstance(so_what, str) and so_what.strip():
        narrative_fields.append(("so_what_strip", so_what))

    for field_name, text in narrative_fields:
        normalized = _norm_ws(text)
        if _B05_TRIVIAL_REMAINDER_RE.search(normalized) or (
            _B05_REMAINDER_WORD_RE.search(normalized)
            and re.search(r"100\s*%?\s*[-–−]", normalized)
        ):
            issues.append(
                GateIssue(
                    "B05_TRIVIAL_REMAINDER",
                    "B-05 violation: takeaway/so-what merely states a trivial 100% - X% remainder",
                    slide_id=sid,
                    field=field_name,
                    details={"text": normalized},
                )
            )
        for token in _iter_numeric_tokens(normalized):
            core = token["core"]
            if core in exhibit_cores:
                issues.append(
                    GateIssue(
                        "B05_RAW_NUMBER_REPEAT",
                        f"B-05 violation: {field_name} repeats raw exhibit value {token['token']!r}; explain the so-what instead",
                        slide_id=sid,
                        field=field_name,
                        details={"token": token["token"], "core": core},
                    )
                )
            elif "%" in token["token"] or "％" in token["token"]:
                # Complement of an exhibit percentage is also a trivial remainder.
                try:
                    value = float(core)
                except ValueError:
                    continue
                if _B05_REMAINDER_WORD_RE.search(normalized) and any(
                    _is_percent_complement(value, ex)
                    for ex in exhibit_cores
                ):
                    issues.append(
                        GateIssue(
                            "B05_TRIVIAL_REMAINDER",
                            f"B-05 violation: {field_name} restates the complement of an exhibit percentage ({token['token']!r})",
                            slide_id=sid,
                            field=field_name,
                            details={"token": token["token"], "core": core},
                        )
                    )
    return issues


def _is_percent_complement(value: float, exhibit_core: str) -> bool:
    try:
        exhibit_value = float(exhibit_core)
    except ValueError:
        return False
    return abs((value + exhibit_value) - 100.0) <= 0.05


def check_unit_line(
    slide: Mapping[str, Any],
    *,
    require_unit_line: bool = True,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Require a complete unit line on analytical/framework/quantitative slides."""
    issues: list[GateIssue] = []
    sid = slide_id or str(slide.get("slide_id") or slide.get("id") or "slide")
    role = str(slide.get("role") or "").lower()
    exhibits = slide.get("exhibits") if isinstance(slide.get("exhibits"), list) else []
    has_quantitative = any(
        isinstance(ex, dict) and ex.get("kind") == "quantitative-chart" for ex in exhibits
    )
    needs_unit_line = role in ("analytical", "framework") or has_quantitative
    unit_line = slide.get("unit_line")
    if require_unit_line and needs_unit_line:
        if not isinstance(unit_line, dict):
            issues.append(
                GateIssue(
                    "UNIT_LINE_MISSING",
                    "analytical/framework/quantitative slide is missing a unit_line object",
                    slide_id=sid,
                    field="unit_line",
                    details={"role": role, "has_quantitative_exhibit": has_quantitative},
                )
            )
        else:
            missing = [
                key
                for key in ("metric_bold", "unit", "period")
                if not isinstance(unit_line.get(key), str) or not unit_line.get(key, "").strip()
            ]
            if missing:
                issues.append(
                    GateIssue(
                        "UNIT_LINE_INCOMPLETE",
                        f"unit_line is missing required field(s): {', '.join(missing)}",
                        slide_id=sid,
                        field="unit_line",
                        details={"missing_fields": missing},
                    )
                )
    # Unit discipline applies whenever a unit line exists.
    if isinstance(unit_line, dict):
        unit_text = str(unit_line.get("unit") or "")
        if _UNIT_POINTS_RE.search(unit_text):
            issues.append(
                GateIssue(
                    "UNIT_DISCIPLINE_POINTS",
                    "bare 'points' unit is banned; use 'pp' in labels and 'percentage points' in sentences",
                    slide_id=sid,
                    field="unit_line.unit",
                    details={"unit": unit_text},
                )
            )
    for field_name, text in _claim_text_fields(slide):
        for match in _UNIT_POINTS_RE.finditer(text):
            start = max(0, match.start() - 12)
            context = text[start : match.end() + 12]
            if "percentage" in context.lower():
                continue
            issues.append(
                GateIssue(
                    "UNIT_DISCIPLINE_POINTS",
                    "bare 'points' is banned in narrative text; use 'percentage points' or 'pp'",
                    slide_id=sid,
                    field=field_name,
                    details={"excerpt": context.strip()},
                )
            )
            break
    return issues


def check_meta_leaks(
    slide: Mapping[str, Any],
    *,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Scan all slide strings for prompt/meta/placeholder artifacts."""
    issues: list[GateIssue] = []
    sid = slide_id or str(slide.get("slide_id") or slide.get("id") or "slide")
    hits: dict[str, list[str]] = {}
    for path, text in _iter_strings(slide):
        for label, pattern, case_sensitive in META_LEAK_PATTERNS:
            flags = 0 if case_sensitive else re.IGNORECASE
            if re.search(pattern, text, flags):
                hits.setdefault(label, []).append(path or "<root>")
    for label, locations in sorted(hits.items()):
        issues.append(
            GateIssue(
                "META_LEAK",
                f"meta-prompt or placeholder leak detected: {label}",
                slide_id=sid,
                field=locations[0],
                details={"pattern": label, "locations": sorted(set(locations))},
            )
        )
    return issues


def check_epistemic_slide(
    slide: Mapping[str, Any],
    ledger: Any = None,
    *,
    slide_id: str | None = None,
    require_unit_line: bool = True,
    exhibit_data: Any = None,
) -> list[GateIssue]:
    """Run all Gate 1 checks for one semantic slide spec."""
    sid = slide_id or str(slide.get("slide_id") or slide.get("id") or "slide")
    issues: list[GateIssue] = []
    issues.extend(check_number_traceability(slide, ledger, slide_id=sid))
    issues.extend(check_b05_redundancy(slide, exhibit_data=exhibit_data, slide_id=sid))
    issues.extend(
        check_unit_line(slide, require_unit_line=require_unit_line, slide_id=sid)
    )
    issues.extend(check_meta_leaks(slide, slide_id=sid))
    return issues


_FORMULA_CHECK_KEYS = (
    "formula_checks",
    "arithmetic_checks",
    "metric_checks",
    "calculations",
    "recompute_checks",
)


def _looks_like_formula_check(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and ("kind" in value or "metric" in value)
        and "inputs" in value
        and ("claimed" in value or "value" in value)
    )


def _normalise_formula_check(
    raw: Mapping[str, Any],
    *,
    slide_id: str | None = None,
    metric: str | None = None,
) -> dict[str, Any]:
    check = dict(raw)
    if "claimed" not in check and "value" in check:
        check["claimed"] = check.pop("value")
    if "metric" not in check:
        check["metric"] = metric or check.get("name") or check.get("evidence_id") or "unnamed_metric"
    if slide_id and not check.get("slide_id"):
        check["slide_id"] = slide_id
    return check


def collect_formula_checks(
    slides_or_deck: Any,
    ledger: Any = None,
    *,
    explicit_checks: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Collect Gate 1 arithmetic checks from explicit args, slides or ledger."""
    checks: list[dict[str, Any]] = []
    if explicit_checks:
        for item in explicit_checks:
            if isinstance(item, Mapping):
                checks.append(_normalise_formula_check(item))

    data = _parse_json_if_path(slides_or_deck)
    if isinstance(data, Mapping):
        for key in _FORMULA_CHECK_KEYS:
            value = data.get(key)
            if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                for item in value:
                    if isinstance(item, Mapping):
                        checks.append(_normalise_formula_check(item))
    for slide in _normalize_slides(data):
        sid = slide.get("slide_id") or slide.get("id")
        for key in _FORMULA_CHECK_KEYS:
            value = slide.get(key)
            if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                for item in value:
                    if isinstance(item, Mapping):
                        checks.append(
                            _normalise_formula_check(
                                item, slide_id=str(sid) if sid else None
                            )
                        )
            elif _looks_like_formula_check(value):
                checks.append(
                    _normalise_formula_check(
                        value, slide_id=str(sid) if sid else None
                    )
                )
        for exhibit in slide.get("exhibits") or []:
            if not isinstance(exhibit, Mapping):
                continue
            for key in _FORMULA_CHECK_KEYS:
                value = exhibit.get(key)
                if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                    for item in value:
                        if isinstance(item, Mapping):
                            checks.append(
                                _normalise_formula_check(
                                    item, slide_id=str(sid) if sid else None
                                )
                            )
                elif _looks_like_formula_check(value):
                    checks.append(
                        _normalise_formula_check(
                            value, slide_id=str(sid) if sid else None
                        )
                    )

    ledger_data = _parse_json_if_path(ledger)
    if isinstance(ledger_data, Mapping):
        evidence_body = ledger_data.get("evidence") if isinstance(ledger_data.get("evidence"), Mapping) else ledger_data
        for key in _FORMULA_CHECK_KEYS:
            value = evidence_body.get(key)
            if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
                for item in value:
                    if isinstance(item, Mapping):
                        checks.append(_normalise_formula_check(item))
        for item in evidence_body.get("items") or []:
            if not isinstance(item, Mapping):
                continue
            nested = item.get("formula_check")
            if isinstance(nested, Mapping):
                checks.append(
                    _normalise_formula_check(
                        nested,
                        metric=str(item.get("metric", "")),
                        slide_id=str(item["slide_id"]) if item.get("slide_id") else None,
                    )
                )
            elif _looks_like_formula_check(item):
                checks.append(
                    _normalise_formula_check(
                        item,
                        metric=str(item.get("metric", "")),
                        slide_id=str(item["slide_id"]) if item.get("slide_id") else None,
                    )
                )
            elif item.get("kind") and item.get("inputs"):
                check = dict(item)
                if "claimed" not in check:
                    check["claimed"] = item.get("value")
                checks.append(
                    _normalise_formula_check(
                        check,
                        metric=str(item.get("metric", "")),
                        slide_id=str(item["slide_id"]) if item.get("slide_id") else None,
                    )
                )
    return checks


def check_formula_arithmetic(
    checks: Sequence[Mapping[str, Any]],
    *,
    slide_id: str | None = None,
) -> tuple[list[GateIssue], dict[str, Any]]:
    """Independently recompute arithmetic checks via ``etl.verifier``."""
    issues: list[GateIssue] = []
    if not checks:
        return issues, {
            "formula_checks_total": 0,
            "formula_checks_passed": 0,
            "formula_checks_failed": 0,
        }
    try:
        from ..etl.verifier import verify_formulas
    except Exception as exc:  # pragma: no cover - dependency guard
        return [
            GateIssue(
                "FORMULA_VERIFIER_UNAVAILABLE",
                f"etl.verifier could not be imported for arithmetic checks: {exc}",
                slide_id=slide_id,
            )
        ], {
            "formula_checks_total": len(checks),
            "formula_checks_passed": 0,
            "formula_checks_failed": len(checks),
        }
    normalised = [
        _normalise_formula_check(item, slide_id=slide_id)
        for item in checks
        if isinstance(item, Mapping)
    ]
    report = verify_formulas(normalised, strict=False)
    for idx, spec in enumerate(normalised):
        result = getattr(report, "results", [])[idx] if idx < len(getattr(report, "results", [])) else None
        if result is not None and result.passed:
            continue
        metric = str(spec.get("metric", "unnamed_metric"))
        claimed = spec.get("claimed")
        recomputed = getattr(result, "recomputed", None) if result else None
        diff = getattr(result, "diff", None) if result else None
        error = getattr(result, "error", None) if result else None
        issues.append(
            GateIssue(
                "FORMULA_MISMATCH",
                f"arithmetic recomputation failed for {metric!r}: "
                f"claimed={claimed}, recomputed={recomputed}, diff={diff}"
                + (f" ({error})" if error else ""),
                slide_id=str(spec.get("slide_id") or slide_id or "slide"),
                field=f"formula_checks[{idx}]",
                details={
                    "metric": metric,
                    "kind": spec.get("kind"),
                    "claimed": claimed,
                    "recomputed": recomputed,
                    "diff": diff,
                    "tolerance": spec.get("tolerance"),
                    "error": error,
                },
            )
        )
    failed = len(issues)
    return issues, {
        "formula_checks_total": len(normalised),
        "formula_checks_passed": max(0, len(normalised) - failed),
        "formula_checks_failed": failed,
    }


def run_epistemic_gate(
    slides_or_deck: Any,
    ledger: Any = None,
    *,
    require_unit_line: bool = True,
    exhibit_data: Any = None,
    formula_checks: Sequence[Mapping[str, Any]] | None = None,
    arithmetic_checks: Sequence[Mapping[str, Any]] | None = None,
    checks: Sequence[Mapping[str, Any]] | None = None,
) -> GateResult:
    """Run Gate 1 across a slide list or engagement-state/04-slides envelope."""
    data = _parse_json_if_path(slides_or_deck)
    if ledger is None and isinstance(data, dict):
        if "evidence" in data:
            ledger = data.get("evidence")
    slides = _normalize_slides(data)
    issues: list[GateIssue] = []
    for idx, slide in enumerate(slides, start=1):
        sid = str(slide.get("slide_id") or slide.get("id") or f"slide-{idx:02d}")
        issues.extend(
            check_epistemic_slide(
                slide,
                ledger,
                slide_id=sid,
                require_unit_line=require_unit_line,
                exhibit_data=exhibit_data,
            )
        )
    explicit_checks: list[Mapping[str, Any]] = []
    for candidate in (formula_checks, arithmetic_checks, checks):
        if candidate:
            explicit_checks.extend(
                item for item in candidate if isinstance(item, Mapping)
            )
    collected_checks = collect_formula_checks(
        data, ledger, explicit_checks=explicit_checks or None
    )
    formula_issues, formula_metrics = check_formula_arithmetic(collected_checks)
    issues.extend(formula_issues)
    code_counts = Counter(issue.code for issue in issues)
    passed = not any(issue.severity == "error" for issue in issues)
    return GateResult(
        gate="gate1-epistemic",
        passed=passed,
        issues=issues,
        checked_slides=len(slides),
        metrics={
            "slides_checked": len(slides),
            "issues_total": len(issues),
            "issues_by_code": dict(sorted(code_counts.items())),
            **formula_metrics,
        },
    )


# Convenient aliases used by callers/tests.
run_gate1 = run_epistemic_gate
gate1 = run_epistemic_gate
epistemic_gate = run_epistemic_gate


class EpistemicGate:
    """Convenience facade around the Gate 1 functions."""

    run = staticmethod(run_epistemic_gate)
    check_slide = staticmethod(check_epistemic_slide)
    check_number_traceability = staticmethod(check_number_traceability)
    check_b05_redundancy = staticmethod(check_b05_redundancy)
    check_unit_line = staticmethod(check_unit_line)
    check_meta_leaks = staticmethod(check_meta_leaks)
    check_formula_arithmetic = staticmethod(check_formula_arithmetic)
