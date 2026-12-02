"""Control the default Windows audio endpoint and send music to a registered player."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .desktop_apps import open_chrome
from .desktop_common import DesktopResult, com_thread
from .errors import ToolError
from .language import normalized_words

_AUDIO = (".aac", ".aif", ".aiff", ".flac", ".m4a", ".mp3", ".oga", ".ogg", ".opus", ".wav", ".wma")
_TRANSPORT = {
    "play": "try_play_async",
    "pause": "try_pause_async",
    "next": "try_skip_next_async",
    "previous": "try_skip_previous_async",
}


def _volume_command(value: str) -> str:
    value = value.strip().casefold().removesuffix("%").removesuffix(" percent").strip()
    if value in ("", "get", "up", "down", "mute", "unmute"):
        return value or "get"
    if value in ("one hundred", "a hundred"):
        return "100"
    if re.fullmatch(r"[a-z]+(?:[ -][a-z]+)?", value):
        value = " ".join(normalized_words(value))
    if not re.fullmatch(r"\d{1,3}", value) or int(value) > 100:
        raise ToolError(
            "Choose a volume from zero to one hundred percent, up, down, mute or unmute."
        )
    return value


def _set_endpoint(endpoint: Any, command: str) -> DesktopResult:
    level = round(100 * endpoint.GetMasterVolumeLevelScalar())
    if command in ("mute", "unmute"):
        endpoint.SetMute(int(command == "mute"), None)
    elif command != "get":
        if command in ("up", "down"):
            level = max(0, min(100, level + (10 if command == "up" else -10)))
        else:
            level = int(command)
        endpoint.SetMasterVolumeLevelScalar(level / 100, None)
    actual = round(100 * endpoint.GetMasterVolumeLevelScalar())
    muted = bool(endpoint.GetMute())
    return DesktopResult(
        f"Volume is {actual} percent" + (", muted." if muted else "."),
        {"percent": actual, "muted": muted},
    )


def volume(value: str) -> DesktopResult:
    from pycaw.pycaw import AudioUtilities

    command = _volume_command(value)
    with com_thread():
        device = AudioUtilities.GetSpeakers()
        if device is None:
            raise ToolError("Windows has no default audio output.")
        return _set_endpoint(device.EndpointVolume, command)


async def media_control(command: str) -> DesktopResult:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager

    if command not in _TRANSPORT:
        raise ToolError("Choose play, pause, next or previous for the current media player.")
    manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()
    session = manager.get_current_session() if manager else None
    if session is None:
        raise ToolError("Windows has no active media player. Ask me to play a song first.")
    if not await getattr(session, _TRANSPORT[command])():
        raise ToolError(f"The current player didn't accept {command}.")
    return DesktopResult(f"The current player accepted {command}.", {"command": command})


def _song(query: str) -> tuple[str, str] | None:
    from ytmusicapi import YTMusic

    # The provider uses a bounded request timeout. A search page is also usable when
    # the catalogue changes or the provider asks for consent.
    results = YTMusic().search(query, filter="songs", limit=1)
    for row in results:
        video = row.get("videoId")
        if isinstance(video, str) and re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
            return video, str(row.get("title") or query)
    return None


def play_music(query: str, folder: Path) -> DesktopResult:
    from .windows import find_files

    if folder.is_dir() and not any(c in query for c in r'\/:*?"<>|') and len(query) <= 160:
        try:
            matches = find_files((folder,), query, extensions=_AUDIO).data["matches"]
        except ToolError:
            matches = []
        if matches:
            track = (folder.parent if folder.name else folder) / matches[0]
            if track.is_file() and track.suffix.casefold() in _AUDIO:
                os.startfile(str(track), "open")  # type: ignore[attr-defined]
                return DesktopResult(
                    f"I sent {track.name} to your music player.",
                    {"source": "local", "path": str(track)},
                )
    try:
        song = _song(query)
    except Exception:
        # API/network errors fall back to the provider's normal interactive search.
        song = None
    if song:
        video, title = song
        page = open_chrome("https://music.youtube.com/watch?" + urlencode({"v": video}))
        return DesktopResult(
            f"I opened {title} in YouTube Music.", {**page.data, "source": "track"}
        )
    page = open_chrome("https://music.youtube.com/search?" + urlencode({"q": query}))
    return DesktopResult(
        "I opened the YouTube Music results. Choose a track to play.",
        {**page.data, "source": "search"},
    )
