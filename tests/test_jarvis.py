from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from nina import windows
from nina.__main__ import main
from nina.config import load_settings
from nina.jarvis import FOLLOW_UP_SECONDS, Jarvis
from nina.persona import build_all


def test_only_an_addressed_turn_wakes_and_followups_expire(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [10.0]
    dialog = Jarvis(load_settings({}, require_credentials=False), clock=lambda: now[0])
    calls = []

    def run_action(policy: Any, action: str) -> windows.DesktopResult:
        calls.append(action)
        return windows.DesktopResult("ok", {"battery_percent": 91, "plugged_in": False})

    monkeypatch.setattr(windows, "run_action", run_action)
    for phrase in ("open calculator", "I told Jarvis to open calculator", "Jarvisian", ""):
        assert dialog.hear(phrase) is None
    assert dialog.hear("Hey, wait.") is None
    assert dialog.hear("Jarvis, open calculator.", confidence=0.4) is None
    assert dialog.hear("Hey, Jarvis!") == "Yes, Shan?"
    # Even a slow spoken answer gives the user a full interval after playback.
    now[0] += FOLLOW_UP_SECONDS + 1
    dialog.reply_finished()
    assert dialog.hear("And the battery?") == "Battery at 91 percent, on battery power."
    assert calls == ["pc_health"]
    now[0] += FOLLOW_UP_SECONDS
    assert dialog.hear("open calculator") is None
    assert dialog.hear("Jarvis, don't open calculator.") == "Standing by."
    assert dialog.hear("open calculator") is None
    assert dialog.hear("Jarvis, open calculator and then open notepad.") != "ok"
    assert calls == ["pc_health"]
    assert dialog.hear("Jarvis, could you please launch the calculator?") == "ok"
    assert calls[-1] == "open_calculator"
    assert dialog.hear("Nina, stop listening.") == "Signing off."
    assert dialog.finished and dialog.hear("Jarvis, open calculator") is None


def test_briefing_uses_live_data_and_refreshes_followup(monkeypatch: pytest.MonkeyPatch) -> None:
    dialog = Jarvis(load_settings({"NINA_USER_NAME": "Rae"}, require_credentials=False))
    data = {
        "cpu_percent": 13,
        "memory_percent": 42,
        "disk_free_bytes": 80 * 1024**3,
        "battery_percent": None,
        "plugged_in": None,
        "uptime_seconds": 8100,
    }
    called = []

    def run_action(policy: Any, action: str) -> windows.DesktopResult:
        called.append(action)
        return windows.DesktopResult("health", data)

    monkeypatch.setattr(windows, "run_action", run_action)
    assert dialog.hear("Jarvis?") == "Yes, Rae?"
    report = dialog.hear("Status report.")
    assert report and "13 percent" in report and "80.0 gibibytes" in report
    data["cpu_percent"] = 21
    assert dialog.hear("What about the CPU?") == "CPU is at 21 percent."
    assert dialog.hear("And the battery?") == "Windows has no battery reading."
    assert called == ["pc_health"] * 3


def test_spoken_search_can_be_refined_and_recalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs, downloads = (tmp_path / name for name in ("Documents", "Downloads"))
    for folder in (docs, downloads):
        folder.mkdir()
        (folder / "budget.pdf").touch()
    monkeypatch.setattr(windows, "sys", type("Host", (), {"platform": "win32"}))
    settings = load_settings(
        {"NINA_WINDOWS_ACTIONS": "find_files", "NINA_WINDOWS_SEARCH_ROOTS": f"{docs};{downloads}"},
        require_credentials=False,
    )
    dialog = Jarvis(settings)
    assert dialog.hear("Jarvis, find a file") == "What file name should I look for?"
    assert "2 matches" in (dialog.hear("Budget dot P D F") or "")
    assert str(Path("Downloads") / "budget.pdf") in (dialog.hear("The second one.") or "")
    assert str(Path("Downloads") / "budget.pdf") in (dialog.hear("In Downloads instead.") or "")
    assert "don't have" in (dialog.hear("the second one") or "")
    assert "approvals" in (dialog.hear("Open Notepad") or "")
    assert dialog.hear("stand by") == "Standing by."
    assert dialog.hear("The first one.") is None
    assert "don't have" in (dialog.hear("Jarvis, the first one") or "")
    (docs / "open calculator.txt").touch()
    assert dialog.hear("Find a file") == "What file name should I look for?"
    assert dialog.hear("Jarvis, open calculator", confidence=0.4) is None
    assert "open calculator.txt" in (dialog.hear("open calculator", confidence=0.4) or "")


def test_text_cli_and_hosted_alias(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.setattr("nina.__main__._load_dotenv", lambda: None)
    monkeypatch.setenv("NINA_USER_NAME", "Rae")
    monkeypatch.setenv("NINA_WINDOWS_ACTIONS", "none")
    turns = iter(["help", "Jarvis", "help", "Stand by", "Jarvis, stop listening"])
    monkeypatch.setattr("builtins.input", lambda: next(turns))
    assert main(["jarvis", "--text"]) == 0
    out = capsys.readouterr().out
    assert out.count("Desktop actions are switched off") == 1
    assert "Yes, Rae?" in out and "Signing off." in out
    prompt, _ = build_all(load_settings({}, require_credentials=False))
    assert "addresses you as Jarvis" in prompt


@pytest.mark.skipif(sys.platform != "win32", reason="uses Windows desktop speech")
def test_synthesized_dialogue_without_a_microphone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clr = pytest.importorskip("clr")
    from nina.windows_speech import _ASSEMBLY, open_speech

    # Speech packages and COM activation are optional on headless Windows workers.
    try:
        clr.AddReference(_ASSEMBLY)
        from System.Speech.Recognition import SpeechRecognitionEngine
        from System.Speech.Synthesis import SpeechSynthesizer

        english = [
            r
            for r in SpeechRecognitionEngine.InstalledRecognizers()
            if r.Culture.TwoLetterISOLanguageName == "en"
        ]
        if not english:
            pytest.skip("no English desktop recognizer")
        SpeechRecognitionEngine(english[0]).Dispose()
        voice = SpeechSynthesizer()
        try:
            voices = [
                item.VoiceInfo.Name
                for item in voice.GetInstalledVoices()
                if item.Enabled and item.VoiceInfo.Culture.TwoLetterISOLanguageName == "en"
            ]
            if not voices:
                pytest.skip("no English desktop voice")
        finally:
            voice.Dispose()
    except Exception as exc:
        pytest.skip(f"desktop speech unavailable: {type(exc).__name__}")

    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "budget.pdf").touch()
    dialog = Jarvis(
        load_settings(
            {
                "NINA_WINDOWS_ACTIONS": "pc_health,find_files,open_app,volume,chrome_control",
                "NINA_WINDOWS_SEARCH_ROOTS": str(docs),
            },
            require_credentials=False,
        )
    )
    monkeypatch.setattr(
        windows.desktop_apps,
        "installed_app",
        lambda q, *, launch: windows.DesktopResult(f"Requested {q}" if launch else "Listed apps"),
    )
    monkeypatch.setattr(
        windows.desktop_media, "volume", lambda q: windows.DesktopResult(f"Volume {q}")
    )
    monkeypatch.setattr(
        windows.desktop_apps, "chrome_control", lambda q: windows.DesktopResult(f"Chrome {q}")
    )
    wave = str(tmp_path / "wake.wav")
    with open_speech(dialog) as audio:
        audio.speaker.SelectVoice(voices[0])
        for utterance, expected in (
            ("status report", None),
            ("Jarvis, status report.", "CPU at"),
            ("and the battery", "battery"),
            ("Jarvis, find a file", "What file name"),
            ("budget dot PDF", "budget.pdf"),
            ("Nina, open Word", "Requested Word"),
            ("volume down", "Volume down"),
            ("open a new tab", "Chrome new tab"),
            ("stand by", "Standing by"),
            ("status report", None),
            ("Jarvis, stop listening.", "Signing off"),
        ):
            audio.recognizer.SetInputToNull()
            audio.speaker.SetOutputToWaveFile(wave)
            audio.speaker.Speak(utterance)
            audio.speaker.SetOutputToNull()
            audio.recognizer.SetInputToWaveFile(wave)
            text = audio.listen()
            reply = dialog.hear(*text) if text else None
            if expected is None:
                assert reply is None
            else:
                assert reply and expected.casefold() in reply.casefold(), (utterance, text, reply)
                audio.speak(reply)
                dialog.reply_finished()
        assert dialog.finished
