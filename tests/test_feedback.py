from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from nina.feedback import FeedbackStore, last_exchange
from nina.ranking import ToolSpec, default_ranker


def test_packaged_ranker_uses_available_tools_and_ignores_candidate_order() -> None:
    _, ranker = default_ranker()
    weather = ToolSpec.from_schema(
        {
            "name": "get_weather",
            "description": "Get current weather conditions for a city.",
            "parameters": {
                "properties": {"location": {"type": "string"}},
                "required": ["location"],
            },
        }
    )
    question = "What is the current weather in Bengaluru?"
    call = '{"name":"get_weather","arguments":{"location":"Bengaluru"}}'
    missing = "I cannot check the current weather."
    assert ranker.choose(question, [missing, call], [weather]) == call
    assert ranker.choose(question, [call, missing], [weather]) == call
    assert ranker.choose(question, [call, missing], []) == missing
    with pytest.raises(ValueError, match="required inputs"):
        ranker.choose(
            question,
            ['{"name":"get_weather","arguments":{}}', call.replace("get_", "lookup_")],
            [weather],
        )


def test_retry_revision_and_concurrent_profiles(tmp_path: Path) -> None:
    path = tmp_path / "feedback.db"
    profile = FeedbackStore(path, "Shan", "v1")
    assert profile.adjustment(2) == []
    profile.record("turn", [0.1, -0.2])
    profile.record("turn", [0.1, -0.2])
    assert profile.adjustment(2) == [0.1, -0.2]
    profile.record("turn", [-0.1, 0.2])
    assert FeedbackStore(path, "Shan", "v1").adjustment(2) == [-0.1, 0.2]
    assert FeedbackStore(path, "Shan", "v2").adjustment(2) == [0.0, 0.0]
    other = FeedbackStore(path, "Rae", "v1")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: other.record(str(i), [0.125, 0.0]), range(8)))
    assert other.adjustment(2) == [1.0, 0.0]
    assert profile.adjustment(2) == [-0.1, 0.2]


def test_feedback_needs_a_completed_answer_to_a_user_question() -> None:
    greeting = SimpleNamespace(role="assistant", text_content="Hello!", id="intro")
    question = SimpleNamespace(role="user", text_content="What time is it?")
    partial = SimpleNamespace(role="assistant", text_content="It is", id="short", interrupted=True)
    assert last_exchange([greeting, question]) is None
    assert last_exchange([greeting, question, partial]) is None
