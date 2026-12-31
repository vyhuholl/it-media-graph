"""Style checks for external-facing bot copy (`AGENTS.md` `### Bot texts`)."""

import re

from itgraph.bot.copy import (
    ABOUT_PROFILE,
    DESCRIPTION_PROFILE,
    PRIVACY_URL,
    TERMS_URL,
    all_admin_prose,
    all_buttons,
    all_prose,
)
from itgraph.bot.search import _LANG_CHOICES, _PERIOD_CHOICES, _SOURCE_CHOICES

_FORMAL_YOU = re.compile(
    r"\b(?:вы|вас|вам|вами|ваш|ваша|ваше|ваши|вашего|вашей|вашему|вашим|ваших|вашу)\b",
    re.IGNORECASE,
)
_INFORMAL_YOU = re.compile(
    r"\b(?:ты|тебя|тебе|тобой|твой|твоя|твоё|твое|твои|твоего|твоей|твоему|твоим|твоих|твою)\b",
    re.IGNORECASE,
)
_JARGON = re.compile(
    r"\b(?:embeddings?|vectors?|z-score|chunks?|utc|cosine)\b",
    re.IGNORECASE,
)
_TRAILING_PUNCT = (".", ",", "!", "?", ";", ":")
# The tags the copy module uses; everything else in angle brackets Telegram
# refuses as an unsupported tag, and the user gets no message at all.
_MARKUP = re.compile(r"</?(?:b|i|code|pre|a)>|<a href=\"[^\"<>]*\">")
_BARE_AMPERSAND = re.compile(r"&(?!(?:lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);)")


def _button_words(label: str) -> list[str]:
    # Leading emoji (non-word token) does not count as a word.
    parts = label.split()
    return parts[1:] if parts else []


def test_every_button_label_is_one_to_three_words_without_trailing_punct() -> (
    None
):
    labels = [
        *all_buttons(),
        *(f"{icon} {text}" for _, icon, text in _SOURCE_CHOICES),
        *(f"✅ {text}" for _, _, text in _SOURCE_CHOICES),
        *(f"{icon} {text}" for _, icon, text in _LANG_CHOICES),
        *(f"✅ {text}" for _, _, text in _LANG_CHOICES),
        *(f"{icon} {text}" for _, icon, text in _PERIOD_CHOICES),
        *(f"✅ {text}" for _, _, text in _PERIOD_CHOICES),
    ]
    for label in labels:
        words = _button_words(label)
        assert 1 <= len(words) <= 3, f"bad word count in {label!r}"
        assert not label.endswith(_TRAILING_PUNCT), (
            f"trailing punct in {label!r}"
        )


def test_no_formal_address_or_jargon_in_prose() -> None:
    for text in all_prose():
        assert _FORMAL_YOU.search(text) is None, f"formal address in {text!r}"
        assert _JARGON.search(text) is None, f"jargon in {text!r}"


def test_no_informal_address_in_admin_prose() -> None:
    for text in all_admin_prose():
        assert _INFORMAL_YOU.search(text) is None, (
            f"informal address in {text!r}"
        )


def test_every_prose_string_is_html_telegram_accepts() -> None:
    """The bot sends these with `parse_mode="HTML"`: a `<` that opens no tag
    Telegram knows, or a bare `&`, makes it refuse the whole message."""
    for text in (*all_prose(), *all_admin_prose()):
        bare = _MARKUP.sub("", text)
        assert "<" not in bare and ">" not in bare, text
        assert _BARE_AMPERSAND.search(bare) is None, text


def test_profile_texts_fit_botfather_limits_and_links() -> None:
    assert len(ABOUT_PROFILE) <= 120
    assert "terms.html" not in ABOUT_PROFILE
    assert "privacy.html" not in ABOUT_PROFILE
    assert len(DESCRIPTION_PROFILE) <= 512
    assert TERMS_URL in DESCRIPTION_PROFILE
    assert PRIVACY_URL in DESCRIPTION_PROFILE
