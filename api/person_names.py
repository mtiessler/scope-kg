"""
Person display names.

About 1.5% of Person nodes store `name` surname-first ("Dalgaard Samir")
while `first_name` / `last_name` hold the parts ("Samir", "Dalgaard").

Two names are therefore kept apart:

- the *ranking key* is the stored label the API has always used
  (``coalesce(p.name, trim(first_name + ' ' + last_name), p.id)``). It is the
  alphabetical tie-break and the ``name`` field of ``PersonEvidence``, so the
  order and selection of answers do not depend on how a name is displayed;
- the *display name* is what a reader sees: fact strings, supporting paths,
  negative constraints and ``display_name``.
"""
from __future__ import annotations

from typing import Any, Optional


def _part(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def person_display_name(
    name: Any,
    first_name: Any,
    last_name: Any,
    fallback: Any,
) -> str:
    """
    Display name of a person, by a fixed rule:

    1. ``first_name last_name`` when both are present (non-blank);
    2. otherwise the stored ``name``;
    3. otherwise whichever of first and last name is present;
    4. otherwise ``fallback`` (the ranking key, which ends in the node id).

    Whitespace inside each part is collapsed. The ranking key is never
    derived from this value.
    """
    first = _part(first_name)
    last = _part(last_name)
    if first and last:
        return f"{first} {last}"
    stored = _part(name)
    if stored:
        return stored
    partial = first or last
    if partial:
        return partial
    return str(fallback)
