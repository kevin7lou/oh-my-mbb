"""Contract layer: JSON Schema Draft 2020-12 loading/validation and canonical
Merkle SHA-256 hashing shared by the Scene-Graph IR and incremental caches.

All schema access is local/offline.  No network calls are ever made.
"""

from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

__all__ = [
    "SCHEMA_FILES",
    "SCHEMA_VERSIONS",
    "schema_path",
    "load_schema",
    "get_validator",
    "validate",
    "is_valid",
    "validation_errors",
    "canonical_json",
    "canonical_json_bytes",
    "sha256_hex",
    "merkle_sha256",
    "merkle_node_hash",
    "merkle_tree_hash",
    "ValidationError",
]

SCHEMA_FILES: dict[str, str] = {
    "scene-graph-ir": "scene-graph-ir.schema.json",
    "engagement-state": "engagement-state.schema.json",
    "extension-manifest": "extension-manifest.schema.json",
}

SCHEMA_VERSIONS: dict[str, str] = {
    "scene-graph-ir": "oh-my-mbb.scene-graph.v1",
    "engagement-state": "oh-my-mbb.engagement.v1",
    "extension-manifest": "oh-my-mbb.extension.v1",
}

_DEFAULT_SCHEMA = "scene-graph-ir"


def _candidate_schema_dirs() -> Iterable[Path]:
    env = os.environ.get("MBB_SCHEMAS_DIR")
    if env:
        yield Path(env).expanduser()
    here = Path(__file__).resolve()
    # Walk up from the module: src/mbb_core -> src -> package root -> project root.
    for base in (here.parent, *here.parents):
        yield base / "schemas"
    # Installed-package fallback (schemas vendored next to the module).
    yield here.parent / "schemas"


@lru_cache(maxsize=1)
def schema_dir() -> Path:
    """Locate the repository's authoritative ``schemas/`` directory."""
    for candidate in _candidate_schema_dirs():
        if (candidate / SCHEMA_FILES[_DEFAULT_SCHEMA]).is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        "Could not locate schemas/. Set MBB_SCHEMAS_DIR to the directory "
        "containing scene-graph-ir.schema.json."
    )


def schema_path(name: str = _DEFAULT_SCHEMA) -> Path:
    if name not in SCHEMA_FILES:
        raise KeyError(
            f"Unknown schema {name!r}; expected one of {sorted(SCHEMA_FILES)}"
        )
    return schema_dir() / SCHEMA_FILES[name]


@lru_cache(maxsize=None)
def load_schema(name: str = _DEFAULT_SCHEMA) -> dict[str, Any]:
    """Load and cache a schema document from disk (local-only)."""
    with schema_path(name).open("r", encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=None)
def get_validator(name: str = _DEFAULT_SCHEMA) -> Draft202012Validator:
    schema = load_schema(name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def validation_errors(
    instance: Any, schema_name: str = _DEFAULT_SCHEMA
) -> list[ValidationError]:
    """Return all schema violations for *instance* (empty list means valid)."""
    return sorted(
        get_validator(schema_name).iter_errors(instance),
        key=lambda err: list(err.path),
    )


def is_valid(instance: Any, schema_name: str = _DEFAULT_SCHEMA) -> bool:
    return not validation_errors(instance, schema_name)


def validate(instance: Any, schema_name: str = _DEFAULT_SCHEMA) -> None:
    """Validate *instance*, raising :class:`ValidationError` on the first error."""
    get_validator(schema_name).validate(instance)


# --------------------------------------------------------------------------
# Canonical JSON + Merkle SHA-256
# --------------------------------------------------------------------------


def canonical_json_bytes(obj: Any) -> bytes:
    """RFC-8785-style canonical JSON: sorted keys, no whitespace, UTF-8.

    Used as the pre-image for every Merkle digest so identical logical payloads
    always hash identically regardless of dict insertion order.
    """
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def canonical_json(obj: Any) -> str:
    """Canonical JSON as a UTF-8 decoded string."""
    return canonical_json_bytes(obj).decode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def merkle_sha256(obj: Any) -> str:
    """Deterministic SHA-256 over the canonical JSON representation."""
    return sha256_hex(canonical_json_bytes(obj))


def merkle_node_hash(
    node_dict: dict[str, Any], child_hashes: list[str] | None = None
) -> str:
    """Hash a node, optionally folding in ordered child digests (Merkle style)."""
    payload: dict[str, Any] = dict(node_dict)
    if child_hashes is not None:
        payload["_child_merkle"] = list(child_hashes)
    return merkle_sha256(payload)


def merkle_tree_hash(node: dict[str, Any]) -> str:
    """Bottom-up Merkle hash for a nested ``SceneNode``-style dict tree."""
    children = node.get("children") or []
    child_hashes = [merkle_tree_hash(child) for child in children]
    return merkle_node_hash(node, child_hashes if children else None)
