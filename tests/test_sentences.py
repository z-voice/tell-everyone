"""Tests for the shared announce and repeat sentence definitions."""

from __future__ import annotations

import pytest

from custom_components.z_voice_tell_everyone.const import (
    ANNOUNCE_BARE_RE,
    ANNOUNCE_BARE_SENTENCES,
    ANNOUNCE_PREFIX_STEMS,
    ANNOUNCE_RE,
    ANNOUNCE_SENTENCES,
    CANCEL_RE,
    REPEAT_RE,
    REPEAT_SENTENCES,
    REPLY_BARE_RE,
    REPLY_BARE_TEMPLATES,
    REPLY_RE,
    REPLY_SENTENCES,
    REPLY_STEMS,
    expand_sentence_template,
)


def test_sentence_lists_match_documented_phrases() -> None:
    """The trigger sentence lists contain the documented templates."""
    assert ANNOUNCE_SENTENCES == [
        "announce {message}",
        "announce that {message}",
        "announce to everyone [that] {message}",
        "broadcast {message}",
        "broadcast that {message}",
        "broadcast to everyone [that] {message}",
        "tell everyone [that] {message}",
        "tell everybody [that] {message}",
        "make an announcement [that] {message}",
    ]
    assert REPEAT_SENTENCES == [
        "repeat",
        "repeat that",
        "say that again",
        "can you repeat that",
        "what did they say",
        "what was that [again]",
        "repeat the announcement",
        "repeat the last announcement",
        "what was the announcement",
        "play the announcement again",
    ]


def test_reply_sentence_lists_match_documented_phrases() -> None:
    """The reply sentence lists contain the documented templates."""
    assert REPLY_SENTENCES == [
        "reply [that] {message}",
        "reply with {message}",
        "send a reply [that] {message}",
        "send a reply with {message}",
    ]
    assert REPLY_BARE_TEMPLATES == ["reply [that|with]", "send a reply [that|with]"]
    assert "reply with" in expand_sentence_template(REPLY_BARE_TEMPLATES[0])


@pytest.mark.parametrize("template", REPLY_SENTENCES)
def test_every_reply_sentence_matches_reply_re(template: str) -> None:
    """Every reply template matches the reply regex after filling the wildcard."""
    literal = template.replace("{message}", "I'll be right down")
    assert REPLY_RE.search(literal)
    for phrase in expand_sentence_template(literal):
        assert REPLY_RE.search(phrase), phrase


@pytest.mark.parametrize("template", REPLY_BARE_TEMPLATES)
def test_every_reply_bare_template_matches_bare_re(template: str) -> None:
    """Every expansion of a bare reply template matches the bare reply regex."""
    for phrase in expand_sentence_template(template):
        assert REPLY_BARE_RE.search(phrase), phrase
        assert REPLY_BARE_RE.search(f"{phrase}?"), phrase


@pytest.mark.parametrize(
    "text",
    [
        ", reply I'll be right down",
        "REPLY: on my way",
        "reply that we are leaving",
        "reply with dinner is ready",
        "send a reply to the kitchen",
    ],
)
def test_reply_separators_and_case_are_accepted(text: str) -> None:
    """Leading comma/space, separators after the prefix, and case are accepted."""
    assert REPLY_RE.search(text)


@pytest.mark.parametrize(
    "text",
    [
        "replying later",
        "reply's fine",
        "send a replyish thing",
        "turn on the kitchen light",
    ],
)
def test_non_reply_phrases_are_not_matched(text: str) -> None:
    """Partial words and possessive forms are not reply prefixes."""
    assert REPLY_RE.search(text) is None
    assert REPLY_BARE_RE.search(text) is None


@pytest.mark.parametrize("stem", REPLY_STEMS)
def test_every_reply_stem_matches_bare_re(stem: str) -> None:
    """A reply stem alone, optionally with 'that'/'with' and punctuation, is bare."""
    for text in (
        stem,
        f"  {stem}  ",
        f"{stem}.",
        f"{stem}!",
        f"{stem.upper()} that",
        f"{stem} WITH?",
    ):
        assert REPLY_BARE_RE.search(text), text


@pytest.mark.parametrize(
    "text",
    [
        "reply I'll be right down",
        "reply with dinner is ready",
        "send a reply that we are leaving",
        "replying later",
        "turn on the kitchen light",
    ],
)
def test_bare_re_rejects_replies_with_a_message(text: str) -> None:
    """A bare reply stem followed by a message is not a bare reply."""
    assert REPLY_BARE_RE.search(text) is None


@pytest.mark.parametrize("template", ANNOUNCE_SENTENCES)
def test_every_announce_sentence_matches_announce_re(template: str) -> None:
    """Every announce template matches the announce regex after filling the wildcard."""
    literal = template.replace("{message}", "dinner is ready")
    assert ANNOUNCE_RE.search(literal)
    for phrase in expand_sentence_template(literal):
        assert ANNOUNCE_RE.search(phrase), phrase


@pytest.mark.parametrize("template", REPEAT_SENTENCES)
def test_every_repeat_sentence_expansion_matches_repeat_re(template: str) -> None:
    """Every concrete expansion of a repeat template matches the repeat regex."""
    for phrase in expand_sentence_template(template):
        assert REPEAT_RE.search(phrase), phrase
        assert REPEAT_RE.search(f"{phrase}."), phrase
        assert REPEAT_RE.search(f"{phrase}!"), phrase
        assert REPEAT_RE.search(f"{phrase}?"), phrase


@pytest.mark.parametrize(
    "text",
    [
        "turn on the kitchen light",
        "what's the weather",
        "announcements are boring",
        "tell everybody's friends",
    ],
)
def test_non_announce_phrases_are_not_matched(text: str) -> None:
    """Ordinary phrases and partial words are not announce or repeat commands.

    Boundary rule: a prefix counts only at the start of the transcript and must
    be followed by end of input, whitespace, or punctuation -- never a word
    character or an apostrophe. Thus "announcements" fails the boundary after
    "announce", and possessive "tell everybody's" fails because the apostrophe
    is not a separator.
    """
    assert ANNOUNCE_RE.search(text) is None
    assert REPEAT_RE.search(text) is None


@pytest.mark.parametrize(
    "text",
    [
        ", announce dinner is ready",
        "ANNOUNCE: dinner is ready",
        "tell everybody, dinner is ready",
        "broadcast to everyone that dinner is ready",
    ],
)
def test_announce_separators_and_case_are_accepted(text: str) -> None:
    """Leading comma/space, separators after the prefix, and case are accepted."""
    assert ANNOUNCE_RE.search(text)


def test_announce_bare_sentences_cover_each_stem() -> None:
    """The bare trigger sentences contain exactly one entry per prefix stem."""
    assert set(ANNOUNCE_BARE_SENTENCES) == {stem for stem, _optional_that in ANNOUNCE_PREFIX_STEMS}


@pytest.mark.parametrize("stem", ANNOUNCE_BARE_SENTENCES)
def test_every_bare_stem_matches_bare_re(stem: str) -> None:
    """A stem alone, optionally with 'that' and punctuation, is a bare announce."""
    for text in (
        stem,
        f"  {stem}  ",
        f"{stem}.",
        f"{stem}!",
        f"{stem.upper()} that",
        f"{stem} THAT?",
    ):
        assert ANNOUNCE_BARE_RE.search(text), text


@pytest.mark.parametrize(
    "text",
    [
        "tell everyone dinner is ready",
        "announce that dinner is ready",
        "broadcast to everyone that we are leaving",
        "announcements are boring",
        "turn on the kitchen light",
    ],
)
def test_bare_re_rejects_announcements_with_a_message(text: str) -> None:
    """A bare prefix with a message is not a bare announce."""
    assert ANNOUNCE_BARE_RE.search(text) is None


@pytest.mark.parametrize(
    "phrase",
    ["cancel", "never mind", "nevermind", "stop", "forget it", "nothing"],
)
def test_cancel_re_matches_cancel_phrases(phrase: str) -> None:
    """Each cancel phrase matches case-insensitively with surrounding punctuation."""
    for text in (phrase, f" {phrase} ", f"{phrase}!", phrase.upper()):
        assert CANCEL_RE.search(text), text


@pytest.mark.parametrize(
    "text",
    [
        "cancel that",
        "please stop",
        "nothing much",
        "never mind the rest",
        "tell everyone stop",
    ],
)
def test_cancel_re_rejects_longer_utterances(text: str) -> None:
    """Cancel phrases only match when they are the whole utterance."""
    assert CANCEL_RE.search(text) is None
