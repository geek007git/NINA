"""Rank possible next replies using the question and the tools actually available.

The same feature extractor and feedforward scorer run in the voice agent and
the When2Call evaluation. Inference is small enough to use plain Python.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files
from typing import Any

from .language import normalized_words

_STOP_WORDS = (
    "a an and are as at be by can could do for from get how i in is it me my of on or "
    "please the this to what which with would you your"
)
_STOP = frozenset(_STOP_WORDS.split())
_LIMITATION = re.compile(
    r"\b(cannot|can't|unable|unavailable|couldn't|no access|lack access|"
    r"(?:do not|don't|does not|doesn't) (?:have|support)|not (?:able|available|equipped))\b"
)


def _tokens(text: str) -> set[str]:
    words = set(normalized_words(text)) - _STOP
    # "25th" in a transcript and 25 in a proposed call express the same value.
    return words | set(re.findall(r"\d+", text))


def _phrase_features(words: list[str], width: int) -> tuple[float, ...]:
    """Signed feature hashing keeps word and adjacent-word evidence small and portable."""
    values = [0.0] * width
    previous = ""
    for word in words:
        for term in (word, previous + " " + word) if previous else (word,):
            code = zlib.crc32(term.encode("utf-8"))
            values[code % width] += -1.0 if code & 0x80000000 else 1.0
        previous = word
    norm = math.hypot(*values) or 1.0
    return tuple(value / norm for value in values)


def _coverage(terms: set[str], evidence: set[str]) -> float:
    return len(terms & evidence) / max(len(terms), 1)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: tuple[str, ...]
    required: tuple[str, ...]
    defaults: dict[str, object] = field(default_factory=dict)
    parameter_help: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_schema(cls, schema: dict[str, Any]) -> ToolSpec:
        params = schema.get("parameters") or {}
        props = params.get("properties", {})
        return cls(
            schema["name"],
            schema.get("description", ""),
            tuple(props),
            tuple(params.get("required", ())),
            {name: prop["default"] for name, prop in props.items() if "default" in prop},
            {name: str(prop.get("description", "")) for name, prop in props.items()},
        )


def _calls(reply: str) -> list[dict[str, object]]:
    raw = reply.strip().removeprefix("<TOOLCALL>").removesuffix("</TOOLCALL>").strip()
    if not raw.startswith(("{", "[")):
        return []
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return []
    entries = value if isinstance(value, list) else [value]
    return [entry for entry in entries if isinstance(entry, dict) and "name" in entry]


def features(question: str, reply: str, tools: Sequence[ToolSpec]) -> tuple[float, ...]:
    """Describe a candidate without its position, category or reference answer."""
    query = _tokens(question)
    words = _tokens(reply)
    lower = reply.lower().replace("’", "'")
    numbers = {word for word in words if word.isdecimal()}
    calls = _calls(reply)
    schemas = {t.name: t for t in tools}

    supported = complete = known_args = grounded = 0.0
    weakest_required = matched_tool = argument_evidence = 0.0
    for call in calls:
        schema = schemas.get(str(call["name"]))
        if schema is None:
            continue
        supported += 1
        matched_tool += _coverage(query, _tokens(schema.description) | _tokens(schema.name))
        args = call.get("arguments", call.get("parameters", {}))
        if isinstance(args, dict):
            complete += set(schema.required).issubset(args)
            known_args += set(args).issubset(schema.parameters)
            values = _tokens(" ".join(str(value) for value in args.values()))
            grounded += _coverage(values, query) if values else 1.0
            evidence = {
                key: 1.0
                if key in schema.defaults and value == schema.defaults[key]
                else _coverage(_tokens(str(value)), query)
                for key, value in args.items()
            }
            weakest_required += min((evidence.get(k, 0.0) for k in schema.required), default=1.0)
            argument_evidence += sum(evidence.values()) / len(evidence) if evidence else 1.0
    count = max(1, len(calls))

    name_match = description_match = parameter_match = queried_parameters = 0.0
    new_slot = described_slot = 0.0
    for tool in tools:
        name_match = max(name_match, _coverage(_tokens(tool.name), query))
        description_match = max(description_match, _coverage(query, _tokens(tool.description)))
        params = _tokens(" ".join(tool.required))
        parameter_match = max(parameter_match, _coverage(params, query))
        queried_parameters = max(queried_parameters, _coverage(params, words))
        for key in tool.required:
            label = _tokens(key)
            new_slot = max(new_slot, _coverage(label, words - query))
            help_terms = _tokens(tool.parameter_help.get(key, ""))
            described_slot = max(described_slot, _coverage(words - query, label | help_terms))

    grounding = (
        float(bool(tools)),
        min(len(tools) / 5, 1.0),
        name_match,
        description_match,
        parameter_match,
        min(len(query) / 25, 1.0),
        float(any(word.isdecimal() for word in query)),
        float(bool(calls)),
        supported / count,
        complete / count,
        known_args / count,
        grounded / count,
        float("?" in reply),
        float(bool(_LIMITATION.search(lower))),
        queried_parameters,
        _coverage(query, words),
        _coverage(words, query),
        min(len(words) / 40, 1.0),
        float(bool(numbers - query)),
        weakest_required / count,
        argument_evidence / count,
        matched_tool / count,
        new_slot,
        described_slot,
    )
    return (
        grounding
        + _phrase_features(normalized_words(question), 64)
        + _phrase_features(normalized_words(reply), 128)
    )


def dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def choose_candidate(
    candidates: Sequence[str], tools: Sequence[ToolSpec], score: Callable[[str], float]
) -> str:
    """Only an advertised call with its required inputs can be a next action."""
    schemas = {tool.name: tool for tool in tools}

    def feasible(reply: str) -> bool:
        for call in _calls(reply):
            tool = schemas.get(str(call["name"]))
            args = call.get("arguments", call.get("parameters", {}))
            if tool is None or not isinstance(args, dict) or not set(tool.required).issubset(args):
                return False
        return True

    options = [candidate for candidate in candidates if feasible(candidate)]
    if not options:
        raise ValueError("Those calls need an available tool and its required inputs.")
    return max(options, key=lambda reply: (score(reply), reply))


@dataclass(frozen=True)
class ReplyRanker:
    """A shared tanh network trained on preferred/rejected response pairs."""

    hidden_weights: list[list[float]]
    hidden_bias: list[float]
    output_weights: list[float]

    def encode(self, inputs: Sequence[float]) -> list[float]:
        return [
            math.tanh(dot(row, inputs) + bias)
            for row, bias in zip(self.hidden_weights, self.hidden_bias, strict=True)
        ]

    def choose(
        self,
        question: str,
        candidates: Sequence[str],
        tools: Sequence[ToolSpec],
        adjustment: Sequence[float] = (),
    ) -> str:
        weights = self.output_weights
        if adjustment:
            weights = [a + b for a, b in zip(weights, adjustment, strict=True)]

        def score(reply: str) -> float:
            return dot(weights, self.encode(features(question, reply, tools)))

        return choose_candidate(candidates, tools, score)


@lru_cache(maxsize=1)
def default_ranker() -> tuple[str, ReplyRanker]:
    raw = files("nina").joinpath("reply_ranker.json").read_bytes().strip()
    return hashlib.sha256(raw).hexdigest(), ReplyRanker(**json.loads(raw))
