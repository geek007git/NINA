"""A per-user wake name shared by the desktop and hosted voice entrypoints."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

from .errors import ToolError


def name_path(env: Mapping[str, str]) -> Path:
    if path := env.get("NINA_NAME_PATH"):
        return Path(path).expanduser()
    base = env.get("LOCALAPPDATA") or env.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "NINA" / "assistant-name.txt"


def checked_name(name: str) -> str:
    name = " ".join(name.split())
    if not (
        1 <= len(name) <= 40 and name[0].isalpha() and all(c.isalpha() or c in " '-" for c in name)
    ):
        raise ToolError("Choose a spoken name of up to 40 letters, spaces, apostrophes or hyphens.")
    return name


def saved_name(env: Mapping[str, str]) -> str:
    try:
        return checked_name(name_path(env).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ToolError):
        return "NINA"


def set_name(env: Mapping[str, str], name: str) -> str:
    name = checked_name(name)
    dest = name_path(env)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=dest.parent, prefix=".name-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(name + "\n")
        Path(path).replace(dest)
    finally:
        Path(path).unlink(missing_ok=True)
    return name
