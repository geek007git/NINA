"""Use Windows network profiles, radio discovery and the owner's device pairing UI."""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any

from .desktop_common import DesktopResult, com_thread, select_name
from .errors import ToolError


def _chooser(uri: str, message: str) -> DesktopResult:
    os.startfile(uri)  # type: ignore[attr-defined]
    return DesktopResult(message, {"state": "choose_in_windows"})


def device_settings(page: str) -> DesktopResult:
    pages = {
        "devices": "connecteddevices",
        "printers": "printers",
        "sound": "sound",
        "bluetooth": "bluetooth",
        "wi-fi": "network-wifi",
        "wifi": "network-wifi",
    }
    key = page.casefold()
    if key not in pages:
        raise ToolError("Choose devices, printers, sound, Bluetooth or Wi-Fi settings.")
    return _chooser("ms-settings:" + pages[key], f"I opened {page} settings.")


def _saved_wifi() -> dict[str, str]:
    from winrt.windows.networking.connectivity import NetworkInformation

    profiles = {}
    for profile in NetworkInformation.get_connection_profiles():
        if profile.is_wlan_connection_profile:
            try:
                ssid = (
                    profile.wlan_connection_profile_details.get_connected_ssid()
                    or profile.profile_name
                )
            except OSError:
                ssid = profile.profile_name
            if ssid:
                profiles[ssid] = profile.profile_name
    return profiles


async def _nearby_wifi() -> dict[str, tuple[Any, Any]]:
    from winrt.windows.devices.wifi import WiFiAccessStatus, WiFiAdapter

    if await WiFiAdapter.request_access_async() != WiFiAccessStatus.ALLOWED:
        raise PermissionError("Windows denied Wi-Fi scan access.")
    networks: dict[str, tuple[Any, Any]] = {}
    for adapter in await WiFiAdapter.find_all_adapters_async():
        await adapter.scan_async()
        for network in adapter.network_report.available_networks:
            if network.ssid and (
                network.ssid not in networks
                or network.signal_bars > networks[network.ssid][1].signal_bars
            ):
                networks[network.ssid] = (adapter, network)
    return networks


def _join_profile(profile: str) -> bool:
    from .windows import _system_directory

    system = _system_directory()
    result = subprocess.run(
        [str(system / "netsh.exe"), "wlan", "connect", "name=" + profile],
        cwd=system,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
    )
    return result.returncode == 0


def _wifi_is_connected(ssid: str) -> bool:
    from winrt.windows.networking.connectivity import NetworkConnectivityLevel, NetworkInformation

    try:
        return any(
            p.is_wlan_connection_profile
            and p.get_network_connectivity_level() != NetworkConnectivityLevel.NONE
            and p.wlan_connection_profile_details.get_connected_ssid() == ssid
            for p in NetworkInformation.get_connection_profiles()
        )
    except (OSError, RuntimeError):
        return False


async def _connect_saved(ssid: str, profile: str) -> DesktopResult | None:
    for attempt in range(4):
        if _wifi_is_connected(ssid):
            return DesktopResult(f"Connected to {ssid}.", {"ssid": ssid, "state": "connected"})
        if attempt == 0 and not _join_profile(profile):
            return None
        if attempt < 3:
            await asyncio.sleep(0.5)
    return DesktopResult(
        f"Windows accepted the connection request for {ssid}.", {"ssid": ssid, "state": "requested"}
    )


async def _connect_wifi(adapter: Any, network: Any) -> bool:
    from winrt.windows.devices.wifi import WiFiConnectionStatus, WiFiReconnectionKind

    result = await asyncio.wait_for(adapter.connect_async(network, WiFiReconnectionKind.MANUAL), 20)
    return bool(result.connection_status == WiFiConnectionStatus.SUCCESS)


async def wifi(query: str = "") -> DesktopResult:
    try:
        saved = _saved_wifi()
    except (OSError, RuntimeError):
        saved = {}
    # Windows already holds the credentials. A successful netsh request can still be pending.
    if query in saved and (joined := await _connect_saved(query, saved[query])):
        return joined
    scanned = True
    try:
        nearby = await asyncio.wait_for(_nearby_wifi(), 15)
    except (OSError, RuntimeError, asyncio.TimeoutError):
        scanned, nearby = False, {}
    names = sorted(saved.keys() | nearby.keys(), key=str.casefold)
    if not query:
        message = (
            "Wi-Fi networks: " + ", ".join(names[:8]) + "."
            if names
            else "No Wi-Fi networks were listed."
        )
        if not scanned:
            message += " A nearby scan needs Windows Wi-Fi and location access."
        return DesktopResult(
            message, {"nearby": sorted(nearby), "saved": sorted(saved), "scanned": scanned}
        )
    if names and any(n.casefold() == query.casefold() for n in names):
        name = select_name(names, query, "Wi-Fi network", exact=True)
        if name in saved and name != query and (joined := await _connect_saved(name, saved[name])):
            return joined
        if name in nearby:
            adapter, network = nearby[name]
            try:
                if await _connect_wifi(adapter, network):
                    return DesktopResult(
                        f"Connected to {name}.", {"ssid": name, "state": "connected"}
                    )
            except (OSError, RuntimeError, asyncio.TimeoutError):
                pass
    return _chooser(
        "ms-availablenetworks:",
        f"Choose {query} in Windows Wi-Fi. Enter its password there if asked.",
    )


@dataclass
class _Accessory:
    info: Any
    name: str
    paired: bool
    connected: bool


def _accessories() -> list[_Accessory]:
    from winrt import system
    from winrt.windows.devices.bluetooth import BluetoothDevice, BluetoothLEDevice
    from winrt.windows.devices.enumeration import DeviceInformation, DeviceInformationKind

    connected = "System.Devices.Aep.IsConnected"
    address = "System.Devices.Aep.DeviceAddress"
    selectors = (
        radio.get_device_selector_from_pairing_state(paired)
        for radio in (BluetoothDevice, BluetoothLEDevice)
        for paired in (True, False)
    )
    watcher = DeviceInformation.create_watcher_with_kind_aqs_filter_and_additional_properties(
        " OR ".join(f"({s})" for s in selectors),
        [connected, address],
        DeviceInformationKind.ASSOCIATION_ENDPOINT,
    )
    devices: dict[str, Any] = {}
    lock = threading.Lock()
    done = threading.Event()

    def added(_: Any, item: Any) -> None:
        with lock:
            devices[item.id] = item

    def updated(_: Any, change: Any) -> None:
        with lock:
            if change.id in devices:
                devices[change.id].update(change)

    def removed(_: Any, change: Any) -> None:
        with lock:
            devices.pop(change.id, None)

    def completed(_: Any, __: Any) -> None:
        done.set()

    handlers = [
        (watcher.add_added, watcher.remove_added, added),
        (watcher.add_updated, watcher.remove_updated, updated),
        (watcher.add_removed, watcher.remove_removed, removed),
        (watcher.add_enumeration_completed, watcher.remove_enumeration_completed, completed),
    ]
    subscriptions = [(remove, add(callback)) for add, remove, callback in handlers]
    try:
        watcher.start()
        try:
            done.wait(6)
        finally:
            watcher.stop()
    finally:
        for remove, token in subscriptions:
            remove(token)
    results: dict[tuple[str, str], _Accessory] = {}
    with lock:
        for item in devices.values():
            if not item.name:
                continue
            props = item.properties
            active = (
                system.unbox_boolean(props[connected])
                if props.get(connected) is not None
                else False
            )
            key = system.unbox_string(props[address]) if props.get(address) is not None else item.id
            device = _Accessory(item, item.name, item.pairing.is_paired, active)
            previous = results.get((key, item.name))
            if not previous or (device.connected, device.paired) > (
                previous.connected,
                previous.paired,
            ):
                results[key, item.name] = device
    return sorted(results.values(), key=lambda d: d.name.casefold())


def _settings_connect(name: str) -> bool:
    """Invoke only the Connect control belonging to this device in Windows Settings."""
    import psutil
    import uiautomation as ui
    import win32gui
    import win32process

    def settings_root() -> Any:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if psutil.Process(pid).name().casefold() == "systemsettings.exe":
            return ui.ControlFromHandle(hwnd)
        return None

    def invoke(control: Any) -> bool:
        pattern = control.GetPattern(ui.PatternId.InvokePattern)
        if control.IsEnabled and pattern:
            pattern.Invoke()
            return True
        return False

    with com_thread():
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            root = settings_root()
            if root is not None:
                for label, _ in ui.WalkControl(root, maxDepth=22):
                    if label.Name.casefold() != name.casefold():
                        continue
                    card: Any = label
                    while card and card.ControlTypeName not in (
                        "ListItemControl",
                        "DataItemControl",
                    ):
                        card = card.GetParentControl()
                    if not card:
                        continue
                    buttons = [
                        b
                        for b, _ in ui.WalkControl(card, maxDepth=8)
                        if b.ControlTypeName == "ButtonControl"
                    ]
                    for button in buttons:
                        if button.Name.casefold() == "connect":
                            return invoke(button)
                    more = [b for b in buttons if b.Name.casefold().startswith("more options")]
                    if len(more) == 1 and invoke(more[0]):
                        time.sleep(0.25)
                        choices = [
                            m
                            for m, _ in ui.WalkControl(root, maxDepth=24)
                            if m.ControlTypeName == "MenuItemControl"
                            and m.Name.casefold() == "connect"
                        ]
                        return len(choices) == 1 and invoke(choices[0])
            time.sleep(0.2)
    return False


async def _pair(info: Any) -> bool:
    from winrt.windows.devices.enumeration import DevicePairingResultStatus

    result = await asyncio.wait_for(info.pairing.pair_async(), 45)
    return result.status in (
        DevicePairingResultStatus.PAIRED,
        DevicePairingResultStatus.ALREADY_PAIRED,
    )


async def bluetooth(query: str = "") -> DesktopResult:
    try:
        devices = _accessories()
    except (OSError, RuntimeError):
        if not query:
            raise ToolError(
                "Windows could not scan for Bluetooth devices. Check the radio in Settings."
            ) from None
        devices = []
    if not query:
        rows = [{"name": d.name, "paired": d.paired, "connected": d.connected} for d in devices]
        message = (
            ", ".join(
                d.name + (" (connected)" if d.connected else " (paired)" if d.paired else "")
                for d in devices[:8]
            )
            or "No named devices found"
        )
        return DesktopResult(message + ".", {"devices": rows})
    if not any(query.casefold() in d.name.casefold() for d in devices):
        return _chooser(
            "ms-settings:bluetooth",
            f"Put {query} in pairing mode and select Add device in Bluetooth settings.",
        )
    name = select_name([d.name for d in devices], query, "Bluetooth device")
    device = next(d for d in devices if d.name == name)
    if device.connected:
        return DesktopResult(f"{name} is connected.", {"device": name, "state": "connected"})
    if not device.paired:
        try:
            if await _pair(device.info):
                return DesktopResult(
                    f"{name} is paired. Windows manages the device connection.",
                    {"device": name, "state": "paired"},
                )
        except (OSError, RuntimeError, asyncio.TimeoutError):
            pass
        return _chooser(
            "ms-settings:bluetooth", f"Select {name} in Bluetooth settings to finish pairing."
        )
    choice = _chooser(
        "ms-settings:connecteddevices",
        f"Select {name} in Bluetooth settings and choose Connect if available.",
    )
    try:
        requested = _settings_connect(name)
    except Exception:
        # The Settings accessibility tree differs by Windows version and display language.
        requested = False
    if requested:
        return DesktopResult(
            f"Windows accepted the connection request for {name}.",
            {"device": name, "state": "requested"},
        )
    return choice
