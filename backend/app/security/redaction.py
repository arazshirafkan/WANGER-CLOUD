"""Secret detection and redaction.

Pattern matching cannot catch every secret. It is a second line of defence: the first is that
credentials are never handed to agents or workspaces at all.
"""

import re

MASK = "[REDACTED]"

_TOKENS = [
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"sk-[A-Za-z0-9_\-]{20,}",
    r"AKIA[0-9A-Z]{16}",
    r"AIza[0-9A-Za-z_\-]{35}",
    r"xox[baprs]-[A-Za-z0-9\-]{10,}",
    r"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}",
    r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----[\s\S]*?(?:-----END (?:[A-Z]+ )*PRIVATE KEY-----|\Z)",
]
_TOKEN_RE = re.compile("|".join(f"(?:{p})" for p in _TOKENS))
_URL_CREDENTIAL_RE = re.compile(r"(?P<pre>[a-z][a-z0-9+.\-]*://[^\s:/@]*:)(?P<secret>[^\s@/]+)(?=@)", re.I)
_AUTH_HEADER_RE = re.compile(r"(?P<pre>\b(?:bearer|basic)\s+)(?P<secret>[A-Za-z0-9._~+/\-]{12,}=*)", re.I)
_ASSIGNMENT_RE = re.compile(
    r"(?P<pre>[\w\-]*(?:password|passwd|secret|token|api[_\-]?key|private[_\-]?key|access[_\-]?key)[\w\-]*"
    r"[\"']?\s*[:=]\s*[\"']?)(?P<secret>[^\s\"',;]{6,})",
    re.I,
)


def redact(text: str, known: tuple[str, ...] = ()) -> str:
    for value in known:
        if len(value) >= 6:
            text = text.replace(value, MASK)
    text = _TOKEN_RE.sub(MASK, text)
    for pattern in (_URL_CREDENTIAL_RE, _AUTH_HEADER_RE, _ASSIGNMENT_RE):
        text = pattern.sub(lambda m: m.group("pre") + MASK, text)
    return text


def redact_value(value):
    """Redact strings anywhere inside a JSON-like structure."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(v) for v in value]
    return value


def contains_secret(text: str) -> bool:
    """High-confidence token formats only, used to block commits without drowning users in noise."""
    return bool(_TOKEN_RE.search(text))
