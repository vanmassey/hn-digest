from __future__ import annotations

import re
from typing import Any

# Public story text can contain accidental credentials. These deliberately
# narrow patterns cover common key formats without claiming to be a secret scanner.
_SECRET_PATTERNS = (
    re.compile(r"\bAKID[A-Za-z0-9]{32}\b", re.IGNORECASE),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{35}\b"),
)
_REDACTED = "[redacted credential]"


def redact_text(value: str) -> str:
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub(_REDACTED, value)
    return value


def redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    return value
