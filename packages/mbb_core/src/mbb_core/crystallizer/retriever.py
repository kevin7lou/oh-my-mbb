"""Hybrid tag + BM25 Top-K retriever over local methodology/framework cards.

No network calls: the index is built from ``knowledge/methods/*.md`` and
``knowledge/frameworks/*.yaml`` on disk.  Returned snippets keep each card's
schema-defining header intact while respecting a character/token budget.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml

__all__ = [
    "KnowledgeCard",
    "RetrievalHit",
    "HybridRetriever",
    "truncate_preserving_schema",
    "default_knowledge_root",
]

_WORD_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")
_SCHEMA_LINE_RE = re.compile(
    r"^(schema_version|extension_kind|id|title|version|tags|framework_spec|methodology_spec):"
)
_TRUNC_MARK = "\n… [schema-preserving truncation]\n"


def default_knowledge_root() -> Path:
    here = Path(__file__).resolve()
    for base in (here.parent, *here.parents):
        if (base / "schemas" / "engagement-state.schema.json").is_file():
            return base / "knowledge"
    return Path("knowledge")


def _tokens(text: str) -> list[str]:
    lowered = str(text).lower()
    tokens = _WORD_RE.findall(lowered)
    cjk_runs = re.findall(r"[\u4e00-\u9fff]{2,}", lowered)
    tokens.extend(run[i : i + 2] for run in cjk_runs for i in range(len(run) - 1))
    return tokens


@dataclass(frozen=True)
class KnowledgeCard:
    id: str
    title: str
    kind: str
    path: Path
    tags: tuple[str, ...]
    text: str
    header: str
    body: str


@dataclass(frozen=True)
class RetrievalHit:
    card: KnowledgeCard
    score: float
    tag_score: float
    bm25_score: float
    snippet: str


def _split_schema_header(text: str, suffix: str) -> tuple[str, str]:
    if suffix == ".md" and text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            split = end + len("\n---\n")
            return text[:split], text[split:]
    lines = text.splitlines(keepends=True)
    header: list[str] = []
    idx = next(
        (i for i, line in enumerate(lines) if _SCHEMA_LINE_RE.match(line)),
        len(lines),
    )
    if idx >= len(lines):
        return "", text
    while idx < len(lines):
        line = lines[idx]
        if _SCHEMA_LINE_RE.match(line):
            header.append(line)
            idx += 1
            while idx < len(lines) and (
                lines[idx].startswith("  ") or lines[idx].lstrip().startswith("-")
            ):
                header.append(lines[idx])
                idx += 1
        else:
            break
    return "".join(header), "".join(lines[idx:])


def truncate_preserving_schema(text: str, budget_chars: int) -> str:
    """Trim *text* to *budget_chars* while keeping its schema header intact."""
    if budget_chars <= 0:
        raise ValueError("budget_chars must be positive")
    if len(text) <= budget_chars:
        return text
    header, body = _split_schema_header(text, ".md" if text.startswith("---") else ".yaml")
    room = budget_chars - len(_TRUNC_MARK)
    if room <= 0:
        return header[:budget_chars]

    # Always keep the schema-defining prefix; tags are optional in the schemas.
    header_lines = header.splitlines(keepends=True)
    essential_lines: list[str] = []
    spec_index = len(header_lines)
    skip_tags_children = False
    for idx, line in enumerate(header_lines):
        if skip_tags_children and (
            line.startswith("  ") or line.lstrip().startswith("-")
        ):
            continue
        skip_tags_children = False
        if re.match(r"^tags:", line):
            skip_tags_children = True
            continue
        essential_lines.append(line)
        if re.match(r"^(framework_spec|methodology_spec):", line):
            spec_index = idx
            break
    essential = "".join(essential_lines)
    if len(essential) >= room:
        cut = essential[:room]
        newline = cut.rfind("\n")
        return (cut[:newline] if newline > room * 0.4 else cut).rstrip() + _TRUNC_MARK

    optional_header = "".join(
        line for idx, line in enumerate(header_lines)
        if line not in essential_lines and idx > spec_index
    )
    available_header = essential + optional_header[: room - len(essential)]
    room_for_body = room - len(available_header)
    if room_for_body <= 0:
        return available_header.rstrip() + _TRUNC_MARK
    cut = body[:room_for_body]
    newline = cut.rfind("\n")
    if newline > room_for_body * 0.55:
        cut = cut[:newline]
    else:
        space = cut.rfind(" ")
        if space > room_for_body * 0.55:
            cut = cut[:space]
    return available_header + cut.rstrip() + _TRUNC_MARK


class HybridRetriever:
    """Local hybrid retriever (tag overlap + Okapi BM25)."""

    def __init__(
        self,
        methods_dir: str | Path | None = None,
        frameworks_dir: str | Path | None = None,
        sops_dir: str | Path | None = None,
        *,
        knowledge_root: str | Path | None = None,
        tag_weight: float = 3.0,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        root = Path(knowledge_root) if knowledge_root else default_knowledge_root()
        self.methods_dir = Path(methods_dir) if methods_dir else root / "methods"
        self.frameworks_dir = Path(frameworks_dir) if frameworks_dir else root / "frameworks"
        if sops_dir is not None:
            self.sops_dir = Path(sops_dir)
        elif knowledge_root is not None:
            self.sops_dir = root / "sops"
        else:
            candidates: list[Path] = []
            if methods_dir is not None:
                candidates.append(Path(methods_dir).parent / "sops")
            if frameworks_dir is not None:
                candidates.append(Path(frameworks_dir).parent / "sops")
            existing = next((p for p in candidates if p.is_dir()), None)
            self.sops_dir = existing or (candidates[0] if candidates else root / "sops")
        self.tag_weight = tag_weight
        self.k1 = k1
        self.b = b
        self._cards: list[KnowledgeCard] | None = None

    # -- indexing ----------------------------------------------------------
    def _parse_card(self, path: Path) -> KnowledgeCard | None:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        meta: dict[str, Any] = {}
        header, body = _split_schema_header(text, path.suffix.lower())
        try:
            if path.suffix.lower() == ".md" and text.startswith("---"):
                parts = text.split("---", 2)
                if len(parts) >= 3:
                    meta = yaml.safe_load(parts[1]) or {}
            elif path.suffix.lower() == ".yaml":
                meta = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        tags = tuple(str(tag) for tag in (meta.get("tags") or []))
        spec = meta.get("methodology_spec") or meta.get("framework_spec") or {}
        extra = " ".join(
            str(item) for value in spec.values() if isinstance(value, list)
            for item in value
        ) if isinstance(spec, dict) else ""
        searchable = "\n".join([
            str(meta.get("title", "")), " ".join(tags),
            str(meta.get("id", "")), extra, body,
        ])
        return KnowledgeCard(
            id=str(meta.get("id", path.stem)),
            title=str(meta.get("title", path.stem)),
            kind="method" if path.suffix.lower() == ".md" else "framework",
            path=path,
            tags=tags,
            text=searchable,
            header=header,
            body=body,
        )

    def _parse_sop_directory(self, directory: Path) -> list[KnowledgeCard]:
        """Index a crystallized SOP version directory (manifest + rules + template)."""
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file():
            return []
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        if not isinstance(manifest, dict):
            return []
        spec = manifest.get("crystallized_sop_spec") or {}
        tags_list = [str(tag) for tag in (manifest.get("tags") or [])]
        if isinstance(spec, dict):
            for extra_tag in (spec.get("scope"), spec.get("epistemic_status")):
                if extra_tag:
                    tags_list.append(str(extra_tag))
        slug = directory.parent.name
        version = directory.name
        header_lines = [
            "schema_version: oh-my-mbb.extension.v1",
            "extension_kind: crystallized-sop-skill",
            f"id: {manifest.get('id', f'{slug}-{version}')}",
            f"title: {manifest.get('title', f'{slug} {version}')}",
            "tags:",
            *[f"- {tag}" for tag in tags_list],
        ]
        header = "\n".join(header_lines) + "\n"
        body_parts: list[str] = []
        for filename in (
            "SKILL.md",
            "rules.yaml",
            "slide-template.yaml",
            "sop-contract.json",
        ):
            candidate = directory / filename
            if candidate.is_file():
                try:
                    body_parts.append(candidate.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError):
                    pass
        body = "\n".join(body_parts)
        card_id = str(manifest.get("id") or f"sop-{slug}-{version}")
        title = str(manifest.get("title") or f"{slug} {version} SOP")
        searchable = "\n".join([title, " ".join(tags_list), card_id, slug, version, body])
        return [
            KnowledgeCard(
                id=card_id,
                title=title,
                kind="sop",
                path=manifest_path,
                tags=tuple(tags_list),
                text=searchable,
                header=header,
                body=body,
            )
        ]

    def _index_sops(self) -> list[KnowledgeCard]:
        directory = self.sops_dir
        if not directory.is_dir():
            return []
        cards: list[KnowledgeCard] = []
        indexed_dirs: set[Path] = set()
        for manifest_path in sorted(directory.glob("**/manifest.json")):
            sop_dir = manifest_path.parent
            if sop_dir in indexed_dirs:
                continue
            indexed_dirs.add(sop_dir)
            cards.extend(self._parse_sop_directory(sop_dir))
        # Fallback: index standalone SOP markdown/yaml cards not inside a bundle.
        for pattern in ("*.md", "*.yaml"):
            for path in sorted(directory.glob(f"**/{pattern}")):
                if any(parent in indexed_dirs for parent in (path.parent, *path.parents)):
                    continue
                if path.name.lower() in ("skill.md", "rules.yaml", "slide-template.yaml"):
                    # A file whose sibling manifest exists is already covered.
                    if path.parent in indexed_dirs:
                        continue
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                try:
                    meta = yaml.safe_load(text) if path.suffix.lower() == ".yaml" else {}
                except yaml.YAMLError:
                    meta = {}
                if not isinstance(meta, dict):
                    meta = {}
                tags = tuple(str(tag) for tag in (meta.get("tags") or ["sop"]))
                card_id = str(meta.get("id") or f"sop:{path.relative_to(directory).with_suffix('')}")
                title = str(meta.get("title") or path.stem)
                cards.append(
                    KnowledgeCard(
                        id=card_id,
                        title=title,
                        kind="sop",
                        path=path,
                        tags=tags or ("sop",),
                        text="\n".join([title, " ".join(tags), card_id, text]),
                        header="",
                        body=text,
                    )
                )
        return cards

    def index(self, *, force: bool = False) -> list[KnowledgeCard]:
        if self._cards is not None and not force:
            return self._cards
        cards: list[KnowledgeCard] = []
        for directory in (self.methods_dir, self.frameworks_dir):
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.md")) + sorted(directory.glob("*.yaml")):
                card = self._parse_card(path)
                if card:
                    cards.append(card)
        cards.extend(self._index_sops())
        self._cards = cards
        return cards

    # -- BM25 --------------------------------------------------------------
    def _bm25(self, query_tokens: list[str]) -> dict[str, float]:
        cards = self.index()
        docs = [_tokens(card.text) for card in cards]
        n_docs = max(1, len(docs))
        avgdl = max(1.0, sum(len(doc) for doc in docs) / n_docs)
        df: dict[str, int] = {}
        for doc in docs:
            for term in set(doc):
                df[term] = df.get(term, 0) + 1
        idf = {
            term: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }
        scores: dict[str, float] = {}
        for card, doc in zip(cards, docs):
            total = 0.0
            if not doc:
                continue
            tf: dict[str, int] = {}
            for term in doc:
                tf[term] = tf.get(term, 0) + 1
            for term in query_tokens:
                freq = tf.get(term, 0)
                if not freq:
                    continue
                denom = freq + self.k1 * (
                    1.0 - self.b + self.b * len(doc) / avgdl
                )
                total += idf.get(term, 0.0) * freq * (self.k1 + 1.0) / denom
            scores[card.id] = total
        return scores

    def _tag_score(self, card: KnowledgeCard, query: str) -> float:
        query_terms = {t for t in _tokens(query) if len(t) > 1}
        if not query_terms or not card.tags:
            return 0.0
        joined = " ".join(card.tags).lower()
        matches = sum(
            1.0 for term in query_terms
            if term in joined or any(term in tag or tag in term for tag in card.tags)
        )
        return self.tag_weight * matches / len(query_terms)

    # -- retrieval ---------------------------------------------------------
    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 2,
        budget_chars: int | None = None,
        budget_tokens: int | None = None,
        kinds: Iterable[str] | None = None,
    ) -> list[RetrievalHit]:
        """Return the Top-K cards with schema-preserving snippet truncation."""
        cards = self.index()
        if kinds is not None:
            allowed = set(kinds)
            cards = [card for card in cards if card.kind in allowed]
        if not cards or not query.strip() or top_k <= 0:
            return []
        query_tokens = _tokens(query)
        bm25 = self._bm25(query_tokens)
        ranked = sorted(
            cards,
            key=lambda card: (
                bm25.get(card.id, 0.0) + self._tag_score(card, query),
                card.id,
            ),
            reverse=True,
        )
        budget = budget_chars
        if budget is None and budget_tokens is not None:
            budget = int(budget_tokens) * 4
        hits: list[RetrievalHit] = []
        for card in ranked[:top_k]:
            score = bm25.get(card.id, 0.0) + self._tag_score(card, query)
            snippet = (
                truncate_preserving_schema(card.header + card.body, budget)
                if budget else card.header + card.body
            )
            hits.append(
                RetrievalHit(
                    card=card,
                    score=round(score, 6),
                    tag_score=round(self._tag_score(card, query), 6),
                    bm25_score=round(bm25.get(card.id, 0.0), 6),
                    snippet=snippet,
                )
            )
        return hits
