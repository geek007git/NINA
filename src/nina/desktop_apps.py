"""Windows Shell applications, foreground windows, and fixed Chrome navigation controls."""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import time
from contextlib import suppress
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .desktop_common import DesktopResult, com_thread, select_name, web_url
from .errors import ToolError

_ALIASES = {
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "chrome": "Google Chrome",
    "vlc": "VLC media player",
    "microsoft word": "Word",
    "microsoft excel": "Excel",
    "microsoft powerpoint": "PowerPoint",
}


def installed_app(query: str, *, launch: bool) -> DesktopResult:
    from win32com.client import Dispatch

    with com_thread():
        folder = Dispatch("Shell.Application").NameSpace("shell:AppsFolder")
        if folder is None:
            raise ToolError("Windows could not open its installed app catalog.")
        items = [(str(item.Name), item) for item in folder.Items() if item.Name]
        names = sorted(name for name, _ in items)
        if not launch:
            visible = [n for n in names if query.casefold() in n.casefold()]
            if not visible:
                return DesktopResult("I found no matching apps.", {"apps": []})
            label = "app" if len(visible) == 1 else "apps"
            shown = " The first eight are " if len(visible) > 8 else " "
            return DesktopResult(
                f"I found {len(visible)} matching {label}." + shown + ", ".join(visible[:8]) + ".",
                {"apps": visible},
            )
        display = _ALIASES.get(query.casefold(), query)
        name = select_name(names, display, "installed app")
        next(item for label, item in items if label == name).InvokeVerb()
        return DesktopResult(f"I sent the launch request for {name}.", {"app": name})


def switch_app(query: str) -> DesktopResult:
    import psutil
    import win32con
    import win32gui
    import win32process

    windows: list[tuple[int, str, str]] = []

    def visit(hwnd: int, _: object) -> bool:
        title = win32gui.GetWindowText(hwnd)
        if title and win32gui.IsWindowVisible(hwnd):
            try:
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                app = Path(psutil.Process(pid).name()).stem
                windows.append((hwnd, title, app))
            except (OSError, psutil.Error):
                pass
        return True

    win32gui.EnumWindows(visit, None)
    aliases = {
        "word": "winword",
        "vs code": "code",
        "visual studio code": "code",
        "powerpoint": "powerpnt",
        "file explorer": "explorer",
        "google chrome": "chrome",
    }
    app = aliases.get(query.casefold(), query.casefold())
    matched = [row for row in windows if row[2].casefold() == app]
    candidates = matched or windows
    if len(matched) == 1:
        hwnd, title, _ = matched[0]
    else:
        if len(matched) > 1:
            raise ToolError("Choose a window by title: " + ", ".join(r[1] for r in matched[:5]))
        title = select_name([row[1] for row in candidates], query, "window")
        hwnd = next(row[0] for row in candidates if row[1] == title)
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    with suppress(OSError, win32gui.error):
        win32gui.SetForegroundWindow(hwnd)
    if win32gui.GetForegroundWindow() != hwnd:
        raise ToolError("Windows kept the current window in front. Select the requested window.")
    return DesktopResult(f"Switched to {title}.", {"window": title})


def chrome_path() -> Path:
    if sys.platform == "win32":
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(
                    hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
                ) as key:
                    path = Path(winreg.QueryValueEx(key, "")[0].strip('"'))
                    if (
                        path.is_absolute()
                        and path.name.casefold() == "chrome.exe"
                        and path.is_file()
                    ):
                        return path
            except OSError:
                pass
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if base := os.environ.get(variable):
            path = Path(base) / "Google/Chrome/Application/chrome.exe"
            if path.is_file():
                return path
    raise ToolError("Google Chrome could not be found on this PC.")


def open_chrome(url: str) -> DesktopResult:
    url = web_url(url, allow_domain=True)
    exe = chrome_path()
    subprocess.Popen(
        [str(exe), "--new-tab", url],
        cwd=exe.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return DesktopResult("I sent the page to Chrome.", {"url": url})


def chrome_search(query: str) -> DesktopResult:
    return open_chrome("https://www.google.com/search?" + urlencode({"q": query}))


_CHROME_KEYS = {
    "scroll down": (0x22,),  # Page Down
    "scroll up": (0x21,),  # Page Up
    "back": (0x12, 0x25),  # Alt + Left
    "forward": (0x12, 0x27),  # Alt + Right
    "refresh": (0x74,),  # F5
    "new tab": (0x11, 0x54),  # Ctrl + T
    "next tab": (0x11, 0x09),  # Ctrl + Tab
    "previous tab": (0x11, 0x10, 0x09),  # Ctrl + Shift + Tab
}
CHROME_CONTROLS = tuple(_CHROME_KEYS)


def _send_chrome_keys(hwnd: int, command: str) -> None:
    import win32gui

    # Send the whole modifier sequence in one call. No free-form keyboard input is accepted.
    class Key(ctypes.Structure):
        _fields_ = [
            ("vk", wintypes.WORD),
            ("scan", wintypes.WORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("extra", ctypes.c_size_t),
        ]

    class Mouse(ctypes.Structure):
        _fields_ = [
            ("x", wintypes.LONG),
            ("y", wintypes.LONG),
            ("data", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("extra", ctypes.c_size_t),
        ]

    class Event(ctypes.Union):
        _fields_ = [("key", Key), ("mouse", Mouse)]

    class Input(ctypes.Structure):
        _fields_ = [("kind", wintypes.DWORD), ("event", Event)]

    keys = _CHROME_KEYS[command]
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    events = [
        Input(1, Event(key=Key(k, 0, flag | int(k in (0x21, 0x22, 0x25, 0x27)), 0, 0)))
        for flag, group in ((0, keys), (2, keys[::-1]))
        for k in group
    ]
    if any(user32.GetAsyncKeyState(k) & 0x8000 for k in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        raise ToolError("Release the keyboard modifiers and try again.")
    if win32gui.GetForegroundWindow() != hwnd:
        raise ToolError("Chrome lost focus. Bring it forward and try again.")
    sent = user32.SendInput(len(events), (Input * len(events))(*events), ctypes.sizeof(Input))
    if sent != len(events):
        raise ToolError("Windows did not accept the Chrome shortcut.")


def _foreground_chrome() -> int:
    import psutil
    import win32gui
    import win32process

    hwnd = win32gui.GetForegroundWindow()
    if (
        not hwnd
        or psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name().lower()
        != "chrome.exe"
    ):
        raise ToolError("Bring the Chrome window to the front first.")
    return int(hwnd)


def chrome_control(command: str) -> DesktopResult:
    if command not in CHROME_CONTROLS:
        raise ToolError("Chrome supports " + ", ".join(CHROME_CONTROLS) + ".")
    _send_chrome_keys(_foreground_chrome(), command)
    return DesktopResult(f"Sent {command} to Chrome.", {"command": command})


def _page_targets(
    automation: Any, api: Any, hwnd: int, query: str
) -> tuple[list[tuple[str, Any]], bool]:
    root = automation.ElementFromHandle(hwnd)
    prop = automation.CreatePropertyCondition
    both = automation.CreateAndCondition
    scope = api.TreeScope_Descendants
    visible = prop(api.UIA_IsOffscreenPropertyId, False)
    document_type = prop(api.UIA_ControlTypePropertyId, api.UIA_DocumentControlTypeId)
    deadline = time.monotonic() + 2
    while not (document := root.FindFirst(scope, both(document_type, visible))):
        if time.monotonic() >= deadline:
            raise ToolError("Chrome has no accessible page in view.")
        time.sleep(0.1)

    # Filter in the native provider, so long pages don't require a cross-process
    # lookup for every piece of text or every out-of-view element.
    link_role = prop(api.UIA_ControlTypePropertyId, api.UIA_HyperlinkControlTypeId)
    roles = automation.CreateOrCondition(
        link_role, prop(api.UIA_ControlTypePropertyId, api.UIA_ButtonControlTypeId)
    )
    active = both(visible, prop(api.UIA_IsEnabledPropertyId, True))
    selectable = both(roles, active)
    exact = None
    if query:
        name = automation.CreatePropertyConditionEx(
            api.UIA_NamePropertyId, query, api.PropertyConditionFlags_IgnoreCase
        )
        match_roles = (
            selectable
            if re.match(r"^(?:download|save file)\b", query, re.I)
            else both(link_role, active)
        )
        exact = document.FindAll(scope, both(match_roles, name))
    elements = exact if exact and exact.Length else document.FindAll(scope, selectable)
    targets = []
    for index in range(min(elements.Length, 250)):
        control = elements.GetElement(index)
        label = (control.CurrentName or "").strip()
        if label and (
            control.CurrentControlType == api.UIA_HyperlinkControlTypeId
            or re.match(r"^(?:download|save file)\b", label, re.I)
        ):
            targets.append((label, control))
    return targets, elements.Length > 250


def page_links(query: str = "") -> DesktopResult:
    """Use accessible links and download buttons inside the foreground page document."""
    import win32gui
    from comtypes.client import CreateObject, GetModule

    from .windows import _system_directory

    hwnd = _foreground_chrome()
    with com_thread():
        api = GetModule(str(_system_directory() / "UIAutomationCore.dll"))
        automation = CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
        targets, partial = _page_targets(automation, api, hwnd, query)
        names = [name for name, _ in targets]
        if not query:
            listed = list(dict.fromkeys(names))
            message = (
                "Visible page links and downloads include " + ", ".join(listed[:8]) + "."
                if listed
                else "I found no named links or download buttons in view."
            )
            if partial:
                message += " That was a partial list."
            return DesktopResult(message, {"labels": listed, "partial": partial})
        if partial:
            raise ToolError("Several controls are in view. Say the link's full label.")
        label = select_name(names, query, "visible page link or download button")
        selected = next(control for name, control in targets if name == label)
        if (
            win32gui.GetForegroundWindow() != hwnd
            or selected.CurrentIsOffscreen
            or not selected.CurrentIsEnabled
        ):
            raise ToolError("The active page changed. Bring the link into view and try again.")
        invoke = None
        if selected.GetCurrentPropertyValue(api.UIA_IsInvokePatternAvailablePropertyId):
            invoke = selected.GetCurrentPattern(api.UIA_InvokePatternId)
        if invoke:
            invoke.QueryInterface(api.IUIAutomationInvokePattern).Invoke()
        else:
            legacy = selected.GetCurrentPattern(api.UIA_LegacyIAccessiblePatternId)
            if not legacy:
                raise ToolError("Chrome did not expose an action for that link.")
            legacy.QueryInterface(api.IUIAutomationLegacyIAccessiblePattern).DoDefaultAction()
        return DesktopResult(f"I activated {label} in Chrome.", {"label": label})
