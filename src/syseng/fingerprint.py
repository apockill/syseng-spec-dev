"""Fingerprints of a spec item's meaning (MODEL-24, DR-5).

A fingerprint covers what the engineer approves: the statement and the prose that gives it
meaning. It leaves out links the checker verifies by itself, such as test links and
related code (MODEL-31), so re-pointing a test never un-approves a requirement.

A verification item's fingerprint covers the requirements it verifies, by ID. Each is taken by the first ID it had, so
moving a requirement to another element leaves the fingerprint of what verifies it as it was (MODEL-48).

A constraint covers its element and everything under it, so the element is part of what it means (MODEL-52). On the root
it covers everything, and its text says all there is to say.
"""

import hashlib

from syseng.model import Spec

MEANING_FIELDS = {
    "need": ("text", "context"),
    "system": ("text",),
    "constraint": ("text",),
    "requirement": ("text",),
    "vi": ("description", "method", "technique", "verifies"),
    "decision": ("title", "status", "context", "decision", "alternatives", "consequences"),
    "element": ("title", "purpose", "parent", "depends_on"),
}


def _normalize(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return " ".join(str(value).split())


def of(spec: Spec, kind: str, data: dict) -> str:
    if kind == "vi":
        data = {**data, "verifies": [spec.known_as(str(i))[0] for i in data.get("verifies") or []]}
    canonical = "\n".join(f"{f}: {_normalize(data.get(f))}" for f in MEANING_FIELDS[kind])
    home = spec.elements.get(str(data.get("id")).rsplit("-", 1)[0]) if kind == "constraint" else None
    if home is not None and home.parent:
        canonical += f"\ncovers: {home.id}"
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


def summary(kind: str, data: dict) -> str:
    """The short text an approval record keeps, so a reviewer sees what was approved."""
    if kind == "decision":
        return f"{data.get('title', '')}: {_normalize(data.get('decision'))}"
    if kind == "element":
        return f"{data.get('title', '')}: {_normalize(data.get('purpose'))}"
    if kind == "vi":
        return _normalize(data.get("description"))
    return _normalize(data.get("text"))
