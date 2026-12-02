"""Stream direct web downloads into the owner's Downloads folder."""

from __future__ import annotations

import os
import re
import tempfile
from http.client import HTTPException
from pathlib import Path, PureWindowsPath
from threading import Event
from urllib.error import URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .desktop_common import DesktopResult, web_url
from .errors import ToolError


class _WebRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return super().redirect_request(req, fp, code, msg, headers, web_url(newurl))


def _filename(raw: str) -> str:
    leaf = raw.replace("\\", "/").rsplit("/", 1)[-1]
    leaf = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", leaf).strip(" .")
    if not leaf or PureWindowsPath(leaf).is_reserved():
        leaf = "download" + (Path(leaf).suffix if leaf else "")
    # Leave space for a collision suffix and retain the extension of long names.
    if len(leaf.encode("utf-16-le")) > 400:
        suffix = Path(leaf).suffix[:20]
        budget = 400 - len(suffix.encode("utf-16-le"))
        stem = Path(leaf).stem.encode("utf-16-le")[:budget].decode("utf-16-le", errors="ignore")
        leaf = stem.rstrip(" .") + suffix
    return leaf


def _mark_internet_file(temp: Path) -> bool:
    if os.name != "nt":
        return False
    try:
        Path(str(temp) + ":Zone.Identifier").write_bytes(b"[ZoneTransfer]\r\nZoneId=3\r\n")
    except OSError as exc:
        # FAT/exFAT and some network shares do not implement named streams.
        if getattr(exc, "winerror", None) in (1, 50, 123):
            return False
        raise
    return True


def _publish(temp: Path, folder: Path, name: str) -> Path:
    base = folder / name
    for index in range(10000):
        target = base if not index else base.with_name(f"{base.stem} ({index}){base.suffix}")
        try:
            if os.name == "nt":
                temp.rename(target)  # Windows refuses to replace an existing destination.
            else:
                os.link(temp, target)
            return target
        except FileExistsError:
            continue
    raise ToolError("There are too many downloads with that name.")


def download(url: str, folder: Path, *, cancel: Event | None = None) -> DesktopResult:
    url = web_url(url)
    if cancel is not None and cancel.is_set():
        raise ToolError("Download canceled.")
    request = Request(
        url, headers={"User-Agent": "NINA desktop assistant", "Accept-Encoding": "identity"}
    )
    temp: Path | None = None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with build_opener(_WebRedirect).open(request, timeout=30) as response:
            final_url = web_url(response.geturl())
            if response.status != 200:
                raise ToolError(f"The server returned HTTP {response.status} for that download.")
            name = _filename(response.headers.get_filename() or unquote(urlsplit(final_url).path))
            fd, raw_path = tempfile.mkstemp(dir=folder, prefix=".nina-", suffix=".part")
            temp = Path(raw_path)
            size = 0
            with os.fdopen(fd, "wb") as output:
                # A short socket read lets the listener cancel even a slow, large transfer.
                while chunk := response.read1(256 * 1024):
                    if cancel is not None and cancel.is_set():
                        raise ToolError("Download canceled.")
                    output.write(chunk)
                    size += len(chunk)
            expected = response.headers.get("Content-Length")
            if expected and expected.isdecimal() and int(expected) != size:
                raise ToolError("The download ended early. The incomplete file was discarded.")
        if cancel is not None and cancel.is_set():
            raise ToolError("Download canceled.")
        marked = _mark_internet_file(temp)
        path = _publish(temp, folder, name)
        return DesktopResult(
            f"Downloaded {path.name} to {folder}.",
            {"path": str(path), "bytes": size, "internet_zone_marked": marked},
        )
    except (OSError, URLError, HTTPException) as exc:
        raise ToolError(
            "The download failed. Check the link, connection and Downloads folder."
        ) from exc
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
