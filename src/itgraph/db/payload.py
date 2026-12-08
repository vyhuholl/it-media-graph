"""How a payload is written as JSON: with no NUL character in it."""

import json
from typing import Any

__all__ = ["dump"]


def _without_nul(value: Any) -> Any:
    """The value again, every string in it without the NUL character."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {
            _without_nul(key): _without_nul(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    return value


def dump(value: Any) -> str:
    """The JSON text of a payload, as ``json.dumps`` writes it, with no NUL
    character in it.

    PostgreSQL's text cannot hold the character, and YouTube handed one
    over in a comment's text on 2026-12-08: the statement that carried it
    failed as a whole, and the refresh's run ended there. Every payload of
    every JSON column is written through here — ``Database`` hands this to
    the engine as its serializer — so the character is dropped from every
    string, keys included, and nothing else of what a platform said changes.

    The engine's serializer and not a column type's bind: on PostgreSQL's
    drivers a JSON type is replaced by the driver's own on its way to a
    statement, and a bind written on a subclass of it never runs.

    Written once, as any JSON is, and walked only where the text holds the
    character's escape: a backslash and ``u0000`` written out in a string
    produce the same escape twice over, and the walk leaves such a string
    as it is.
    """
    text = json.dumps(value)
    if "\\u0000" in text:
        text = json.dumps(_without_nul(value))
    return text
