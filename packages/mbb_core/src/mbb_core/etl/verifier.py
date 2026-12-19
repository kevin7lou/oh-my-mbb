"""Formula recomputation verifier, T1-T4 Source Bar & A/B/C/E confidence grader.

Independently recomputes derived metrics from raw inputs, enforces T1-T4 Source Bar
and A/B/C/E confidence grading, constructs typed T8NarrativeEntity objects, and emits
EvidenceLedger artifacts validated 100% against schemas/engagement-state.schema.json.
"""

from __future__ import annotations

import ast
import json
import operator
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import jsonschema

SCHEMA_VERSION = "oh-my-mbb.engagement.v1"

_T1_KEYWORDS = re.compile(
    r"(?:10-k|10-q|20-f|annual\s+report|statutory|sec\s+filing|audited|"
    r"national\s+bureau\s+of\s+statistics|\bnbs\b|\bimf\b|world\s+bank|"
    r"\boecd\b|federal\s+reserve|eurostat|census\s+bureau|ministry\s+of|"
    r"国家统计局|央行|中国人民银行|年报|招股书|审计报告)",
    re.IGNORECASE,
)

_T2_KEYWORDS = re.compile(
    r"(?:mckinsey|bcg|boston\s+consulting|bain|gartner|\bidc\b|forrester|"
    r"bloomberg|reuters|the\s+economist|moody|s&p\s+global|fitch|goldman|"
    r"morgan\s+stanley|jp\s*morgan|statista|euromonitor|nielsen|麦肯锡|波士顿咨询|贝恩|经济学人)",
    re.IGNORECASE,
)

_T4_KEYWORDS = re.compile(
    r"(?:reddit|twitter|x\.com|weibo|zhihu|forum|anonymous|rumor|blog\s*post|bbs|贴吧|论坛|匿名)",
    re.IGNORECASE,
)

_BARE_POINTS_RE = re.compile(r"\b\d+(?:\.\d+)?\s*points?\b", re.IGNORECASE)

_ALLOWED_BINOPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}

_ALLOWED_UNARYOPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_ALLOWED_FUNCS: dict[str, Any] = {
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "round": round,
}


class FormulaVerificationError(ValueError):
    """Raised when independent formula recomputation fails tolerance check."""


def _find_default_schema_path() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "schemas" / "engagement-state.schema.json"
        if candidate.exists():
            return candidate
    return here.parents[5] / "schemas" / "engagement-state.schema.json"


def _safe_eval_expr(expr: str, variables: Mapping[str, Any]) -> float:
    """Safely evaluate a pure arithmetic expression using Python's AST (no eval)."""
    tree = ast.parse(expr, mode="eval")

    def _visit(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _visit(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in variables:
                raise FormulaVerificationError(f"Unknown variable '{node.id}' in expression '{expr}'.")
            return float(variables[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
            left = _visit(node.left)
            right = _visit(node.right)
            if isinstance(node.op, ast.Div) and right == 0:
                raise FormulaVerificationError(f"Division by zero in expression '{expr}'.")
            return float(_ALLOWED_BINOPS[type(node.op)](left, right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARYOPS:
            return float(_ALLOWED_UNARYOPS[type(node.op)](_visit(node.operand)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _ALLOWED_FUNCS:
            fn = _ALLOWED_FUNCS[node.func.id]
            args = [_visit(a) for a in node.args]
            return float(fn(*args))
        if isinstance(node, (ast.List, ast.Tuple)):
            return [_visit(el) for el in node.elts]
        raise FormulaVerificationError(f"Disallowed syntax node {type(node).__name__} in expression '{expr}'.")

    return float(_visit(tree))


def _verify_driver_tree_node(node: Mapping[str, Any], tolerance: float) -> tuple[float, list[str]]:
    """Recursively validate arithmetic consistency of a B8 quant-driver-tree."""
    children = node.get("children") or []
    claimed = float(node["value"])
    if not children:
        return claimed, []

    errors: list[str] = []
    child_vals: list[float] = []
    for child in children:
        c_val, c_errs = _verify_driver_tree_node(child, tolerance)
        child_vals.append(c_val)
        errors.extend(c_errs)

    op = str(node.get("op", "+")).strip()
    if op == "+":
        recomputed = sum(child_vals)
    elif op in ("-", "−"):
        recomputed = child_vals[0] - sum(child_vals[1:])
    elif op in ("*", "×"):
        recomputed = 1.0
        for v in child_vals:
            recomputed *= v
    elif op in ("/", "÷"):
        if len(child_vals) != 2 or child_vals[1] == 0:
            raise FormulaVerificationError(f"Invalid division node '{node.get('name')}' in driver tree.")
        recomputed = child_vals[0] / child_vals[1]
    else:
        raise FormulaVerificationError(f"Unsupported driver-tree operator '{op}'.")

    if abs(recomputed - claimed) > tolerance:
        errors.append(
            f"Driver-tree mismatch at '{node.get('name')}': claimed={claimed}, recomputed={recomputed:.6f}"
        )
    return recomputed, errors


def recompute_metric(kind: str, inputs: Mapping[str, Any]) -> float:
    """Independently recompute a derived quantitative metric from raw inputs."""
    k = kind.lower().strip()

    if k == "sum":
        return float(sum(float(v) for v in inputs["values"]))

    if k == "waterfall_bridge":
        start = float(inputs["start"])
        deltas = [float(d) for d in inputs["deltas"]]
        return start + sum(deltas)

    if k in ("ratio", "share", "multiple"):
        denom = float(inputs["denominator"])
        if denom == 0:
            raise FormulaVerificationError(f"Division by zero in {k} computation.")
        return float(inputs["numerator"]) / denom

    if k == "yoy_growth":
        prior = float(inputs["prior"])
        if prior == 0:
            raise FormulaVerificationError("Division by zero in yoy_growth (prior == 0).")
        return (float(inputs["current"]) - prior) / abs(prior)

    if k == "yoy_pp":
        return float(inputs["current_pct"]) - float(inputs["prior_pct"])

    if k == "cagr":
        start = float(inputs["start"])
        end = float(inputs["end"])
        periods = float(inputs["periods"])
        if start <= 0 or end < 0 or periods <= 0:
            raise FormulaVerificationError("CAGR requires start > 0, end >= 0, periods > 0.")
        return (end / start) ** (1.0 / periods) - 1.0

    if k == "weighted_mean":
        values = [float(v) for v in inputs["values"]]
        weights = [float(w) for w in inputs["weights"]]
        if len(values) != len(weights) or sum(weights) == 0:
            raise FormulaVerificationError("weighted_mean requires equal-length arrays with non-zero weight sum.")
        return sum(v * w for v, w in zip(values, weights)) / sum(weights)

    if k == "margin":
        revenue = float(inputs["revenue"])
        cost = float(inputs["cost"])
        if revenue == 0:
            raise FormulaVerificationError("Division by zero in margin (revenue == 0).")
        return (revenue - cost) / revenue

    if k == "ols_residual":
        xs = [float(x) for x in inputs["x"]]
        ys = [float(y) for y in inputs["y"]]
        if len(xs) != len(ys) or len(xs) < 2:
            raise FormulaVerificationError("ols_residual requires paired x/y arrays of length >= 2.")
        mean_x = sum(xs) / len(xs)
        mean_y = sum(ys) / len(ys)
        ss_xx = sum((x - mean_x) ** 2 for x in xs)
        if ss_xx == 0:
            raise FormulaVerificationError("Zero variance in x for ols_residual.")
        slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / ss_xx
        intercept = mean_y - slope * mean_x
        predicted = slope * float(inputs["target_x"]) + intercept
        return float(inputs["target_y"]) - predicted

    if k == "driver_tree":
        tol = float(inputs.get("tolerance", 1e-6))
        val, errs = _verify_driver_tree_node(inputs["root"], tol)
        if errs:
            raise FormulaVerificationError("; ".join(errs))
        return val

    if k == "expr":
        return _safe_eval_expr(str(inputs["expression"]), inputs.get("variables") or {})

    raise ValueError(f"Unsupported metric verification kind: '{kind}'")


@dataclass
class FormulaCheckResult:
    """Result of verifying one derived metric against its claimed value."""

    metric: str
    kind: str
    claimed: float
    recomputed: float | None
    diff: float | None
    tolerance: float
    passed: bool
    excel_formula: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "kind": self.kind,
            "claimed": self.claimed,
            "recomputed": round(self.recomputed, 8) if self.recomputed is not None else None,
            "diff": round(self.diff, 8) if self.diff is not None else None,
            "tolerance": self.tolerance,
            "passed": self.passed,
            "excel_formula": self.excel_formula,
            "error": self.error,
        }


@dataclass
class VerificationReport:
    """Aggregate report from verifying a batch of derived metrics."""

    passed: bool
    total_checked: int
    failed_count: int
    results: list[FormulaCheckResult] = field(default_factory=list)
    verdict_revised_signals: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "total_checked": self.total_checked,
            "failed_count": self.failed_count,
            "results": [r.to_dict() for r in self.results],
            "verdict_revised_signals": self.verdict_revised_signals,
        }


def verify_formulas(
    checks: Sequence[Mapping[str, Any]],
    *,
    strict: bool = False,
) -> VerificationReport:
    """Independently recompute and verify a batch of derived metric specifications."""
    results: list[FormulaCheckResult] = []
    signals: list[dict[str, Any]] = []

    for spec in checks:
        metric = str(spec["metric"])
        kind = str(spec["kind"])
        claimed = float(spec["claimed"])
        tolerance = float(spec.get("tolerance", 1e-4))
        excel_formula = spec.get("excel_formula")

        try:
            recomputed = recompute_metric(kind, spec["inputs"])
            diff = abs(recomputed - claimed)
            ok = diff <= tolerance
            err = None if ok else (
                f"Metric '{metric}' diff {diff:.6g} exceeds tolerance {tolerance} "
                f"(claimed={claimed}, recomputed={recomputed:.6g})"
            )
            results.append(
                FormulaCheckResult(
                    metric=metric,
                    kind=kind,
                    claimed=claimed,
                    recomputed=recomputed,
                    diff=diff,
                    tolerance=tolerance,
                    passed=ok,
                    excel_formula=excel_formula,
                    error=err,
                )
            )
            if not ok:
                signals.append(
                    {
                        "slide_id": spec.get("slide_id", "UNKNOWN"),
                        "signal": "VERDICT_REVISED",
                        "owner": "Buildmbb",
                        "defect": err,
                        "prescribed_fix": f"Update '{metric}' from {claimed} to verified value {recomputed:.6g}.",
                    }
                )
        except Exception as exc:
            err_msg = str(exc)
            results.append(
                FormulaCheckResult(
                    metric=metric,
                    kind=kind,
                    claimed=claimed,
                    recomputed=None,
                    diff=None,
                    tolerance=tolerance,
                    passed=False,
                    excel_formula=excel_formula,
                    error=err_msg,
                )
            )
            signals.append(
                {
                    "slide_id": spec.get("slide_id", "UNKNOWN"),
                    "signal": "VERDICT_REVISED",
                    "owner": "Buildmbb",
                    "defect": err_msg,
                    "prescribed_fix": f"Fix formula inputs for '{metric}'.",
                }
            )

    failed_count = sum(1 for r in results if not r.passed)
    report = VerificationReport(
        passed=(failed_count == 0),
        total_checked=len(results),
        failed_count=failed_count,
        results=results,
        verdict_revised_signals=signals,
    )
    if strict and not report.passed:
        first_err = next((r.error for r in results if not r.passed), "Formula verification failed.")
        raise FormulaVerificationError(first_err)
    return report


def classify_source_tier(
    *,
    title: str,
    publisher: str = "",
    kind: str = "document",
    locator_or_url: str = "",
    explicit_tier: str | None = None,
) -> str:
    """Classify a source into T1..T4 or USER_PRIMARY per the MBB Source Bar."""
    valid_tiers = {"T1", "T2", "T3", "T4", "USER_PRIMARY"}
    if explicit_tier:
        norm = explicit_tier.upper().strip()
        if norm not in valid_tiers:
            raise ValueError(f"Invalid source tier '{explicit_tier}'; expected one of {sorted(valid_tiers)}.")
        return norm

    combined = f"{title} {publisher} {locator_or_url}"
    if _T1_KEYWORDS.search(combined):
        return "T1"
    if _T2_KEYWORDS.search(combined):
        return "T2"
    if kind in ("spreadsheet", "database") and not locator_or_url.lower().startswith(("http://", "https://")):
        return "USER_PRIMARY"
    if _T4_KEYWORDS.search(combined):
        return "T4"
    return "T3"


def grade_confidence(
    *,
    tier: str,
    corroborated_count: int = 1,
    formula_verified: bool = True,
    is_estimate: bool = False,
    audited: bool = False,
    has_conflict: bool = False,
    basis: str | None = None,
) -> tuple[str, str | None]:
    """Assign Grade A/B/C/E confidence rating and optional mandatory caveat."""
    if is_estimate:
        caveat = f"Team estimate (basis: {basis})." if basis else "Explicit team estimate; basis formula required on slide."
        return "E", caveat

    if has_conflict:
        return "C", "Source conflict detected; reconcile before executive sign-off and footnote on slide."

    if not formula_verified:
        return "C", "Derived formula unverified; requires independent recomputation."

    tier_u = tier.upper().strip()
    if tier_u in ("T1", "T2") and (corroborated_count >= 2 or (tier_u == "T1" and audited)):
        return "A", None

    if tier_u in ("T1", "T2", "USER_PRIMARY"):
        return "B", None

    return "C", f"Secondary/uncorroborated {tier_u} source; mandatory slide footnote required."


def build_t8_entity(
    *,
    entity_type: str,
    raw_value: int | float | str,
    formatted_text: str,
    evidence_id: str,
    assessment: str = "neutral",
) -> dict[str, Any]:
    """Construct and validate a T8NarrativeEntity dict per engagement-state.schema.json."""
    valid_types = {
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
    }
    valid_assessments = {"positive", "negative", "neutral", "focal", "warning"}

    if entity_type not in valid_types:
        raise ValueError(f"Invalid T8 entity_type '{entity_type}'.")
    if assessment not in valid_assessments:
        raise ValueError(f"Invalid T8 assessment '{assessment}'.")
    if not re.match(r"^(?:EV-[0-9]{3,5}|ILLUSTRATIVE)$", evidence_id):
        raise ValueError(f"Invalid evidence_id '{evidence_id}'; must match ^EV-[0-9]{{3,5}}$ or ILLUSTRATIVE.")
    if _BARE_POINTS_RE.search(formatted_text):
        raise ValueError(
            f"Unit discipline violation in '{formatted_text}': bare 'points' forbidden; use 'pp' or 'percentage points'."
        )

    return {
        "entity_type": entity_type,
        "raw_value": raw_value,
        "formatted_text": formatted_text,
        "assessment": assessment,
        "evidence_id": evidence_id,
    }


def _load_engagement_schema(schema_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(schema_path) if schema_path else _find_default_schema_path()
    if not path.exists():
        raise FileNotFoundError(f"Engagement schema not found at: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def validate_evidence_ledger(
    artifact: Mapping[str, Any],
    *,
    schema_path: str | Path | None = None,
    strict: bool = False,
) -> tuple[bool, list[str]]:
    """Validate an EvidenceLedger envelope against schemas/engagement-state.schema.json."""
    schema = _load_engagement_schema(schema_path)
    validator = jsonschema.Draft202012Validator(schema)
    errors = [
        f"{'/'.join(str(p) for p in err.absolute_path) or '<root>'}: {err.message}"
        for err in sorted(validator.iter_errors(dict(artifact)), key=lambda e: list(e.absolute_path))
    ]
    if strict and errors:
        raise jsonschema.ValidationError("; ".join(errors))
    return len(errors) == 0, errors


def build_evidence_ledger(
    sources: Sequence[Mapping[str, Any]],
    items: Sequence[Mapping[str, Any]],
    *,
    schema_path: str | Path | None = None,
    validate: bool = True,
) -> dict[str, Any]:
    """Build a schema-valid EvidenceLedger artifact envelope."""
    normalized_sources: list[dict[str, Any]] = []
    source_tier_map: dict[str, str] = {}

    for src in sources:
        src_id = str(src["source_id"])
        kind = str(src.get("kind", "document"))
        tier = classify_source_tier(
            title=str(src["title"]),
            publisher=str(src.get("publisher", "")),
            kind=kind,
            locator_or_url=str(src.get("locator_or_url", "")),
            explicit_tier=src.get("tier"),
        )
        source_tier_map[src_id] = tier

        entry: dict[str, Any] = {
            "source_id": src_id,
            "title": str(src["title"]),
            "tier": tier,
            "kind": kind,
        }
        for opt_key in ("publisher", "published_date", "locator_or_url", "sha256"):
            if src.get(opt_key) is not None:
                entry[opt_key] = str(src[opt_key])
        normalized_sources.append(entry)

    normalized_items: list[dict[str, Any]] = []
    for idx, item in enumerate(items, start=1):
        ev_id = str(item.get("evidence_id") or f"EV-{idx:03d}")
        src_id = str(item["source_id"])
        tier = source_tier_map.get(src_id, "T3")

        caveat = item.get("caveat_or_conflict")
        if item.get("grade"):
            grade = str(item["grade"]).upper().strip()
        else:
            grade, auto_caveat = grade_confidence(
                tier=tier,
                corroborated_count=int(item.get("corroborated_count", 1)),
                formula_verified=bool(item.get("formula_verified", True)),
                is_estimate=bool(item.get("is_estimate", False)),
                audited=bool(item.get("audited", False)),
                has_conflict=bool(item.get("has_conflict", False)),
                basis=item.get("basis"),
            )
            if caveat is None and auto_caveat is not None:
                caveat = auto_caveat

        ev_entry: dict[str, Any] = {
            "evidence_id": ev_id,
            "metric": str(item["metric"]),
            "value": item["value"],
            "unit": str(item["unit"]),
            "period": str(item["period"]),
            "source_id": src_id,
            "grade": grade,
        }
        for opt_key in ("exact_locator", "verbatim_excerpt", "formula_excel"):
            if item.get(opt_key) is not None:
                ev_entry[opt_key] = str(item[opt_key])
        if item.get("derived_from"):
            ev_entry["derived_from"] = [str(x) for x in item["derived_from"]]
        if caveat is not None:
            ev_entry["caveat_or_conflict"] = str(caveat)

        normalized_items.append(ev_entry)

    artifact: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "artifact_kind": "evidence-ledger",
        "evidence": {
            "sources": normalized_sources,
            "items": normalized_items,
        },
    }

    if validate:
        validate_evidence_ledger(artifact, schema_path=schema_path, strict=True)

    return artifact
