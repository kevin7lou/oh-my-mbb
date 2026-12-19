"""SOP crystallization, scoped taste memory and hybrid knowledge retrieval."""

from .distiller import (
    DistillationResult,
    distill_image,
    distill_pdf,
    distill_pptx,
    distill_reference,
)
from .retriever import (
    HybridRetriever,
    KnowledgeCard,
    RetrievalHit,
    default_knowledge_root,
    truncate_preserving_schema,
)
from .sop_compiler import (
    EditDelta,
    ReplayResult,
    SopBundle,
    active_version,
    bump_version,
    compile_sop,
    extract_deltas,
    extract_deltas_from_tuning_log,
    list_versions,
    replay_sop,
    rollback,
)
from .taste_ledger import TasteEntry, TasteLedger, validate_scope

__all__ = [
    "EditDelta",
    "SopBundle",
    "ReplayResult",
    "extract_deltas",
    "extract_deltas_from_tuning_log",
    "bump_version",
    "compile_sop",
    "list_versions",
    "active_version",
    "rollback",
    "replay_sop",
    "TasteEntry",
    "TasteLedger",
    "validate_scope",
    "HybridRetriever",
    "KnowledgeCard",
    "RetrievalHit",
    "truncate_preserving_schema",
    "default_knowledge_root",
    "DistillationResult",
    "distill_reference",
    "distill_pptx",
    "distill_pdf",
    "distill_image",
]
