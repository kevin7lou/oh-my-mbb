"""Clean-room reference distiller for ``.pptx`` / ``.pdf`` / ``.png`` inputs.

Extracts only uncopyrightable structural metadata:

* dominant palette tokens (hex + share, never pixels or images)
* spatial ratios (margins, occupancy, aspect, mark counts — never raw XML)
* a schema-valid ``chart-archetype-spec`` skeleton proposal YAML

Zero raw XML, image binaries, or source prose is copied into the outputs.
"""

from __future__ import annotations

import colorsys
import hashlib
import json
import math
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml

from ..contracts import validation_errors

__all__ = [
    "DistillationResult",
    "distill_reference",
    "distill_pptx",
    "distill_pdf",
    "distill_image",
    "main",
]

SUPPORTED_SUFFIXES = {".pptx", ".potx", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
RIGHTS_STATUS = "clean-room-derived-metadata"


@dataclass
class DistillationResult:
    source_path: str
    source_sha256: str
    file_type: str
    output_dir: str
    skeleton_id: str
    recommended_archetype: str
    recommended_solver: str
    palette_tokens: list[dict[str, Any]]
    spatial_metrics: dict[str, Any]
    files: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    page: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "oh-my-mbb.distill-result.v1",
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "file_type": self.file_type,
            "output_dir": self.output_dir,
            "skeleton_id": self.skeleton_id,
            "recommended_archetype": self.recommended_archetype,
            "recommended_solver": self.recommended_solver,
            "palette_tokens": self.palette_tokens,
            "spatial_metrics": self.spatial_metrics,
            "files": self.files,
            "warnings": self.warnings,
            "page": self.page,
            "rights_status": RIGHTS_STATUS,
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    slug = re.sub(r"-+", "-", slug)
    if not slug:
        slug = "reference"
    if not re.match(r"^[a-z0-9]", slug):
        slug = "ref-" + slug
    return slug[:64]


def _hex_rgb(value: str) -> tuple[float, float, float] | None:
    match = re.fullmatch(r"#?([0-9A-Fa-f]{6})", str(value).strip())
    if not match:
        return None
    raw = match.group(1)
    return tuple(int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def _normalize_hex(value: str) -> str:
    raw = value.lstrip("#").upper()
    return "#" + raw


def _classify_palette(colors: list[tuple[str, int]]) -> tuple[list[dict[str, Any]], dict[str, str | None]]:
    total = sum(count for _, count in colors) or 1
    tokens: list[dict[str, Any]] = []
    darkest: tuple[float, str] | None = None
    lightest: tuple[float, str] | None = None
    most_chromatic: tuple[float, str] | None = None
    for hex_color, count in colors:
        rgb = _hex_rgb(hex_color)
        if rgb is None:
            continue
        h, s, v = colorsys.rgb_to_hsv(*rgb)
        if lightest is None or v > lightest[0]:
            lightest = (v, hex_color)
        if darkest is None or v < darkest[0]:
            darkest = (v, hex_color)
        chroma = s * v
        if most_chromatic is None or chroma > most_chromatic[0]:
            most_chromatic = (chroma, hex_color)
        if v >= 0.86 and s <= 0.18:
            role = "canvas_or_surface"
        elif s >= 0.45 and v >= 0.3:
            role = "focal_or_semantic_accent"
        elif v <= 0.28:
            role = "primary_ink"
        elif s <= 0.25:
            role = "muted_context_or_rule"
        else:
            role = "data_series_or_secondary"
        tokens.append(
            {
                "hex": hex_color,
                "count": int(count),
                "share": round(count / total, 4),
                "role_guess": role,
            }
        )
    role_summary = {
        "background_hex": lightest[1] if lightest else None,
        "primary_ink_hex": darkest[1] if darkest else None,
        "focal_accent_hex": most_chromatic[1] if most_chromatic else None,
    }
    return tokens, role_summary


def _infer_skeleton(
    *,
    shape_count: int,
    chart_count: int,
    table_count: int,
    picture_count: int,
    ole_count: int,
    palette_count: int,
) -> dict[str, Any]:
    if table_count > 0:
        archetype = "B4 bar-table-combo"
        solver = "bar-table"
        topology = "comparison-scorecard"
        fields = ["entity", "primary_metric", "companion_metrics"]
        annotations = ["lineY", "span_bracket", "point_callout"]
        caveat = "Detected table/picture structure; verify editable mark count before binding."
    elif chart_count > 0:
        archetype = (
            "A5 stacked-alluvial-flow"
            if palette_count >= 4
            else "B4 bar-table-combo"
        )
        solver = "stacked-alluvial" if palette_count >= 4 else "bar-table"
        topology = "stage-chain-chevron" if palette_count >= 4 else "comparison-scorecard"
        fields = (
            ["period", "component", "share", "absolute_total_optional"]
            if palette_count >= 4
            else ["entity", "primary_metric", "companion_metrics"]
        )
        annotations = (
            ["connector_bridge", "lineX"]
            if palette_count >= 4
            else ["lineY", "point_callout"]
        )
        caveat = "Chart-bearing reference; infer exact series semantics from a clean-room synthetic case."
    elif shape_count >= 12 and palette_count <= 2:
        archetype = "F8 structured-bento-canvas"
        solver = "structured-bento-canvas"
        topology = "structured-bento-canvas"
        fields = ["zone_title", "metric_label", "metric_value", "commentary"]
        annotations = ["point_callout", "span_bracket"]
        caveat = "Achromatic structured layout; prefer Framework topology over a quantitative solver."
    elif shape_count >= 8:
        archetype = "F2 matrix-grid"
        solver = "matrix-grid"
        topology = "matrix-grid"
        fields = ["row", "column", "cell_label", "cell_value"]
        annotations = ["span_bracket", "point_callout"]
        caveat = "Dense shape composition; confirm grid cardinality from clean-room synthetic data."
    else:
        archetype = "A1 rank-bump-cards"
        solver = "rank-bump-cards"
        topology = "stage-chain-chevron"
        fields = ["period", "entity", "rank_or_value"]
        annotations = ["span_bracket", "point_callout"]
        caveat = "Sparse reference; treat archetype suggestion as low confidence."
    return {
        "recommended_archetype": archetype,
        "recommended_solver": solver,
        "suggested_topology": topology,
        "required_data_fields": fields,
        "suggested_annotations": annotations,
        "caveats": [caveat],
        "ole_detected": ole_count > 0,
    }


def _content_bbox_ratios(
    bbox: tuple[float, float, float, float] | None,
    width: float,
    height: float,
) -> dict[str, float]:
    if not bbox or width <= 0 or height <= 0:
        return {
            "margin_left": 0.0,
            "margin_top": 0.0,
            "margin_right": 0.0,
            "margin_bottom": 0.0,
            "content_occupancy": 0.0,
        }
    x0, y0, x1, y1 = bbox
    left = max(0.0, min(1.0, x0 / width))
    top = max(0.0, min(1.0, y0 / height))
    right = max(0.0, min(1.0, (width - x1) / width))
    bottom = max(0.0, min(1.0, (height - y1) / height))
    occupancy = max(0.0, min(1.0, ((x1 - x0) * (y1 - y0)) / (width * height)))
    return {
        "margin_left": round(left, 4),
        "margin_top": round(top, 4),
        "margin_right": round(right, 4),
        "margin_bottom": round(bottom, 4),
        "content_occupancy": round(occupancy, 4),
    }


# ---------------------------------------------------------------------------
# PPTX / POTX
# ---------------------------------------------------------------------------


def distill_pptx(
    path: Path,
    *,
    page: int | None = None,
    max_colors: int = 8,
) -> dict[str, Any]:
    with zipfile.ZipFile(path, "r") as archive:
        names = archive.namelist()
        slide_parts = sorted(
            (n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.search(r"slide(\d+)\.xml$", n).group(1)),
        )
        slide_width = 960.0
        slide_height = 540.0
        if "ppt/presentation.xml" in names:
            pres = archive.read("ppt/presentation.xml").decode("utf-8", errors="ignore")
            match = re.search(
                r'<p:sldSz\b[^>]*\bcx="(\d+)"[^>]*\bcy="(\d+)"', pres
            ) or re.search(
                r'<p:sldSz\b[^>]*\bcy="(\d+)"[^>]*\bcx="(\d+)"', pres
            )
            if match:
                cx = float(match.group(1))
                cy = float(match.group(2))
                if cx > 0 and cy > 0:
                    slide_width = cx / 12700.0
                    slide_height = cy / 12700.0
        if page is not None:
            if page < 1 or page > len(slide_parts):
                raise ValueError(
                    f"page {page} out of range for deck with {len(slide_parts)} slides"
                )
            selected_parts = [slide_parts[page - 1]]
        else:
            selected_parts = slide_parts
        color_counts: Counter[str] = Counter()
        shape_count = 0
        chart_count = 0
        table_count = 0
        picture_count = 0
        text_shape_count = 0
        ole_count = 0
        bbox: list[float] | None = None
        for part in selected_parts:
            xml = archive.read(part).decode("utf-8", errors="ignore")
            shape_count += len(re.findall(r"<p:sp\b", xml))
            chart_count += len(re.findall(r"<c:chart\b", xml))
            table_count += len(re.findall(r"<p:tbl\b", xml))
            picture_count += len(re.findall(r"<p:pic\b", xml))
            ole_count += len(re.findall(r"<p:oleObj\b", xml))
            text_shape_count += len(re.findall(r"<a:t>", xml))
            for hex_value in re.findall(r'srgbClr\s+val="([0-9A-Fa-f]{6})"', xml):
                color_counts["#" + hex_value.upper()] += 1
            for off_match in re.finditer(
                r'<a:off\b[^>]*\bx="(-?\d+)"[^>]*\by="(-?\d+)"[^>]*/>'
                r'(?:\s*<[^>]+>)*\s*<a:ext\b[^>]*\bcx="(\d+)"[^>]*\bcy="(\d+)"',
                xml,
            ):
                x = float(off_match.group(1)) / 12700.0
                y = float(off_match.group(2)) / 12700.0
                w = float(off_match.group(3)) / 12700.0
                h = float(off_match.group(4)) / 12700.0
                if w <= 0 or h <= 0:
                    continue
                if bbox is None:
                    bbox = [x, y, x + w, y + h]
                else:
                    bbox[0] = min(bbox[0], x)
                    bbox[1] = min(bbox[1], y)
                    bbox[2] = max(bbox[2], x + w)
                    bbox[3] = max(bbox[3], y + h)
        # Theme colors are metadata-level palette context, never copied XML.
        if "ppt/theme/theme1.xml" in names:
            theme_xml = archive.read("ppt/theme/theme1.xml").decode(
                "utf-8", errors="ignore"
            )
            for hex_value in re.findall(r'srgbClr\s+val="([0-9A-Fa-f]{6})"', theme_xml):
                color_counts["#" + hex_value.upper()] += 1
        embedded_ole_files = [
            name
            for name in names
            if "oleobject" in name.lower() and name.lower().endswith(".bin")
        ]
    top_colors = sorted(color_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:max_colors]
    palette_tokens, role_summary = _classify_palette(top_colors)
    width = max(1.0, slide_width)
    height = max(1.0, slide_height)
    ratios = _content_bbox_ratios(
        tuple(bbox) if bbox else None, width, height
    )
    spatial = {
        "aspect_ratio": round(width / height, 4),
        "width_pt": round(width, 2),
        "height_pt": round(height, 2),
        "page_count": len(slide_parts),
        "selected_pages": [page] if page else list(range(1, len(slide_parts) + 1)),
        "shape_count": shape_count,
        "chart_count": chart_count,
        "table_count": table_count,
        "picture_count": picture_count,
        "text_run_count": text_shape_count,
        "ole_count": ole_count,
        "ole_binary_files_listed": len(embedded_ole_files),
        "ole_binary_read": False,
        **ratios,
    }
    skeleton = _infer_skeleton(
        shape_count=shape_count,
        chart_count=chart_count,
        table_count=table_count,
        picture_count=picture_count,
        ole_count=ole_count,
        palette_count=len(palette_tokens),
    )
    return {
        "file_type": "pptx",
        "page_count": len(slide_parts),
        "selected_page": page,
        "palette_tokens": palette_tokens,
        "role_summary": role_summary,
        "spatial_metrics": spatial,
        "skeleton": skeleton,
        "warnings": (
            ["OLE objects detected; reuse only clean-room math/geometry, never OLE payloads."]
            if ole_count > 0
            else []
        ),
    }


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def distill_pdf(path: Path, *, page: int | None = None, max_colors: int = 8) -> dict[str, Any]:
    warnings: list[str] = []
    try:
        from pypdf import PdfReader
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("pypdf is required to distil PDF references") from exc
    reader = PdfReader(str(path))
    page_count = len(reader.pages)
    if page is not None and (page < 1 or page > page_count):
        raise ValueError(f"page {page} out of range for PDF with {page_count} pages")
    selected_indices = [page - 1] if page else list(range(page_count))
    widths: list[float] = []
    heights: list[float] = []
    color_counts: Counter[str] = Counter()
    text_char_count = 0
    image_count = 0
    for idx in selected_indices:
        pdf_page = reader.pages[idx]
        box = pdf_page.mediabox
        widths.append(float(box.width))
        heights.append(float(box.height))
        try:
            text_char_count += len(pdf_page.extract_text() or "")
        except Exception:
            pass
        try:
            for image_file in pdf_page.images:
                image_count += 1
                try:
                    pil_image = image_file.image.convert("RGB")
                    pil_image.thumbnail((240, 240))
                    quant = pil_image.quantize(colors=max_colors)
                    palette = quant.getpalette() or []
                    for count, color_index in (quant.getcolors(maxcolors=max_colors * 4) or [])[:max_colors]:
                        base = color_index * 3
                        if base + 2 < len(palette):
                            r, g, b = palette[base : base + 3]
                            color_counts[f"#{r:02X}{g:02X}{b:02X}"] += int(count)
                except Exception:
                    continue
        except Exception:
            continue
    width = max(widths) if widths else 960.0
    height = max(heights) if heights else 540.0
    top_colors = sorted(color_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:max_colors]
    palette_tokens, role_summary = _classify_palette(top_colors)
    if not palette_tokens:
        warnings.append("No embedded raster palette extracted; palette tokens left empty.")
    spatial = {
        "aspect_ratio": round(width / max(1.0, height), 4),
        "width_pt": round(width, 2),
        "height_pt": round(height, 2),
        "page_count": page_count,
        "selected_pages": [page] if page else list(range(1, page_count + 1)),
        "image_count": image_count,
        "text_char_count": text_char_count,
        "content_occupancy": 0.0,
        "inferred_scales": True,
    }
    skeleton = _infer_skeleton(
        shape_count=max(1, image_count * 4),
        chart_count=1 if image_count else 0,
        table_count=0,
        picture_count=image_count,
        ole_count=0,
        palette_count=len(palette_tokens),
    )
    skeleton["caveats"].append(
        "PDF structure inferred from page geometry/embedded images; scales and labels are inferred, not exact."
    )
    return {
        "file_type": "pdf",
        "page_count": page_count,
        "selected_page": page,
        "palette_tokens": palette_tokens,
        "role_summary": role_summary,
        "spatial_metrics": spatial,
        "skeleton": skeleton,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Raster PNG / JPEG / WebP
# ---------------------------------------------------------------------------


def distill_image(
    path: Path, *, page: int | None = None, max_colors: int = 8
) -> dict[str, Any]:
    from PIL import Image, ImageChops

    if page is not None and page != 1:
        raise ValueError("Raster image references contain a single page")
    with Image.open(path) as raw_image:
        rgb = raw_image.convert("RGB")
        width, height = rgb.size
        quant = rgb.quantize(colors=max_colors)
        palette = quant.getpalette() or []
        color_counts: Counter[str] = Counter()
        for count, color_index in (quant.getcolors(maxcolors=max_colors * 4) or [])[:max_colors]:
            base = color_index * 3
            if base + 2 < len(palette):
                r, g, b = palette[base : base + 3]
                color_counts[f"#{r:02X}{g:02X}{b:02X}"] += int(count)
        top_colors = sorted(color_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:max_colors]
        palette_tokens, role_summary = _classify_palette(top_colors)
        # Content bounding box (mask non-background pixels on a downscaled copy).
        bbox: tuple[float, float, float, float] | None = None
        if top_colors:
            bg_rgb = _hex_rgb(top_colors[0][0])
            if bg_rgb is not None:
                bg_int = tuple(int(round(v * 255)) for v in bg_rgb)
                background = Image.new("RGB", rgb.size, bg_int)
                diff = ImageChops.difference(rgb, background).convert("L")
                mask = diff.point(lambda p: 255 if p > 24 else 0)
                raw_box = mask.getbbox()
                if raw_box:
                    bbox = tuple(float(v) for v in raw_box)
    ratios = _content_bbox_ratios(bbox, float(width), float(height))
    spatial = {
        "aspect_ratio": round(width / max(1, height), 4),
        "width_pt": float(width),
        "height_pt": float(height),
        "pixel_width": width,
        "pixel_height": height,
        "page_count": 1,
        "selected_pages": [1],
        "inferred_scales": True,
        **ratios,
    }
    skeleton = _infer_skeleton(
        shape_count=0,
        chart_count=1,
        table_count=0,
        picture_count=1,
        ole_count=0,
        palette_count=len(palette_tokens),
    )
    skeleton["caveats"].append(
        "Raster reference: inferred scales, labels and mark counts require clean-room synthetic redraw."
    )
    return {
        "file_type": "image",
        "page_count": 1,
        "selected_page": 1 if page else None,
        "palette_tokens": palette_tokens,
        "role_summary": role_summary,
        "spatial_metrics": spatial,
        "skeleton": skeleton,
        "warnings": ["Raster input: geometry and text are inferred, not extracted."],
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def distill_reference(
    input_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    page: int | None = None,
    title: str | None = None,
    slug: str | None = None,
) -> DistillationResult:
    path = Path(input_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Reference input not found: {path}")
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(
            f"Unsupported reference type {suffix!r}; expected one of {sorted(SUPPORTED_SUFFIXES)}"
        )
    if suffix in (".pptx", ".potx"):
        analysis = distill_pptx(path, page=page)
    elif suffix == ".pdf":
        analysis = distill_pdf(path, page=page)
    else:
        analysis = distill_image(path, page=page)

    digest = _sha256(path)
    out_dir = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else path.parent / f"{path.stem}-distilled"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    skeleton_id = "distilled-" + _slugify(slug or path.stem)
    source_title = title or path.stem
    spatial = analysis["spatial_metrics"]
    palette_tokens = analysis["palette_tokens"]
    role_summary = analysis["role_summary"]
    skeleton_info = analysis["skeleton"]

    palette_doc = {
        "schema_version": "oh-my-mbb.distilled-palette.v1",
        "source_file": path.name,
        "source_sha256": digest,
        "rights_status": RIGHTS_STATUS,
        "tokens": palette_tokens,
        "role_summary": role_summary,
        "spatial_metrics": spatial,
    }
    palette_path = out_dir / "palette-tokens.yaml"
    palette_path.write_text(
        yaml.safe_dump(
            palette_doc,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        ),
        encoding="utf-8",
    )

    skeleton_doc = {
        "schema_version": "oh-my-mbb.extension.v1",
        "extension_kind": "chart-archetype-spec",
        "id": skeleton_id,
        "title": f"Clean-room skeleton proposal: {source_title}",
        "version": "0.1.0",
        "tags": ["distilled", "clean-room", analysis["file_type"]],
        "archetype_spec": {
            "source_file": path.name,
            "source_sha256": digest,
            "file_type": analysis["file_type"],
            "page": page,
            "rights_status": RIGHTS_STATUS,
            "recommended_archetype": skeleton_info["recommended_archetype"],
            "recommended_solver": skeleton_info["recommended_solver"],
            "suggested_topology": skeleton_info["suggested_topology"],
            "required_data_fields": skeleton_info["required_data_fields"],
            "suggested_annotations": skeleton_info["suggested_annotations"],
            "spatial_metrics": spatial,
            "palette_tokens": palette_tokens,
            "role_summary": role_summary,
            "encoding_recipe": {
                "aspect_ratio": spatial.get("aspect_ratio"),
                "content_occupancy": spatial.get("content_occupancy"),
                "margin_left": spatial.get("margin_left"),
                "margin_top": spatial.get("margin_top"),
                "margin_right": spatial.get("margin_right"),
                "margin_bottom": spatial.get("margin_bottom"),
                "corner_radius_pt": 3.0,
                "min_stroke_pt": 0.5,
            },
            "capacity": {
                "max_series": max(2, min(8, len(palette_tokens) or 2)),
                "max_categories": 8,
            },
            "caveats": skeleton_info["caveats"],
            "clean_room_note": (
                "Palette tokens, spatial ratios and topology advice only; "
                "zero raw XML, pixels, or source prose copied."
            ),
        },
    }
    errors = validation_errors(skeleton_doc, "extension-manifest")
    if errors:
        raise AssertionError(
            "skeleton-proposal.yaml failed extension-manifest validation: "
            + "; ".join(err.message for err in errors[:5])
        )
    skeleton_path = out_dir / "skeleton-proposal.yaml"
    skeleton_path.write_text(
        yaml.safe_dump(
            skeleton_doc,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        ),
        encoding="utf-8",
    )

    report_path = out_dir / "distill-report.json"
    result = DistillationResult(
        source_path=str(path),
        source_sha256=digest,
        file_type=analysis["file_type"],
        output_dir=str(out_dir),
        skeleton_id=skeleton_id,
        recommended_archetype=skeleton_info["recommended_archetype"],
        recommended_solver=skeleton_info["recommended_solver"],
        palette_tokens=palette_tokens,
        spatial_metrics=spatial,
        files={
            "palette_tokens": str(palette_path),
            "skeleton_proposal": str(skeleton_path),
            "report": str(report_path),
        },
        warnings=list(analysis.get("warnings") or []),
        page=page,
    )
    report_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - CLI helper
    import argparse

    parser = argparse.ArgumentParser(description="Clean-room reference distiller")
    parser.add_argument("input")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--page", type=int, default=None)
    parser.add_argument("--title", default=None)
    parser.add_argument("--slug", default=None)
    args = parser.parse_args(argv)
    result = distill_reference(
        args.input,
        output_dir=args.output_dir,
        page=args.page,
        title=args.title,
        slug=args.slug,
    )
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
