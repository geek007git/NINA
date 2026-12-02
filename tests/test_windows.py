from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nina import windows
from nina.__main__ import main
from nina.config import Settings, load_settings
from nina.errors import ConfigError, ToolError
from nina.language import filename_terms, normalized_words


def test_speech_and_keyboard_spellings() -> None:
    assert normalized_words("Don’t open TWENTY-one files") == normalized_words(
        "Do not open 21 files"
    )
    assert normalized_words("I'm on port eighty") == normalized_words("I am on port 80")
    assert filename_terms("budget twenty five dot P. D. F.") == filename_terms("Budget 25.PDF")
    assert filename_terms("dot x l s x") == ([], ".xlsx")


def test_search_ranks_exact_names_and_reports_display_limit(tmp_path: Path) -> None:
    root = tmp_path / "Documents"
    root.mkdir()
    for idx in range(8):
        (root / f"Copy of budget 25 ({idx}).pdf").touch()
    (root / "Budget 25.PDF").touch()
    (root / "Budget 25.pdf.bak").touch()
    (root / ".budget 25.pdf").touch()
    result = windows.find_files((root,), "budget twenty five dot p d f", "documents")
    assert result.data["match_count"] == 9
    assert len(result.data["matches"]) == 6
    assert result.data["matches"][0] == str(Path("Documents") / "Budget 25.PDF")
    assert not result.data["partial"]


def test_search_is_scoped_to_requested_folder(tmp_path: Path) -> None:
    roots = tuple(tmp_path / name for name in ("Desktop", "Downloads"))
    for root in roots:
        root.mkdir()
        (root / "Meeting.pdf").touch()
    result = windows.find_files(roots, ".pdf", "Downloads")
    assert result.data["matches"] == [str(Path("Downloads") / "Meeting.pdf")]
    with pytest.raises(ToolError, match="configured folder"):
        windows.find_files(roots, "Meeting", str(tmp_path))
    with pytest.raises(ToolError, match="file name"):
        windows.find_files(roots, "../outside")
    with pytest.raises(ToolError, match="access"):
        windows.find_files((tmp_path / "missing",), "Meeting")


def test_search_skips_directory_links_even_as_root(tmp_path: Path) -> None:
    root = tmp_path / "Documents"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.pdf").touch()
    link = root / "linked"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    assert not windows.find_files((root,), "private").data["matches"]
    with pytest.raises(ToolError, match="access"):
        windows.find_files((link,), "private")


def test_search_deadline_reports_partial(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    times = iter((1.0, 5.0))
    monkeypatch.setattr(windows.time, "monotonic", lambda: next(times))
    result = windows.find_files((tmp_path,), "missing")
    assert result.data["partial"]
    assert "partial search" in result.message


def test_approvals_are_local_and_exact(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("nina.config.sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    config = load_settings(
        {"NINA_WINDOWS_ACTIONS": "open_notepad", "NINA_WINDOWS_SEARCH_ROOTS": str(tmp_path)},
        require_credentials=False,
    )
    assert "windows" not in config.available_tools
    assert "windows" in config.tools_for_session(local_console=True)
    monkeypatch.setattr(windows, "_system_directory", lambda: tmp_path)
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: calls.append((argv, kw)))
    assert "Notepad" in windows.run_action(config.windows, "open_notepad").message
    assert calls[0][0] == [str(tmp_path / "notepad.exe")]
    assert calls[0][1]["cwd"] == tmp_path
    assert not calls[0][1].get("shell", False)
    for action in ("open_calculator", "cmd.exe", "open_notepad & echo hello"):
        with pytest.raises(ToolError, match="approvals"):
            windows.run_action(config.windows, action)
    with pytest.raises(ToolError, match="no arguments"):
        windows.run_action(config.windows, "open_notepad", query="an argument")
    assert len(calls) == 1

    with pytest.raises(ToolError, match="approvals"):
        windows.run_action(config.windows, "open_command_prompt")
    prompt_only = windows.WindowsSettings(actions=("open_command_prompt",))
    monkeypatch.setattr(subprocess, "CREATE_NEW_CONSOLE", 0x10, raising=False)
    with pytest.raises(ToolError, match="no arguments"):
        windows.run_action(prompt_only, "open_command_prompt", query="/c echo text")
    windows.run_action(prompt_only, "open_command_prompt")
    assert calls[-1][0] == [str(tmp_path / "cmd.exe"), "/d"]
    assert calls[-1][1]["creationflags"] == subprocess.CREATE_NEW_CONSOLE


def test_windows_config_validates_approvals_and_roots() -> None:
    with pytest.raises(ConfigError, match="NINA_WINDOWS_ACTIONS"):
        load_settings({"NINA_WINDOWS_ACTIONS": "run_anything"}, require_credentials=False)
    with pytest.raises(ConfigError, match="NINA_WINDOWS_SEARCH_ROOTS"):
        load_settings({"NINA_WINDOWS_SEARCH_ROOTS": "relative/path"}, require_credentials=False)
    with pytest.raises(ConfigError, match="NINA_DOWNLOAD_DIR"):
        load_settings({"NINA_DOWNLOAD_DIR": "relative/path"}, require_credentials=False)
    assert not load_settings({"NINA_TOOLS": "none"}, require_credentials=False).windows.actions
    assert not load_settings(
        {"NINA_WINDOWS_ACTIONS": "none"}, require_credentials=False
    ).windows.actions


def test_json_cli_can_be_used_without_voice_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    monkeypatch.setattr("nina.__main__._load_dotenv", lambda: None)
    for key in list(os.environ):
        if key.startswith(("NINA_", "LIVEKIT_", "GOOGLE_API_")):
            monkeypatch.delenv(key)
    monkeypatch.setattr(windows, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("NINA_WINDOWS_SEARCH_ROOTS", str(tmp_path))
    (tmp_path / "notes.md").touch()
    assert main(["windows", "list"]) == 0
    assert json.loads(capsys.readouterr().out)["actions"]["find_files"]["approved"]
    assert main(["windows", "find_files", "notes dot m d"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["match_count"] == 1
    assert main(["windows", "open_task_manager"]) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]


@pytest.mark.skipif(sys.platform != "win32", reason="uses native Windows diagnostics")
def test_native_health_and_power_diagnostics() -> None:
    policy = Settings().windows
    data = windows.run_action(policy, "pc_health").data
    assert 0 <= data["cpu_percent"] <= 100 and 0 <= data["memory_percent"] <= 100
    assert 0 <= data["disk_free_bytes"] <= data["disk_total_bytes"]
    assert data["uptime_seconds"] >= 0
    assert windows.run_action(policy, "power_plan").data["output"]
