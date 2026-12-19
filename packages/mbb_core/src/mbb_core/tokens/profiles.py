"""Four structural Style Profiles plus hot-pluggable YAML theme loading."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping

import yaml

from ..contracts import merkle_sha256, validate
from .oklch import OklchBrandEngine, normalize_hex

__all__ = [
    "FontStack",
    "StyleProfile",
    "STYLE_PROFILES",
    "DEFAULT_PROFILE_ID",
    "TYPE_SCALE",
    "get_profile",
    "list_profiles",
    "profile_fingerprint",
    "load_theme",
    "load_theme_from_dict",
]

DEFAULT_PROFILE_ID = "mbb-economist-hybrid"

# C0 / T1..T9 point-size bands from the Visual Design Constitution.
TYPE_SCALE: dict[str, tuple[float, float]] = {
    "C0": (30.0, 36.0),
    "T1": (19.0, 22.0),
    "T2": (11.5, 13.0),
    "T3": (10.5, 11.0),
    "T4": (9.5, 10.5),
    "T5": (8.5, 10.0),
    "T6": (8.0, 9.0),
    "T7": (22.0, 34.0),
    "T8": (8.0, 8.5),
    "T9": (7.0, 7.5),
}


@dataclass(frozen=True)
class FontStack:
    """Ordered host-fallback stacks, latin first / east-asian second."""

    headline_latin: tuple[str, ...]
    headline_ea: tuple[str, ...]
    body_latin: tuple[str, ...]
    body_ea: tuple[str, ...]

    @property
    def headline_latin_primary(self) -> str:
        return self.headline_latin[0]

    @property
    def headline_ea_primary(self) -> str:
        return self.headline_ea[0]

    @property
    def body_latin_primary(self) -> str:
        return self.body_latin[0]

    @property
    def body_ea_primary(self) -> str:
        return self.body_ea[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "headline_latin": list(self.headline_latin),
            "headline_ea": list(self.headline_ea),
            "body_latin": list(self.body_latin),
            "body_ea": list(self.body_ea),
        }


# Stack constants shared by the profiles (Constitution §4.1).
_SERIF = FontStack(
    headline_latin=("Georgia", "Charter", "Times New Roman", "Times"),
    headline_ea=(
        "PingFang SC Semibold",
        "Source Han Serif SC Bold",
        "Songti SC Bold",
        "Microsoft YaHei Bold",
    ),
    body_latin=("Arial", "Helvetica Neue", "Helvetica"),
    body_ea=("PingFang SC Regular", "Source Han Sans SC", "Microsoft YaHei"),
)
_SANS = FontStack(
    headline_latin=("Helvetica Neue Bold", "Arial Bold", "Arial"),
    headline_ea=(
        "PingFang SC Semibold",
        "Source Han Sans SC Bold",
        "STHeiti Medium",
        "Microsoft YaHei Bold",
    ),
    body_latin=("Arial", "Helvetica Neue", "Helvetica"),
    body_ea=("PingFang SC Regular", "Source Han Sans SC", "Microsoft YaHei"),
)
_MONO = FontStack(
    headline_latin=("Helvetica Neue Bold", "Arial Bold", "Arial"),
    headline_ea=(
        "PingFang SC Semibold",
        "Source Han Sans SC Bold",
        "STHeiti Medium",
        "Microsoft YaHei Bold",
    ),
    body_latin=("Arial", "Helvetica Neue", "Helvetica"),
    body_ea=("PingFang SC Regular", "Source Han Sans SC", "Microsoft YaHei"),
)


@dataclass(frozen=True)
class StyleProfile:
    id: str
    name: str
    aspect_ratios: tuple[str, ...]
    canvas_ground_hex: str
    recessed_surface_hex: str
    primary_ink_hex: str
    muted_fill_hex: str
    focal_accent_hex: str
    sequential_ramp: tuple[str, ...]
    header_architecture: str
    axis_grammar: str
    fonts: FontStack
    leading_latin: float = 1.28
    leading_cjk: float = 1.42
    action_title_leading_latin: float = 1.12
    action_title_leading_cjk: float = 1.22
    brand_seed_hex: str | None = None
    surface_contour_hex: str | None = None

    @property
    def default_aspect_ratio(self) -> str:
        return self.aspect_ratios[0]

    def brand_engine(self) -> OklchBrandEngine:
        return OklchBrandEngine(self.brand_seed_hex or self.focal_accent_hex)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "aspect_ratios": list(self.aspect_ratios),
            "canvas_ground_hex": self.canvas_ground_hex,
            "recessed_surface_hex": self.recessed_surface_hex,
            "primary_ink_hex": self.primary_ink_hex,
            "muted_fill_hex": self.muted_fill_hex,
            "focal_accent_hex": self.focal_accent_hex,
            "sequential_ramp": list(self.sequential_ramp),
            "header_architecture": self.header_architecture,
            "axis_grammar": self.axis_grammar,
            "fonts": self.fonts.to_dict(),
            "leading_latin": self.leading_latin,
            "leading_cjk": self.leading_cjk,
            "action_title_leading_latin": self.action_title_leading_latin,
            "action_title_leading_cjk": self.action_title_leading_cjk,
            "brand_seed_hex": self.brand_seed_hex,
            "surface_contour_hex": self.surface_contour_hex,
            "type_scale": {k: list(v) for k, v in TYPE_SCALE.items()},
        }


STYLE_PROFILES: dict[str, StyleProfile] = {
    "mbb-economist-hybrid": StyleProfile(
        id="mbb-economist-hybrid",
        name="MBB Economist Hybrid (default signature)",
        aspect_ratios=("16:9",),
        canvas_ground_hex="#FFFFFF",
        recessed_surface_hex="#F3F1EC",
        primary_ink_hex="#051C2C",
        muted_fill_hex="#B8C0C8",
        focal_accent_hex="#0077C8",
        sequential_ramp=("#E3EFF8", "#B3D4EC", "#6BAED6", "#2171B5", "#051C2C"),
        header_architecture=(
            "10pt section tracker -> 2-line Action Title (19-21pt) -> "
            "Metric/unit/period (10.5pt)"
        ),
        axis_grammar="no_vertical_y_spine; 0.4pt #E2E5E9 horizontal reference lines",
        fonts=_SERIF,
    ),
    "mbb-classic": StyleProfile(
        id="mbb-classic",
        name="MBB Classic (boardroom executive)",
        aspect_ratios=("16:9",),
        canvas_ground_hex="#FFFFFF",
        recessed_surface_hex="#F4F6F9",
        primary_ink_hex="#051C2C",
        muted_fill_hex="#C5CCD4",
        focal_accent_hex="#0052D9",
        sequential_ramp=("#E6EEFC", "#B8CFFA", "#75A3F5", "#2B6CB0", "#051C2C"),
        header_architecture=(
            "10pt breadcrumb tracker -> 2-line Serif Action Title (21-24pt) -> "
            "0.5pt divider + Unit Line"
        ),
        axis_grammar="zero gridlines; 0.75pt #374151 zero-baseline spine; direct labels",
        fonts=_SERIF,
    ),
    "economist-editorial": StyleProfile(
        id="economist-editorial",
        name="Economist Editorial (data journalism)",
        aspect_ratios=("16:9", "4:3", "1:1"),
        canvas_ground_hex="#F5F4F0",
        recessed_surface_hex="#EAE7DF",
        primary_ink_hex="#121212",
        muted_fill_hex="#758D99",
        focal_accent_hex="#E3120B",
        sequential_ramp=("#D8E8F0", "#AFD0DF", "#5D9EC0", "#006BA2", "#0D2C49"),
        header_architecture=(
            "#E3120B 0.55inx0.09in top-left tag + 1.5pt full-width top rule -> "
            "punchy headline -> standfirst unit subtitle"
        ),
        axis_grammar=(
            "zero outer box; 0.5pt #D9D6CE horizontal lines; numerals above gridlines"
        ),
        fonts=_SANS,
        brand_seed_hex="#E3120B",
    ),
    "monochrome-minimal": StyleProfile(
        id="monochrome-minimal",
        name="Monochrome Minimal (Swiss achromatic)",
        aspect_ratios=("16:9",),
        canvas_ground_hex="#FFFFFF",
        recessed_surface_hex="#FAFAFA",
        primary_ink_hex="#111111",
        muted_fill_hex="#8E8E8E",
        focal_accent_hex="#111111",
        sequential_ramp=("#F5F5F5", "#D9D9D9", "#A6A6A6", "#595959", "#111111"),
        header_architecture=(
            "bilingual header: 20pt bold title + 8pt tracked uppercase English "
            "subtitle + top-right index + 0.5pt header/footer rules"
        ),
        axis_grammar="0.6pt #111111 L-axes + dashed 2 5 #9A9A9F threshold guides",
        fonts=_MONO,
        surface_contour_hex="#C1C1C1",
    ),
}


def list_profiles() -> list[str]:
    return list(STYLE_PROFILES)


def get_profile(profile_id: str = DEFAULT_PROFILE_ID) -> StyleProfile:
    try:
        return STYLE_PROFILES[profile_id]
    except KeyError:
        raise KeyError(
            f"Unknown style profile {profile_id!r}; expected {list_profiles()}"
        ) from None


def profile_fingerprint(profile: StyleProfile) -> str:
    """Stable Merkle digest of a profile's tokens (feeds slide Merkle hashing)."""
    return merkle_sha256(profile.to_dict())


def load_theme_from_dict(data: Mapping[str, Any]) -> StyleProfile:
    """Compile a theme-profile manifest dict into a concrete ``StyleProfile``.

    The manifest is validated against ``extension-manifest.schema.json`` first.
    """
    manifest = dict(data)
    manifest.setdefault("schema_version", "oh-my-mbb.extension.v1")
    manifest.setdefault("extension_kind", "theme-profile")
    manifest.setdefault("id", manifest.get("id", "custom-theme"))
    manifest.setdefault("title", manifest.get("title", "Custom theme"))
    validate(manifest, "extension-manifest")

    spec = manifest.get("theme_spec") or {}
    base = get_profile(spec.get("base_profile", DEFAULT_PROFILE_ID))
    overrides: dict[str, Any] = {}

    if spec.get("canvas_ground_hex"):
        overrides["canvas_ground_hex"] = normalize_hex(spec["canvas_ground_hex"])
    if spec.get("recessed_surface_hex"):
        overrides["recessed_surface_hex"] = normalize_hex(spec["recessed_surface_hex"])

    seed = spec.get("brand_seed_hex")
    if seed:
        engine = OklchBrandEngine(seed, secondary_hex=spec.get("secondary_hex"))
        engine.assert_legible()
        overrides["brand_seed_hex"] = engine.seed_hex
        overrides["focal_accent_hex"] = engine.primary
        # The 7-stop Oklch ramp is downsampled to the 5-stop profile scale.
        full_ramp = engine.ramp
        overrides["sequential_ramp"] = tuple(full_ramp[i] for i in (0, 1, 3, 5, 6))
        if not spec.get("recessed_surface_hex"):
            overrides["recessed_surface_hex"] = engine.surface_recessed

    fonts_spec = spec.get("fonts") or {}
    if fonts_spec:
        current = base.fonts
        fonts = replace(
            current,
            headline_latin=tuple([fonts_spec["headline_latin"], *current.headline_latin])
            if fonts_spec.get("headline_latin")
            else current.headline_latin,
            headline_ea=tuple([fonts_spec["headline_ea"], *current.headline_ea])
            if fonts_spec.get("headline_ea")
            else current.headline_ea,
            body_latin=tuple([fonts_spec["body_latin"], *current.body_latin])
            if fonts_spec.get("body_latin")
            else current.body_latin,
            body_ea=tuple([fonts_spec["body_ea"], *current.body_ea])
            if fonts_spec.get("body_ea")
            else current.body_ea,
        )
        overrides["fonts"] = fonts

    result = replace(base, **overrides)
    return replace(result, id=manifest["id"], name=manifest["title"])


def load_theme(path: str | Path) -> StyleProfile:
    """Load a YAML theme-profile manifest from disk (local/offline)."""
    with Path(path).open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Theme manifest must be a mapping: {path}")
    return load_theme_from_dict(data)
