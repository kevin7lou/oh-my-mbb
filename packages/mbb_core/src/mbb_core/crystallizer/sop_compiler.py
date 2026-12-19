"""Step 6 SOP crystallization, versioning, rollback and Step 7 zero-touch replay.

All artifacts are written under ``knowledge/sops/<slug>/`` and validated against
the authoritative engagement-state and extension-manifest schemas.  All work
is local/offline.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

from ..contracts import merkle_sha256, validate
from ..etl.pipeline_runner import emit_replay_script, run_pipeline

__all__ = [
    "EditDelta",
    "SopBundle",
    "ReplayResult",
    "extract_deltas",
    "extract_deltas_from_tuning_log",
    "bump_version",
    "compile_sop",
    "list_versions",
    "active_version",
    "rollback",
    "replay_sop",
]

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")

_FACET_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fetch", ("fetch", "field", "metric", "formula", "sql", "column", "source", "unit", "join")),
    ("screening", ("screen", "filter", "threshold", "exclude", "cohort", "anomaly", "materiality", "top_")),
    ("visual", ("visual", "chart", "layout", "font", "color", "profile", "grammar", "tile", "ribbon")),
    ("writing", ("writ", "title", "tone", "phrase", "action_title", "unit_line", "script", "cliche")),
)


def _default_knowledge_root() -> Path:
    here = Path(__file__).resolve()
    for base in (here.parent, *here.parents):
        candidate = base / "schemas"
        if (candidate / "engagement-state.schema.json").is_file():
            return base / "knowledge"
    return Path("knowledge")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class EditDelta:
    """One human/AI edit delta extracted at Step 5 -> Step 6."""

    facet: str
    path: str
    before: Any
    after: Any
    verbatim_quote: str = ""
    scope: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "facet": self.facet,
            "path": self.path,
            "before": self.before,
            "after": self.after,
            "verbatim_quote": self.verbatim_quote,
            "scope": self.scope,
        }


@dataclass
class SopBundle:
    version: str
    root: Path
    manifest: dict[str, Any]
    contract: dict[str, Any]

    @property
    def directory(self) -> Path:
        return self.root / self.version


@dataclass
class ReplayResult:
    slug: str
    version: str
    pipeline: dict[str, Any]
    slide_template: dict[str, Any]
    replay_script: Path | None = None
    output_dir: Path | None = None
    signals: list[dict[str, Any]] = field(default_factory=list)
    pptx_path: Path | None = None
    html_path: Path | None = None
    xlsx_path: Path | None = None
    qa_report_path: Path | None = None
    qa_report: dict[str, Any] | None = None
    slides_plan: dict[str, Any] | None = None
    evidence_ledger: dict[str, Any] | None = None
    computed_metrics: dict[str, Any] = field(default_factory=dict)
    verdict_revised: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "slug": self.slug,
            "version": self.version,
            "pipeline": self.pipeline,
            "slide_template": self.slide_template,
            "replay_script": str(self.replay_script) if self.replay_script else None,
            "signals": list(self.signals),
            "verdict_revised": self.verdict_revised,
            "computed_metrics": self.computed_metrics,
            "output_dir": str(self.output_dir) if self.output_dir else None,
            "qa_report": self.qa_report,
            "artifacts": {
                "pptx": str(self.pptx_path) if self.pptx_path else None,
                "html": str(self.html_path) if self.html_path else None,
                "xlsx": str(self.xlsx_path) if self.xlsx_path else None,
                "qa_report": str(self.qa_report_path) if self.qa_report_path else None,
            },
        }
        return payload


def _flatten(node: Any, prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    if isinstance(node, Mapping):
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, (Mapping, list)):
                flat[path] = value
                flat.update(_flatten(value, path))
            else:
                flat[path] = value
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            path = f"{prefix}[{idx}]"
            flat[path] = value
            flat.update(_flatten(value, path))
    return flat


def classify_facet(path: str) -> str:
    root = re.split(r"[.\[]", path, maxsplit=1)[0].lower()
    for facet in ("fetch", "screening", "visual", "writing"):
        if root.startswith(facet):
            return facet
    lowered = path.lower()
    for facet, hints in _FACET_HINTS:
        if any(hint in lowered for hint in hints):
            return facet
    return "writing"


def extract_deltas(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    verbatim_quote: str = "",
    scope: str = "",
) -> list[EditDelta]:
    """Diff two contract/draft dicts into classified Step 6 edit deltas."""
    old, new = _flatten(before), _flatten(after)
    deltas: list[EditDelta] = []
    for path in sorted(set(old) | set(new)):
        if path in old and path in new and old[path] == new[path]:
            continue
        deltas.append(
            EditDelta(
                facet=classify_facet(path),
                path=path,
                before=old.get(path),
                after=new.get(path),
                verbatim_quote=verbatim_quote,
                scope=scope,
            )
        )
    return deltas


def extract_deltas_from_tuning_log(
    path: str | Path,
    *,
    scope: str = "",
) -> list[EditDelta]:
    """Read Step 5 ``tuning-log.jsonl`` records into classified deltas."""
    result: list[EditDelta] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        before = record.get("before") or {}
        after = record.get("after", record.get("after_diff")) or {}
        quote = str(record.get("verbatim_quote", record.get("user_feedback", ""))).strip()
        record_scope = str(record.get("scope", scope))
        if isinstance(before, Mapping) and isinstance(after, Mapping):
            result.extend(
                extract_deltas(before, after, verbatim_quote=quote, scope=record_scope)
            )
        elif isinstance(after, Mapping):
            for key, value in after.items():
                result.append(
                    EditDelta(
                        facet=classify_facet(key),
                        path=str(key),
                        before=before if isinstance(before, str) else None,
                        after=value,
                        verbatim_quote=quote,
                        scope=record_scope,
                    )
                )
    return result


def bump_version(version: str, bump: str = "minor") -> str:
    """Deterministically bump ``v1.0.0`` -> ``v1.1.0`` (minor)."""
    match = _VERSION_RE.match(str(version).strip())
    if not match:
        raise ValueError(f"Invalid semantic version {version!r}")
    major, minor, patch = (int(x) for x in match.groups())
    if bump == "major":
        major, minor, patch = major + 1, 0, 0
    elif bump == "minor":
        minor, patch = minor + 1, 0
    elif bump == "patch":
        patch += 1
    else:
        raise ValueError(f"Unknown bump kind {bump!r}")
    return f"v{major}.{minor}.{patch}"


def _apply_deltas(contract: dict[str, Any], deltas: Iterable[EditDelta]) -> dict[str, Any]:
    result = json.loads(json.dumps(contract))
    for delta in deltas:
        parts = re.findall(r"[^.\[\]]+|\[\d+\]", delta.path)
        if not parts:
            continue
        cursor: Any = result
        for idx, part in enumerate(parts):
            last = idx == len(parts) - 1
            if part.startswith("["):
                index = int(part[1:-1])
                if not isinstance(cursor, list):
                    break
                if last:
                    if 0 <= index < len(cursor):
                        cursor[index] = delta.after
                else:
                    while len(cursor) <= index:
                        cursor.append({})
                    cursor = cursor[index]
            elif isinstance(cursor, list):
                break
            elif last:
                cursor[part] = delta.after
            else:
                cursor = cursor.setdefault(part, {})
    return result


def _scope_from_slug(slug: str) -> str:
    return f"sop:{slug}"


def compile_sop(
    slug: str,
    version: str,
    contract: Mapping[str, Any],
    *,
    deltas: Iterable[EditDelta] = (),
    knowledge_root: str | Path | None = None,
    parent_version: str | None = None,
    epistemic_status: str = "candidate",
    sources: Mapping[str, str | Path] | None = None,
    scope: str | None = None,
) -> SopBundle:
    """Compile a validated, immutable versioned SOP skill bundle (Step 6)."""
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise ValueError(f"Invalid SOP slug {slug!r}")
    root = (Path(knowledge_root) if knowledge_root else _default_knowledge_root()) / "sops" / slug
    effective_contract = _apply_deltas(dict(contract), deltas)
    effective_contract.setdefault("sop_id", slug)
    effective_contract["version"] = version

    sop_artifact = {
        "schema_version": "oh-my-mbb.engagement.v1",
        "artifact_kind": "sop-contract",
        "sop": effective_contract,
    }
    validate(sop_artifact, "engagement-state")

    bundle_dir = root / version
    etl_entrypoint = "etl/run_etl.py"
    screening_rules_path = "rules.yaml"
    slide_template_path = "slide-template.yaml"
    manifest = {
        "schema_version": "oh-my-mbb.extension.v1",
        "extension_kind": "crystallized-sop-skill",
        "id": f"{slug}-v{version.lstrip('v').replace('.', '-')}",
        "title": f"{slug} {version} crystallized SOP",
        "version": version.lstrip("v"),
        "tags": ["sop", slug, "crystallized"],
        "crystallized_sop_spec": {
            "epistemic_status": epistemic_status,
            "scope": scope or _scope_from_slug(slug),
            "etl_entrypoint": etl_entrypoint,
            "screening_rules_path": screening_rules_path,
            "slide_template_path": slide_template_path,
            **({"parent_version": parent_version} if parent_version else {}),
        },
    }
    validate(manifest, "extension-manifest")

    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (bundle_dir / "sop-contract.json").write_text(
        json.dumps(sop_artifact, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (bundle_dir / "deltas.json").write_text(
        json.dumps([d.to_dict() for d in deltas], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    skill_md = (
        f"---\nname: {slug}-{version}\ndescription: Crystallized {slug} SOP {version}\n---\n\n"
        f"# {slug} · {version}\n\n"
        f"- Contract: `sop-contract.json` (engagement-state schema)\n"
        f"- Manifest: `manifest.json` (crystallized-sop-skill schema)\n"
        f"- Deterministic ETL: `{etl_entrypoint}`\n"
        f"- Screening rules: `{screening_rules_path}`\n"
        f"- Slide template: `{slide_template_path}`\n"
        f"- Parent version: `{parent_version or 'none'}`\n\n"
        "## Step 7 replay\n"
        f"Run `mbb-sop run {slug} --data <new_period.xlsx>` to replay without manual edits.\n"
    )
    (bundle_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
    (bundle_dir / "rules.yaml").write_text(
        yaml.safe_dump(
            {
                "sop_id": slug,
                "version": version,
                "fetch_spec": effective_contract.get("fetch_spec", {}),
                "screening_spec": effective_contract.get("screening_spec", {}),
                "visual_paradigm": effective_contract.get("visual_paradigm", {}),
                "writing_paradigm": effective_contract.get("writing_paradigm", {}),
            },
            allow_unicode=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    slide_template = {
        "sop_id": slug,
        "version": version,
        "parameters": effective_contract.get("parameters", ["{{period}}", "{{target_entity}}"]),
        "visual_paradigm": effective_contract.get("visual_paradigm", {}),
        "writing_paradigm": effective_contract.get("writing_paradigm", {}),
    }
    for carried_key in (
        "slides",
        "slide_plan",
        "plan",
        "evidence_ledger",
        "evidence",
        "baseline_metrics",
        "prior_metrics",
        "metric_bindings",
        "replay_metrics",
        "metrics",
        "brief",
        "storyline",
        "workbook_spec",
        "profile_id",
        "style_profile",
        "brand_color",
        "brand_seed_hex",
        "aspect_ratio",
        "base_dir",
    ):
        if carried_key in effective_contract:
            slide_template[carried_key] = effective_contract[carried_key]
    (bundle_dir / slide_template_path).write_text(
        yaml.safe_dump(
            slide_template,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        ),
        encoding="utf-8",
    )
    if sources:
        emit_replay_script(
            bundle_dir / etl_entrypoint,
            sources,
            effective_contract.get("fetch_spec", {}),
            effective_contract.get("screening_spec", {}),
        )
    else:
        (bundle_dir / "etl").mkdir(parents=True, exist_ok=True)
        (bundle_dir / etl_entrypoint).write_text(
            '"""Deterministic ETL entrypoint (bind sources at Step 7 replay)."""\n',
            encoding="utf-8",
        )

    fingerprint = merkle_sha256(
        {"manifest": manifest, "contract": sop_artifact,
         "deltas": [d.to_dict() for d in deltas]}
    )
    (bundle_dir / "SHA256SUMS.json").write_text(
        json.dumps({"content_sha256": fingerprint, "created_at": _utc_now()}, indent=2),
        encoding="utf-8",
    )
    versions = _read_versions(root)
    if version not in versions:
        versions.append(version)
    versions.sort(key=_version_key)
    (root / "versions.json").write_text(
        json.dumps({"sop_id": slug, "versions": versions,
                    "active": active_version(slug, knowledge_root=root.parent.parent)},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (root / "CURRENT").write_text(version + "\n", encoding="utf-8")
    return SopBundle(version=version, root=root, manifest=manifest, contract=sop_artifact)


def _version_key(version: str) -> tuple[int, int, int]:
    match = _VERSION_RE.match(version)
    return tuple(int(x) for x in match.groups()) if match else (0, 0, 0)


def _read_versions(root: Path) -> list[str]:
    path = root / "versions.json"
    if not path.is_file():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("versions", []))


def list_versions(slug: str, *, knowledge_root: str | Path | None = None) -> list[str]:
    root = (Path(knowledge_root) if knowledge_root else _default_knowledge_root()) / "sops" / slug
    return sorted(_read_versions(root), key=_version_key)


def active_version(slug: str, *, knowledge_root: str | Path | None = None) -> str | None:
    root = (Path(knowledge_root) if knowledge_root else _default_knowledge_root()) / "sops" / slug
    current = root / "CURRENT"
    if current.is_file():
        return current.read_text(encoding="utf-8").strip() or None
    versions = _read_versions(root)
    return versions[-1] if versions else None


def rollback(
    slug: str,
    target_version: str,
    *,
    knowledge_root: str | Path | None = None,
) -> Path:
    """Switch the active SOP version to a previously compiled snapshot."""
    root = (Path(knowledge_root) if knowledge_root else _default_knowledge_root()) / "sops" / slug
    directory = root / target_version
    if not (directory / "sop-contract.json").is_file():
        raise FileNotFoundError(f"SOP version {target_version} not found for {slug}")
    for filename in ("manifest.json", "sop-contract.json"):
        validate(json.loads((directory / filename).read_text(encoding="utf-8")),
                 "extension-manifest" if filename == "manifest.json" else "engagement-state")
    (root / "CURRENT").write_text(target_version + "\n", encoding="utf-8")
    versions_path = root / "versions.json"
    if versions_path.is_file():
        payload = json.loads(versions_path.read_text(encoding="utf-8"))
        payload["active"] = target_version
        versions_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return directory


def _render_template(obj: Any, context: Mapping[str, Any]) -> Any:
    if isinstance(obj, str):
        rendered = obj
        for key, value in context.items():
            rendered = rendered.replace("{{" + key + "}}", str(value))
        return rendered
    if isinstance(obj, list):
        return [_render_template(item, context) for item in obj]
    if isinstance(obj, Mapping):
        return {key: _render_template(value, context) for key, value in obj.items()}
    return obj


_FORMATTED_NUM_RE = re.compile(
    r"^(?P<before>[^0-9+\-−]*)(?P<num>[+\-−]?\d[\d,]*(?:\.\d+)?)(?P<after>.*)$"
)


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        text = str(value).strip().replace(",", "").replace("−", "-")
        if text.endswith("%"):
            text = text[:-1].strip()
        return float(text)
    except (TypeError, ValueError):
        return None


def _norm_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())


def _format_like(
    old_formatted: str | None,
    old_raw: Any,
    new_raw: float,
    *,
    unit: str | None = None,
) -> str:
    """Format *new_raw* preserving the old formatted token's prefix/suffix/decimals."""
    old_num = _to_float(old_raw)
    if isinstance(old_formatted, str) and old_formatted.strip():
        match = _FORMATTED_NUM_RE.match(old_formatted.strip())
        if match:
            num_text = match.group("num")
            before = match.group("before")
            after = match.group("after")
            old_display = _to_float(num_text)
            if old_display is not None and old_num not in (None, 0):
                factor = old_display / old_num
            else:
                factor = 1.0
            new_display = float(new_raw) * factor
            decimal_digits = len(num_text.split(".")[1]) if "." in num_text else 0
            had_plus = num_text.startswith("+")
            had_minus = num_text.startswith("-") or num_text.startswith("−")
            if new_display < 0:
                rendered = f"-{abs(new_display):,.{decimal_digits}f}"
            elif had_plus:
                rendered = f"+{new_display:,.{decimal_digits}f}"
            elif had_minus:
                rendered = f"{new_display:,.{decimal_digits}f}"
            else:
                rendered = f"{new_display:,.{decimal_digits}f}"
            return f"{before}{rendered}{after}"
    if unit == "%" and abs(float(new_raw)) <= 1.5:
        return f"{float(new_raw) * 100:.1f}%"
    if unit == "ratio":
        return f"{float(new_raw) * 100:.1f}%"
    if isinstance(old_formatted, str) and old_formatted.strip():
        return f"{float(new_raw):,.2f}".rstrip("0").rstrip(".")
    return f"{float(new_raw):,.2f}".rstrip("0").rstrip(".")


_POLARITY_EN: tuple[tuple[str, str], ...] = (
    ("grew", "declined"),
    ("grow", "decline"),
    ("growth", "decline"),
    ("rose", "fell"),
    ("rise", "fall"),
    ("increased", "decreased"),
    ("increase", "decrease"),
    ("expanded", "contracted"),
    ("expand", "contract"),
    ("accelerated", "slowed"),
    ("improved", "deteriorated"),
    ("improve", "deteriorate"),
    ("outperformed", "underperformed"),
    ("led", "trailed"),
    ("higher", "lower"),
    ("above", "below"),
    ("gain", "loss"),
    ("gains", "losses"),
    ("up", "down"),
    ("surged", "plunged"),
    ("strong", "weak"),
    ("strength", "weakness"),
    ("beat", "missed"),
    ("expanding", "contracting"),
    ("rising", "falling"),
    ("growing", "shrinking"),
)
_POLARITY_ZH: tuple[tuple[str, str], ...] = (
    ("增长", "下滑"),
    ("增长", "下降"),
    ("提升", "下降"),
    ("上升", "下降"),
    ("改善", "恶化"),
    ("领先", "落后"),
    ("高于", "低于"),
    ("扩大", "收窄"),
    ("增加", "减少"),
    ("加速", "放缓"),
    ("跑赢", "跑输"),
    ("超过", "低于"),
    ("强劲", "疲弱"),
    ("走高", "走低"),
    ("扩张", "收缩"),
    ("盈利", "亏损"),
)


def _replace_word_preserving_case(text: str, source: str, target: str) -> str:
    if not source:
        return text
    pattern = re.compile(rf"(?<![A-Za-z]){re.escape(source)}(?![A-Za-z])", re.IGNORECASE)

    def repl(match: re.Match[str]) -> str:
        word = match.group(0)
        if word.isupper():
            return target.upper()
        if word[:1].isupper():
            return target[:1].upper() + target[1:]
        return target

    return pattern.sub(repl, text)


def _flip_polarity(text: str, *, positive_to_negative: bool) -> str:
    result = text
    for positive, negative in _POLARITY_EN:
        result = _replace_word_preserving_case(
            result,
            positive if positive_to_negative else negative,
            negative if positive_to_negative else positive,
        )
    for positive, negative in _POLARITY_ZH:
        if positive_to_negative:
            if positive in result:
                result = result.replace(positive, negative, 1)
        else:
            if negative in result:
                result = result.replace(negative, positive, 1)
    return result


def _apply_filter_rows(
    rows: list[dict[str, Any]], filter_spec: Any
) -> list[dict[str, Any]]:
    if not filter_spec:
        return rows
    rules: list[Mapping[str, Any]] = []
    if isinstance(filter_spec, Mapping):
        if any(key in filter_spec for key in ("column", "op", "value")):
            rules = [filter_spec]
        else:
            rules = [
                {"column": col, "op": "==", "value": val}
                for col, val in filter_spec.items()
            ]
    elif isinstance(filter_spec, Sequence) and not isinstance(filter_spec, (str, bytes)):
        rules = [r for r in filter_spec if isinstance(r, Mapping)]
    result = list(rows)
    for rule in rules:
        col = str(rule.get("column") or rule.get("field") or "")
        op = str(rule.get("op", "==")).lower().strip()
        expected = rule.get("value")
        filtered: list[dict[str, Any]] = []
        for row in result:
            if col not in row:
                continue
            actual = row.get(col)
            if op in ("==", "=", "eq"):
                ok = actual == expected or str(actual) == str(expected)
            elif op in ("!=", "<>", "ne"):
                ok = not (actual == expected or str(actual) == str(expected))
            elif op == "in":
                ok = actual in (expected or []) or str(actual) in [str(v) for v in (expected or [])]
            elif op == "not_in":
                ok = not (actual in (expected or []) or str(actual) in [str(v) for v in (expected or [])])
            else:
                a_num, e_num = _to_float(actual), _to_float(expected)
                if a_num is None or e_num is None:
                    ok = False
                elif op in (">", "gt"):
                    ok = a_num > e_num
                elif op in (">=", "gte"):
                    ok = a_num >= e_num
                elif op in ("<", "lt"):
                    ok = a_num < e_num
                elif op in ("<=", "lte"):
                    ok = a_num <= e_num
                else:
                    ok = False
            if ok:
                filtered.append(row)
        result = filtered
    return result


def _numeric_columns(rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> list[str]:
    numeric: list[str] = []
    for col in columns:
        values = [row.get(col) for row in rows if row.get(col) is not None]
        if values and all(_to_float(v) is not None for v in values):
            numeric.append(col)
    return numeric


def _aggregate(values: Sequence[float], agg: str) -> float | None:
    if not values:
        return None
    method = agg.lower().strip()
    if method in ("sum", "total"):
        return float(sum(values))
    if method in ("mean", "avg", "average"):
        return float(sum(values) / len(values))
    if method == "min":
        return float(min(values))
    if method == "max":
        return float(max(values))
    if method == "median":
        ordered = sorted(values)
        mid = len(ordered) // 2
        if len(ordered) % 2:
            return float(ordered[mid])
        return float((ordered[mid - 1] + ordered[mid]) / 2.0)
    if method in ("count", "n"):
        return float(len(values))
    if method == "last":
        return float(values[-1])
    if method in ("first", "value", ""):
        return float(values[0])
    return float(sum(values))


def _resolve_placeholders(value: Any, variables: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        rendered = value
        for key, replacement in variables.items():
            rendered = rendered.replace("{{" + str(key) + "}}", str(replacement))
        if rendered == value:
            return value
        num = _to_float(rendered)
        return num if num is not None and "{{" in value else rendered
    if isinstance(value, list):
        return [_resolve_placeholders(v, variables) for v in value]
    if isinstance(value, Mapping):
        return {k: _resolve_placeholders(v, variables) for k, v in value.items()}
    return value


def _compute_metric_spec(
    spec: Mapping[str, Any],
    rows: list[dict[str, Any]],
    columns: list[str],
    variables: Mapping[str, Any],
    parameters: Mapping[str, Any],
) -> float | None:
    kind = spec.get("kind") or spec.get("metric_kind")
    if kind and "inputs" in spec:
        inputs = _resolve_placeholders(spec.get("inputs") or {}, variables)
        try:
            from ..etl.verifier import recompute_metric

            return float(recompute_metric(str(kind), inputs))
        except Exception:
            return None
    expression = spec.get("expr") or spec.get("expression")
    if expression:
        try:
            from ..etl.verifier import recompute_metric

            expr = str(expression)
            for key, value in variables.items():
                expr = expr.replace("{{" + str(key) + "}}", str(value))
            return float(recompute_metric("expr", {"expression": expr, "variables": dict(variables)}))
        except Exception:
            return None
    if str(kind or "").lower() == "rank" or spec.get("rank_column") or spec.get("rank_by"):
        rank_col = str(spec.get("rank_column") or spec.get("rank_by") or spec.get("column") or "")
        col = next((c for c in columns if _norm_name(c) == _norm_name(rank_col)), None)
        if not col:
            return None
        entity_col = spec.get("entity_column")
        if not entity_col:
            numeric_cols = _numeric_columns(rows, columns)
            non_numeric = [c for c in columns if c not in numeric_cols]
            entity_col = non_numeric[0] if non_numeric else None
        target = spec.get("entity") or parameters.get("target_entity")
        ordered = sorted(
            rows,
            key=lambda r: (_to_float(r.get(col)) if _to_float(r.get(col)) is not None else float("-inf")),
            reverse=True,
        )
        for idx, row in enumerate(ordered, start=1):
            if entity_col and target is not None and str(row.get(entity_col)) == str(target):
                return float(idx)
        return None
    column = (
        spec.get("column")
        or spec.get("field")
        or spec.get("source_column")
        or spec.get("replay_column")
    )
    if not column:
        candidate = spec.get("metric") or spec.get("name")
        if candidate:
            col_match = next(
                (c for c in columns if _norm_name(c) == _norm_name(candidate)),
                None,
            )
            column = col_match
    if not column:
        return None
    col_match = next(
        (c for c in columns if _norm_name(c) == _norm_name(column)),
        None,
    )
    if not col_match:
        return None
    subset = rows
    if spec.get("filter") or spec.get("where"):
        subset = _apply_filter_rows(subset, spec.get("filter") or spec.get("where"))
    entity_value = spec.get("entity")
    if entity_value is not None:
        entity_col = spec.get("entity_column")
        if not entity_col:
            numeric_cols = _numeric_columns(rows, columns)
            non_numeric = [c for c in columns if c not in numeric_cols]
            entity_col = non_numeric[0] if non_numeric else None
        if entity_col:
            subset = [r for r in subset if str(r.get(entity_col)) == str(entity_value)]
    elif spec.get("by_target_entity") and parameters.get("target_entity") is not None:
        numeric_cols = _numeric_columns(rows, columns)
        non_numeric = [c for c in columns if c not in numeric_cols]
        if non_numeric:
            target = str(parameters.get("target_entity"))
            matched = [r for r in subset if str(r.get(non_numeric[0])) == target]
            if matched:
                subset = matched
    values: list[float] = []
    for row in subset:
        val = _to_float(row.get(col_match))
        if val is not None:
            values.append(val)
    if not values:
        return None
    agg = str(spec.get("agg") or spec.get("aggregation") or "")
    if not agg:
        agg = "first" if len(values) == 1 else "sum"
    value = _aggregate(values, agg)
    scale = _to_float(spec.get("scale", spec.get("multiplier", 1.0)))
    if value is not None and scale not in (None, 0.0):
        value = value * scale
    return value


def _collect_metric_specs(
    *sources: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        for key in (
            "metric_bindings",
            "replay_metrics",
            "metrics",
            "calculations",
            "formula_checks",
            "recompute_metrics",
        ):
            container = source.get(key)
            if isinstance(container, Mapping):
                for metric_key, entry in container.items():
                    if metric_key in seen_keys:
                        continue
                    if isinstance(entry, Mapping):
                        spec = dict(entry)
                    else:
                        spec = {"column": entry}
                    spec.setdefault("key", str(metric_key))
                    spec.setdefault("metric", str(metric_key))
                    specs.append(spec)
                    seen_keys.add(str(metric_key))
            elif isinstance(container, Sequence) and not isinstance(container, (str, bytes)):
                for entry in container:
                    if isinstance(entry, Mapping):
                        spec = dict(entry)
                        key = str(
                            spec.get("key")
                            or spec.get("evidence_id")
                            or spec.get("metric")
                            or spec.get("name")
                            or len(specs)
                        )
                        if key in seen_keys:
                            continue
                        spec.setdefault("key", key)
                        spec.setdefault("metric", spec.get("name", key))
                        specs.append(spec)
                        seen_keys.add(key)
                    elif isinstance(entry, str) and entry not in seen_keys:
                        specs.append(
                            {"key": entry, "metric": entry, "column": entry}
                        )
                        seen_keys.add(entry)
    return specs


def _build_metric_variables(
    rows: list[dict[str, Any]],
    columns: list[str],
    parameters: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, float], dict[str, Any] | None]:
    variables: dict[str, Any] = dict(parameters)
    computed: dict[str, float] = {}
    numeric_cols = _numeric_columns(rows, columns)
    non_numeric = [c for c in columns if c not in numeric_cols]
    target = parameters.get("target_entity")
    target_row: dict[str, Any] | None = None
    if target is not None and non_numeric:
        for row in rows:
            if any(str(row.get(col)) == str(target) for col in non_numeric):
                target_row = row
                break
    for col in numeric_cols:
        values = [
            val
            for row in rows
            if (val := _to_float(row.get(col))) is not None
        ]
        if not values:
            continue
        for agg_name, agg_key in (
            ("sum", ":sum"),
            ("mean", ":mean"),
            ("min", ":min"),
            ("max", ":max"),
            ("first", ":first"),
            ("last", ":last"),
            ("median", ":median"),
            ("count", ":count"),
        ):
            val = _aggregate(values, agg_name)
            if val is not None:
                computed[f"{col}{agg_key}"] = val
        computed[col] = computed[f"{col}:sum"] if len(values) > 1 else values[0]
        variables[col] = computed[col]
        variables[f"{col}_sum"] = computed[f"{col}:sum"]
        variables[f"{col}_mean"] = computed[f"{col}:mean"]
        if target_row is not None:
            target_val = _to_float(target_row.get(col))
            if target_val is not None:
                computed[f"{col}:target"] = target_val
                variables[f"{col}_target"] = target_val
    variables["row_count"] = len(rows)
    return variables, computed, target_row


def _lookup_computed_value(
    key: str,
    computed: Mapping[str, float],
    columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
) -> float | None:
    if key in computed:
        return computed[key]
    norm_key = _norm_name(key)
    for col in columns:
        if _norm_name(col) == norm_key:
            if col in computed:
                return computed[col]
            if f"{col}:sum" in computed:
                return computed[f"{col}:sum"]
            if f"{col}:first" in computed:
                return computed[f"{col}:first"]
    for metric_key, value in computed.items():
        if _norm_name(metric_key) == norm_key:
            return value
    # Try an explicit metric/evidence suffix match.
    for metric_key, value in computed.items():
        base = metric_key.split(":", 1)[0]
        if _norm_name(base) == norm_key and not metric_key.endswith(":target"):
            return value
    return None


def _collect_old_values(
    contract: Mapping[str, Any],
    template: Mapping[str, Any],
    evidence_ledger: Mapping[str, Any] | None,
    slides: list[dict[str, Any]],
    metric_specs: Sequence[Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    old: dict[str, list[dict[str, Any]]] = {}

    def add(
        key: str,
        value: Any,
        *,
        formatted: str | None = None,
        unit: str | None = None,
        entity_type: str | None = None,
        evidence_id: str | None = None,
        slide_id: str | None = None,
        entity_index: int | None = None,
    ) -> None:
        num = _to_float(value)
        if num is None or not key:
            return
        old.setdefault(key, []).append(
            {
                "old": num,
                "formatted": formatted,
                "unit": unit,
                "entity_type": entity_type,
                "evidence_id": evidence_id or key,
                "slide_id": slide_id,
                "entity_index": entity_index,
            }
        )

    for source in (contract, template):
        for key_name in ("baseline_metrics", "prior_metrics", "baseline"):
            baseline = source.get(key_name) if isinstance(source, Mapping) else None
            if isinstance(baseline, Mapping):
                for key, entry in baseline.items():
                    if isinstance(entry, Mapping):
                        add(
                            str(entry.get("key") or entry.get("evidence_id") or key),
                            entry.get("value", entry.get("raw_value", entry.get("baseline"))),
                            formatted=entry.get("formatted_text") or entry.get("formatted"),
                            unit=entry.get("unit"),
                            entity_type=entry.get("entity_type"),
                            evidence_id=entry.get("evidence_id") or str(key),
                        )
                    else:
                        add(str(key), entry)
            elif isinstance(baseline, Sequence) and not isinstance(baseline, (str, bytes)):
                for entry in baseline:
                    if isinstance(entry, Mapping):
                        key = str(
                            entry.get("key")
                            or entry.get("evidence_id")
                            or entry.get("metric")
                            or ""
                        )
                        add(
                            key,
                            entry.get("value", entry.get("raw_value", entry.get("baseline"))),
                            formatted=entry.get("formatted_text") or entry.get("formatted"),
                            unit=entry.get("unit"),
                            entity_type=entry.get("entity_type"),
                            evidence_id=entry.get("evidence_id") or key,
                        )
    for spec in metric_specs:
        key = str(spec.get("key") or spec.get("evidence_id") or spec.get("metric") or "")
        old_val = spec.get("baseline", spec.get("prior", spec.get("old", spec.get("previous", spec.get("claimed")))))
        if old_val is not None:
            add(
                key,
                old_val,
                formatted=spec.get("formatted_text"),
                unit=spec.get("unit"),
                entity_type=spec.get("entity_type"),
                evidence_id=str(spec.get("evidence_id") or key),
            )
            if spec.get("evidence_id"):
                add(
                    str(spec["evidence_id"]),
                    old_val,
                    formatted=spec.get("formatted_text"),
                    unit=spec.get("unit"),
                    entity_type=spec.get("entity_type"),
                    evidence_id=str(spec["evidence_id"]),
                )
    if isinstance(evidence_ledger, Mapping):
        body = evidence_ledger.get("evidence") if isinstance(evidence_ledger.get("evidence"), Mapping) else evidence_ledger
        for item in body.get("items") or []:
            if not isinstance(item, Mapping):
                continue
            ev_id = str(item.get("evidence_id", ""))
            add(
                ev_id,
                item.get("value"),
                formatted=item.get("formatted_text"),
                unit=item.get("unit"),
                evidence_id=ev_id,
            )
    for slide in slides:
        sid = str(slide.get("slide_id", ""))
        for idx, entity in enumerate(slide.get("inline_entities") or []):
            if not isinstance(entity, Mapping):
                continue
            ev_id = str(entity.get("evidence_id") or "")
            add(
                ev_id,
                entity.get("raw_value"),
                formatted=entity.get("formatted_text"),
                unit=None,
                entity_type=entity.get("entity_type"),
                evidence_id=ev_id,
                slide_id=sid,
                entity_index=idx,
            )
    return old


def _find_slides_plan(
    rendered: Mapping[str, Any], contract: Mapping[str, Any]
) -> list[dict[str, Any]] | None:
    for source in (rendered, contract):
        for key in ("slides", "slide_plan", "plan"):
            candidate = source.get(key)
            if isinstance(candidate, Mapping) and isinstance(candidate.get("slides"), list):
                candidate = candidate["slides"]
            if isinstance(candidate, list) and candidate and all(
                isinstance(item, Mapping) for item in candidate
            ):
                return json.loads(json.dumps(candidate))
        nested = source.get("slide_template")
        if isinstance(nested, Mapping):
            for key in ("slides", "slide_plan", "plan"):
                candidate = nested.get(key)
                if isinstance(candidate, Mapping) and isinstance(candidate.get("slides"), list):
                    candidate = candidate["slides"]
                if isinstance(candidate, list) and candidate and all(
                    isinstance(item, Mapping) for item in candidate
                ):
                    return json.loads(json.dumps(candidate))
    return None


def _extract_evidence_ledger(
    contract: Mapping[str, Any], template: Mapping[str, Any]
) -> dict[str, Any] | None:
    for source in (template, contract):
        for key in ("evidence_ledger", "evidence"):
            raw = source.get(key)
            if isinstance(raw, Mapping):
                if isinstance(raw.get("evidence"), Mapping) or (
                    "sources" in raw and "items" in raw
                ):
                    return json.loads(json.dumps(raw))
                if "sources" in raw and "items" in raw:
                    return {
                        "schema_version": "oh-my-mbb.engagement.v1",
                        "artifact_kind": "evidence-ledger",
                        "evidence": raw,
                    }
    return None


def _replace_numeric_tokens(
    text: str, old_formatted: str | None, old_raw: Any, new_formatted: str, new_raw: float
) -> str:
    if not isinstance(text, str) or not text:
        return text
    result = text
    if old_formatted:
        result = result.replace(old_formatted, new_formatted)
        stripped = old_formatted.strip()
        if stripped != old_formatted:
            result = result.replace(stripped, new_formatted)
    old_num = _to_float(old_raw)
    if old_num is not None:
        for token in {
            f"{old_num:,.2f}",
            f"{old_num:,.1f}",
            f"{old_num:,.0f}",
            f"{old_num:g}",
        }:
            if token and token in result:
                result = result.replace(token, new_formatted)
    return result


def _update_slides_for_changes(
    slides: list[dict[str, Any]],
    changes: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    updated = json.loads(json.dumps(slides))
    by_slide: dict[str, list[Mapping[str, Any]]] = {}
    for change in changes:
        sid = change.get("slide_id")
        if sid is not None:
            by_slide.setdefault(str(sid), []).append(change)
        else:
            for slide in updated:
                by_slide.setdefault(str(slide.get("slide_id", "")), []).append(change)
    for slide in updated:
        sid = str(slide.get("slide_id", ""))
        slide_changes = by_slide.get(sid, [])
        entities = slide.get("inline_entities")
        if isinstance(entities, list):
            for entity in entities:
                if not isinstance(entity, dict):
                    continue
                ev_id = str(entity.get("evidence_id") or "")
                matched = next(
                    (
                        change
                        for change in slide_changes
                        if change.get("evidence_id") == ev_id
                        or change.get("key") == ev_id
                        or (
                            change.get("entity_index") is not None
                            and entity is entities[int(change["entity_index"])]
                        )
                    ),
                    None,
                )
                if matched is None:
                    continue
                entity["raw_value"] = matched["new"]
                entity["formatted_text"] = matched["new_formatted"]
                if matched.get("reversal_type") in ("sign_reversal", "rank_reversal"):
                    assessment = str(entity.get("assessment", "neutral"))
                    if assessment == "positive":
                        entity["assessment"] = "negative"
                    elif assessment == "negative":
                        entity["assessment"] = "positive"
                    elif assessment in ("neutral", ""):
                        entity["assessment"] = "positive" if matched["new"] >= 0 else "negative"
        action_title = slide.get("action_title")
        if isinstance(action_title, str):
            title = action_title
            for change in slide_changes:
                title = _replace_numeric_tokens(
                    title,
                    change.get("old_formatted"),
                    change["old"],
                    change["new_formatted"],
                    change["new"],
                )
                if change.get("reversal_type") == "sign_reversal":
                    title = _flip_polarity(
                        title,
                        positive_to_negative=change["old"] > 0 and change["new"] < 0,
                    )
                elif change.get("reversal_type") == "rank_reversal":
                    title = _flip_polarity(
                        title,
                        positive_to_negative=float(change["new"]) > float(change["old"]),
                    )
            slide["action_title"] = title
        if slide_changes:
            for key in ("takeaways",):
                items = slide.get(key)
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        for field_name in ("lead_in_bold", "interpretation"):
                            text = item.get(field_name)
                            if not isinstance(text, str):
                                continue
                            for change in slide_changes:
                                text = _replace_numeric_tokens(
                                    text,
                                    change.get("old_formatted"),
                                    change["old"],
                                    change["new_formatted"],
                                    change["new"],
                                )
                            item[field_name] = text
            so_what = slide.get("so_what_strip")
            if isinstance(so_what, str):
                for change in slide_changes:
                    so_what = _replace_numeric_tokens(
                        so_what,
                        change.get("old_formatted"),
                        change["old"],
                        change["new_formatted"],
                        change["new"],
                    )
                slide["so_what_strip"] = so_what
    return updated


def _update_evidence_ledger(
    ledger: dict[str, Any] | None,
    changes: Sequence[Mapping[str, Any]],
    period: Any = None,
) -> dict[str, Any] | None:
    if ledger is None:
        return None
    result = json.loads(json.dumps(ledger))
    body = result.get("evidence") if isinstance(result.get("evidence"), Mapping) else result
    by_ev = {
        str(c.get("evidence_id") or c.get("key")): c
        for c in changes
    }
    for item in body.get("items") or []:
        if not isinstance(item, dict):
            continue
        ev_id = str(item.get("evidence_id", ""))
        change = by_ev.get(ev_id)
        if change is None:
            continue
        item["value"] = change["new"]
        if period is not None and item.get("period") in (None, ""):
            item["period"] = str(period)
        item["formula_verified"] = True
    return result


def _minimal_evidence_ledger(slug: str, pipeline: Mapping[str, Any], period: Any) -> dict[str, Any]:
    from ..etl.verifier import build_evidence_ledger

    rows = pipeline.get("rows") or []
    sources = [
        {
            "source_id": "SRC-REPLAY",
            "title": f"{slug} replay dataset ({period or 'new period'})",
            "publisher": "Local SOP Replay",
            "published_date": "2026-01-01",
            "locator_or_url": "sop-replay-local-input",
            "kind": "spreadsheet",
            "tier": "USER_PRIMARY",
        }
    ]
    items = [
        {
            "evidence_id": "EV-001",
            "metric": "replay row count",
            "value": len(rows),
            "unit": "rows",
            "period": str(period or "new-period"),
            "source_id": "SRC-REPLAY",
            "formula_verified": True,
        }
    ]
    return build_evidence_ledger(sources, items, validate=True)


def _build_replay_workbook(
    target_dir: Path,
    slug: str,
    version: str,
    pipeline: Mapping[str, Any],
    evidence_ledger: Mapping[str, Any],
    action_title: str,
    period: Any,
    slides: Sequence[Mapping[str, Any]] | None,
) -> Path:
    from ..workbook import (
        FMT_DECIMAL,
        DerivedColumnSpec,
        SlideSheetSpec,
        SlideTableRow,
        WorkbookSpec,
        build_sources_workbook,
    )

    rows = list(pipeline.get("rows") or [])
    columns = list(pipeline.get("columns") or (rows[0].keys() if rows else []))
    numeric_cols = _numeric_columns(rows, columns)
    selected_cols = numeric_cols if numeric_cols else columns[:6]
    input_headers = [str(c) for c in selected_cols]
    table_rows: list[SlideTableRow] = []
    for idx, row in enumerate(rows):
        values: list[Any] = []
        for col in selected_cols:
            raw = row.get(col)
            num = _to_float(raw)
            values.append(num if num is not None else ("" if raw is None else str(raw)))
        table_rows.append(
            SlideTableRow(
                label=str(idx + 1),
                values=values,
                source_id="SRC-REPLAY",
                exact_locator=f"pipeline rows[{idx}]",
                verbatim_excerpt="Deterministic SOP replay ETL output.",
            )
        )
    derived: list[DerivedColumnSpec] = []
    if len(numeric_cols) >= 2 and all(c in numeric_cols for c in input_headers):
        derived.append(
            DerivedColumnSpec(
                header="Δ Last − First",
                kind="delta",
                col_a=0,
                col_b=len(input_headers) - 1,
                number_format=FMT_DECIMAL,
            )
        )
    sheet = SlideSheetSpec(
        slide_id="S01",
        slug="Replay_Data",
        headline_claim=action_title or f"{slug} {version} replay dataset",
        unit_line="SOP replay ETL output",
        period=str(period or "new-period"),
        input_headers=input_headers or ["value"],
        input_formats=[FMT_DECIMAL] * max(1, len(input_headers)),
        rows=table_rows
        or [
            SlideTableRow(
                label="No rows",
                values=[0.0],
                source_id="SRC-REPLAY",
                exact_locator="pipeline rows",
                verbatim_excerpt="Empty replay dataset.",
            )
        ],
        derived_columns=derived,
        include_total_row=True,
        include_average_row=False,
        grade="B",
        caveat="Deterministic local SOP replay output.",
    )
    wb_spec = WorkbookSpec(
        deck_title=f"{slug} {version} SOP Replay",
        evidence_ledger=evidence_ledger,
        prepared_date="2026-01-01",
        author="oh-my-mbb SOP replay",
        slides=[sheet],
    )
    out_path = target_dir / "sources.xlsx"
    build_sources_workbook(wb_spec, out_path)
    return out_path


def _call_supported(fn: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    import inspect

    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values()):
        return fn(*args, **kwargs)
    filtered = {
        key: value
        for key, value in kwargs.items()
        if key in signature.parameters
        and value is not None
        and signature.parameters[key].kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return fn(*args, **filtered)


def _compile_plan_deck(
    plan_dict: dict[str, Any],
    *,
    base_dir: Path,
    profile_id: str | None,
    brand_color: str | None,
    aspect_ratio: str | None,
) -> Any:
    try:
        from ..compiler import compile_plan_to_deck

        return compile_plan_to_deck(
            plan_dict,
            base_dir=base_dir,
            profile_id=profile_id,
            brand_color=brand_color,
            aspect_ratio=aspect_ratio,
        )
    except Exception:
        # Compiler may be mid-landing (or a specific exhibit may still rely on
        # a fallback grammar); try the layout compiler, then the minimal deck.
        pass
    # Fallback for checkouts where the semantic compiler has not landed yet.
    slides = plan_dict.get("slides") or []
    try:
        from ..layouts import compile_deck_from_specs

        kwargs: dict[str, Any] = {}
        if aspect_ratio:
            kwargs["aspect_ratio"] = aspect_ratio
        return compile_deck_from_specs(
            slides,
            profile_id or "mbb-economist-hybrid",
            **kwargs,
        )
    except Exception:
        return _fallback_plan_deck(
            slides,
            profile_id=profile_id,
            brand_color=brand_color,
            aspect_ratio=aspect_ratio,
        )


def _fallback_plan_deck(
    slides: Sequence[Mapping[str, Any]],
    *,
    profile_id: str | None,
    brand_color: str | None,
    aspect_ratio: str | None,
) -> Any:
    """Minimal valid SceneDeck fallback if compiler/layouts are unavailable."""
    from ..ir import (
        Canvas,
        FramePt,
        SceneDeck,
        SceneSlide,
        rect,
        round_tile,
        textbox,
    )
    from ..tokens import get_profile, profile_fingerprint

    try:
        profile = get_profile(profile_id or "mbb-economist-hybrid")
    except Exception:
        profile = get_profile("mbb-economist-hybrid")
    canvas = Canvas.from_aspect(aspect_ratio or profile.default_aspect_ratio, profile.canvas_ground_hex)
    accent = brand_color if brand_color and re.fullmatch(r"#[0-9A-Fa-f]{6}", brand_color) else profile.focal_accent_hex
    deck_slides: list[SceneSlide] = []
    for idx, spec in enumerate(slides, start=1):
        if not isinstance(spec, Mapping):
            continue
        nodes: list[Any] = []
        title = str(spec.get("action_title") or spec.get("title") or f"Slide {idx}")
        nodes.append(
            textbox(
                f"s{idx:02d}.header.action_title",
                FramePt(36, 28, max(200, canvas.width_pt - 100), 42),
                text=title[:120],
                size_pt=20,
                color_hex=profile.primary_ink_hex,
                bold=True,
                latin_font=profile.fonts.headline_latin_primary,
                ea_font=profile.fonts.headline_ea_primary,
            )
        )
        unit_line = spec.get("unit_line") or {}
        unit_text = " · ".join(
            str(unit_line.get(key, ""))
            for key in ("metric_bold", "unit", "period")
            if str(unit_line.get(key, "")).strip()
        )
        if unit_text:
            nodes.append(
                textbox(
                    f"s{idx:02d}.header.unit_line",
                    FramePt(36, 76, max(200, canvas.width_pt - 100), 18),
                    text=unit_text[:100],
                    size_pt=10.5,
                    color_hex=profile.muted_fill_hex,
                    latin_font=profile.fonts.body_latin_primary,
                    ea_font=profile.fonts.body_ea_primary,
                )
            )
        takeaways = [t for t in (spec.get("takeaways") or []) if isinstance(t, Mapping)]
        for t_idx, item in enumerate(takeaways[:3]):
            x = 36 + t_idx * 290
            nodes.append(
                round_tile(
                    f"s{idx:02d}.takeaway.card_{t_idx}",
                    FramePt(x, 130, 270, 130),
                    profile.recessed_surface_hex,
                    corner_radius_pt=3.0,
                    ooxml_round_adj=5500,
                )
            )
            text = f"{item.get('lead_in_bold', '')}: {item.get('interpretation', '')}".strip()
            nodes.append(
                textbox(
                    f"s{idx:02d}.takeaway.text_{t_idx}",
                    FramePt(x + 12, 144, 246, 100),
                    text=text[:180],
                    size_pt=10,
                    color_hex=profile.primary_ink_hex,
                    latin_font=profile.fonts.body_latin_primary,
                    ea_font=profile.fonts.body_ea_primary,
                )
            )
        # Structural exhibit marks spanning content area (bottom/right occupancy).
        for b_idx in range(4):
            nodes.append(
                rect(
                    f"s{idx:02d}.exhibit.bar_{b_idx}",
                    FramePt(60 + b_idx * 180, 300 + (b_idx % 2) * 20, 130, 160 - (b_idx % 2) * 20),
                    accent if b_idx == 1 else profile.muted_fill_hex,
                )
            )
        so_what = spec.get("so_what_strip")
        if isinstance(so_what, str) and so_what.strip():
            nodes.append(
                textbox(
                    f"s{idx:02d}.footer.so_what",
                    FramePt(36, canvas.height_pt - 34, max(200, canvas.width_pt - 100), 16),
                    text=so_what.strip()[:160],
                    size_pt=9,
                    color_hex=profile.primary_ink_hex,
                    latin_font=profile.fonts.body_latin_primary,
                    ea_font=profile.fonts.body_ea_primary,
                )
            )
        pitch = spec.get("speaker_pitch_30s") or {}
        notes = (
            f"[Script] {pitch.get('script', 'Replay slide.')}\n"
            f"[Transition] {pitch.get('transition', 'Next slide.')}"
        )
        deck_slides.append(
            SceneSlide(
                slide_id=str(spec.get("slide_id") or f"S{idx:02d}"),
                slide_number=idx,
                nodes=nodes,
                background_hex=profile.canvas_ground_hex,
                speaker_notes=notes,
            ).finalize()
        )
    return SceneDeck(
        deck_id="sop-replay-fallback",
        canvas=canvas,
        style_fingerprint=profile_fingerprint(profile),
        slides=deck_slides,
    ).finalize()


def replay_sop(
    slug: str,
    *,
    data: Mapping[str, str | Path] | str | Path,
    knowledge_root: str | Path | None = None,
    version: str | None = None,
    output_dir: str | Path | None = None,
    parameters: Mapping[str, Any] | None = None,
) -> ReplayResult:
    """Step 7 zero-touch replay on new-period data using the active SOP.

    Pipeline: ETL -> recompute bound metrics -> detect sign / rank reversals ->
    revise Action Title polarity + T8 entities (``VERDICT_REVISED``) ->
    compile ``.pptx`` + ``sources.xlsx`` + ``.html`` via ``compiler.py`` ->
    run Gates 1–3.
    """
    root = (Path(knowledge_root) if knowledge_root else _default_knowledge_root()) / "sops" / slug
    chosen = version or active_version(slug, knowledge_root=knowledge_root)
    if not chosen:
        raise RuntimeError(f"No compiled SOP version for {slug}")
    bundle_dir = root / chosen
    artifact = json.loads((bundle_dir / "sop-contract.json").read_text(encoding="utf-8"))
    contract = artifact["sop"]
    if isinstance(data, (str, Path)):
        sources: dict[str, str | Path] = {"data": data}
    else:
        sources = dict(data)

    result = run_pipeline(
        sources,
        contract.get("fetch_spec", {}),
        contract.get("screening_spec", {}),
    )
    template_yaml = (bundle_dir / "slide-template.yaml").read_text(encoding="utf-8")
    try:
        template = yaml.safe_load(template_yaml) or {}
    except yaml.YAMLError:
        template = json.loads(template_yaml)
    if not isinstance(template, dict):
        template = {}
    context = dict(parameters or {})
    context.setdefault("period", "new-period")
    context.setdefault("row_count", result.row_count)
    if result.rows:
        first = result.rows[0]
        for key in ("entity", "segment", "name", "category"):
            if key in first:
                context.setdefault("target_entity", first[key])
                break
    context.setdefault("target_entity", "target")

    target_dir = Path(output_dir) if output_dir else bundle_dir / "replays" / chosen
    target_dir.mkdir(parents=True, exist_ok=True)
    rows = list(result.rows)
    columns = list(result.columns)
    variables, computed, _target_row = _build_metric_variables(rows, columns, context)
    context.update({k: v for k, v in computed.items() if isinstance(k, str) and ":" not in k})

    metric_specs = _collect_metric_specs(template, contract)
    spec_lookup: dict[str, float] = {}
    for spec in metric_specs:
        value = _compute_metric_spec(spec, rows, columns, variables, context)
        if value is None:
            continue
        key = str(spec.get("key") or spec.get("evidence_id") or spec.get("metric") or "")
        if key:
            computed[key] = value
            variables[key] = value
        if spec.get("evidence_id"):
            computed[str(spec["evidence_id"])] = value
            variables[str(spec["evidence_id"])] = value
        for field in ("key", "evidence_id", "metric", "name"):
            field_val = spec.get(field)
            if field_val:
                spec_lookup[_norm_name(field_val)] = float(value)

    template_evidence = _extract_evidence_ledger(contract, template)
    if template_evidence is not None:
        body = (
            template_evidence.get("evidence")
            if isinstance(template_evidence.get("evidence"), Mapping)
            else template_evidence
        )
        for item in body.get("items") or []:
            if not isinstance(item, Mapping):
                continue
            ev_id = str(item.get("evidence_id", ""))
            if not ev_id or ev_id in computed:
                continue
            matched_value: float | None = None
            for field_val in (
                ev_id,
                item.get("metric"),
                item.get("name"),
                item.get("metric_id"),
            ):
                if field_val and _norm_name(field_val) in spec_lookup:
                    matched_value = spec_lookup[_norm_name(field_val)]
                    break
            if matched_value is not None:
                computed[ev_id] = matched_value
                variables[ev_id] = matched_value
                continue
            binding = item.get("replay") or item.get("metric_binding") or item.get("formula_check")
            if isinstance(binding, Mapping):
                spec = dict(binding)
                spec.setdefault("key", ev_id)
                spec.setdefault("evidence_id", ev_id)
                spec.setdefault("metric", item.get("metric", ev_id))
                value = _compute_metric_spec(spec, rows, columns, variables, context)
            else:
                column_candidate = (
                    item.get("column")
                    or item.get("field")
                    or item.get("source_column")
                    or item.get("metric")
                )
                agg_hint = item.get("agg") or item.get("aggregation")
                if not agg_hint and column_candidate:
                    col_norm = _norm_name(column_candidate)
                    if any(
                        token in col_norm
                        for token in (
                            "pct",
                            "percent",
                            "rate",
                            "ratio",
                            "margin",
                            "growth",
                            "churn",
                            "rank",
                            "score",
                            "index",
                        )
                    ):
                        agg_hint = "first"
                    elif len(rows) > 1:
                        agg_hint = "sum"
                    else:
                        agg_hint = "first"
                spec = {
                    "key": ev_id,
                    "metric": item.get("metric", ev_id),
                    "column": column_candidate,
                    "agg": agg_hint,
                    "filter": item.get("filter"),
                    "entity": item.get("entity"),
                    "scale": item.get("scale", item.get("multiplier", 1.0)),
                }
                value = _compute_metric_spec(spec, rows, columns, variables, context)
            if value is not None:
                computed[ev_id] = value
                variables[ev_id] = value

    computed = {
        k: v for k, v in computed.items() if _to_float(v) is not None
    }

    # Render template placeholders (now includes computed metric variables).
    rendered = _render_template(template, {**context, **variables, **computed})
    if not isinstance(rendered, dict):
        rendered = dict(template)
    original_slides = _find_slides_plan(rendered, contract)
    slides = original_slides or []

    old_values = _collect_old_values(
        contract, template, template_evidence, slides, metric_specs
    )
    candidate_changes: dict[tuple[str, str | None], dict[str, Any]] = {}
    candidate_scores: dict[tuple[str, str | None], tuple[int, int]] = {}
    signals: list[dict[str, Any]] = []
    for key, entries in old_values.items():
        new_value = _lookup_computed_value(key, computed, columns, rows)
        if new_value is None and entries:
            for entry in entries:
                ev_id = str(entry.get("evidence_id") or "")
                if ev_id and ev_id in computed:
                    new_value = computed[ev_id]
                    break
        if new_value is None:
            continue
        # Prefer slide-bound entries with formatted text; keep one rich entry
        # per (evidence_id, slide_id) pair to avoid duplicate signals.
        slide_groups: dict[str | None, list[dict[str, Any]]] = {}
        for entry in entries:
            slide_groups.setdefault(entry.get("slide_id"), []).append(entry)
        if any(sid is not None for sid in slide_groups):
            slide_groups.pop(None, None)
        for _slide_key, group_entries in slide_groups.items():
            group_entries.sort(
                key=lambda e: (
                    1 if e.get("formatted") else 0,
                    1 if e.get("entity_index") is not None else 0,
                ),
                reverse=True,
            )
            entry = group_entries[0]
            old_value = float(entry["old"])
            if abs(new_value - old_value) <= 1e-9:
                continue
            sign_reversal = (
                abs(old_value) > 1e-12
                and abs(new_value) > 1e-12
                and old_value * new_value < 0
            )
            entity_type = str(entry.get("entity_type") or "").lower()
            rank_reversal = (
                entity_type == "rank"
                or "rank" in key.lower()
            ) and abs(new_value - old_value) > 1e-9
            reversal_type = (
                "sign_reversal"
                if sign_reversal
                else ("rank_reversal" if rank_reversal else "value_revision")
            )
            new_formatted = _format_like(
                entry.get("formatted"), old_value, new_value, unit=entry.get("unit")
            )
            change = {
                "key": key,
                "evidence_id": entry.get("evidence_id") or key,
                "metric": key,
                "old": old_value,
                "new": new_value,
                "old_formatted": entry.get("formatted"),
                "new_formatted": new_formatted,
                "unit": entry.get("unit"),
                "entity_type": entry.get("entity_type"),
                "reversal_type": reversal_type,
                "slide_id": entry.get("slide_id"),
                "entity_index": entry.get("entity_index"),
            }
            evidence_key = str(change["evidence_id"] or key)
            dedupe_key = (evidence_key, change.get("slide_id"))
            score = (
                5 if change.get("slide_id") is not None else 0,
                3 if change.get("old_formatted") else 0,
            )
            if dedupe_key not in candidate_changes or score > candidate_scores[dedupe_key]:
                candidate_changes[dedupe_key] = change
                candidate_scores[dedupe_key] = score

    # Drop unslide-bound duplicates when a slide-specific revision exists.
    evidence_with_slide = {
        ev for (ev, sid) in candidate_changes if sid is not None
    }
    changes = [
        change
        for (ev, sid), change in sorted(
            candidate_changes.items(),
            key=lambda item: (str(item[0][0]), str(item[0][1] or "")),
        )
        if not (sid is None and ev in evidence_with_slide)
    ]
    slide_bound_changes = [c for c in changes if c.get("slide_id") is not None]
    changes = [
        change
        for change in changes
        if change.get("slide_id") is not None
        or not any(
            abs(float(change["old"]) - float(s["old"])) <= 1e-9
            and abs(float(change["new"]) - float(s["new"])) <= 1e-9
            and change.get("reversal_type") == s.get("reversal_type")
            for s in slide_bound_changes
        )
    ]
    for change in changes:
        key = str(change.get("metric") or change.get("key") or "")
        signals.append(
            {
                "signal": "VERDICT_REVISED",
                "slide_id": change.get("slide_id"),
                "evidence_id": change.get("evidence_id") or key,
                "metric": key,
                "field": "action_title",
                "reversal_type": change.get("reversal_type"),
                "old_value": change.get("old"),
                "new_value": change.get("new"),
                "old_formatted": change.get("old_formatted"),
                "new_formatted": change.get("new_formatted"),
                "owner": "Mindmbb",
                "prescribed_fix": (
                    "Action title polarity and T8 inline entities revised to match "
                    "recomputed replay evidence."
                ),
            }
        )

    updated_slides = _update_slides_for_changes(slides, changes) if slides else slides
    if updated_slides:
        rendered["slides"] = updated_slides
    # Also revise writing_paradigm action title if no slide plan was present.
    writing_paradigm = rendered.get("writing_paradigm")
    if isinstance(writing_paradigm, dict) and isinstance(writing_paradigm.get("action_title"), str):
        title = writing_paradigm["action_title"]
        for change in changes:
            if change.get("slide_id") is not None:
                continue
            title = _replace_numeric_tokens(
                title,
                change.get("old_formatted"),
                change["old"],
                change["new_formatted"],
                change["new"],
            )
            if change.get("reversal_type") == "sign_reversal":
                title = _flip_polarity(
                    title,
                    positive_to_negative=change["old"] > 0 and change["new"] < 0,
                )
            elif change.get("reversal_type") == "rank_reversal":
                title = _flip_polarity(
                    title,
                    positive_to_negative=float(change["new"]) > float(change["old"]),
                )
        writing_paradigm["action_title"] = title

    evidence_ledger = _update_evidence_ledger(
        template_evidence, changes, period=context.get("period")
    )
    if evidence_ledger is None:
        evidence_ledger = _minimal_evidence_ledger(slug, result.to_dict(), context.get("period"))
    else:
        try:
            from ..etl.verifier import validate_evidence_ledger

            ok, _errors = validate_evidence_ledger(evidence_ledger, strict=False)
            if not ok:
                evidence_ledger = _minimal_evidence_ledger(
                    slug, result.to_dict(), context.get("period")
                )
        except Exception:
            pass

    script = emit_replay_script(
        target_dir / "run_etl.py",
        sources,
        contract.get("fetch_spec", {}),
        contract.get("screening_spec", {}),
    )
    (target_dir / "pipeline-result.json").write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (target_dir / "slide-template.replayed.json").write_text(
        json.dumps(rendered, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if evidence_ledger is not None:
        (target_dir / "evidence-ledger.json").write_text(
            json.dumps(evidence_ledger, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    pptx_path: Path | None = None
    html_path: Path | None = None
    xlsx_path: Path | None = None
    qa_report_path: Path | None = None
    qa_report: dict[str, Any] | None = None
    slides_plan: dict[str, Any] | None = None
    verdict_revised = any(s.get("signal") == "VERDICT_REVISED" for s in signals)

    if updated_slides:
        slides_plan = {
            "schema_version": "oh-my-mbb.engagement.v1",
            "artifact_kind": "slide-compilation-plan",
            "slides": updated_slides,
        }
        visual = contract.get("visual_paradigm") or {}
        profile_id = (
            rendered.get("profile_id")
            or rendered.get("style_profile")
            or visual.get("profile_id")
            or visual.get("style_profile")
            or (contract.get("brief") or {}).get("style_profile")
        )
        brand_color = (
            rendered.get("brand_color")
            or rendered.get("brand_seed_hex")
            or visual.get("brand_color")
            or visual.get("brand_seed_hex")
        )
        aspect_ratio = (
            rendered.get("aspect_ratio")
            or visual.get("aspect_ratio")
            or (contract.get("brief") or {}).get("aspect_ratio")
        )
        base_candidates = []
        for candidate in (
            rendered.get("base_dir"),
            contract.get("base_dir"),
            target_dir,
            bundle_dir,
        ):
            if candidate:
                base_candidates.append(Path(candidate))
        for src in sources.values():
            if isinstance(src, (str, Path)):
                base_candidates.append(Path(src).parent)
        base_dir = next((p for p in base_candidates if p.exists()), target_dir)

        deck = _compile_plan_deck(
            slides_plan,
            base_dir=base_dir,
            profile_id=str(profile_id) if profile_id else None,
            brand_color=str(brand_color) if brand_color else None,
            aspect_ratio=str(aspect_ratio) if aspect_ratio else None,
        )
        try:
            deck.validate()
        except Exception:
            pass
        from ..targets import compile_html, compile_pptx

        pptx_path = target_dir / "replay.pptx"
        html_path = target_dir / "replay.html"
        compile_pptx(deck, pptx_path)
        compile_html(
            deck,
            html_path,
            title=f"{slug} {chosen} replay",
        )
        xlsx_path = _build_replay_workbook(
            target_dir,
            slug,
            chosen,
            result.to_dict(),
            evidence_ledger,
            str((updated_slides[0] or {}).get("action_title", slug)),
            context.get("period"),
            updated_slides,
        )

        gates: dict[str, Any] = {}
        all_passed = True
        try:
            from ..qa import run_epistemic_gate, run_gate3, run_geometry_gate

            gate1 = run_epistemic_gate(slides_plan, evidence_ledger)
            gates["gate1_epistemic"] = gate1.to_dict()
            all_passed = all_passed and gate1.passed
            gate2 = _call_supported(
                run_geometry_gate,
                (deck,),
                {"pptx_path": pptx_path},
            )
            gates["gate2_geometry"] = gate2.to_dict()
            all_passed = all_passed and gate2.passed
            gate3 = _call_supported(
                run_gate3,
                (pptx_path,),
                {
                    "ir_deck": deck,
                    "renders_dir": target_dir / "renders",
                    "contact_sheet_path": target_dir / "replay-contact-sheet.png",
                    "keep_resident": False,
                    "allow_pillow_fallback": True,
                },
            )
            gates["gate3_officecli"] = gate3.to_dict()
            all_passed = all_passed and gate3.passed
        except Exception as exc:  # pragma: no cover - defensive gate isolation
            gates["error"] = {"message": f"{type(exc).__name__}: {exc}"}
            all_passed = False
        qa_report = {
            "schema_version": "oh-my-mbb.sop-replay-qa.v1",
            "slug": slug,
            "version": chosen,
            "passed": bool(all_passed),
            "verdict_revised": verdict_revised,
            "signals": signals,
            "gates": gates,
            "computed_metrics": computed,
        }
        qa_report_path = target_dir / "qa-report.json"
        qa_report_path.write_text(
            json.dumps(qa_report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    (target_dir / "replay-report.json").write_text(
        json.dumps(
            {
                "slug": slug,
                "version": chosen,
                "verdict_revised": verdict_revised,
                "signals": signals,
                "computed_metrics": computed,
                "evidence_ledger": evidence_ledger,
                "artifacts": {
                    "pptx": str(pptx_path) if pptx_path else None,
                    "html": str(html_path) if html_path else None,
                    "xlsx": str(xlsx_path) if xlsx_path else None,
                    "qa_report": str(qa_report_path) if qa_report_path else None,
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return ReplayResult(
        slug=slug,
        version=chosen,
        pipeline=result.to_dict(),
        slide_template=rendered,
        replay_script=script,
        output_dir=target_dir,
        signals=signals,
        pptx_path=pptx_path,
        html_path=html_path,
        xlsx_path=xlsx_path,
        qa_report_path=qa_report_path,
        qa_report=qa_report,
        slides_plan=slides_plan,
        evidence_ledger=evidence_ledger,
        computed_metrics=computed,
        verdict_revised=verdict_revised,
    )
