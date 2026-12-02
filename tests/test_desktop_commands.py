from __future__ import annotations

import asyncio
import sys
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from nina import desktop_apps as apps
from nina import desktop_media as media
from nina import desktop_wireless as radio
from nina import windows
from nina.config import load_settings
from nina.desktop_common import DesktopResult, web_url
from nina.errors import ToolError
from nina.jarvis import Jarvis


@pytest.mark.parametrize(
    ("spoken", "action", "value"),
    [
        ("open VS Code", "open_app", "VS Code"),
        ("switch to Quarterly Report", "switch_app", "Quarterly Report"),
        ("go to https://example.com/Foo?X=AbC!", "chrome_open", "https://example.com/Foo?X=AbC!"),
        ("go to example dot com slash News", "chrome_open", "example.com/News"),
        ("search Chrome for Miles Davis", "chrome_search", "Miles Davis"),
        ("scroll down", "chrome_control", "scroll down"),
        ("go back", "chrome_control", "back"),
        ("new tab", "chrome_control", "new tab"),
        ("open a new tab", "chrome_control", "new tab"),
        ("switch to the previous tab", "chrome_control", "previous tab"),
        ("list links", "chrome_links", ""),
        ("follow link API Guide", "chrome_link", "API Guide"),
        ("click Download", "chrome_link", "Download"),
        ("show Wi-Fi networks", "wifi_networks", ""),
        ("connect to Wi-Fi MySSID!", "wifi_connect", "MySSID!"),
        ("connect Bluetooth My Headset", "bluetooth_connect", "My Headset"),
        ("list Bluetooth devices", "bluetooth_devices", ""),
        ("set volume to forty percent", "volume", "forty percent"),
        ("play the song Blue in Green", "play_music", "Blue in Green"),
        ("pause music", "media_control", "pause"),
        ("open Device Manager", "open_device_manager", ""),
        ("add a printer", "device_settings", "printers"),
    ],
)
def test_spoken_desktop_request(monkeypatch, spoken, action, value):
    dispatch = Mock(return_value=DesktopResult("done"))
    monkeypatch.setattr(windows, "run_action", dispatch)
    dialog = Jarvis(load_settings({}, require_credentials=False))
    assert dialog.hear(spoken) is None
    assert dialog.hear("Nina, please " + spoken) == "done"
    dispatch.assert_called_once_with(
        dialog.settings.windows, action, **({"query": value} if value else {})
    )
    dialog.close()


def test_short_navigation_confidence_applies_only_to_an_awake_browser_followup(monkeypatch):
    run = Mock(return_value=DesktopResult("sent"))
    monkeypatch.setattr(windows, "run_action", run)
    dialog = Jarvis(load_settings({}, require_credentials=False))
    assert dialog.hear("new tab", 0.68) is None
    assert dialog.hear("Nina, new tab", 0.68) is None
    assert dialog.hear("Nina") == "Yes, Shan?"
    assert dialog.hear("new tab", 0.68) == "sent"
    assert dialog.hear("click Download", 0.68) is None
    assert dialog.hear("new tab", 0.5) is None
    run.assert_called_once_with(dialog.settings.windows, "chrome_control", query="new tab")
    dialog.close()


def test_background_download_keeps_dialog_live_until_complete(monkeypatch):
    entered, release = Event(), Event()
    url = "https://example.org/File.ZIP?Sig=ABc!"

    def dispatch(policy, action, *, query="", cancel_download=None):
        if action == "download_file":
            assert query == url
            entered.set()
            assert release.wait(4)
            assert cancel_download.is_set()
            raise ToolError("Download canceled.")
        return DesktopResult(action)

    monkeypatch.setattr(windows, "run_action", dispatch)
    dialog = Jarvis(load_settings({}, require_credentials=False))
    try:
        assert "started" in dialog.hear("Nina, download " + url)
        assert entered.wait(3)
        assert dialog.hear("volume up") == "volume"
        assert "already in progress" in dialog.hear("download " + url)
        assert "in progress" in dialog.hear("download status")
        assert "Canceling" in dialog.hear("cancel download")
        release.set()
        with pytest.raises(ToolError, match="canceled"):
            dialog._download.result(timeout=3)
        assert dialog.hear("download status") == "Download canceled."
    finally:
        release.set()
        dialog.close()


def test_catalog_and_chrome_do_not_interpret_app_arguments(monkeypatch, tmp_path):
    word = SimpleNamespace(Name="Word", InvokeVerb=Mock())
    writer = SimpleNamespace(Name="WordPad", InvokeVerb=Mock())
    code = SimpleNamespace(Name="Visual Studio Code", InvokeVerb=Mock())
    folder = SimpleNamespace(Items=lambda: [word, writer, code])
    shell = SimpleNamespace(NameSpace=lambda name: folder if name == "shell:AppsFolder" else None)
    monkeypatch.setitem(sys.modules, "win32com.client", SimpleNamespace(Dispatch=lambda _: shell))
    monkeypatch.setattr(apps, "com_thread", nullcontext)
    assert apps.installed_app("wor", launch=False).data["apps"] == ["Word", "WordPad"]
    assert apps.installed_app("VS Code", launch=True).data["app"] == code.Name
    code.InvokeVerb.assert_called_once_with()
    with pytest.raises(ToolError, match="Several"):
        apps.installed_app("Wor", launch=True)
    with pytest.raises(ToolError, match="matching"):
        apps.installed_app("Word --argument", launch=True)
    word.InvokeVerb.assert_not_called()
    exe = tmp_path / "chrome.exe"
    monkeypatch.setattr(apps, "chrome_path", lambda: exe)
    launch = Mock()
    monkeypatch.setattr(apps.subprocess, "Popen", launch)
    page = apps.chrome_search("jazz & soul")
    assert launch.call_args.args == ([str(exe), "--new-tab", page.data["url"]],)
    assert page.data["url"].endswith("q=jazz+%26+soul")
    assert web_url("example.com/A", allow_domain=True) == "https://example.com/A"
    for url in (
        "file:///program",
        "javascript:open()",
        "https://u:p@example.com",
        "https://example.com:99999/",
        "https://example.com\\@other.example/",
    ):
        with pytest.raises(ToolError):
            apps.open_chrome(url)
    assert launch.call_count == 1


def test_chrome_shortcuts_are_sent_only_to_foreground_chrome(monkeypatch):
    foreground = Mock(return_value=42)
    executable = Mock(return_value="chrome.exe")
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(GetForegroundWindow=foreground))
    monkeypatch.setitem(
        sys.modules, "win32process", SimpleNamespace(GetWindowThreadProcessId=lambda _: (1, 2))
    )
    monkeypatch.setitem(
        sys.modules, "psutil", SimpleNamespace(Process=lambda _: SimpleNamespace(name=executable))
    )
    events = []

    def send(count, inputs, size):
        events.append([(e.event.key.vk, e.event.key.flags) for e in inputs])
        return count

    native = SimpleNamespace(SendInput=send, GetAsyncKeyState=lambda _: 0)
    monkeypatch.setattr(apps.ctypes, "windll", SimpleNamespace(user32=native), raising=False)
    assert apps.chrome_control("scroll down").data["command"] == "scroll down"
    assert events[-1] == [(0x22, 1), (0x22, 3)]
    apps.chrome_control("previous tab")
    assert [key for key, flags in events[-1] if not flags] == [0x11, 0x10, 0x09]
    executable.return_value = "notepad.exe"
    with pytest.raises(ToolError, match="front"):
        apps.chrome_control("back")
    executable.return_value = "chrome.exe"
    foreground.side_effect = [42, 100]
    with pytest.raises(ToolError, match="lost focus"):
        apps.chrome_control("back")
    with pytest.raises(ToolError, match="supports"):
        apps.chrome_control("type arbitrary text")
    assert len(events) == 2


def test_chrome_activates_visible_links_and_download_buttons_only(monkeypatch, tmp_path):
    api = SimpleNamespace(
        CUIAutomation=1,
        IUIAutomation=2,
        UIA_ControlTypePropertyId="CurrentControlType",
        UIA_NamePropertyId="CurrentName",
        UIA_IsOffscreenPropertyId="CurrentIsOffscreen",
        UIA_IsEnabledPropertyId="CurrentIsEnabled",
        UIA_DocumentControlTypeId=30,
        UIA_ButtonControlTypeId=1,
        UIA_HyperlinkControlTypeId=5,
        PropertyConditionFlags_IgnoreCase=1,
        TreeScope_Descendants=4,
        UIA_InvokePatternId=10,
        UIA_IsInvokePatternAvailablePropertyId=13,
        IUIAutomationInvokePattern=12,
    )
    invoke = Mock()
    pattern = SimpleNamespace(QueryInterface=lambda _: invoke)

    def target(label, role, offscreen=False):
        return SimpleNamespace(
            CurrentName=label,
            CurrentControlType=role,
            CurrentIsOffscreen=offscreen,
            CurrentIsEnabled=True,
            GetCurrentPropertyValue=lambda _: True,
            GetCurrentPattern=lambda _: pattern,
        )

    elements = [
        target("Guide", 5),
        target("Download", 1),
        target("Purchase", 1),
        target("Hidden", 5, True),
    ]

    def find_all(scope, condition):
        found = [e for e in elements if condition(e)]
        return SimpleNamespace(Length=len(found), GetElement=found.__getitem__)

    document = SimpleNamespace(FindAll=find_all)
    root = SimpleNamespace(FindFirst=lambda *_: document)
    auto = SimpleNamespace(
        ElementFromHandle=lambda _: root,
        CreatePropertyCondition=lambda k, v: lambda e: getattr(e, k) == v,
        CreatePropertyConditionEx=lambda k, v, _: (
            lambda e: getattr(e, k).casefold() == v.casefold()
        ),
        CreateAndCondition=lambda a, b: lambda e: a(e) and b(e),
        CreateOrCondition=lambda a, b: lambda e: a(e) or b(e),
    )
    monkeypatch.setattr(apps, "_foreground_chrome", lambda: 10)
    monkeypatch.setattr(apps, "com_thread", nullcontext)
    monkeypatch.setattr(windows, "_system_directory", lambda: tmp_path)
    foreground = Mock(return_value=10)
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(GetForegroundWindow=foreground))
    monkeypatch.setitem(
        sys.modules,
        "comtypes.client",
        SimpleNamespace(GetModule=lambda _: api, CreateObject=Mock(return_value=auto)),
    )
    assert apps.page_links().data["labels"] == ["Guide", "Download"]
    assert apps.page_links("download").data["label"] == "Download"
    for unavailable in ("Hidden", "Purchase"):
        with pytest.raises(ToolError, match="find"):
            apps.page_links(unavailable)
    elements.append(target("Guide", 5))
    with pytest.raises(ToolError, match="Several"):
        apps.page_links("Guide")
    foreground.return_value = 99
    with pytest.raises(ToolError, match="changed"):
        apps.page_links("Download")
    invoke.Invoke.assert_called_once()


def test_volume_readback_and_bounds():
    endpoint = Mock()
    endpoint.GetMasterVolumeLevelScalar.return_value = 0.94
    endpoint.GetMute.return_value = 0
    media._set_endpoint(endpoint, "up")
    endpoint.SetMasterVolumeLevelScalar.assert_called_once_with(1.0, None)
    endpoint.GetMute.return_value = 1
    assert media._set_endpoint(endpoint, "mute").data == {"percent": 94, "muted": True}
    endpoint.SetMute.assert_called_once_with(1, None)
    for text, value in [
        ("forty-two percent", "42"),
        ("one hundred", "100"),
        ("37%", "37"),
        ("", "get"),
    ]:
        assert media._volume_command(text) == value
    for text in ("-1", "101", "45.5", "mute then play"):
        with pytest.raises(ToolError):
            media._volume_command(text)


def test_switch_to_matching_window_and_disambiguate(monkeypatch):
    titles = {7: "Budget - Excel", 9: "Sales - Excel"}
    active = [0]

    def enumerate_windows(visit, arg):
        for hwnd in titles:
            visit(hwnd, arg)

    gui = SimpleNamespace(
        EnumWindows=enumerate_windows,
        GetWindowText=titles.get,
        IsWindowVisible=lambda _: True,
        IsIconic=lambda _: False,
        SetForegroundWindow=lambda h: active.__setitem__(0, h),
        GetForegroundWindow=lambda: active[0],
        error=OSError,
    )
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(SW_RESTORE=9))
    monkeypatch.setitem(
        sys.modules, "win32process", SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, h))
    )
    monkeypatch.setitem(
        sys.modules,
        "psutil",
        SimpleNamespace(Process=lambda _: SimpleNamespace(name=lambda: "EXCEL.EXE")),
    )
    with pytest.raises(ToolError, match="Choose a window"):
        apps.switch_app("Excel")
    assert active == [0]
    assert apps.switch_app("Budget").data["window"] == titles[7]
    assert active == [7]


def test_media_transport_uses_active_session(monkeypatch):
    pause = AsyncMock(return_value=True)
    current = Mock(return_value=SimpleNamespace(try_pause_async=pause))
    manager = SimpleNamespace(
        request_async=AsyncMock(return_value=SimpleNamespace(get_current_session=current))
    )
    monkeypatch.setitem(
        sys.modules,
        "winrt.windows.media.control",
        SimpleNamespace(GlobalSystemMediaTransportControlsSessionManager=manager),
    )
    assert asyncio.run(media.media_control("pause")).data["command"] == "pause"
    pause.assert_awaited_once()
    pause.return_value = False
    with pytest.raises(ToolError, match="didn't accept"):
        asyncio.run(media.media_control("pause"))
    current.return_value = None
    with pytest.raises(ToolError, match="no active media"):
        asyncio.run(media.media_control("next"))


def test_reconnect_invokes_only_the_target_accessory_button(monkeypatch):
    chosen, other = Mock(), Mock()

    def button(pattern):
        return SimpleNamespace(
            Name="Connect",
            ControlTypeName="ButtonControl",
            IsEnabled=True,
            GetPattern=lambda _: pattern,
        )

    card = SimpleNamespace(Name="device card", ControlTypeName="ListItemControl")
    label = SimpleNamespace(
        Name="Studio", ControlTypeName="TextControl", GetParentControl=lambda: card
    )
    root = object()

    def walk(node, *, maxDepth):
        return [(label, 2), (button(other), 3)] if node is root else [(button(chosen), 1)]

    fake_ui = SimpleNamespace(
        WalkControl=walk,
        ControlFromHandle=lambda _: root,
        PatternId=SimpleNamespace(InvokePattern=1),
    )
    monkeypatch.setitem(sys.modules, "uiautomation", fake_ui)
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(GetForegroundWindow=lambda: 43))
    monkeypatch.setitem(
        sys.modules, "win32process", SimpleNamespace(GetWindowThreadProcessId=lambda _: (0, 1))
    )
    monkeypatch.setitem(
        sys.modules,
        "psutil",
        SimpleNamespace(Process=lambda _: SimpleNamespace(name=lambda: "SystemSettings.exe")),
    )
    monkeypatch.setattr(radio, "com_thread", nullcontext)
    assert radio._settings_connect("Studio")
    chosen.Invoke.assert_called_once_with()
    other.Invoke.assert_not_called()


def test_music_uses_audio_matches_and_falls_back_to_provider(monkeypatch, tmp_path):
    folder = tmp_path / "Music"
    folder.mkdir()
    song = folder / "Blue in Green.flac"
    song.touch()
    (folder / "Blue in Green.exe").touch()
    start = Mock()
    monkeypatch.setattr(media.os, "startfile", start, raising=False)
    catalogue = Mock(return_value=("AbC123xyZ_0", "Take Five"))
    monkeypatch.setattr(media, "_song", catalogue)
    monkeypatch.setattr(media, "open_chrome", lambda url: DesktopResult("sent", {"url": url}))
    assert media.play_music("Blue in Green", folder).data["path"] == str(song)
    start.assert_called_once_with(str(song), "open")
    catalogue.assert_not_called()
    assert media.play_music("Take Five", folder).data["url"].endswith("v=AbC123xyZ_0")
    catalogue.side_effect = OSError("offline")
    assert media.play_music("Miles & Davis", folder).data == {
        "source": "search",
        "url": "https://music.youtube.com/search?q=Miles+%26+Davis",
    }
    start.assert_called_once()


def test_wifi_profiles_scan_results_and_credential_handoff(monkeypatch):
    profile = Mock(return_value=True)
    scan = AsyncMock(return_value={"Cafe": (1, 2)})
    connect = AsyncMock(return_value=True)
    opened = Mock()
    monkeypatch.setattr(radio, "_saved_wifi", lambda: {"Home": "Home Profile"})
    monkeypatch.setattr(radio, "_nearby_wifi", scan)
    monkeypatch.setattr(radio, "_join_profile", profile)
    connected = Mock(return_value=False)
    monkeypatch.setattr(radio, "_wifi_is_connected", connected)
    monkeypatch.setattr(radio, "_connect_wifi", connect)
    monkeypatch.setattr(radio.os, "startfile", opened, raising=False)
    assert asyncio.run(radio.wifi("Home")).data["state"] == "requested"
    profile.assert_called_once_with("Home Profile")
    scan.assert_not_awaited()
    connected.return_value = True
    assert asyncio.run(radio.wifi("Home")).data["state"] == "connected"
    assert asyncio.run(radio.wifi("Cafe")).data["state"] == "connected"
    connect.assert_awaited_once_with(1, 2)
    connect.return_value = False
    assert asyncio.run(radio.wifi("Cafe")).data["state"] == "choose_in_windows"
    opened.assert_called_once_with("ms-availablenetworks:")
    scan.side_effect = PermissionError()
    assert asyncio.run(radio.wifi()).data == {"saved": ["Home"], "nearby": [], "scanned": False}


def test_bluetooth_reports_pairing_and_connection_separately(monkeypatch):
    device = radio._Accessory(object(), "Studio Headphones", False, False)
    scan = Mock(return_value=[device])
    pair = AsyncMock(return_value=True)
    connect = Mock(return_value=True)
    opened = Mock()
    monkeypatch.setattr(radio, "_accessories", scan)
    monkeypatch.setattr(radio, "_pair", pair)
    monkeypatch.setattr(radio, "_settings_connect", connect)
    monkeypatch.setattr(radio.os, "startfile", opened, raising=False)

    def state():
        return asyncio.run(radio.bluetooth("Studio")).data["state"]

    assert state() == "paired"
    pair.assert_awaited_once_with(device.info)
    device.paired = True
    assert state() == "requested"
    connect.assert_called_once_with("Studio Headphones")
    device.connected = True
    assert state() == "connected"
    assert asyncio.run(radio.bluetooth()).data["devices"][0]["connected"]
    scan.return_value = [device, radio._Accessory(object(), "Studio Monitor", True, True)]
    with pytest.raises(ToolError, match="Several"):
        state()
    scan.return_value = []
    assert state() == "choose_in_windows"
    assert opened.call_args.args == ("ms-settings:bluetooth",)
