"""Values shared by the local Windows adapters."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .errors import ToolError


@dataclass
class DesktopResult:
    message: str
    data: dict[str, Any] = field(default_factory=dict)


def select_name(names: Sequence[str], query: str, kind: str, *, exact: bool = False) -> str:
    """Resolve display names without silently choosing between ambiguous matches."""
    needle = query.strip().casefold()
    matches = [n for n in names if n == query.strip()] or [
        n for n in names if n.casefold() == needle
    ]
    if not matches and not exact and len(needle) >= 2:
        matches = [n for n in names if needle in n.casefold()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ToolError(
            f"Several {kind} entries match. Be more specific: {', '.join(matches[:5])}."
        )
    raise ToolError(f"I couldn't find a matching {kind}.")


def web_url(value: str, *, allow_domain: bool = False) -> str:
    value = value.strip()
    if allow_domain and "://" not in value and re.match(r"^[\w-]+(?:\.[\w-]+)+(?=[:/?#]|$)", value):
        value = "https://" + value
    try:
        parts = urlsplit(value)
        if (
            parts.scheme in {"https", "http"}
            and parts.hostname
            and parts.username is None
            and parts.password is None
            and parts.port != 0
            and "\\" not in value
            and not any(c.isspace() or ord(c) < 32 for c in value)
        ):
            return value
    except ValueError:
        pass
    raise ToolError("Give me an HTTP or HTTPS link without embedded credentials.")


@contextmanager
def com_thread() -> Iterator[None]:
    import pythoncom

    initialized = False
    try:
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            initialized = True
        except pythoncom.com_error as exc:
            if exc.hresult != -2147417850:  # RPC_E_CHANGED_MODE: the thread already uses MTA.
                raise
        yield
    finally:
        if initialized:
            pythoncom.CoUninitialize()
