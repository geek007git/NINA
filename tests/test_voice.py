from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import FakeHttp, run
from nina import compat, providers, runtime, windows
from nina.agent import ToolDeps, build_tools
from nina.config import Settings, load_settings
from nina.errors import ConfigError
from nina.memory import NullMemoryStore


def test_pipeline_and_realtime_route_turn_timing_to_the_right_component(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = load_settings({"NINA_TURN_PAUSE_MS": "900"}, require_credentials=False)
    monkeypatch.setattr(compat, "load_realtime_model_cls", lambda: lambda **kw: kw)
    monkeypatch.setattr(compat, "google_turn_config", lambda ms: {"silence_duration_ms": ms})
    kwargs = providers.build_session_kwargs(settings, "voice instructions")
    assert kwargs["turn_handling"] == {"turn_detection": "realtime_llm"}
    assert kwargs["llm"]["realtime_input_config"]["silence_duration_ms"] == 900
    assert kwargs["llm"]["instructions"] == "voice instructions"
    inference = SimpleNamespace(STT=lambda *a, **kw: (a, kw), LLM=str, TTS=str)
    monkeypatch.setattr(compat, "load_inference", lambda: inference)
    settings = replace(settings, model=replace(settings.model, provider="pipeline"))
    kwargs = providers.build_session_kwargs(settings, "voice instructions")
    assert kwargs["turn_handling"]["endpointing"] == {
        "mode": "dynamic",
        "min_delay": 0.9,
        "max_delay": 3.0,
    }
    assert kwargs["llm"] == settings.model.llm_model
    with pytest.raises(ConfigError, match="NINA_TURN_PAUSE_MS"):
        load_settings({"NINA_TURN_PAUSE_MS": "0"}, require_credentials=False)


def test_custom_model_endpoint_keeps_the_speech_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = load_settings(
        {
            "NINA_PROVIDER": "pipeline",
            "NINA_LLM_BASE_URL": "https://example.org/v1",
            "NINA_LLM_MODEL": "custom",
            "NINA_LLM_API_KEY": "test-value",
        },
        require_credentials=False,
    )
    monkeypatch.setattr(compat, "load_compatible_llm", lambda **kw: kw)
    monkeypatch.setattr(
        compat,
        "load_inference",
        lambda: SimpleNamespace(STT=lambda model, **kw: {"model": model, **kw}, TTS=str),
    )
    kwargs = providers.build_session_kwargs(settings, "voice instructions")
    assert kwargs["llm"] == {
        "model": "custom",
        "base_url": "https://example.org/v1",
        "api_key": "test-value",
    }
    assert kwargs["tts"] == settings.model.tts_model
    assert kwargs["stt"]["language"] == settings.model.stt_language
    assert "test-value" not in str(settings.redacted())
    with pytest.raises(ConfigError, match="NINA_LLM_BASE_URL"):
        load_settings(
            {"NINA_LLM_BASE_URL": "https://key@example.org/v1"}, require_credentials=False
        )


def test_windows_voice_tools_use_the_local_dispatcher(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("nina.config.sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(compat, "load_function_tool", lambda: lambda fn: fn)
    monkeypatch.setattr(compat, "load_run_context", lambda: object)
    settings = load_settings(
        {
            "NINA_TOOLS": "windows",
            "NINA_WINDOWS_ACTIONS": "find_files,pc_health,chrome_search",
            "NINA_WINDOWS_SEARCH_ROOTS": str(tmp_path),
        },
        require_credentials=False,
    )
    deps = ToolDeps(settings, FakeHttp({}), NullMemoryStore(), local_console=True)
    tools = {tool.__name__: tool for tool in build_tools(deps)}
    assert set(tools) == {"find_files", "pc_health", "chrome_search"}
    (tmp_path / "notes.md").touch()
    assert "notes.md" in run(tools["find_files"](None, "notes dot m d"))
    monkeypatch.setattr(windows.desktop_apps, "chrome_search", lambda q: windows.DesktopResult(q))
    assert run(tools["chrome_search"](None, "C++ Essentials")) == "C++ Essentials"
    assert build_tools(replace(deps, local_console=False)) == []


@pytest.mark.parametrize(
    ("console", "fake", "expected"),
    [(True, True, True), (True, False, False), (False, True, False), (False, False, False)],
)
def test_worker_keeps_windows_actions_out_of_connected_rooms(
    monkeypatch: pytest.MonkeyPatch, console: bool, fake: bool, expected: bool
) -> None:
    monkeypatch.setattr("nina.config.sys", SimpleNamespace(platform="win32"))
    settings = load_settings(
        {
            "NINA_TOOLS": "windows",
            "NINA_GREET_ON_START": "false",
            "NINA_NOISE_CANCELLATION": "none",
        },
        require_credentials=False,
    )
    observed = {}

    class Session:
        async def start(self, *, room: Any, agent: Any, room_options: Any) -> None:
            observed["tools"] = agent.available_tools
            observed["video"] = room_options.video_input
            await agent.aclose()

    room_io = SimpleNamespace(RoomOptions=SimpleNamespace, AudioInputOptions=SimpleNamespace)
    monkeypatch.setattr(
        compat,
        "load_agents",
        lambda: SimpleNamespace(
            AgentSession=Session, WorkerOptions=SimpleNamespace, room_io=room_io
        ),
    )
    monkeypatch.setattr(runtime, "build_agent", lambda deps: deps)

    def provider(settings: Settings, instructions: str) -> dict[str, Any]:
        observed["instructions"] = instructions
        return {}

    monkeypatch.setattr(providers, "build_session_kwargs", provider)
    ctx = SimpleNamespace(room=SimpleNamespace(name="console-room"), is_fake_job=lambda: fake)
    run(runtime.build_worker_options(settings, local_console=console).entrypoint_fnc(ctx))
    assert ("windows" in observed["tools"]) == expected
    assert ("approved Windows" in observed["instructions"]) == expected
    assert observed["video"] is False
