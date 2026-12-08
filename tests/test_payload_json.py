"""What a payload is written as when it holds a NUL character."""

import json

from itgraph.db.payload import dump

# The shape of a comment as YouTube sent one on 2026-12-08 — the text is
# invented — with the character PostgreSQL cannot hold, in a reply and under
# a key as well.
THREAD = {
    "id": "fakethread0001",
    "snippet": {"textDisplay": "fake\u0000comment"},
    "replies": ["a\u0000b", {"deep": "c\u0000"}],
    "a\u0000key": 1,
}


def test_a_nul_character_is_dropped_from_every_string() -> None:
    # What JSON writes for it, and PostgreSQL refuses as a whole.
    assert json.dumps(THREAD) == (
        '{"id": "fakethread0001", "snippet": {"textDisplay": "fake\\u0000comment"}, '
        '"replies": ["a\\u0000b", {"deep": "c\\u0000"}], "a\\u0000key": 1}'
    )
    assert dump(THREAD) == (
        '{"id": "fakethread0001", "snippet": {"textDisplay": "fakecomment"}, '
        '"replies": ["ab", {"deep": "c"}], "akey": 1}'
    )


def test_a_payload_without_one_is_written_as_json_writes_it() -> None:
    # A backslash and u0000 spelled out in the text is not the character, and
    # stays as it is.
    payload = {"id": "fake0001", "none": None, "text": "back\\u0000slash"}

    assert dump(payload) == json.dumps(payload)
    assert json.loads(dump(payload)) == payload


def test_none_and_an_empty_payload_are_written_as_json_writes_them() -> None:
    assert dump(None) == "null"
    assert dump({}) == json.dumps({})
    assert dump([]) == json.dumps([])
