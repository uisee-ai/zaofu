"""Pre-trial novelty rejection sampler for Offline RSI (AC-07, ShinkaEvolve).

Blocks duplicate, no-op, and near-duplicate skill/prompt/workflow proposals
*before* spending evaluation trial budget. Uses structural edit hashing plus
normalized word n-gram Jaccard similarity so semantically recycled proposals
are rejected deterministically.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

NOVELTY_SCHEMA = "rsi-novelty-check.v1"

_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9_./-]+")


def normalize_text(text: str) -> str:
    """Canonicalize text for structural comparison (whitespace + case folded)."""
    return _WHITESPACE_RE.sub(" ", str(text or "").strip().lower())


def content_digest(content: str) -> str:
    return hashlib.sha256(str(content or "").encode("utf-8")).hexdigest()


def normalized_content_digest(content: str) -> str:
    return hashlib.sha256(normalize_text(content).encode("utf-8")).hexdigest()


def edit_fingerprint(
    edits: Sequence[Mapping[str, Any]],
    *,
    candidate_content: str = "",
) -> str:
    """Hash normalized edit hunks (or normalized full content if no explicit edits)."""
    if edits:
        canonical_edits = [
            {
                "op": str(e.get("op") or e.get("kind") or "replace").strip().lower(),
                "old": normalize_text(str(e.get("old") or e.get("target") or "")),
                "new": normalize_text(str(e.get("new") or e.get("replacement") or "")),
            }
            for e in edits
            if isinstance(e, Mapping)
        ]
        raw = json.dumps(canonical_edits, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    else:
        raw = normalize_text(candidate_content)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _word_ngrams(text: str, *, n: int = 3) -> set[tuple[str, ...]]:
    tokens = _TOKEN_RE.findall(normalize_text(text))
    if not tokens:
        return set()
    if len(tokens) < n:
        return {tuple(tokens)}
    return {tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}


def ngram_jaccard_similarity(left: str, right: str, *, n: int = 3) -> float:
    """Compute word n-gram Jaccard similarity in ``[0.0, 1.0]``."""
    a = _word_ngrams(left, n=n)
    b = _word_ngrams(right, n=n)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return round(len(a & b) / len(a | b), 6)


def check_candidate_novelty(
    *,
    base_content: str,
    candidate_content: str,
    edits: Sequence[Mapping[str, Any]] = (),
    prior_contents: Sequence[str] = (),
    prior_digests: Sequence[str] = (),
    prior_edit_fingerprints: Sequence[str] = (),
    max_rejected_similarity: float = 0.96,
) -> dict[str, Any]:
    """Decide whether a proposed candidate is sufficiently novel to merit a trial."""
    cand_digest = content_digest(candidate_content)
    cand_norm_digest = normalized_content_digest(candidate_content)
    base_norm_digest = normalized_content_digest(base_content)
    fp = edit_fingerprint(edits, candidate_content=candidate_content)

    if cand_norm_digest == base_norm_digest:
        return {
            "schema_version": NOVELTY_SCHEMA,
            "novel": False,
            "reason": "noop_identical_to_base",
            "content_digest": cand_digest,
            "edit_fingerprint": fp,
            "max_prior_similarity": 1.0,
        }

    known_digests = {str(d) for d in prior_digests if d}
    if cand_digest in known_digests or cand_norm_digest in known_digests:
        return {
            "schema_version": NOVELTY_SCHEMA,
            "novel": False,
            "reason": "duplicate_content_digest",
            "content_digest": cand_digest,
            "edit_fingerprint": fp,
            "max_prior_similarity": 1.0,
        }

    known_fps = {str(item) for item in prior_edit_fingerprints if item}
    if edits and fp in known_fps:
        return {
            "schema_version": NOVELTY_SCHEMA,
            "novel": False,
            "reason": "duplicate_edit_fingerprint",
            "content_digest": cand_digest,
            "edit_fingerprint": fp,
            "max_prior_similarity": 1.0,
        }

    max_sim = 0.0
    for prior in prior_contents:
        if normalized_content_digest(prior) == cand_norm_digest:
            return {
                "schema_version": NOVELTY_SCHEMA,
                "novel": False,
                "reason": "duplicate_normalized_prior",
                "content_digest": cand_digest,
                "edit_fingerprint": fp,
                "max_prior_similarity": 1.0,
            }
        sim = ngram_jaccard_similarity(candidate_content, prior)
        if sim > max_sim:
            max_sim = sim

    if prior_contents and max_sim >= max_rejected_similarity:
        return {
            "schema_version": NOVELTY_SCHEMA,
            "novel": False,
            "reason": "near_duplicate_of_prior_candidate",
            "content_digest": cand_digest,
            "edit_fingerprint": fp,
            "max_prior_similarity": max_sim,
        }

    return {
        "schema_version": NOVELTY_SCHEMA,
        "novel": True,
        "reason": "novel_candidate",
        "content_digest": cand_digest,
        "edit_fingerprint": fp,
        "max_prior_similarity": max_sim,
    }


__all__ = [
    "NOVELTY_SCHEMA",
    "check_candidate_novelty",
    "content_digest",
    "edit_fingerprint",
    "ngram_jaccard_similarity",
    "normalize_text",
    "normalized_content_digest",
]
