"""Local Windows actions shared by the voice console and the JSON CLI."""

from __future__ import annotations

import asyncio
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
from threading import Event

from . import desktop_apps, desktop_media, desktop_wireless, downloads
from .desktop_common import DesktopResult as DesktopResult
from .errors import ToolError
from .language import filename_terms, normalized_words

_APPS = {
    "open_calculator": ("Calculator", "calc.exe"),
    "open_notepad": ("Notepad", "notepad.exe"),
    "open_explorer": ("File Explorer", "explorer.exe"),
    "open_task_manager": ("Task Manager", "Taskmgr.exe"),
    "open_device_manager": ("Device Manager", "mmc.exe"),
}
_DIAGNOSTICS = {
    "power_plan": ("Read the active Windows power plan.", "powercfg.exe", ("/getactivescheme",)),
    "hostname": ("Read the computer name.", "hostname.exe", ()),
}
QUERY_ACTIONS = {
    "list_apps": "List installed apps. Pass an empty string or part of a name.",
    "open_app": "Launch an installed Windows app by its Start menu name, such as Word or VS Code.",
    "switch_app": "Bring an existing app to the front by app name or window title.",
    "chrome_open": "Open an HTTP or HTTPS URL in the owner's regular Chrome profile.",
    "chrome_search": "Search Google in Chrome for the given words.",
    "chrome_link": "Follow a visible link or activate a download button in Chrome by its label.",
    "chrome_control": "Control foreground Chrome with scroll down, scroll up, back, forward, "
    "refresh, new tab, next tab or previous tab.",
    "download_file": "Save a direct HTTP or HTTPS URL to Downloads. Preserve case.",
    "wifi_connect": "Connect by Wi-Fi network name (SSID). Windows handles credentials.",
    "bluetooth_connect": "Pair or reconnect a Bluetooth device by its displayed name.",
    "volume": "Set output volume with get, up, down, mute, unmute or a percentage from 0 to 100.",
    "play_music": "Play by title or artist. Search the Music folder, then YouTube Music.",
    "media_control": "Choose play, pause, next or previous for the current player.",
    "device_settings": "Open Windows settings for devices, printers, Bluetooth, Wi-Fi or sound.",
}
_RADIO_LISTS = {
    "wifi_networks": "List nearby Wi-Fi networks and saved Wi-Fi profiles.",
    "bluetooth_devices": "Discover paired and nearby Bluetooth devices.",
}
ACTION_HELP = {
    "pc_health": "Check this PC's CPU, memory, system drive, uptime and battery.",
    "find_files": "Find files by name in the owner's configured Windows folders.",
    "open_command_prompt": "Open an interactive Command Prompt for the owner to type in.",
    "chrome_links": "List visible links and download buttons in the foreground Chrome page.",
    **QUERY_ACTIONS,
    **_RADIO_LISTS,
    **{key: desc for key, (desc, _, _) in _DIAGNOSTICS.items()},
    **{key: f"Launch {label} on this PC." for key, (label, _) in _APPS.items()},
}
DEFAULT_ACTIONS = (
    "pc_health",
    "find_files",
    "power_plan",
    "open_calculator",
    "open_notepad",
    "open_device_manager",
    "chrome_links",
    *QUERY_ACTIONS,
    *_RADIO_LISTS,
)


def _user_folders() -> tuple[Path, ...]:
    return tuple(Path.home() / name for name in ("Desktop", "Documents", "Downloads"))


def _known_folder(label: str, value: str) -> Path:
    if os.name == "nt" and sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                path = Path(os.path.expandvars(winreg.QueryValueEx(key, value)[0]))
                if path.is_absolute():
                    return path
        except OSError:
            pass
    return Path.home() / label


@dataclass(frozen=True, slots=True)
class WindowsSettings:
    actions: tuple[str, ...] = DEFAULT_ACTIONS
    roots: tuple[Path, ...] = field(default_factory=_user_folders)
    download_dir: Path = field(
        default_factory=lambda: _known_folder("Downloads", "{374DE290-123F-4565-9164-39C4925E467B}")
    )
    music_dir: Path = field(default_factory=lambda: _known_folder("Music", "My Music"))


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


def find_files(
    roots: tuple[Path, ...], query: str, folder: str = "", *, extensions: tuple[str, ...] = ()
) -> DesktopResult:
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
                    if extensions and path.suffix.casefold() not in extensions:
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
        app_args = [str(system / "devmgmt.msc")] if action == "open_device_manager" else []
        subprocess.Popen(
            [str(directory / exe), *app_args],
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
    policy: WindowsSettings,
    action: str,
    *,
    query: str = "",
    folder: str = "",
    cancel_download: Event | None = None,
) -> DesktopResult:
    """Dispatch an approved action under the local user's Windows account."""
    if sys.platform != "win32":
        raise ToolError("Windows actions need a local Windows session.")
    if action not in ACTION_HELP or action not in policy.actions:
        raise ToolError("That action is outside the local NINA_WINDOWS_ACTIONS approvals.")
    if action != "find_files" and (folder or (query and action not in QUERY_ACTIONS)):
        raise ToolError("That Windows action takes no arguments.")
    if action in QUERY_ACTIONS:
        if any(ord(c) < 32 for c in query):
            raise ToolError("Give me a single line for that command.")
        query = query.strip()
        limit = 8192 if action in ("chrome_open", "download_file") else 300
        if len(query) > limit or (not query and action not in ("list_apps", "volume")):
            raise ToolError("Give me a name, link or value for that command.")
    try:
        if action == "find_files":
            return find_files(policy.roots, query, folder)
        if action == "pc_health":
            return _pc_health()
        if action in ("list_apps", "open_app"):
            return desktop_apps.installed_app(query, launch=action == "open_app")
        if action == "switch_app":
            return desktop_apps.switch_app(query)
        if action == "chrome_open":
            return desktop_apps.open_chrome(query)
        if action == "chrome_search":
            return desktop_apps.chrome_search(query)
        if action == "chrome_control":
            return desktop_apps.chrome_control(query.casefold())
        if action in ("chrome_link", "chrome_links"):
            return desktop_apps.page_links(query)
        if action == "download_file":
            return downloads.download(query, policy.download_dir, cancel=cancel_download)
        if action in ("wifi_networks", "wifi_connect"):
            return asyncio.run(desktop_wireless.wifi(query))
        if action in ("bluetooth_devices", "bluetooth_connect"):
            return asyncio.run(desktop_wireless.bluetooth(query))
        if action == "device_settings":
            return desktop_wireless.device_settings(query)
        if action == "volume":
            return desktop_media.volume(query)
        if action == "media_control":
            return asyncio.run(desktop_media.media_control(query.casefold()))
        if action == "play_music":
            return desktop_media.play_music(query, policy.music_dir)
        return _utility(action)
    except ToolError:
        raise
    except ImportError as exc:
        raise ToolError("Install the Windows dependencies with python -m pip install -e .") from exc
    except Exception as exc:
        # Windows, COM and WinRT bindings expose different native error classes.
        raise ToolError(f"Windows could not complete {action.replace('_', ' ')}.") from exc
