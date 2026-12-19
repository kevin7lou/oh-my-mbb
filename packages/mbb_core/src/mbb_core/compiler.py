"""Semantic-to-SceneGraph compiler.

Turns a validated ``04-slides.json`` compilation plan
(``artifact_kind == "slide-compilation-plan"``) into a schema-valid
``SceneDeck``:

* validates the plan against ``schemas/engagement-state.schema.json``;
* resolves the ``StyleProfile`` honouring ``--profile``, ``--brand-color`` and
  ``--aspect-ratio`` overrides;
* builds profile chrome (strict Y-bands) and dispatches each slide through its
  spatial grammar (7 grammars) to real quantitative solvers and conceptual
  frameworks;
* caches solved ``SceneSlide`` payloads by a per-slide Merkle SHA-256 of
  ``(compiler version, profile, canvas, semantic spec, exhibit data digests)``
  so unchanged slides are reused across runs.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, MutableMapping, Sequence

from .contracts import canonical_json_bytes, sha256_hex, validate, validation_errors
from .ir import Canvas, SceneDeck, SceneSlide
from .layouts.grammars import (
    SPATIAL_GRAMMAR_IDS,
    compile_grammar,
    resolve_exhibit,
)
from .tokens.oklch import OklchBrandEngine, normalize_hex
from .tokens.profiles import (
    DEFAULT_PROFILE_ID,
    StyleProfile,
    get_profile,
    profile_fingerprint,
)

__all__ = [
    "COMPILER_VERSION",
    "PLAN_ARTIFACT_KIND",
    "CompilerError",
    "SlideCompilationCache",
    "resolve_profile",
    "slide_merkle_key",
    "compile_plan_to_deck",
    "compile_plan_file",
]

COMPILER_VERSION = "2.0"
PLAN_ARTIFACT_KIND = "slide-compilation-plan"
_ALLOWED_ASPECTS = ("16:9", "4:3", "1:1")


class CompilerError(ValueError):
    """Raised when a compilation plan is invalid or cannot be resolved."""


class SlideCompilationCache:
    """Tiny in-memory cache: slide input Merkle -> serialized ``SceneSlide``."""

    def __init__(self, store: MutableMapping[str, Any] | None = None) -> None:
        self.store: MutableMapping[str, Any] = store if store is not None else {}

    def get(self, key: str) -> Any | None:
        return self.store.get(key)

    def put(self, key: str, value: Any) -> None:
        self.store[key] = value

    def __len__(self) -> int:
        return len(self.store)

    def __contains__(self, key: object) -> bool:
        return key in self.store


# --------------------------------------------------------------------------
# Profile resolution (--profile / --brand-color / --aspect-ratio)
# --------------------------------------------------------------------------


def resolve_profile(
    profile_id: str | None = None,
    brand_color: str | None = None,
    *,
    base: StyleProfile | None = None,
) -> StyleProfile:
    """Resolve a ``StyleProfile``, optionally re-seeded by ``--brand-color``."""
    if base is None:
        pid = profile_id or DEFAULT_PROFILE_ID
        try:
            base = get_profile(pid)
        except KeyError as exc:
            raise CompilerError(
                f"Unknown style profile {pid!r}; expected one of "
                f"{sorted(__import__('mbb_core.tokens.profiles', fromlist=['STYLE_PROFILES']).STYLE_PROFILES)}"
            ) from exc
    if not brand_color:
        return base
    try:
        seed = normalize_hex(brand_color)
    except Exception as exc:  # noqa: BLE001
        raise CompilerError(f"Invalid --brand-color {brand_color!r}: expected #RRGGBB") from exc
    engine = OklchBrandEngine(seed)
    full_ramp = engine.ramp
    overrides: dict[str, Any] = {
        "brand_seed_hex": engine.seed_hex,
        "focal_accent_hex": engine.primary,
        "sequential_ramp": tuple(full_ramp[i] for i in (0, 1, 3, 5, 6)),
        "recessed_surface_hex": engine.surface_recessed,
    }
    return replace(base, **overrides)


# --------------------------------------------------------------------------
# Per-slide Merkle key (input -> cache lookup)
# --------------------------------------------------------------------------


def _file_digest(ref: Any, base_dir: Path | None) -> str:
    """Stable digest of an exhibit's backing data (so cache invalidates on edit)."""
    if ref in (None, ""):
        return "none"
    from .layouts.grammars import _locate  # local helper reuse (private, same package)

    path = _locate(str(ref), base_dir)
    if path is None:
        return f"missing:{ref}"
    try:
        raw = path.read_bytes()
    except OSError:
        return f"unreadable:{ref}"
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def slide_merkle_key(
    spec: Any,
    *,
    profile: StyleProfile,
    canvas: Canvas,
    base_dir: str | Path | None = None,
) -> str:
    """Deterministic SHA-256 over everything that can change a solved slide."""
    base_path = Path(base_dir).expanduser().resolve() if base_dir is not None else None
    data_digests: dict[str, str] = {}
    if isinstance(spec, dict) and isinstance(spec.get("exhibits"), list):
        for ex in spec["exhibits"]:
            if isinstance(ex, dict):
                eid = str(ex.get("exhibit_id") or ex.get("archetype_id") or "")
                data_digests[eid] = _file_digest(ex.get("data_ref"), base_path)
    payload = {
        "compiler": COMPILER_VERSION,
        "profile": profile_fingerprint(profile),
        "canvas": canvas.to_dict(),
        "spec": spec,
        "data": data_digests,
    }
    return sha256_hex(canonical_json_bytes(payload))


def _cache_get(cache: Any, key: str) -> Any | None:
    if cache is None:
        return None
    if hasattr(cache, "get_slide"):
        return cache.get_slide(key)
    if hasattr(cache, "get"):
        return cache.get(key)
    return None


def _cache_put(cache: Any, key: str, value: Any) -> None:
    if cache is None:
        return
    if hasattr(cache, "put_slide"):
        cache.put_slide(key, value)
        return
    if hasattr(cache, "put"):
        cache.put(key, value)
        return
    try:
        cache[key] = value
    except TypeError:
        pass


# --------------------------------------------------------------------------
# Plan validation + compilation
# --------------------------------------------------------------------------


def _validate_plan(plan: Any) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise CompilerError("Compilation plan must be a JSON object (04-slides.json)")
    errors = validation_errors(plan, "engagement-state")
    if errors:
        first = errors[0]
        loc = "/".join(str(p) for p in first.absolute_path) or "<root>"
        raise CompilerError(
            f"04-slides.json failed engagement-state schema ({len(errors)} error(s)); "
            f"first at {loc}: {first.message}"
        )
    if plan.get("artifact_kind") != PLAN_ARTIFACT_KIND:
        raise CompilerError(
            f"Expected artifact_kind == {PLAN_ARTIFACT_KIND!r}, got {plan.get('artifact_kind')!r}"
        )
    slides = plan.get("slides")
    if not isinstance(slides, list) or not slides:
        raise CompilerError("04-slides.json has no slides[] to compile")
    return plan


def compile_plan_to_deck(
    plan_dict: dict[str, Any],
    *,
    base_dir: str | Path | None = None,
    profile_id: str | None = None,
    brand_color: str | None = None,
    aspect_ratio: str | None = None,
    cache: Any | None = None,
) -> SceneDeck:
    """Compile a ``slide-compilation-plan`` dict into a finalized ``SceneDeck``.

    Parameters
    ----------
    plan_dict:
        Parsed ``04-slides.json`` (``oh-my-mbb.engagement.v1`` /
        ``artifact_kind == "slide-compilation-plan"``).
    base_dir:
        Directory used to resolve each exhibit's relative ``data_ref``
        (defaults to the current working directory + repository ancestors).
    profile_id / brand_color / aspect_ratio:
        CLI overrides (``--profile``, ``--brand-color``, ``--aspect-ratio``).
    cache:
        Optional mutable mapping (or :class:`SlideCompilationCache`) of
        ``slide input Merkle -> serialized SceneSlide``. Unchanged slides are
        reused without re-running solvers / frameworks.
    """
    plan = _validate_plan(plan_dict)
    brief = plan.get("brief") if isinstance(plan.get("brief"), dict) else {}
    pid = profile_id or brief.get("style_profile") or DEFAULT_PROFILE_ID

    # brand colour can re-seed any base profile
    if brand_color:
        try:
            base = get_profile(str(pid))
        except KeyError as exc:
            raise CompilerError(f"Unknown style profile {pid!r}") from exc
        profile = resolve_profile(base=base, brand_color=brand_color)
    else:
        profile = resolve_profile(str(pid))

    aspect = aspect_ratio or profile.default_aspect_ratio
    if aspect not in _ALLOWED_ASPECTS:
        raise CompilerError(f"Unsupported --aspect-ratio {aspect!r}; expected one of {_ALLOWED_ASPECTS}")
    canvas = Canvas.from_aspect(aspect, profile.canvas_ground_hex)
    fingerprint = profile_fingerprint(profile)
    base_path = Path(base_dir).expanduser().resolve() if base_dir is not None else None

    def _resolver(exhibit: Any, frame: Any, prefix: str) -> list[Any]:
        return resolve_exhibit(exhibit, frame, profile, base_dir=base_path, node_prefix=prefix)

    slides: list[SceneSlide] = []
    stats = {"slides": len(plan["slides"]), "cache_hits": 0, "cache_misses": 0, "exhibits": 0}
    for idx, spec in enumerate(plan["slides"], start=1):
        if not isinstance(spec, dict):
            raise CompilerError(f"Slide #{idx} is not an object")
        grammar = str(spec.get("spatial_grammar") or "full-exhibit")
        if grammar not in SPATIAL_GRAMMAR_IDS:
            raise CompilerError(
                f"Slide #{idx} ({spec.get('slide_id')!r}) uses unknown spatial_grammar {grammar!r}; "
                f"expected one of {SPATIAL_GRAMMAR_IDS}"
            )
        stats["exhibits"] += len(spec.get("exhibits") or [])

        key = slide_merkle_key(spec, profile=profile, canvas=canvas, base_dir=base_path)
        cached = _cache_get(cache, key)
        slide: SceneSlide | None = None
        if cached is not None:
            try:
                candidate = cached if isinstance(cached, SceneSlide) else SceneSlide.from_dict(cached)
                expected_id = str(spec.get("slide_id") or f"s{idx:02d}")
                if candidate.slide_id == expected_id and candidate.slide_number == idx:
                    slide = candidate
            except Exception:  # noqa: BLE001 - stale / corrupt cache entry is rebuilt
                slide = None
        if slide is not None:
            stats["cache_hits"] += 1
            slides.append(slide)
            continue

        slide = compile_grammar(
            grammar, spec, profile,
            canvas=canvas, slide_number=idx,
            resolver=_resolver, base_dir=base_path,
        )
        slides.append(slide)
        stats["cache_misses"] += 1
        if cache is not None:
            _cache_put(cache, key, slide.to_dict())

    deck = SceneDeck(
        deck_id=str(plan.get("deck_id") or f"deck-{profile.id}"),
        canvas=canvas,
        style_fingerprint=fingerprint,
        slides=slides,
    ).finalize()
    # Hard contract: compiler output must be schema-valid Scene-Graph IR.
    validate(deck.to_dict(), "scene-graph-ir")
    deck.compile_stats = stats  # type: ignore[attr-defined]
    return deck


def compile_plan_file(
    plan_path: str | Path,
    *,
    profile_id: str | None = None,
    brand_color: str | None = None,
    aspect_ratio: str | None = None,
    cache: Any | None = None,
) -> SceneDeck:
    """Load a ``04-slides.json`` file and compile it (``base_dir`` = its folder)."""
    p = Path(plan_path).expanduser().resolve()
    try:
        plan = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CompilerError(f"Cannot read plan file {p}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CompilerError(f"Invalid JSON in {p.name}: {exc}") from exc
    return compile_plan_to_deck(
        plan,
        base_dir=p.parent,
        profile_id=profile_id,
        brand_color=brand_color,
        aspect_ratio=aspect_ratio,
        cache=cache,
    )
