"""Local Windows actions shared by the voice console and the JSON CLI."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ToolError
from .language import filename_terms, normalized_words

_APPS = {
    "open_calculator": ("Calculator", "calc.exe"),
    "open_notepad": ("Notepad", "notepad.exe"),
    "open_explorer": ("File Explorer", "explorer.exe"),
    "open_task_manager": ("Task Manager", "Taskmgr.exe"),
}
_DIAGNOSTICS = {
    "power_plan": ("Read the active Windows power plan.", "powercfg.exe", ("/getactivescheme",)),
    "hostname": ("Read the computer name.", "hostname.exe", ()),
}
ACTION_HELP = {
    "pc_health": "Check this PC's CPU, memory, system drive, uptime and battery.",
    "find_files": "Find files by name in the owner's configured Windows folders.",
    "open_command_prompt": "Open an interactive Command Prompt for the owner to type in.",
    **{key: desc for key, (desc, _, _) in _DIAGNOSTICS.items()},
    **{key: f"Launch {label} on this PC." for key, (label, _) in _APPS.items()},
}
DEFAULT_ACTIONS = ("pc_health", "find_files", "power_plan", "open_calculator", "open_notepad")


def _user_folders() -> tuple[Path, ...]:
    return tuple(Path.home() / name for name in ("Desktop", "Documents", "Downloads"))


@dataclass(frozen=True, slots=True)
class WindowsSettings:
    actions: tuple[str, ...] = DEFAULT_ACTIONS
    roots: tuple[Path, ...] = field(default_factory=_user_folders)


@dataclass
class DesktopResult:
    message: str
    data: dict[str, Any] = field(default_factory=dict)


def _system_directory() -> Path:
    # Ask Windows so the working directory and PATH cannot select the executable.
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))  # type: ignore[attr-defined]
    if not 0 < size < len(buffer):
        raise ToolError("Windows could not locate its system directory.")
    return Path(buffer.value)


def _pc_health() -> DesktopResult:
    try:
        import psutil
    except ImportError as exc:
        raise ToolError("Install psutil to enable Windows health checks.") from exc

    system_drive = _system_directory().anchor
    disk = shutil.disk_usage(system_drive)
    cpu = psutil.cpu_percent(interval=0.2)
    memory = psutil.virtual_memory().percent
    uptime = max(0, int(time.time() - psutil.boot_time()))
    free_gib = disk.free / (1024**3)
    hours, minutes = divmod(uptime // 60, 60)
    message = (
        f"CPU is at {cpu:g} percent and memory is at {memory:g} percent. "
        f"The system drive has {free_gib:.1f} gibibytes free. "
        f"Uptime is {hours} hours and {minutes} minutes."
    )
    battery = psutil.sensors_battery()
    data = {
        "cpu_percent": cpu,
        "memory_percent": memory,
        "drive": system_drive,
        "disk_free_bytes": disk.free,
        "disk_total_bytes": disk.total,
        "uptime_seconds": uptime,
        "battery_percent": None if battery is None else battery.percent,
        "plugged_in": None if battery is None else battery.power_plugged,
    }
    if battery is not None:
        message += f" Battery is at {battery.percent:g} percent."
    else:
        message += " Windows reports no battery reading."
    return DesktopResult(message, data)


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _skip(info: os.stat_result) -> bool:
    hidden = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    return _is_link(info) or bool(getattr(info, "st_file_attributes", 0) & hidden)


def find_files(roots: tuple[Path, ...], query: str, folder: str = "") -> DesktopResult:
    """Search names breadth-first, keeping both work and the spoken result bounded."""
    if len(query) > 160 or any(char in query for char in r'\/:*?"<>|'):
        raise ToolError("Give me a file name or a few words from it.")
    terms, suffix = filename_terms(query)
    if not terms and not suffix:
        raise ToolError("What file name or extension should I look for?")
    selected = [r for r in roots if not folder or r.name.casefold() == folder.strip().casefold()]
    if not selected:
        raise ToolError("Choose a configured folder: " + ", ".join(r.name for r in roots) + ".")

    queue: deque[tuple[Path, Path]] = deque()
    incomplete = False
    for root in selected:
        try:
            # Check from the drive to the root before opening any redirected folder.
            if (
                any(_is_link(p.lstat()) for p in (*reversed(root.parents), root))
                or not root.is_dir()
            ):
                incomplete = True
                continue
            queue.append((root, root))
        except OSError:
            incomplete = True
    if not queue:
        raise ToolError("I couldn't access those search folders. Check NINA_WINDOWS_SEARCH_ROOTS.")

    best: list[tuple[int, str, str]] = []
    match_count = 0
    seen: set[Path] = set()
    examined = 0
    phrase = " ".join(terms)
    deadline = time.monotonic() + 3
    while queue:
        if time.monotonic() >= deadline or examined >= 20_000:
            incomplete = True
            break
        root, directory = queue.popleft()
        if directory in seen:
            continue
        seen.add(directory)
        try:
            if _skip(directory.lstat()):
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    examined += 1
                    if examined > 20_000 or time.monotonic() >= deadline:
                        incomplete = True
                        queue.clear()
                        break
                    if entry.name.startswith("."):
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if _skip(info):
                        continue
                    path = Path(entry.path)
                    if stat.S_ISDIR(info.st_mode):
                        queue.append((root, path))
                        continue
                    name = unicodedata.normalize("NFKC", entry.name).casefold()
                    if not stat.S_ISREG(info.st_mode) or not name.endswith(suffix):
                        continue
                    stem = " ".join(normalized_words(Path(name).stem))
                    # Match extensions too when the speaker says "budget PDF" without "dot".
                    searchable = stem + " " + Path(name).suffix.lstrip(".")
                    if all(term in searchable for term in terms):
                        match_count += 1
                        priority = 0 if stem == phrase else 1 if stem.startswith(phrase) else 2
                        relative = str(Path(root.name) / path.relative_to(root))
                        best.append((priority, relative.casefold(), relative))
                        best.sort()
                        del best[6:]
        except OSError:
            incomplete = True
    matches = [path for _, _, path in best]
    message = "Found " + ", ".join(matches) + "." if matches else "I found no matching file names."
    if match_count > len(matches):
        message += f" Showing six of {match_count} matches."
    if incomplete:
        message += " That was a partial search."
    return DesktopResult(
        message, {"matches": matches, "match_count": match_count, "partial": incomplete}
    )


def _utility(action: str) -> DesktopResult:
    system = _system_directory()
    if action == "open_command_prompt":
        subprocess.Popen(
            [str(system / "cmd.exe"), "/d"],
            cwd=Path.home(),
            creationflags=subprocess.CREATE_NEW_CONSOLE,  # type: ignore[attr-defined]
        )
        return DesktopResult(
            "I sent the launch request for Command Prompt.", {"app": "Command Prompt"}
        )
    if action in _APPS:
        label, exe = _APPS[action]
        directory = system.parent if exe == "explorer.exe" else system
        subprocess.Popen(
            [str(directory / exe)],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return DesktopResult(f"I sent the launch request for {label}.", {"app": label})
    _, exe, args = _DIAGNOSTICS[action]
    output = subprocess.run(
        [str(system / exe), *args],
        cwd=system,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=5,
        encoding="oem",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
    ).stdout.strip()
    if not output:
        raise ToolError("Windows returned no result for that diagnostic.")
    plan = re.search(r"\((.+)\)\s*$", output) if action == "power_plan" else None
    message = f"The active power plan is {plan[1]}." if plan else output
    return DesktopResult(message, {"output": output})


def run_action(
    policy: WindowsSettings, action: str, *, query: str = "", folder: str = ""
) -> DesktopResult:
    """Dispatch an approved action under the local user's Windows account."""
    if sys.platform != "win32":
        raise ToolError("Windows actions need a local Windows session.")
    if action not in ACTION_HELP or action not in policy.actions:
        raise ToolError("That action is outside the local NINA_WINDOWS_ACTIONS approvals.")
    if action != "find_files" and (query or folder):
        raise ToolError("That Windows action takes no arguments.")
    try:
        if action == "find_files":
            return find_files(policy.roots, query, folder)
        if action == "pc_health":
            return _pc_health()
        return _utility(action)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ToolError(f"Windows could not complete {action.replace('_', ' ')}.") from exc
