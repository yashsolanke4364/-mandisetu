"""Tamper-evident audit trail for selling transactions.

The problem statement asks for a *transparent* workflow.  A status field that
any process can quietly rewrite is not transparent; it is just a status field.

Every state change on an order appends an entry to a hash chain:

``entry_hash = SHA-256(seq ‖ timestamp ‖ actor ‖ action ‖ payload_hash ‖ prev_hash)``

Changing or deleting any historical entry changes its hash, which breaks every
later ``prev_hash`` link.  :func:`verify_chain` walks the chain and reports the
exact sequence number where it first fails, and the API exposes that so the
farmer's screen can show a live "audit trail intact" badge rather than asking
them to take the platform's word for it.

This is deliberately *tamper-evident*, not tamper-proof: a single server that
rewrites the whole chain can still produce a consistent one.  Making it
tamper-proof needs an external anchor (a co-signing FPO node or a periodic
public checkpoint); the hash chain is the honest building block for that, and
the limitation is stated in the UI rather than hidden behind blockchain
vocabulary.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.domain.models import Actor, ChainVerification, LedgerEntry

__all__ = ["GENESIS_HASH", "hash_payload", "append_entry", "verify_chain"]

GENESIS_HASH = "0" * 64
_SEPARATOR = "\x1f"  # ASCII unit separator: cannot occur in our field values


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_payload(payload: dict[str, Any]) -> str:
    """Stable hash of an arbitrary JSON-serialisable payload.

    Keys are sorted and separators fixed so that two logically identical
    payloads always hash identically, regardless of insertion order.
    """
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return _sha256(canonical)


def _entry_hash(
    *, seq: int, recorded_at: datetime, actor: str, actor_id: str, action: str,
    payload_hash: str, prev_hash: str,
) -> str:
    material = _SEPARATOR.join(
        (
            str(seq),
            recorded_at.isoformat(),
            actor,
            actor_id,
            action,
            payload_hash,
            prev_hash,
        )
    )
    return _sha256(material)


def append_entry(
    chain: Sequence[LedgerEntry],
    *,
    actor: Actor,
    actor_id: str,
    action: str,
    summary: str,
    payload: dict[str, Any],
    recorded_at: datetime,
) -> LedgerEntry:
    """Build the next entry for ``chain`` without mutating it.

    Args:
        chain: The existing entries, in sequence order.
        actor: Who performed the action.
        actor_id: Their identifier, for attribution.
        action: Machine-readable verb, e.g. ``"order.accepted"``.
        summary: One line a farmer can read.
        payload: Full details; only its hash is stored in the chain, so the
            entry stays small and free of personal data.
        recorded_at: Timestamp injected by the caller (never ``datetime.now()``
            here) so that the chain is reproducible in tests.

    Returns:
        The new :class:`LedgerEntry`, ready to append.
    """
    seq = len(chain) + 1
    prev_hash = chain[-1].entry_hash if chain else GENESIS_HASH
    payload_hash = hash_payload(payload)
    return LedgerEntry(
        seq=seq,
        recorded_at=recorded_at,
        actor=actor,
        actor_id=actor_id,
        action=action,
        summary=summary,
        payload_hash=payload_hash,
        prev_hash=prev_hash,
        entry_hash=_entry_hash(
            seq=seq,
            recorded_at=recorded_at,
            actor=actor.value,
            actor_id=actor_id,
            action=action,
            payload_hash=payload_hash,
            prev_hash=prev_hash,
        ),
    )


def verify_chain(chain: Sequence[LedgerEntry]) -> ChainVerification:
    """Recompute every link and report the first break, if any."""
    expected_prev = GENESIS_HASH
    for index, entry in enumerate(chain, start=1):
        if entry.seq != index or entry.prev_hash != expected_prev:
            return ChainVerification(valid=False, entries=len(chain), broken_at_seq=entry.seq)
        recomputed = _entry_hash(
            seq=entry.seq,
            recorded_at=entry.recorded_at,
            actor=entry.actor.value,
            actor_id=entry.actor_id,
            action=entry.action,
            payload_hash=entry.payload_hash,
            prev_hash=entry.prev_hash,
        )
        if recomputed != entry.entry_hash:
            return ChainVerification(valid=False, entries=len(chain), broken_at_seq=entry.seq)
        expected_prev = entry.entry_hash

    return ChainVerification(
        valid=True,
        entries=len(chain),
        head_hash=chain[-1].entry_hash if chain else GENESIS_HASH,
    )
