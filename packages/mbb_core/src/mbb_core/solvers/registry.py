"""Quantitative chart solver registry and dynamic plugin loader.

Solvers register via ``@register_solver`` with a canonical archetype ID and
optional aliases (e.g. ``"A1"``, ``"bubble-4d-matrix"``).  Optional drop-in
extensions placed under ``solvers/plugins/*.py`` are discovered locally and
offline with ``load_plugins()``.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from ..ir.nodes import FramePt, SceneNode
from ..tokens.profiles import StyleProfile

__all__ = [
    "SolverFn",
    "SolverMetadata",
    "register_solver",
    "get_solver",
    "get_solver_meta",
    "list_solvers",
    "has_solver",
    "load_plugins",
    "solve_chart",
]


class SolverFn(Protocol):
    """Canonical signature shared by all Group A and Group B chart solvers."""

    def __call__(
        self,
        data: Mapping[str, Any],
        frame: FramePt,
        profile: StyleProfile,
        *,
        annotations: Sequence[Mapping[str, Any]] | None = None,
        node_prefix: str = "exhibit",
        **kwargs: Any,
    ) -> list[SceneNode]: ...


@dataclass(frozen=True)
class SolverMetadata:
    archetype_id: str
    fn: Callable[..., list[SceneNode]]
    aliases: tuple[str, ...] = ()
    group: str = "A"
    description: str = ""


_CANONICAL_REGISTRY: dict[str, SolverMetadata] = {}
_ALIAS_INDEX: dict[str, str] = {}
_LOADED_PLUGIN_PATHS: set[Path] = set()


def _normalize_key(key: str) -> str:
    return key.strip().lower()


def register_solver(
    archetype_id: str,
    *,
    aliases: Sequence[str] = (),
    group: str = "A",
    description: str = "",
) -> Callable[[Callable[..., list[SceneNode]]], Callable[..., list[SceneNode]]]:
    """Register a chart solver function under *archetype_id* and *aliases*."""
    canonical = archetype_id.strip()
    if not canonical:
        raise ValueError("archetype_id must be a non-empty string")

    clean_aliases = tuple(
        a.strip() for a in aliases if a.strip() and _normalize_key(a) != _normalize_key(canonical)
    )

    def decorator(fn: Callable[..., list[SceneNode]]) -> Callable[..., list[SceneNode]]:
        meta = SolverMetadata(
            archetype_id=canonical,
            fn=fn,
            aliases=clean_aliases,
            group=group,
            description=(
                description
                if description
                else ((fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else "")
            ),
        )
        _CANONICAL_REGISTRY[canonical] = meta
        _ALIAS_INDEX[_normalize_key(canonical)] = canonical
        for alias in clean_aliases:
            _ALIAS_INDEX[_normalize_key(alias)] = canonical
        return fn

    return decorator


def _resolve_canonical(key: str) -> str:
    norm = _normalize_key(key)
    canonical = _ALIAS_INDEX.get(norm)
    if canonical is None:
        available = ", ".join(sorted(_CANONICAL_REGISTRY))
        raise KeyError(
            f"Unknown chart solver {key!r}; registered solvers: [{available}]"
        )
    return canonical


def has_solver(key: str) -> bool:
    return _normalize_key(key) in _ALIAS_INDEX


def get_solver_meta(key: str) -> SolverMetadata:
    return _CANONICAL_REGISTRY[_resolve_canonical(key)]


def get_solver(key: str) -> Callable[..., list[SceneNode]]:
    """Look up a registered solver by canonical ID or alias."""
    return get_solver_meta(key).fn


def list_solvers(
    *,
    group: str | None = None,
    include_aliases: bool = False,
) -> list[str]:
    """Return sorted registered solver identifiers."""
    metas = [
        meta
        for meta in _CANONICAL_REGISTRY.values()
        if group is None or meta.group.upper() == group.upper()
    ]
    if not include_aliases:
        return sorted(meta.archetype_id for meta in metas)
    names: set[str] = set()
    for meta in metas:
        names.add(meta.archetype_id)
        names.update(meta.aliases)
    return sorted(names)


def load_plugins(plugins_dir: str | Path | None = None) -> list[str]:
    """Dynamically load local drop-in solver plugins from ``solvers/plugins/*.py``."""
    base = (
        Path(plugins_dir).resolve()
        if plugins_dir is not None
        else (Path(__file__).resolve().parent / "plugins")
    )
    if not base.is_dir():
        return []

    loaded: list[str] = []
    for path in sorted(base.glob("*.py")):
        if path.name.startswith("_"):
            continue
        resolved = path.resolve()
        module_name = f"mbb_core.solvers.plugins.{path.stem}"
        if resolved in _LOADED_PLUGIN_PATHS and module_name in sys.modules:
            loaded.append(module_name)
            continue
        spec = importlib.util.spec_from_file_location(module_name, resolved)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        _LOADED_PLUGIN_PATHS.add(resolved)
        loaded.append(module_name)
    return loaded


def solve_chart(
    archetype: str,
    data: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str = "exhibit",
    **kwargs: Any,
) -> list[SceneNode]:
    """Dispatch *archetype* to its registered solver and return SceneNodes."""
    solver = get_solver(archetype)
    return solver(
        data,
        frame,
        profile,
        annotations=annotations,
        node_prefix=node_prefix,
        **kwargs,
    )
