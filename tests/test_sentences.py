"""Tests for the shared announce and repeat sentence definitions."""

from __future__ import annotations

import pytest

from custom_components.z_voice_tell_everyone.const import (
    ANNOUNCE_RE,
    ANNOUNCE_SENTENCES,
    REPEAT_RE,
    REPEAT_SENTENCES,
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
