"""Normalize text that can arrive as a keyboard entry or a speech transcript."""

from __future__ import annotations

import re
import unicodedata

_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_SMALL = dict(
    zip(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ],
        range(20),
        strict=True,
    )
)
_TENS = dict(
    zip(
        ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"],
        range(20, 100, 10),
        strict=True,
    )
)
_CONTRACTIONS = re.compile(r"\b(can't|won't|what's|i'm)\b|n't\b")
_EXPANDED = {
    "can't": "cannot",
    "won't": "will not",
    "what's": "what is",
    "i'm": "i am",
    "n't": " not",
}


def normalized_words(text: str) -> list[str]:
    """Preserve word order and negation and reconcile common spoken and typed numbers."""
    text = unicodedata.normalize("NFKC", text).replace("’", "'")
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).casefold()
    text = _CONTRACTIONS.sub(lambda m: _EXPANDED[m[0]], text)
    words = _WORDS.findall(text)
    result: list[str] = []
    i = 0
    while i < len(words):
        word = words[i]
        if word in _TENS:
            number = _TENS[word]
            if i + 1 < len(words) and 0 < _SMALL.get(words[i + 1], 0) < 10:
                i += 1
                number += _SMALL[words[i]]
            result.append(str(number))
        elif word in _SMALL:
            result.append(str(_SMALL[word]))
        else:
            result.append(word)
        i += 1
    return result


_SPOKEN_EXTENSION = re.compile(
    r"(?:^|\s+)dot\s+([a-z0-9]{1,10}|[a-z0-9](?:[ .-]+[a-z0-9]){1,9})\.?$"
)


def filename_terms(query: str) -> tuple[list[str], str]:
    """Return name fragments and an optional literal extension for a file search."""
    query = unicodedata.normalize("NFKC", query).casefold().strip()
    query = _SPOKEN_EXTENSION.sub(lambda m: "." + re.sub(r"[ .-]", "", m[1]), query)
    suffix = re.search(r"\.([\w]+)$", query)
    stem = query[: suffix.start()] if suffix else query
    return normalized_words(stem), suffix[0] if suffix else ""
