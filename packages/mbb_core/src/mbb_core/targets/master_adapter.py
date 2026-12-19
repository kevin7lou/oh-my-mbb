"""Use a copy of a client template to inherit its master and layouts."""

from __future__ import annotations

import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.oxml.ns import qn

from ..contracts import merkle_sha256

__all__ = ["MasterAdapter"]

_TEMPLATE_CT = b"presentationml.template.main+xml"
_PRESENTATION_CT = b"presentationml.presentation.main+xml"


def _readable_pptx_path(path: str | Path, *, scratch_dir: Path | None = None) -> Path:
    """Prepare a local PPTX copy for master inheritance or POTX inspection."""
    source = Path(path).expanduser().resolve()
    if source.suffix.lower() != ".potx" and scratch_dir is None:
        return source
    target_dir = scratch_dir or Path(tempfile.mkdtemp(prefix="mbb_potx_"))
    target = target_dir / "template.pptx"
    with zipfile.ZipFile(str(source), "r") as zin, zipfile.ZipFile(
        str(target), "w", zipfile.ZIP_DEFLATED
    ) as zout:
        for info in zin.infolist():
            if "embeddings/oleobject" in info.filename.lower():
                continue  # zero OLE execution / no binary deserialization
            if scratch_dir is not None and info.filename.lower().startswith("docprops/"):
                # The template thumbnail, author and slide titles can disclose sample content.
                continue
            data = zin.read(info.filename)
            if info.filename == "[Content_Types].xml":
                data = data.replace(_TEMPLATE_CT, _PRESENTATION_CT)
            zout.writestr(info, data)
    return target


def _ole_slide_indices(path: str | Path) -> set[int]:
    """Scan only slide XML for ``<p:oleObj>``; never touch OLE binaries."""
    source = Path(path).expanduser().resolve()
    result: set[int] = set()
    with zipfile.ZipFile(str(source)) as archive:
        for name in archive.namelist():
            match = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name)
            if not match:
                continue
            if b"<p:oleObj" in archive.read(name):
                result.add(int(match.group(1)) - 1)
    return result


def load_template_master(template_path: str | Path) -> Any:
    """Load a fresh presentation without sample slides. Never save over the input."""
    source = Path(template_path).expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix="mbb_master_") as scratch:
        prs = Presentation(str(_readable_pptx_path(source, scratch_dir=Path(scratch))))
    slide_ids = prs.slides._sldIdLst
    for slide_id in list(slide_ids):
        rel = slide_id.get(qn("r:id"))
        if rel:
            prs.part.drop_rel(rel)
        slide_ids.remove(slide_id)
    # OLE frames on layouts and masters would otherwise refer to excluded binaries.
    for master in prs.slide_masters:
        for page in (master, *master.slide_layouts):
            for frame in list(page._element.iter(qn("p:graphicFrame"))):
                if frame.find(".//" + qn("p:oleObj")) is not None:
                    frame.getparent().remove(frame)
    return prs


class MasterAdapter:
    """Inherit a client ``.pptx``/``.potx`` slide master for emitted slides."""

    def __init__(self, template_path: str | Path) -> None:
        self.template_path = Path(template_path).expanduser().resolve()
        if not self.template_path.is_file():
            raise FileNotFoundError(f"Client master template not found: {self.template_path}")
        self._prs = load_template_master(self.template_path)
        self.ole_slide_indices = _ole_slide_indices(self.template_path)

    @property
    def is_custom_template(self) -> bool:
        return True

    @property
    def safe_drawable_frame(self) -> dict[str, float]:
        """Scan master/layout non-placeholder shapes for a drawable bounding box."""
        slide_w = int(self._prs.slide_width) / 12700.0
        slide_h = int(self._prs.slide_height) / 12700.0
        left, top, right, bottom = 0.0, 0.0, slide_w, slide_h
        for layout in self._prs.slide_layouts:
            elements = list(layout._element.iter())
            if getattr(layout, "slide_master", None) is not None:
                elements.extend(layout.slide_master._element.iter())
        for element in elements:
            if element.tag not in (qn("p:sp"), qn("p:pic")):
                continue
            if element.find(".//" + qn("p:ph")) is not None:
                continue
            xfrm = element.find(".//" + qn("a:xfrm"))
            if xfrm is None:
                continue
            off = xfrm.find(qn("a:off"))
            ext = xfrm.find(qn("a:ext"))
            if off is None or ext is None:
                continue
            x = int(off.get("x", 0)) / 12700.0
            y = int(off.get("y", 0)) / 12700.0
            w = int(ext.get("cx", 0)) / 12700.0
            h = int(ext.get("cy", 0)) / 12700.0
            if w <= 0 or h <= 0:
                continue
            if x < slide_w * 0.35 and w < slide_w * 0.4:
                left = max(left, x + w)
            elif x + w > slide_w * 0.65 and w < slide_w * 0.4:
                right = min(right, x)
            if y < slide_h * 0.3 and h < slide_h * 0.3:
                top = max(top, y + h)
            elif y + h > slide_h * 0.7 and h < slide_h * 0.3:
                bottom = min(bottom, y)
        return {
            "x": left,
            "y": top,
            "w": max(10.0, right - left),
            "h": max(10.0, bottom - top),
        }

    @classmethod
    def from_template(cls, template_path: str | Path) -> "MasterAdapter":
        return cls(template_path)

    @property
    def layouts(self) -> list[str]:
        return [layout.name for layout in self._prs.slide_layouts]

    def fingerprint(self) -> str:
        """Merkle digest of the master/layout/layout-master XML set."""
        with zipfile.ZipFile(str(self.template_path)) as archive:
            payload = {
                name: merkle_sha256(archive.read(name).decode("utf-8", "replace"))
                for name in sorted(archive.namelist())
                if name.startswith("ppt/slideMasters/")
                or name.startswith("ppt/slideLayouts/")
                and name.endswith(".xml")
            }
        return merkle_sha256(payload)

    def new_slide(self, prs: Presentation | None = None) -> Any:
        """Add a blank slide that inherits the client's master/theme."""
        target = prs if prs is not None else self._prs
        layout = None
        for candidate in target.slide_layouts:
            if "blank" in candidate.name.lower():
                layout = candidate
                break
        if layout is None:
            layouts = target.slide_layouts
            if not layouts:
                raise RuntimeError("Template exposes no slide layouts")
            layout = layouts[len(layouts) - 1]
        slide = target.slides.add_slide(layout)
        for placeholder in list(slide.placeholders):
            placeholder._element.getparent().remove(placeholder._element)
        return slide

    def compile(
        self,
        deck: Any,
        output_path: str | Path,
        *,
        sanitize: bool = True,
    ) -> Path:
        """Emit *deck* onto the inherited client master."""
        from .pptx_target import PptxEmitter
        return PptxEmitter(deck).emit(
            output_path, template_path=self.template_path, sanitize=sanitize
        )
