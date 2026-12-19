"""Perceptual Oklch brand compiler.

Turns an arbitrary seed hex into a legible, print-safe,WCAG-AA set of design
tokens: a 7-stop sequential ramp, deterministic text-on-fill colours and a
red/green de-conflicted semantic palette.  Pure local math - no dependencies
beyond the standard library.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, asdict
from typing import Any

__all__ = [
    "Oklch",
    "SemanticPalette",
    "OklchBrandEngine",
    "normalize_hex",
    "hex_to_rgb",
    "rgb_to_hex",
    "rgb_to_oklch",
    "oklch_to_rgb",
    "gamut_clip_oklch",
    "hex_to_oklch",
    "oklch_to_hex",
    "relative_luminance",
    "contrast_ratio",
    "best_foreground",
]

_HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")

# Bjorn Ottosson's Oklab matrices (https://bottosson.github.io/posts/oklab/).
_M1 = (
    (0.4122214708, 0.5363325363, 0.0514459929),
    (0.2119034982, 0.6806995451, 0.1073969566),
    (0.0883024619, 0.2817188376, 0.6299787005),
)
_M1_INV = (
    (4.0767416621, -3.3077115913, 0.2309699292),
    (-1.2684380046, 2.6097574011, -0.3413193965),
    (-0.0041960863, -0.7034186147, 1.7076147010),
)
_LMS_TO_LAB = (
    (0.2104542553, 0.7936177850, -0.0040720468),
    (1.9779984951, -2.4285922050, 0.4505937099),
    (0.0259040371, 0.7827717662, -0.8086757660),
)
_LAB_TO_LMS = (
    (1.0, 0.3963377774, 0.2158037573),
    (1.0, -0.1055613458, -0.0638541728),
    (1.0, -0.0894841775, -1.2914855480),
)


def normalize_hex(value: str) -> str:
    """Return a canonical lowercase ``#rrggbb`` string."""
    match = _HEX_RE.match(value.strip())
    if not match:
        raise ValueError(f"Invalid hex colour: {value!r}")
    return "#" + match.group(1).lower()


def hex_to_rgb(value: str) -> tuple[float, float, float]:
    h = normalize_hex(value)
    return tuple(int(h[i : i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]


def rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(
        f"{max(0, min(255, int(round(c * 255)))):02x}" for c in rgb
    )


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055


def _matmul(m: tuple[tuple[float, ...], ...], v: tuple[float, ...]) -> tuple[float, float, float]:
    return tuple(sum(row[i] * v[i] for i in range(3)) for row in m)  # type: ignore[return-value]


def _linear_rgb_to_oklab(r: float, g: float, b: float) -> tuple[float, float, float]:
    l, m, s = _matmul(_M1, (r, g, b))
    l_, m_, s_ = l ** (1.0 / 3.0), m ** (1.0 / 3.0), s ** (1.0 / 3.0)
    return _matmul(_LMS_TO_LAB, (l_, m_, s_))


def _oklab_to_linear_rgb(L: float, a: float, b: float) -> tuple[float, float, float]:
    l_, m_, s_ = _matmul(_LAB_TO_LMS, (L, a, b))
    return _matmul(_M1_INV, (l_**3, m_**3, s_**3))


@dataclass(frozen=True)
class Oklch:
    """Perceptual Oklch: L in [0,1], C >= 0, H in degrees [0,360)."""

    L: float
    C: float
    H: float

    def to_hex(self) -> str:
        return oklch_to_hex(self)


def rgb_to_oklch(rgb: tuple[float, float, float]) -> Oklch:
    lin = tuple(_srgb_to_linear(c) for c in rgb)
    L, a, b = _linear_rgb_to_oklab(*lin)  # type: ignore[arg-type]
    C = math.hypot(a, b)
    H = math.degrees(math.atan2(b, a)) % 360.0
    return Oklch(L=max(0.0, min(1.0, L)), C=max(0.0, C), H=H)


def hex_to_oklch(value: str) -> Oklch:
    return rgb_to_oklch(hex_to_rgb(value))


def _in_gamut(rgb: tuple[float, float, float], eps: float = 1e-5) -> bool:
    return all(-eps <= c <= 1.0 + eps for c in rgb)


def gamut_clip_oklch(color: Oklch) -> Oklch:
    """Reduce chroma until the *linear* sRGB values are inside [0, 1].

    The gamut test must run on linear RGB *before* transfer-function clamping,
    otherwise the binary search never fires for out-of-gamut chroma.
    """
    L, H = max(0.0, min(1.0, color.L)), color.H % 360.0
    target_c = max(0.0, color.C)
    rad = math.radians(H)

    def linear(C: float) -> tuple[float, float, float]:
        return _oklab_to_linear_rgb(
            L, C * math.cos(rad), C * math.sin(rad)
        )

    if _in_gamut(linear(target_c)):
        return Oklch(L=L, C=target_c, H=H)
    lo, hi = 0.0, target_c
    for _ in range(28):
        mid = (lo + hi) / 2.0
        if _in_gamut(linear(mid)):
            lo = mid
        else:
            hi = mid
    return Oklch(L=L, C=lo, H=H)


def oklch_to_rgb(color: Oklch) -> tuple[float, float, float]:
    """Convert Oklch to sRGB using a proper linear-gamut chroma binary search."""
    clipped = gamut_clip_oklch(color)
    rad = math.radians(clipped.H)
    lin = _oklab_to_linear_rgb(
        clipped.L,
        clipped.C * math.cos(rad),
        clipped.C * math.sin(rad),
    )
    return tuple(_linear_to_srgb(max(0.0, min(1.0, c))) for c in lin)  # type: ignore[return-value]


def oklch_to_hex(color: Oklch) -> str:
    return rgb_to_hex(oklch_to_rgb(color))


def relative_luminance(value: str) -> float:
    """WCAG 2.1 relative luminance of an sRGB hex colour."""
    r, g, b = hex_to_rgb(value)
    lin_r, lin_g, lin_b = (_srgb_to_linear(c) for c in (r, g, b))
    return 0.2126 * lin_r + 0.7152 * lin_g + 0.0722 * lin_b


def contrast_ratio(a: str, b: str) -> float:
    """WCAG contrast ratio between two hex colours (symmetric, >= 1.0)."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


_FOREGROUND_CANDIDATES = ("#FFFFFF", "#0F172A", "#000000")


def best_foreground(
    background_hex: str,
    min_contrast: float = 4.5,
    candidates: tuple[str, ...] = _FOREGROUND_CANDIDATES,
) -> tuple[str, float]:
    """Pick the highest-contrast readable ink for a fill colour.

    ``#FFFFFF`` and ``#000000`` together guarantee ``>= 4.5:1`` for every
    possible background luminance; ``#0F172A`` is preferred when it clears the
    bar because it is the house structural ink.
    """
    bg = normalize_hex(background_hex)
    luminance = relative_luminance(bg)
    ink_ratio = contrast_ratio(bg, "#0F172A")
    white_ratio = contrast_ratio(bg, "#FFFFFF")
    # House structural ink wins on light fills; white wins on dark fills.
    if luminance > 0.35 and ink_ratio >= min_contrast:
        return "#0F172A", ink_ratio
    if white_ratio >= min_contrast:
        return "#FFFFFF", white_ratio
    if ink_ratio >= min_contrast:
        return "#0F172A", ink_ratio
    choice, ratio = max(
        ((c, contrast_ratio(bg, c)) for c in candidates),
        key=lambda pair: pair[1],
    )
    if ratio >= min_contrast:
        return choice, ratio
    # Defensive fallback: push the chosen ink toward the extreme that helps.
    extreme = "#FFFFFF" if relative_luminance(bg) <= 0.18 else "#000000"
    return extreme, contrast_ratio(bg, extreme)


@dataclass(frozen=True)
class SemanticPalette:
    """Red/green de-conflicted variance semantics."""

    positive_hex: str
    negative_hex: str
    positive_prefix: str = "▲"
    negative_prefix: str = "▼"
    positive_sign: str = "+"
    negative_sign: str = "−"
    positive_hatch: bool = False
    negative_hatch: bool = False
    rationale: str = "neutral"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _hue_in_sector(hue: float, start: float, end: float) -> bool:
    if start <= end:
        return start <= hue <= end
    return hue >= start or hue <= end


class OklchBrandEngine:
    """Compile a seed hex into an Oklch token set.

    Attributes
    ----------
    ramp : 7 perceptual stops, light -> dark.
    text_on_fill / contrast_on_fill : WCAG-AA ink chosen per stop.
    semantic : variance colours that can never be confused with the brand hue.
    surface_recessed : ultra-low-chroma harmonised recessed surface.
    """

    L_STOPS: tuple[float, ...] = (0.95, 0.87, 0.77, 0.65, 0.53, 0.40, 0.26)
    MIN_FOREGROUND_CONTRAST = 4.5
    MIN_GREYSCALE_RATIO = 1.50
    MUTED_BODY_HEX = "#555555"

    def __init__(
        self,
        seed_hex: str,
        secondary_hex: str | None = None,
        surface_tint_hex: str | None = None,
    ) -> None:
        self.seed_hex = normalize_hex(seed_hex)
        self.seed_oklch = hex_to_oklch(self.seed_hex)
        self._surface_tint_hex = (
            normalize_hex(surface_tint_hex) if surface_tint_hex else None
        )

        self._ramp: tuple[str, ...] = tuple(
            oklch_to_hex(
                Oklch(
                    L=L,
                    C=self.seed_oklch.C
                    * (math.sin(math.pi * (1.0 - L) / 0.85) ** 0.7),
                    H=self.seed_oklch.H,
                )
            )
            for L in self.L_STOPS
        )
        self.secondary_hex = (
            normalize_hex(secondary_hex) if secondary_hex else self._ramp[4]
        )
        resolved = [best_foreground(h, self.MIN_FOREGROUND_CONTRAST) for h in self._ramp]
        self._text_on_fill: tuple[str, ...] = tuple(r[0] for r in resolved)
        self._contrast_on_fill: tuple[float, ...] = tuple(r[1] for r in resolved)
        self._semantic = self._build_semantic()
        if self._surface_tint_hex:
            self._surface_recessed = self._surface_tint_hex
        else:
            self._surface_recessed = oklch_to_hex(
                Oklch(
                    L=0.962,
                    C=min(0.008, 0.08 * self.seed_oklch.C),
                    H=self.seed_oklch.H,
                )
            )

    @property
    def ramp(self) -> list[str]:
        return list(self._ramp)

    @property
    def text_on_fill(self) -> list[str]:
        return list(self._text_on_fill)

    @property
    def contrast_on_fill(self) -> list[float]:
        return list(self._contrast_on_fill)

    @property
    def semantic(self) -> SemanticPalette:
        return self._semantic

    @property
    def surface_recessed(self) -> str:
        return self._surface_recessed

    @property
    def primary(self) -> str:
        return self.seed_hex

    @property
    def greyscale_print_ratio(self) -> float:
        """Contrast of the darkest ramp stop against muted body text."""
        return contrast_ratio(self._ramp[-1], self.MUTED_BODY_HEX)

    def _build_semantic(self) -> SemanticPalette:
        hue = self.seed_oklch.H
        if self.seed_oklch.C >= 0.02 and _hue_in_sector(hue, 345.0, 35.0):
            return SemanticPalette(
                positive_hex="#0F766E",
                negative_hex="#B45309",
                positive_prefix="▲",
                negative_prefix="▼",
                positive_sign="+",
                negative_sign="−",
                negative_hatch=True,
                rationale="brand-red: negative shifted to rust-amber, positive to deep teal",
            )
        if self.seed_oklch.C >= 0.02 and _hue_in_sector(hue, 125.0, 175.0):
            return SemanticPalette(
                positive_hex="#115E59",
                negative_hex="#9F1239",
                positive_prefix="▲",
                negative_prefix="▼",
                positive_sign="+",
                negative_sign="−",
                rationale="brand-green: positive shifted to navy-teal with mandatory ▲ prefix",
            )
        return SemanticPalette(
            positive_hex="#19A974",
            negative_hex="#C8102E",
            rationale="neutral brand: default emerald/crimson semantics",
        )

    def assert_legible(self) -> None:
        """Raise if any generated guarantee is violated."""
        for i in range(1, len(self.L_STOPS)):
            if self.L_STOPS[i] >= self.L_STOPS[i - 1]:
                raise AssertionError("Oklch ramp lightness is not strictly monotonic")
        for fill, ratio in zip(self._ramp, self._contrast_on_fill):
            if ratio < self.MIN_FOREGROUND_CONTRAST:
                raise AssertionError(f"WCAG contrast {ratio:.2f} below 4.5 for {fill}")
        if self.greyscale_print_ratio < self.MIN_GREYSCALE_RATIO:
            raise AssertionError(
                f"Greyscale print ratio {self.greyscale_print_ratio:.2f} below 1.50"
            )

    def to_dict(self) -> dict[str, Any]:
        self.assert_legible()
        return {
            "seed_hex": self.seed_hex,
            "seed_oklch": {
                "L": self.seed_oklch.L,
                "C": self.seed_oklch.C,
                "H": self.seed_oklch.H,
            },
            "primary": self.primary,
            "secondary": self.secondary_hex,
            "ramp": list(self._ramp),
            "text_on_fill": list(self._text_on_fill),
            "contrast_on_fill": [round(x, 3) for x in self._contrast_on_fill],
            "semantic": self.semantic.to_dict(),
            "surface_recessed": self.surface_recessed,
            "greyscale_print_ratio": round(self.greyscale_print_ratio, 3),
        }
