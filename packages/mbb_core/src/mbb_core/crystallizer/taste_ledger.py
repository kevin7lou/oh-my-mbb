"""Scoped, verbatim-backed user taste memory (``~/.mbb-local/taste-ledger.jsonl``)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..contracts import merkle_sha256

__all__ = ["TasteEntry", "TasteLedger", "VALID_STATUSES", "validate_scope"]

VALID_STATUSES = ("candidate", "verified", "superseded")
_SCOPE_RE = re.compile(r"^(?:sop:[a-z0-9-]+|domain:[A-Za-z0-9_-]+|global-user-taste)$")


def validate_scope(scope: str) -> str:
    value = str(scope).strip()
    if not _SCOPE_RE.match(value):
        raise ValueError(
            f"Invalid taste scope {scope!r}; expected sop:<slug>, domain:<x> or global-user-taste"
        )
    return value


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date {value!r}") from exc


@dataclass(frozen=True)
class TasteEntry:
    id: str
    scope: str
    rule: str
    verbatim_quote: str
    created_at: str
    status: str = "candidate"
    expires_at: str | None = None
    supersedes: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TasteEntry":
        return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def expired(self) -> bool:
        expiry = _parse_day(self.expires_at)
        return bool(expiry and expiry < date.today())


class TasteLedger:
    """Append/query JSONL taste entries with strict scope isolation."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path).expanduser() if path
            else Path.home() / ".mbb-local" / "taste-ledger.jsonl"
        )

    # -- persistence -------------------------------------------------------
    def _read_all(self) -> list[TasteEntry]:
        if not self.path.is_file():
            return []
        entries: list[TasteEntry] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(TasteEntry.from_dict(json.loads(line)))
        return entries

    def _write_all(self, entries: Iterable[TasteEntry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(
            json.dumps(entry.to_dict(), ensure_ascii=False) + "\n" for entry in entries
        )
        self.path.write_text(payload, encoding="utf-8")

    # -- mutation ----------------------------------------------------------
    def add(
        self,
        scope: str,
        rule: str,
        verbatim_quote: str,
        *,
        status: str = "candidate",
        expires_at: str | None = None,
        supersedes: str | None = None,
        created_at: str | None = None,
    ) -> TasteEntry:
        """Append one preference; rejects entries without a verbatim quote."""
        checked_scope = validate_scope(scope)
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid epistemic status {status!r}")
        clean_rule = str(rule).strip()
        if not clean_rule:
            raise ValueError("Taste rule must be non-empty")
        quote = str(verbatim_quote or "").strip()
        if not quote:
            raise ValueError(
                "Verbatim-quote guard: every taste entry requires a non-empty verbatim_quote"
            )
        expiry = _parse_day(expires_at)
        if supersedes:
            entries = self._read_all()
            targets = [e for e in entries if e.id == supersedes]
            if len(targets) != 1:
                raise ValueError(f"Unknown taste entry to supersede: {supersedes}")
        else:
            entries = self._read_all()

        payload = {
            "scope": checked_scope,
            "rule": clean_rule,
            "verbatim_quote": quote,
            "status": status,
            "expires_at": expiry.isoformat() if expiry else None,
            "supersedes": supersedes,
            "created_at": created_at or _utc_now(),
        }
        entry_id = "te_" + merkle_sha256(payload)[:16]
        entry = TasteEntry(id=entry_id, **payload)
        if supersedes:
            entries = [
                TasteEntry(**{**e.to_dict(), "status": "superseded"})
                if e.id == supersedes else e
                for e in entries
            ]
        entries.append(entry)
        self._write_all(entries)
        return entry

    def promote(self, entry_id: str) -> TasteEntry:
        """Promote a candidate rule to verified (Step 6 sign-off / 2 runs)."""
        entries = self._read_all()
        for idx, entry in enumerate(entries):
            if entry.id == entry_id:
                updated = TasteEntry(**{**entry.to_dict(), "status": "verified"})
                entries[idx] = updated
                self._write_all(entries)
                return updated
        raise KeyError(entry_id)

    def supersede(
        self,
        entry_id: str,
        rule: str,
        verbatim_quote: str,
        *,
        status: str = "verified",
    ) -> TasteEntry:
        return self.add(
            self._require(entry_id).scope, rule, verbatim_quote,
            status=status, supersedes=entry_id,
        )

    def _require(self, entry_id: str) -> TasteEntry:
        for entry in self._read_all():
            if entry.id == entry_id:
                return entry
        raise KeyError(entry_id)

    # -- query -------------------------------------------------------------
    def query(
        self,
        scope: str | None = None,
        *,
        include_expired: bool = False,
        include_superseded: bool = False,
        strict: bool = False,
    ) -> list[TasteEntry]:
        """Deterministically query entries visible in *scope*.

        ``global-user-taste`` applies everywhere; other scopes are isolated and
        never leak into each other.  Expired and superseded entries are hidden
        unless explicitly requested.
        """
        checked = validate_scope(scope) if scope else None
        entries = sorted(self._read_all(), key=lambda e: e.created_at)
        result: list[TasteEntry] = []
        for entry in entries:
            if entry.status == "superseded" and not include_superseded:
                continue
            if entry.expired and not include_expired:
                continue
            if checked:
                if entry.scope == checked:
                    pass
                elif not strict and entry.scope == "global-user-taste":
                    pass
                else:
                    continue
            result.append(entry)
        return result

    def all_entries(self) -> list[TasteEntry]:
        return sorted(self._read_all(), key=lambda e: e.created_at)
