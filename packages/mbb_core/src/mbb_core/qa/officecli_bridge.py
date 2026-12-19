"""Gate 3 · Warm Resident ``officecli`` Binary Verification Bridge.

Runs the real local binary with ``OFFICECLI_SKIP_UPDATE=1`` (100% offline):

* ``officecli open <deck>`` — warm resident process keyed by file path
* ``officecli validate <deck> --json`` — OpenXML XSD/semantic validation
* ``officecli view <deck> issues --json`` — broken refs / notes / chart issues
* Independent text-loss oracle — compares canonical IR/spec strings against
  extracted ``<a:t>`` runs in true ``p:sldIdLst`` presentation order
* Slide PNG rendering + Pillow 4-column ``contact-sheet.png`` (an optional
  ``officecli view screenshot --grid N`` renderer is also supported when a
  local headless browser is available; Pillow is deterministic/offline by
  default so the SLA holds on every host)
* Merkle slide-level incremental cache helper for ``< 350 ms`` single-slide
  surgical patches (reuses untouched slide artifacts from cache)
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import subprocess
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence
from xml.etree import ElementTree as ET

from ..contracts import merkle_sha256
from .epistemic_gate import GateIssue, GateResult

__all__ = [
    "DEFAULT_OFFICECLI_BIN",
    "OFFICECLI_SKIP_UPDATE_ENV",
    "OfficeCliError",
    "OfficeCliUnavailableError",
    "OfficeCliResponse",
    "TextLossReport",
    "RenderResult",
    "OfficeCliBridge",
    "validate_pptx",
    "view_issues",
    "officecli_validate",
    "officecli_issues",
    "extract_pptx_slide_texts",
    "extract_pptx_text",
    "extract_ir_slide_texts",
    "text_loss_oracle",
    "render_slide_pngs",
    "build_contact_sheet",
    "render_contact_sheet",
    "render_deck_images",
    "officecli_render_contact_sheet",
    "run_gate3",
    "run_officecli_gate",
    "run_gate_3",
    "gate3",
    "officecli_gate",
    "OfficeCliGate",
    "slide_merkle_key",
    "merkle_slide_key",
    "slide_hash",
    "merkle_root",
    "SlideMerkleCache",
    "MerkleSlideCache",
    "IncrementalSlideCache",
]

DEFAULT_OFFICECLI_BIN = str(__import__("pathlib").Path.home() / ".local/bin/officecli")
OFFICECLI_SKIP_UPDATE_ENV = {"OFFICECLI_SKIP_UPDATE": "1"}
_EMU_PER_INCH = 914400.0
_DRAWING_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_PRESENTATION_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


class OfficeCliError(RuntimeError):
    """Base error for officecli bridge failures."""


class OfficeCliUnavailableError(OfficeCliError):
    """Raised when the local officecli binary cannot be found/executed."""


# ---------------------------------------------------------------------------
# Response envelopes
# ---------------------------------------------------------------------------


@dataclass
class OfficeCliResponse:
    command: str
    success: bool
    passed: bool
    data: Any = None
    error: Any = None
    message: str = ""
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    elapsed_ms: float = 0.0
    raw_json: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "success": self.success,
            "passed": self.passed,
            "data": self.data,
            "error": self.error,
            "message": self.message,
            "returncode": self.returncode,
            "elapsed_ms": round(self.elapsed_ms, 3),
        }

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


@dataclass
class TextLossReport:
    passed: bool
    slide_count: int
    expected_count: int
    matched_count: int
    missing: list[dict[str, Any]] = field(default_factory=list)
    survival_rate: float = 1.0
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "slide_count": self.slide_count,
            "expected_count": self.expected_count,
            "matched_count": self.matched_count,
            "missing_count": len(self.missing),
            "missing": self.missing,
            "survival_rate": self.survival_rate,
            "elapsed_ms": round(self.elapsed_ms, 3),
        }


@dataclass
class RenderResult:
    passed: bool
    renderer: str
    slide_pngs: list[str] = field(default_factory=list)
    contact_sheet_path: str | None = None
    columns: int = 4
    rows: int = 0
    slide_count: int = 0
    dpi: int = 200
    elapsed_ms: float = 0.0
    error: str | None = None
    fallback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "renderer": self.renderer,
            "slide_pngs": list(self.slide_pngs),
            "contact_sheet_path": self.contact_sheet_path,
            "columns": self.columns,
            "rows": self.rows,
            "slide_count": self.slide_count,
            "dpi": self.dpi,
            "elapsed_ms": round(self.elapsed_ms, 3),
            "error": self.error,
            "fallback_reason": self.fallback_reason,
        }


# ---------------------------------------------------------------------------
# Warm resident bridge
# ---------------------------------------------------------------------------


class OfficeCliBridge:
    """Warm resident wrapper around the local ``officecli`` binary."""

    def __init__(
        self,
        pptx_path: str | Path | None = None,
        *,
        binary: str | Path | None = None,
        timeout: float = 30.0,
        extra_env: Mapping[str, str] | None = None,
        cwd: str | Path | None = None,
    ) -> None:
        self.pptx_path = Path(pptx_path).resolve() if pptx_path else None
        self.binary = str(
            binary
            or os.environ.get("MBB_OFFICECLI_BIN")
            or DEFAULT_OFFICECLI_BIN
        )
        self.timeout = float(timeout)
        self.cwd = Path(cwd) if cwd else (self.pptx_path.parent if self.pptx_path else None)
        env = os.environ.copy()
        env.update(OFFICECLI_SKIP_UPDATE_ENV)
        if extra_env:
            env.update({str(k): str(v) for k, v in extra_env.items()})
        self.env = env
        self.opened = False
        self.open_ms: float | None = None
        self.last_response: OfficeCliResponse | None = None
        self.resident_reuses = 0
        self.resident_reused = False

    def _command(self, args: Sequence[Any]) -> list[str]:
        return [self.binary, *[str(arg) for arg in args]]

    def _run(
        self,
        args: Sequence[Any],
        *,
        command: str,
        timeout: float | None = None,
    ) -> OfficeCliResponse:
        if not Path(self.binary).is_file():
            return OfficeCliResponse(
                command=command,
                success=False,
                passed=False,
                error=f"officecli binary not found at {self.binary}",
                returncode=127,
                elapsed_ms=0.0,
            )
        cmd = self._command(args)
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                cmd,
                env=self.env,
                cwd=str(self.cwd) if self.cwd else None,
                capture_output=True,
                text=True,
                timeout=timeout if timeout is not None else self.timeout,
                check=False,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
        except subprocess.TimeoutExpired as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return OfficeCliResponse(
                command=command,
                success=False,
                passed=False,
                error=f"officecli timed out after {timeout or self.timeout}s",
                returncode=-1,
                stdout=exc.stdout or "" if isinstance(exc.stdout, str) else "",
                stderr=exc.stderr or "" if isinstance(exc.stderr, str) else "",
                elapsed_ms=elapsed_ms,
            )
        except OSError as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return OfficeCliResponse(
                command=command,
                success=False,
                passed=False,
                error=str(exc),
                returncode=127,
                elapsed_ms=elapsed_ms,
            )
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        parsed: dict[str, Any] | None = None
        raw = stdout.strip()
        if raw:
            try:
                candidate = json.loads(raw)
                if isinstance(candidate, dict):
                    parsed = candidate
            except json.JSONDecodeError:
                start = raw.find("{")
                end = raw.rfind("}")
                if start >= 0 and end > start:
                    try:
                        candidate = json.loads(raw[start : end + 1])
                        if isinstance(candidate, dict):
                            parsed = candidate
                    except json.JSONDecodeError:
                        parsed = None
        if parsed is not None:
            success = bool(parsed.get("success", proc.returncode == 0))
            data = parsed.get("data")
            error = parsed.get("error")
            message = str(parsed.get("message", ""))
        else:
            success = proc.returncode == 0
            data = stdout.strip() or None
            error = stderr.strip() or (None if success else stdout.strip() or f"exit {proc.returncode}")
            message = ""
        response = OfficeCliResponse(
            command=command,
            success=success,
            passed=success,
            data=data,
            error=error,
            message=message,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            elapsed_ms=elapsed_ms,
            raw_json=parsed,
        )
        self.last_response = response
        return response

    def _require_path(self) -> Path:
        if self.pptx_path is None:
            raise OfficeCliError("No pptx_path configured for OfficeCliBridge")
        return self.pptx_path

    def open(self) -> OfficeCliResponse:
        path = self._require_path()
        response = self._run(["open", str(path), "--json"], command="open")
        self.opened = bool(response.success)
        self.open_ms = response.elapsed_ms
        text_hint = f"{response.message} {response.data}".lower()
        self.resident_reused = "reusing" in text_hint or "already" in text_hint
        if response.success:
            self.resident_reuses += 1
        return response

    def close(self) -> OfficeCliResponse:
        path = self._require_path()
        response = self._run(["close", str(path), "--json"], command="close")
        self.opened = False
        return response

    close_resident = close

    def ensure_open(self) -> OfficeCliResponse:
        if self.opened:
            response = OfficeCliResponse(
                command="open(reuse)",
                success=True,
                passed=True,
                data="resident already open",
                message="resident already open",
                elapsed_ms=0.0,
            )
            self.last_response = response
            return response
        return self.open()

    def run_validate(self) -> OfficeCliResponse:
        path = self._require_path()
        response = self._run(["validate", str(path), "--json"], command="validate")
        passed = bool(response.success)
        data = response.data
        if isinstance(data, str) and re.search(r"\b(no errors|passed)\b", data, re.IGNORECASE):
            passed = True
        response.passed = passed
        return response

    validate = run_validate

    def run_issues(
        self,
        *,
        issue_type: str | None = None,
        limit: int | None = None,
        timeout: float | None = None,
    ) -> OfficeCliResponse:
        path = self._require_path()
        args: list[Any] = ["view", str(path), "issues", "--json"]
        if issue_type:
            args.extend(["--type", issue_type])
        if limit is not None:
            args.extend(["--limit", str(limit)])
        response = self._run(args, command="view issues", timeout=timeout)
        issues: list[Any] = []
        count = 0
        if isinstance(response.data, dict):
            raw_issues = response.data.get("issues")
            if isinstance(raw_issues, list):
                issues = raw_issues
            count = int(response.data.get("count", len(issues)) or len(issues))
        elif isinstance(response.data, list):
            issues = response.data
            count = len(issues)
        response.data = {
            "count": count,
            "issues": issues,
        }
        response.passed = bool(response.success and count == 0)
        return response

    issues = run_issues
    view_issues = run_issues

    def warm(self) -> float:
        response = self.ensure_open()
        return float(response.elapsed_ms)

    def __enter__(self) -> "OfficeCliBridge":
        self.open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if self.opened and self.pptx_path is not None:
                self.close()
        finally:
            self.opened = False


def validate_pptx(
    pptx_path: str | Path,
    *,
    bridge: OfficeCliBridge | None = None,
    binary: str | Path | None = None,
) -> OfficeCliResponse:
    """Run ``OFFICECLI_SKIP_UPDATE=1 officecli validate <pptx> --json``."""
    if bridge is None:
        bridge = OfficeCliBridge(pptx_path, binary=binary)
        try:
            bridge.open()
            return bridge.run_validate()
        finally:
            try:
                bridge.close()
            except Exception:
                pass
    return bridge.run_validate()


def view_issues(
    pptx_path: str | Path,
    *,
    bridge: OfficeCliBridge | None = None,
    binary: str | Path | None = None,
    issue_type: str | None = None,
    limit: int | None = None,
) -> OfficeCliResponse:
    """Run ``OFFICECLI_SKIP_UPDATE=1 officecli view <pptx> issues --json``."""
    if bridge is None:
        bridge = OfficeCliBridge(pptx_path, binary=binary)
        try:
            bridge.open()
            return bridge.run_issues(issue_type=issue_type, limit=limit)
        finally:
            try:
                bridge.close()
            except Exception:
                pass
    return bridge.run_issues(issue_type=issue_type, limit=limit)


# ---------------------------------------------------------------------------
# Text-loss oracle
# ---------------------------------------------------------------------------


def _parse_xml_bytes(data: bytes) -> ET.Element | None:
    try:
        return ET.fromstring(data)
    except Exception:
        try:
            from lxml import etree as lxml_etree

            return lxml_etree.fromstring(data)
        except Exception:
            return None


def _local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _slide_order_from_pptx(zf: zipfile.ZipFile) -> list[str]:
    """Resolve slide part names in true ``p:sldIdLst`` presentation order."""
    names = set(zf.namelist())
    order: list[str] = []
    if "ppt/presentation.xml" in names:
        root = _parse_xml_bytes(zf.read("ppt/presentation.xml"))
        rels: dict[str, str] = {}
        if "ppt/_rels/presentation.xml.rels" in names:
            rel_root = _parse_xml_bytes(zf.read("ppt/_rels/presentation.xml.rels"))
            if rel_root is not None:
                for elem in rel_root.iter():
                    if _local_name(elem.tag) == "Relationship":
                        rels[elem.attrib.get("Id", "")] = elem.attrib.get("Target", "")
        if root is not None:
            for elem in root.iter():
                if _local_name(elem.tag) != "sldId":
                    continue
                rid = elem.attrib.get(f"{{{_REL_NS}}}id", "")
                target = rels.get(rid, "")
                if not target:
                    continue
                if target.startswith("/"):
                    part = target.lstrip("/")
                else:
                    part = "ppt/" + target.replace("\\", "/")
                part = str(Path(part).as_posix())
                if part not in names:
                    # Normalize relative segments such as ppt/slides/../slides/slide1.xml.
                    normalized = Path(part)
                    try:
                        part = normalized.resolve().relative_to(Path("/")).as_posix()
                    except Exception:
                        part = normalized.as_posix()
                if part in names:
                    order.append(part)
    if not order:
        slide_files = [
            name
            for name in names
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
        ]
        slide_files.sort(
            key=lambda name: int(re.search(r"slide(\d+)\.xml$", name).group(1))
        )
        order = slide_files
    return order


def extract_pptx_slide_texts(pptx_path: str | Path) -> list[dict[str, Any]]:
    """Extract ``<a:t>`` runs per slide in true presentation order."""
    path = Path(pptx_path)
    results: list[dict[str, Any]] = []
    with zipfile.ZipFile(path, "r") as zf:
        parts = _slide_order_from_pptx(zf)
        for idx, part_name in enumerate(parts, start=1):
            root = _parse_xml_bytes(zf.read(part_name))
            runs: list[str] = []
            if root is not None:
                for elem in root.iter():
                    if _local_name(elem.tag) == "t":
                        runs.append(elem.text or "")
            results.append(
                {
                    "slide_index": idx,
                    "part": part_name,
                    "runs": runs,
                    "text": "".join(runs),
                }
            )
    return results


def _iter_node_paragraph_texts(node: Mapping[str, Any]) -> list[str]:
    texts: list[str] = []
    paragraphs = node.get("paragraphs")
    if isinstance(paragraphs, list):
        for para in paragraphs:
            if not isinstance(para, dict):
                continue
            text = "".join(
                str(run.get("text", ""))
                for run in (para.get("runs") or [])
                if isinstance(run, dict)
            )
            if text.strip():
                texts.append(text)
    children = node.get("children")
    if isinstance(children, list):
        for child in children:
            if isinstance(child, dict):
                texts.extend(_iter_node_paragraph_texts(child))
    return texts


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return value.to_dict()
    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict

        return asdict(value)
    return {}


def extract_ir_slide_texts(ir_deck: Any) -> list[list[str]]:
    """Collect canonical visible strings per slide from Scene-IR or semantic specs."""
    if ir_deck is None:
        return []
    if hasattr(ir_deck, "slides") and not isinstance(ir_deck, (dict, list)):
        slides = [_as_dict(slide) for slide in getattr(ir_deck, "slides")]
    elif isinstance(ir_deck, list):
        slides = [_as_dict(slide) for slide in ir_deck]
    else:
        data = _as_dict(ir_deck)
        if "slides" in data and isinstance(data["slides"], list):
            slides = [_as_dict(slide) for slide in data["slides"]]
        else:
            slides = [data]
    per_slide: list[list[str]] = []
    for slide in slides:
        texts: list[str] = []
        nodes = slide.get("nodes")
        if isinstance(nodes, list):
            for node in nodes:
                if isinstance(node, dict):
                    texts.extend(_iter_node_paragraph_texts(node))
        else:
            # Semantic slide spec fallback: visible header/body components.
            for key in ("action_title", "so_what_strip", "provenance_footer"):
                value = slide.get(key)
                if isinstance(value, str) and value.strip():
                    texts.append(value)
            unit_line = slide.get("unit_line")
            if isinstance(unit_line, dict):
                for key in ("metric_bold", "unit", "period"):
                    value = unit_line.get(key)
                    if isinstance(value, str) and value.strip():
                        texts.append(value)
            for takeaway in slide.get("takeaways") or []:
                if isinstance(takeaway, dict):
                    for key in ("lead_in_bold", "interpretation"):
                        value = takeaway.get(key)
                        if isinstance(value, str) and value.strip():
                            texts.append(value)
            for exhibit in slide.get("exhibits") or []:
                if not isinstance(exhibit, dict):
                    continue
                for annotation in exhibit.get("annotations") or []:
                    if isinstance(annotation, dict):
                        label = annotation.get("label")
                        if isinstance(label, str) and label.strip():
                            texts.append(label)
        per_slide.append(texts)
    return per_slide


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value or "")).strip()


def _normalize_compact(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))


def _normalize_expected_texts(
    expected_texts: Any, slide_count: int
) -> list[list[str]]:
    if expected_texts is None:
        return []
    if isinstance(expected_texts, Mapping):
        items: list[tuple[int, Any]] = []
        for key, value in expected_texts.items():
            try:
                index = int(key)
            except Exception:
                index = len(items) + 1
            items.append((index, value))
        items.sort(key=lambda pair: pair[0])
        per_slide: list[list[str]] = []
        for _index, value in items:
            if isinstance(value, str):
                per_slide.append([value])
            elif isinstance(value, (list, tuple)):
                per_slide.append([str(v) for v in value if str(v).strip()])
            else:
                per_slide.append([str(value)])
        return per_slide
    if isinstance(expected_texts, (list, tuple)):
        if not expected_texts:
            return []
        if all(isinstance(item, (list, tuple)) for item in expected_texts):
            return [
                [str(v) for v in item if str(v).strip()] for item in expected_texts
            ]
        if all(isinstance(item, str) for item in expected_texts):
            if len(expected_texts) == slide_count and slide_count > 0:
                return [[item] for item in expected_texts]
            return [[item for item in expected_texts if item.strip()]]
    if isinstance(expected_texts, str):
        return [[expected_texts]]
    return [[str(expected_texts)]]


def text_loss_oracle(
    pptx_path: str | Path,
    ir_deck: Any = None,
    *,
    expected_texts: Any = None,
    slide_texts: Sequence[Mapping[str, Any]] | None = None,
) -> TextLossReport:
    """Compare canonical IR/spec strings with extracted PPTX ``<a:t>`` runs."""
    started = time.perf_counter()
    if slide_texts is None:
        deck_texts = extract_pptx_slide_texts(pptx_path)
    else:
        deck_texts = [dict(item) for item in slide_texts]
    slide_count = len(deck_texts)
    if expected_texts is None and ir_deck is not None:
        expected_per_slide = extract_ir_slide_texts(ir_deck)
    else:
        expected_per_slide = _normalize_expected_texts(expected_texts, slide_count)

    normalized_texts = [_normalize_text(item.get("text", "")) for item in deck_texts]
    compact_texts = [_normalize_compact(item.get("text", "")) for item in deck_texts]

    expected_count = 0
    matched_count = 0
    missing: list[dict[str, Any]] = []
    for slide_idx, texts in enumerate(expected_per_slide):
        for text in texts:
            if not str(text).strip():
                continue
            expected_count += 1
            if slide_idx >= slide_count:
                missing.append(
                    {
                        "slide_index": slide_idx + 1,
                        "string": str(text),
                        "reason": "slide_missing",
                    }
                )
                continue
            needle = _normalize_text(str(text))
            needle_compact = _normalize_compact(str(text))
            if needle in normalized_texts[slide_idx] or needle_compact in compact_texts[slide_idx]:
                matched_count += 1
            else:
                missing.append(
                    {
                        "slide_index": slide_idx + 1,
                        "string": str(text),
                        "reason": "string_missing",
                    }
                )
    survival_rate = 1.0 if expected_count == 0 else matched_count / expected_count
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return TextLossReport(
        passed=len(missing) == 0,
        slide_count=slide_count,
        expected_count=expected_count,
        matched_count=matched_count,
        missing=missing,
        survival_rate=round(survival_rate, 6),
        elapsed_ms=elapsed_ms,
    )


# ---------------------------------------------------------------------------
# Slide PNG rendering + Pillow 4-column contact sheet
# ---------------------------------------------------------------------------


_FONT_CANDIDATES_CJK = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
)
_FONT_CANDIDATES_LATIN = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
)


def _font_path(needs_cjk: bool) -> str | None:
    for candidate in (
        _FONT_CANDIDATES_CJK + _FONT_CANDIDATES_LATIN
        if needs_cjk
        else _FONT_CANDIDATES_LATIN + _FONT_CANDIDATES_CJK
    ):
        if Path(candidate).is_file():
            return candidate
    return None


@lru_cache(maxsize=64)
def _load_font_cached(needs_cjk: bool, size_px: int, bold: bool = False) -> Any:
    from PIL import ImageFont

    path = _font_path(needs_cjk)
    if bold:
        variants = (
            [c for c in (_FONT_CANDIDATES_CJK + _FONT_CANDIDATES_LATIN)
             if "bold" in c.lower() and Path(c).is_file()]
            if needs_cjk else
            [c for c in (_FONT_CANDIDATES_LATIN + _FONT_CANDIDATES_CJK)
             if "bold" in c.lower() and Path(c).is_file()]
        )
        if variants:
            path = variants[0]
    if path:
        try:
            return ImageFont.truetype(path, size=max(8, int(size_px)))
        except Exception:
            pass
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _load_font(text: str, size_px: int, bold: bool = False) -> Any:
    needs_cjk = any("\u2e80" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef" for ch in text)
    return _load_font_cached(needs_cjk, max(8, int(size_px)), bool(bold))


def _wrap_text(draw: Any, text: str, font: Any, max_width: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for char in paragraph:
            trial = current + char
            try:
                width = draw.textlength(trial, font=font)
            except Exception:
                width = len(trial) * 6.0
            if current and width > max_width:
                lines.append(current)
                current = char
            else:
                current = trial
        lines.append(current)
    return lines[:12]


def _render_slide_to_image(slide: Any, slide_width_emu: int, slide_height_emu: int, dpi: int) -> Any:
    from PIL import Image, ImageDraw

    width_px = max(1, int(round(slide_width_emu / _EMU_PER_INCH * dpi)))
    height_px = max(1, int(round(slide_height_emu / _EMU_PER_INCH * dpi)))
    image = Image.new("RGB", (width_px, height_px), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def px(value: Any) -> float:
        return float(value or 0) / _EMU_PER_INCH * dpi

    def draw_shape(shape: Any) -> None:
        left = px(getattr(shape, "left", 0))
        top = px(getattr(shape, "top", 0))
        width = px(getattr(shape, "width", 0))
        height = px(getattr(shape, "height", 0))
        if width <= 0 or height <= 0:
            return
        fill_rgb: tuple[int, int, int] | None = None
        try:
            if shape.fill.type == 1:  # MSO_FILL.SOLID
                color = shape.fill.fore_color.rgb
                fill_rgb = (int(color[0]), int(color[1]), int(color[2]))
        except Exception:
            fill_rgb = None
        element = getattr(shape, "_element", None)
        alpha = 1.0
        line_color: tuple[int, int, int] | None = None
        line_px = 1.0
        if element is not None:
            try:
                alphas = element.xpath(".//a:alpha")
                if alphas:
                    alpha = max(0.0, min(1.0, int(alphas[0].get("val", "100000")) / 100000.0))
                lines = element.xpath("./p:spPr/a:ln")
                if lines:
                    line_el = lines[0]
                    colors = line_el.xpath("./a:solidFill/a:srgbClr")
                    if colors:
                        val = colors[0].get("val", "000000")
                        line_color = (
                            int(val[0:2], 16), int(val[2:4], 16), int(val[4:6], 16)
                        )
                    if line_el.get("w"):
                        line_px = max(1.0, int(line_el.get("w")) / 12700.0 / 72.0 * dpi)
            except Exception:
                pass
        if fill_rgb is not None and alpha < 0.999:
            fill_rgb = tuple(
                int(round(channel * alpha + 255 * (1.0 - alpha)))
                for channel in fill_rgb
            )  # type: ignore[assignment]
        shape_type = getattr(shape, "shape_type", None)
        if fill_rgb is not None:
            try:
                if shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE and "oval" in str(
                    getattr(shape, "auto_shape_type", "")
                ).lower():
                    draw.ellipse([left, top, left + width, top + height], fill=fill_rgb)
                else:
                    radius = 0
                    try:
                        if shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE and "rounded" in str(
                            getattr(shape, "auto_shape_type", "")
                        ).lower():
                            radius = min(width, height) * 0.06
                    except Exception:
                        radius = 0
                    if radius > 0:
                        draw.rounded_rectangle(
                            [left, top, left + width, top + height],
                            radius=radius,
                            fill=fill_rgb,
                        )
                    else:
                        draw.rectangle([left, top, left + width, top + height], fill=fill_rgb)
            except Exception:
                pass
        if element is not None and line_color is not None:
            try:
                draw.rectangle(
                    [left, top, left + width, top + height],
                    outline=line_color,
                    width=max(1, int(round(line_px))),
                )
            except Exception:
                pass
        if element is not None:
            try:
                for path in element.xpath(".//a:custGeom/a:pathLst/a:path"):
                    points: list[tuple[float, float]] = []
                    closed = False
                    for command in path:
                        local = command.tag.split("}")[-1]
                        if local in ("moveTo", "lnTo", "cubicBezTo"):
                            for point in command:
                                points.append((
                                    left + px(point.get("x")),
                                    top + px(point.get("y")),
                                ))
                        elif local == "close":
                            closed = True
                    if len(points) >= 2:
                        render_points = points + [points[0]] if closed else points
                        draw.line(
                            render_points,
                            fill=line_color or (17, 17, 17),
                            width=max(1, int(round(line_px))),
                            joint="curve",
                        )
            except Exception:
                pass
        if getattr(shape, "has_text_frame", False):
            try:
                text = shape.text_frame.text
            except Exception:
                text = ""
            if text.strip():
                size_pt = 12.0
                bold = False
                color = (17, 17, 17)
                try:
                    all_runs = [
                        run for para in shape.text_frame.paragraphs for run in para.runs
                    ]
                    sized = [r for r in all_runs if r.font.size is not None]
                    if sized:
                        size_pt = float(sized[0].font.size.pt)
                    # never early-exit on the first bold/color run.
                    bold = any(bool(r.font.bold) for r in all_runs)
                    for run in all_runs:
                        try:
                            if run.font.color and run.font.color.rgb is not None:
                                c = run.font.color.rgb
                                color = (int(c[0]), int(c[1]), int(c[2]))
                                break
                        except Exception:
                            continue
                except Exception:
                    pass
                size_px = max(8, int(round(size_pt / 72.0 * dpi)))
                font = _load_font(text, size_px, bold)
                lines = _wrap_text(draw, text, font, max(10.0, width - 8.0))
                line_height = size_px * 1.25
                y = top + 4.0
                for line in lines:
                    if y > top + height + line_height:
                        break
                    draw.text((left + 4.0, y), line, fill=color, font=font)
                    y += line_height
        children = getattr(shape, "shapes", None)
        if children is not None:
            try:
                for child in children:
                    draw_shape(child)
            except Exception:
                pass

    for shape in slide.shapes:
        draw_shape(shape)
    return image


def render_slide_pngs(
    pptx_path: str | Path,
    out_dir: str | Path,
    *,
    dpi: int = 200,
    slide_indices: Sequence[int] | None = None,
) -> list[Path]:
    """Render selected slides (1-based indices; default all) to PNG files."""
    from pptx import Presentation

    presentation = Presentation(str(pptx_path))
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    width_emu = int(presentation.slide_width)
    height_emu = int(presentation.slide_height)
    wanted = set(int(i) for i in slide_indices) if slide_indices is not None else None
    written: list[Path] = []
    for idx, slide in enumerate(presentation.slides, start=1):
        if wanted is not None and idx not in wanted:
            continue
        image = _render_slide_to_image(slide, width_emu, height_emu, dpi)
        target = directory / f"slide-{idx:02d}.png"
        image.save(target, format="PNG", compress_level=1)
        written.append(target)
    return written


def build_contact_sheet(
    image_paths: Sequence[str | Path],
    out_path: str | Path,
    *,
    columns: int = 4,
    thumb_width: int = 480,
    margin: int = 12,
    gap: int = 12,
    background: tuple[int, int, int] = (240, 240, 240),
) -> Path:
    """Tile slide images into a deterministic Pillow contact sheet (default 4 columns)."""
    from PIL import Image, ImageDraw

    paths = [Path(p) for p in image_paths]
    if not paths:
        raise ValueError("No slide images supplied for contact sheet")
    columns = max(1, int(columns))
    with Image.open(paths[0]) as first:
        aspect = first.height / max(1, first.width)
    thumb_height = max(1, int(round(thumb_width * aspect)))
    rows = math.ceil(len(paths) / columns)
    sheet_width = columns * thumb_width + (columns + 1) * gap
    sheet_height = rows * thumb_height + (rows + 1) * gap
    sheet = Image.new("RGB", (sheet_width, sheet_height), background)
    draw = ImageDraw.Draw(sheet)
    try:
        label_font = _load_font("1", max(9, int(thumb_height * 0.055)))
    except Exception:
        label_font = None
    for idx, path in enumerate(paths):
        row, col = divmod(idx, columns)
        x = gap + col * (thumb_width + gap)
        y = gap + row * (thumb_height + gap)
        with Image.open(path) as image:
            thumb = image.convert("RGB").resize((thumb_width, thumb_height))
            sheet.paste(thumb, (x, y))
        try:
            draw.rectangle([x, y, x + thumb_width, y + thumb_height], outline=(200, 200, 200))
            label = f"{idx + 1:02d}"
            if label_font is not None:
                draw.rectangle([x + 4, y + 4, x + 36, y + 20], fill=(5, 28, 44))
                draw.text((x + 8, y + 6), label, fill=(255, 255, 255), font=label_font)
        except Exception:
            pass
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, format="PNG", compress_level=1)
    return target


def officecli_render_contact_sheet(
    pptx_path: str | Path,
    output_path: str | Path,
    *,
    slide_count: int | None = None,
    columns: int = 4,
    screenshot_width: int = 960,
    screenshot_height: int = 540,
    binary: str | Path | None = None,
    timeout: float = 30.0,
) -> RenderResult:
    """Try native ``officecli view screenshot --grid N`` rendering (opt-in)."""
    started = time.perf_counter()
    path = Path(pptx_path).resolve()
    if slide_count is None:
        try:
            from pptx import Presentation

            slide_count = len(Presentation(str(path)).slides)
        except Exception:
            slide_count = 1
    bridge = OfficeCliBridge(path, binary=binary, timeout=timeout)
    args = [
        "view",
        str(path),
        "screenshot",
        "--page",
        f"1-{max(1, slide_count)}",
        "--grid",
        str(columns),
        "-o",
        str(Path(output_path).resolve()),
        "--screenshot-width",
        str(screenshot_width),
        "--screenshot-height",
        str(screenshot_height),
    ]
    response = bridge._run(args, command="view screenshot", timeout=timeout)  # noqa: SLF001
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    target = Path(output_path)
    if response.returncode == 0 and response.success and target.is_file():
        return RenderResult(
            passed=True,
            renderer="officecli",
            slide_pngs=[],
            contact_sheet_path=str(target),
            columns=columns,
            rows=math.ceil(slide_count / max(1, columns)),
            slide_count=slide_count,
            elapsed_ms=elapsed_ms,
        )
    error = response.error or response.stderr or response.stdout or "officecli screenshot failed"
    return RenderResult(
        passed=False,
        renderer="officecli",
        contact_sheet_path=None,
        columns=columns,
        slide_count=slide_count,
        elapsed_ms=elapsed_ms,
        error=str(error),
    )


def render_contact_sheet(
    pptx_path: str | Path,
    output_path: str | Path,
    *,
    slide_dir: str | Path | None = None,
    dpi: int = 200,
    columns: int = 4,
    thumb_width: int = 480,
    slide_indices: Sequence[int] | None = None,
    renderer: str = "officecli",
    fallback: bool = False,
    binary: str | Path | None = None,
) -> RenderResult:
    """Render a real ``officecli`` contact sheet; Pillow is explicit opt-in only."""
    started = time.perf_counter()
    path = Path(pptx_path).resolve()
    output = Path(output_path)
    fallback_reason: str | None = None
    if renderer in ("officecli", "auto"):
        try:
            from pptx import Presentation

            slide_count = len(Presentation(str(path)).slides)
        except Exception:
            slide_count = 1
        office_result = officecli_render_contact_sheet(
            path,
            output,
            slide_count=slide_count,
            columns=columns,
            binary=binary,
        )
        if office_result.passed:
            return office_result
        fallback_reason = office_result.error
        if not fallback:
            office_result.elapsed_ms = (time.perf_counter() - started) * 1000.0
            return office_result
    try:
        from pptx import Presentation

        presentation = Presentation(str(path))
        slide_count = len(presentation.slides)
        wanted = (
            sorted(int(i) for i in slide_indices)
            if slide_indices is not None
            else list(range(1, slide_count + 1))
        )
        render_dir = Path(slide_dir) if slide_dir else output.parent / "slides"
        render_dir.mkdir(parents=True, exist_ok=True)
        width_emu = int(presentation.slide_width)
        height_emu = int(presentation.slide_height)
        written: list[Path] = []
        for idx, slide in enumerate(presentation.slides, start=1):
            if idx not in wanted:
                continue
            image = _render_slide_to_image(slide, width_emu, height_emu, dpi)
            target = render_dir / f"slide-{idx:02d}.png"
            image.save(target, format="PNG", compress_level=1)
            written.append(target)
        if not written:
            return RenderResult(
                passed=False,
                renderer="pillow",
                contact_sheet_path=None,
                columns=columns,
                slide_count=slide_count,
                dpi=dpi,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                error="no slides selected for rendering",
                fallback_reason=fallback_reason,
            )
        sheet = build_contact_sheet(
            written,
            output,
            columns=columns,
            thumb_width=thumb_width,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return RenderResult(
            passed=True,
            renderer="pillow",
            slide_pngs=[str(p) for p in written],
            contact_sheet_path=str(sheet),
            columns=columns,
            rows=math.ceil(len(written) / max(1, columns)),
            slide_count=len(written),
            dpi=dpi,
            elapsed_ms=elapsed_ms,
            fallback_reason=fallback_reason,
        )
    except Exception as exc:
        return RenderResult(
            passed=False,
            renderer="pillow",
            contact_sheet_path=None,
            columns=columns,
            slide_count=0,
            dpi=dpi,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            error=f"{type(exc).__name__}: {exc}",
            fallback_reason=fallback_reason,
        )


render_deck_images = render_contact_sheet


# ---------------------------------------------------------------------------
# Merkle slide-level incremental cache
# ---------------------------------------------------------------------------


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return {"__bytes_base64__": base64.b64encode(value).decode("ascii")}
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _jsonable(value.to_dict())
    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict

        return _jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


def _from_jsonable(value: Any) -> Any:
    if isinstance(value, dict) and set(value.keys()) == {"__bytes_base64__"}:
        try:
            return base64.b64decode(value["__bytes_base64__"])
        except Exception:
            return value
    if isinstance(value, dict):
        return {k: _from_jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_jsonable(v) for v in value]
    return value


def slide_merkle_key(
    slide_spec: Any,
    exhibit_data: Any = None,
    style_profile_hash: str = "",
) -> str:
    """Hash ``(slide_spec, exhibit_data, style_profile_hash)`` canonically."""
    return merkle_sha256(
        {
            "slide_spec": _jsonable(slide_spec),
            "exhibit_data": _jsonable(exhibit_data),
            "style_profile_hash": str(style_profile_hash),
        }
    )


hash_slide_inputs = slide_merkle_key
merkle_slide_key = slide_merkle_key
slide_hash = slide_merkle_key


def merkle_root(slide_hashes: Sequence[str]) -> str:
    """Deterministic binary Merkle root over ordered slide digests."""
    level = [str(item) for item in slide_hashes]
    if not level:
        return merkle_sha256({"leaves": []})
    while len(level) > 1:
        next_level: list[str] = []
        for idx in range(0, len(level), 2):
            left = level[idx]
            right = level[idx + 1] if idx + 1 < len(level) else left
            next_level.append(merkle_sha256({"left": left, "right": right}))
        level = next_level
    return level[0]


class SlideMerkleCache:
    """Slide-level content-addressed cache for incremental recompilation."""

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._entries: dict[str, Any] = {}
        self.hits = 0
        self.misses = 0
        self.builds = 0
        if self.cache_dir is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    def key(
        self,
        slide_spec: Any,
        exhibit_data: Any = None,
        style_profile_hash: str = "",
    ) -> str:
        return slide_merkle_key(slide_spec, exhibit_data, style_profile_hash)

    def _entry_path(self, key: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / f"{key}.json"

    def get(self, key: str) -> Any:
        if key in self._entries:
            self.hits += 1
            return self._entries[key]
        path = self._entry_path(key)
        if path is not None and path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                value = _from_jsonable(payload.get("value"))
                self._entries[key] = value
                self.hits += 1
                return value
            except Exception:
                pass
        self.misses += 1
        return None

    def put(self, key: str, value: Any) -> None:
        self._entries[key] = value
        path = self._entry_path(key)
        if path is not None:
            try:
                path.write_text(
                    json.dumps({"key": key, "value": _jsonable(value)}, ensure_ascii=False),
                    encoding="utf-8",
                )
            except Exception:
                pass

    def invalidate(self, key: str) -> None:
        self._entries.pop(key, None)
        path = self._entry_path(key)
        if path is not None and path.is_file():
            try:
                path.unlink()
            except Exception:
                pass

    @staticmethod
    def _call_builder(
        builder: Callable[..., Any] | None,
        slide_spec: Any,
        exhibit_data: Any,
        style_profile_hash: str,
        slide_index: int,
    ) -> Any:
        if builder is None:
            return {"key": slide_merkle_key(slide_spec, exhibit_data, style_profile_hash)}
        try:
            return builder(slide_spec, exhibit_data, style_profile_hash)
        except TypeError:
            try:
                return builder(slide_spec, exhibit_data)
            except TypeError:
                try:
                    return builder(slide_spec)
                except TypeError:
                    return builder(slide_index=slide_index, slide_spec=slide_spec)

    def _data_for_slide(
        self, exhibit_data: Any, slide_spec: Any, slide_index: int
    ) -> Any:
        if isinstance(exhibit_data, Mapping):
            if isinstance(slide_spec, Mapping):
                for key in ("slide_id", "exhibit_id", "id"):
                    value = slide_spec.get(key)
                    if value in exhibit_data:
                        return exhibit_data[value]
            if slide_index in exhibit_data:
                return exhibit_data[slide_index]
            if str(slide_index) in exhibit_data:
                return exhibit_data[str(slide_index)]
            return None
        if isinstance(exhibit_data, (list, tuple)) and slide_index < len(exhibit_data):
            return exhibit_data[slide_index]
        return exhibit_data

    def build_deck(
        self,
        slide_specs: Sequence[Any],
        *,
        exhibit_data: Any = None,
        style_profile_hash: str = "",
        builder: Callable[..., Any] | None = None,
        slide_offset: int = 0,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        keys: list[str] = []
        artifacts: list[Any] = []
        reused: list[int] = []
        rebuilt: list[int] = []
        for idx, spec in enumerate(slide_specs):
            absolute_index = slide_offset + idx
            data = self._data_for_slide(exhibit_data, spec, absolute_index)
            if data is None:
                data = self._data_for_slide(exhibit_data, spec, idx)
            key = slide_merkle_key(spec, data, style_profile_hash)
            cached = self.get(key)
            if cached is not None:
                reused.append(absolute_index)
                artifact = cached
            else:
                artifact = self._call_builder(
                    builder, spec, data, style_profile_hash, absolute_index
                )
                self.put(key, artifact)
                self.builds += 1
                rebuilt.append(absolute_index)
            keys.append(key)
            artifacts.append(artifact)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return {
            "keys": keys,
            "slide_hashes": keys,
            "merkle_root": merkle_root(keys),
            "artifacts": artifacts,
            "reused_slide_indices": reused,
            "rebuilt_slide_indices": rebuilt,
            "slide_count": len(keys),
            "cache_hits": len(reused),
            "cache_misses": len(rebuilt),
            "elapsed_ms": round(elapsed_ms, 3),
        }

    def patch_deck(
        self,
        slide_specs: Sequence[Any],
        *,
        slide_index: int,
        new_spec: Any,
        exhibit_data: Any = None,
        style_profile_hash: str = "",
        builder: Callable[..., Any] | None = None,
    ) -> dict[str, Any]:
        """Replace one slide (0-based index) and rebuild only the changed slide."""
        started = time.perf_counter()
        updated = list(slide_specs)
        if slide_index < 0 or slide_index >= len(updated):
            raise IndexError(
                f"slide_index {slide_index} out of range for {len(updated)} slides"
            )
        updated[slide_index] = new_spec
        result = self.build_deck(
            updated,
            exhibit_data=exhibit_data,
            style_profile_hash=style_profile_hash,
            builder=builder,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        result["patched_slide_index"] = slide_index
        result["elapsed_ms"] = round(elapsed_ms, 3)
        result["patch_rebuilt_slide_indices"] = [
            idx for idx in result["rebuilt_slide_indices"] if idx == slide_index
        ]
        return result

    apply_patch = patch_deck
    patch = patch_deck
    build = build_deck

    def get_or_build(
        self,
        slide_spec: Any,
        exhibit_data: Any = None,
        *,
        style_profile_hash: str = "",
        builder: Callable[..., Any] | None = None,
        slide_index: int = 0,
    ) -> Any:
        """Return a cached slide artifact or build + store it on a miss."""
        key = slide_merkle_key(slide_spec, exhibit_data, style_profile_hash)
        cached = self.get(key)
        if cached is not None:
            return cached
        artifact = self._call_builder(
            builder, slide_spec, exhibit_data, style_profile_hash, slide_index
        )
        self.put(key, artifact)
        self.builds += 1
        return artifact

    def stats(self) -> dict[str, int]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "builds": self.builds,
            "entries": len(self._entries),
        }


IncrementalSlideCache = SlideMerkleCache
MerkleSlideCache = SlideMerkleCache


# ---------------------------------------------------------------------------
# Gate 3 entry point
# ---------------------------------------------------------------------------


def run_gate3(
    pptx_path: str | Path,
    ir_deck: Any = None,
    *,
    expected_texts: Any = None,
    renders_dir: str | Path | None = None,
    contact_sheet_path: str | Path | None = None,
    slide_count: int | None = None,
    columns: int = 4,
    dpi: int = 200,
    renderer: str = "officecli",
    allow_pillow_fallback: bool = False,
    dirty_slide_indices: Sequence[int] | None = None,
    include_renders: bool = True,
    include_checks: bool = True,
    keep_resident: bool = True,
    bridge: OfficeCliBridge | None = None,
    binary: str | Path | None = None,
) -> GateResult:
    """Run real local officecli validate/issues + text-loss + render contact sheet."""
    started = time.perf_counter()
    path = Path(pptx_path).expanduser().resolve()
    issues: list[GateIssue] = []
    metrics: dict[str, Any] = {
        "pptx_path": str(path),
        "officecli_binary": str(
            binary
            or (bridge.binary if bridge is not None else None)
            or os.environ.get("MBB_OFFICECLI_BIN")
            or DEFAULT_OFFICECLI_BIN
        ),
        "officecli_skip_update": OFFICECLI_SKIP_UPDATE_ENV["OFFICECLI_SKIP_UPDATE"],
        "renderer": renderer,
        "allow_pillow_fallback": bool(allow_pillow_fallback),
    }
    if not path.is_file():
        issues.append(
            GateIssue(
                "PPTX_NOT_FOUND",
                f"PPTX fixture not found: {path}",
            )
        )
        return GateResult(
            gate="gate3-officecli",
            passed=False,
            issues=issues,
            checked_slides=0,
            metrics={**metrics, "total_ms": round((time.perf_counter() - started) * 1000.0, 3)},
        )

    owns_bridge = bridge is None
    if bridge is None:
        bridge = OfficeCliBridge(path, binary=binary)
    elif bridge.pptx_path is None:
        bridge.pptx_path = path
    if slide_count is None:
        try:
            from pptx import Presentation

            slide_count = len(Presentation(str(path)).slides)
        except Exception:
            slide_count = 0
    metrics["slide_count"] = slide_count

    open_ms = 0.0
    validate_ms = 0.0
    issues_ms = 0.0
    text_loss_ms = 0.0
    render_ms = 0.0
    close_ms = 0.0
    warm_pipe = False

    try:
        if include_checks:
            if not bridge.opened:
                opened = bridge.open()
                open_ms = opened.elapsed_ms
                if not opened.success:
                    issues.append(
                        GateIssue(
                            "OFFICECLI_OPEN_FAILED",
                            f"officecli open failed: {opened.error or opened.stderr or opened.message}",
                            details=opened.to_dict(),
                        )
                    )
                else:
                    warm_pipe = True
            else:
                warm_pipe = True
            if bridge.opened:
                validated = bridge.run_validate()
                validate_ms = validated.elapsed_ms
                metrics["validate_message"] = validated.message or str(validated.data or "")
                if not validated.passed:
                    issues.append(
                        GateIssue(
                            "OPENXML_VALIDATE_FAILED",
                            f"officecli validate failed: {validated.error or validated.message or validated.data}",
                            details=validated.to_dict(),
                        )
                    )
                else:
                    metrics["validate_passed"] = True

                issue_resp = bridge.run_issues()
                issues_ms = issue_resp.elapsed_ms
                issue_data = issue_resp.data if isinstance(issue_resp.data, dict) else {}
                issue_list = issue_data.get("issues", []) if isinstance(issue_data, dict) else []
                metrics["issues_count"] = int(issue_data.get("count", len(issue_list)) or 0)
                if not issue_resp.passed:
                    if issue_list:
                        for idx, item in enumerate(issue_list):
                            issues.append(
                                GateIssue(
                                    "OPENXML_ISSUE",
                                    f"officecli view issues reported: {item}",
                                    details={"issue": item, "index": idx},
                                )
                            )
                    else:
                        issues.append(
                            GateIssue(
                                "OPENXML_ISSUES_FAILED",
                                f"officecli view issues failed: {issue_resp.error or issue_resp.stderr or issue_resp.message}",
                                details=issue_resp.to_dict(),
                            )
                        )
                else:
                    metrics["issues_passed"] = True

        # Text-loss oracle (always cheap; compare when caller supplies IR/expected).
        if ir_deck is not None or expected_texts is not None:
            text_started = time.perf_counter()
            report = text_loss_oracle(
                path,
                ir_deck=ir_deck,
                expected_texts=expected_texts,
            )
            text_loss_ms = (time.perf_counter() - text_started) * 1000.0
            report.elapsed_ms = text_loss_ms
            metrics["text_loss"] = report.to_dict()
            if not report.passed:
                for missing in report.missing:
                    issues.append(
                        GateIssue(
                            "TEXT_LOSS",
                            f"text-loss oracle: expected string missing on slide "
                            f"{missing.get('slide_index')}: {missing.get('string')!r}",
                            details=missing,
                        )
                    )
        else:
            metrics["text_loss"] = None

        # Slide PNG + 4-column contact sheet rendering.
        if include_renders:
            if renders_dir is None and contact_sheet_path is None:
                renders_dir = path.parent / "renders"
            if renders_dir is not None:
                renders_dir = Path(renders_dir)
            if contact_sheet_path is None:
                contact_sheet_path = (
                    (Path(renders_dir) if renders_dir is not None else path.parent / "renders")
                    / "contact-sheet.png"
                )
            render_result = render_contact_sheet(
                path,
                contact_sheet_path,
                slide_dir=renders_dir,
                dpi=dpi,
                columns=columns,
                slide_indices=dirty_slide_indices,
                renderer=renderer,
                fallback=allow_pillow_fallback if renderer == "officecli" else True,
            )
            render_ms = render_result.elapsed_ms
            metrics["render"] = render_result.to_dict()
            if not render_result.passed:
                issues.append(
                    GateIssue(
                        "RENDER_FAILED",
                        f"slide render/contact-sheet failed: {render_result.error}",
                        details=render_result.to_dict(),
                    )
                )
    finally:
        if owns_bridge and bridge.opened and not keep_resident:
            closed = bridge.close()
            close_ms = closed.elapsed_ms

    total_ms = (time.perf_counter() - started) * 1000.0
    metrics.update(
        {
            "open_ms": round(open_ms, 3),
            "validate_ms": round(validate_ms, 3),
            "issues_ms": round(issues_ms, 3),
            "text_loss_ms": round(text_loss_ms, 3),
            "render_ms": round(render_ms, 3),
            "close_ms": round(close_ms, 3),
            "total_ms": round(total_ms, 3),
            "warm_pipe": bool(warm_pipe),
            "resident_reused": bool(bridge.resident_reused) if bridge else False,
            "sla_1_8s_ok": total_ms < 1800.0,
        }
    )
    passed = not any(issue.severity == "error" for issue in issues)
    return GateResult(
        gate="gate3-officecli",
        passed=passed,
        issues=issues,
        checked_slides=slide_count or 0,
        metrics=metrics,
    )


run_officecli_gate = run_gate3
run_gate_3 = run_gate3
gate3 = run_gate3
officecli_gate = run_gate3
officecli_validate = validate_pptx
officecli_issues = view_issues
extract_pptx_text = extract_pptx_slide_texts


class OfficeCliGate:
    """Convenience facade around the Gate 3 entry point."""

    run = staticmethod(run_gate3)
    validate = staticmethod(validate_pptx)
    issues = staticmethod(view_issues)
    text_loss_oracle = staticmethod(text_loss_oracle)
    render_contact_sheet = staticmethod(render_contact_sheet)
