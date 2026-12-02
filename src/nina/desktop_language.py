"""Shared phrases for Windows speech recognition and the local command parser."""

from __future__ import annotations

import re

from .desktop_apps import CHROME_CONTROLS
from .errors import ToolError

FIXED = {
    "list links": ("chrome_links", ""),
    "list page links": ("chrome_links", ""),
    "click download": ("chrome_link", "Download"),
    "open a new tab": ("chrome_control", "new tab"),
    "open new tab": ("chrome_control", "new tab"),
    "switch to the next tab": ("chrome_control", "next tab"),
    "switch to the previous tab": ("chrome_control", "previous tab"),
    **{
        f"open {s} settings": ("device_settings", s)
        for s in ("devices", "printers", "sound", "bluetooth", "wi-fi", "wifi")
    },
    "add a wireless device": ("device_settings", "devices"),
    "add a printer": ("device_settings", "printers"),
    **{p: ("chrome_control", p) for p in CHROME_CONTROLS},
    **{"go " + p: ("chrome_control", p) for p in ("back", "forward")},
    "refresh the page": ("chrome_control", "refresh"),
    "list apps": ("list_apps", ""),
    "list installed apps": ("list_apps", ""),
    "show wi-fi networks": ("wifi_networks", ""),
    "list wifi networks": ("wifi_networks", ""),
    "show wifi networks": ("wifi_networks", ""),
    "list wi-fi networks": ("wifi_networks", ""),
    "list bluetooth devices": ("bluetooth_devices", ""),
    "show bluetooth devices": ("bluetooth_devices", ""),
    "volume": ("volume", "get"),
    "volume up": ("volume", "up"),
    "volume down": ("volume", "down"),
    "mute": ("volume", "mute"),
    "unmute": ("volume", "unmute"),
    "pause": ("media_control", "pause"),
    "pause music": ("media_control", "pause"),
    "resume music": ("media_control", "play"),
    "next track": ("media_control", "next"),
    "previous track": ("media_control", "previous"),
}
PREFIXES = {
    "chrome_link": ("follow the link", "follow link", "open link", "click link", "click"),
    "chrome_open": ("go to", "open the website", "open website", "open in chrome"),
    "chrome_search": ("search chrome for", "search google for", "search the web for", "google"),
    "list_apps": ("find installed apps named", "list apps matching"),
    "open_app": ("open", "launch", "start"),
    "switch_app": ("switch to", "bring up"),
    "download_file": ("download",),
    "wifi_connect": (
        "connect to wi-fi",
        "connect to wifi",
        "connect to wi fi",
        "join wifi",
        "join wi-fi",
    ),
    "bluetooth_connect": ("connect to bluetooth", "connect bluetooth", "pair bluetooth"),
    "volume": ("set volume to", "set the volume to"),
    "play_music": ("play music by", "play the song", "play"),
}
_PREFIXES = sorted(
    ((prefix, action) for action, group in PREFIXES.items() for prefix in group),
    key=lambda item: -len(item[0]),
)
_MAJOR_APPS = (
    "Chrome",
    "Word",
    "Excel",
    "PowerPoint",
    "Outlook",
    "Teams",
    "Spotify",
    "Visual Studio Code",
    "VS Code",
    "VLC",
    "Settings",
)


def phrases(actions: tuple[str, ...]) -> list[str]:
    items = [p for p, (action, _) in FIXED.items() if action in actions]
    if "open_app" in actions:
        items.extend(f"open {app}" for app in _MAJOR_APPS)
    if "download_file" in actions:
        items.extend(("download status", "cancel download"))
    return items


def _spoken_link(value: str) -> str:
    if "://" in value or " " not in value:
        return value
    for word, symbol in (("dot", "."), ("slash", "/"), ("dash", "-")):
        value = re.sub(rf"\s+{word}\s+", symbol, value, flags=re.IGNORECASE)
    return value


def parse(text: str, original: str) -> tuple[str, str] | None:
    if text in FIXED:
        return FIXED[text]
    for prefix, action in _PREFIXES:
        if not original.casefold().startswith(prefix + " "):
            continue
        value = original[len(prefix) :].strip()
        if action in ("chrome_open", "download_file"):
            return action, _spoken_link(value)
        if action == "open_app" and re.match(r"https?://", value, re.IGNORECASE):
            return "chrome_open", value
        if action in ("wifi_connect", "bluetooth_connect"):
            return action, value
        value = value.rstrip(".,!?").strip()
        if action in ("open_app", "switch_app"):
            if re.search(
                r"\b(?:and|then)\s+(?:then\s+)?(?:open|launch|start|run|download)\b", value, re.I
            ):
                raise ToolError("Give me one app name at a time.")
            value = re.sub(r"^the\s+", "", value, flags=re.I)
        return action, value
    return None
