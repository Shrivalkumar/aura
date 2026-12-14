"""Sensitive-data guard: memory must never persist secrets, credentials or card numbers."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from app.core.errors import ValidationFailure
from app.observability.logging import redact_text

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")),
    (
        "credential_assignment",
        re.compile(
            r"(?i)\b(?:password|passwd|pwd|passphrase|passcode|pin|api[ _-]?key|secret(?:[ _-]?key)?|"
            r"access[ _-]?token|auth[ _-]?token|refresh[ _-]?token|client[ _-]?secret|private[ _-]?key)\b"
            r"\s*(?:[:=]|=>)\s*\S+"
        ),
    ),
    (
        "credential_statement",
        re.compile(
            r"(?i)\b(?:my|the|our)\s+(?:\w+\s+)?(?:password|passwd|passphrase|passcode|pin|api[ _-]?key|"
            r"secret key|access token|ssn|social security number)\s+(?:is|was|=)\s+\S+"
        ),
    ),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{16,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("us_ssn", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")),
    ("url_credentials", re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s/:@]+:[^\s/@]+@", re.I)),
]

_CARD_CANDIDATE = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")


def luhn_valid(digits: str) -> bool:
    if not digits.isdigit():
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _card_numbers(text: str) -> Iterator[re.Match[str]]:
    for m in _CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"[ -]", "", m.group(0))
        if 13 <= len(digits) <= 19 and len(set(digits)) > 1 and luhn_valid(digits):
            yield m


def find_sensitive(text: str) -> list[str]:
    """Return the names of sensitive-data detectors that match ``text`` (never the matched values)."""
    hits: list[str] = []
    if redact_text(text) != text:
        hits.append("secret_token")
    for name, rx in _PATTERNS:
        if rx.search(text):
            hits.append(name)
    if any(True for _ in _card_numbers(text)):
        hits.append("payment_card")
    return hits


def redact_sensitive(text: str) -> str:
    """Mask everything ``find_sensitive`` would flag (for derived records such as episodic summaries)."""
    text = redact_text(text)
    for _name, rx in _PATTERNS:
        text = rx.sub("***REDACTED***", text)
    for m in reversed(list(_card_numbers(text))):
        text = text[: m.start()] + "***REDACTED***" + text[m.end() :]
    return text


def _iter_strings(value: Any, depth: int = 0) -> Iterator[str]:
    if depth > 8:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str):
                yield k
            yield from _iter_strings(v, depth + 1)
    elif isinstance(value, list | tuple | set):
        for v in value:
            yield from _iter_strings(v, depth + 1)


def ensure_not_sensitive(*values: Any, field: str = "memory") -> None:
    """Raise ``ValidationFailure`` if any string inside ``values`` looks like a secret."""
    found: set[str] = set()
    for v in values:
        for s in _iter_strings(v):
            found.update(find_sensitive(s))
    if found:
        raise ValidationFailure(
            f"Refusing to store {field}: it appears to contain sensitive data "
            "(credentials, secrets, private keys or payment card numbers).",
            details={"detectors": sorted(found)},
        )
