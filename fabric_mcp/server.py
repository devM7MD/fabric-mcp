"""The MCP server: Fabric framework desktop services as tools.

Domains:
- status:      environment probe (fabric version, running WMs, fabric D-Bus services)
- audio:       Cvc mixer (streams, volume, mute)
- notifications: freedesktop notification daemon (send/close)
- power:       PowerProfiles (status, set profile)
- bluetooth:   GNOME Bluetooth (adapter state, devices, power, scan)
- window managers: i3/Sway, Hyprland and Niri (workspaces, windows, focus,
  close/fullscreen/float, move, monitors, raw commands)
- misc: spawn, generic dbus_call, screenshots (grim/slurp), clipboard
  (wl-clipboard)
"""

from __future__ import annotations

import json
import os
from typing import Any

from mcp.server.fastmcp import FastMCP

from fabric_mcp.context import (
    context,
    detect_window_manager,
    hyprctl,
    hyprland_dispatch,
    wm_workspaces,
)

#: Hyprland Lua dispatcher syntaxes (verified on Hyprland 0.57 with a Lua
#: config) mapped against their legacy string forms.
_LUA_DISPATCH = {
    "close": ("hl.dsp.window.close()", "killactive"),
    "fullscreen": ("hl.dsp.window.fullscreen({ action = \"toggle\" })", "fullscreen toggle"),
    "float": ("hl.dsp.window.float({ action = \"toggle\" })", "togglefloating"),
}

mcp = FastMCP(
    "fabric-mcp",
    instructions=(
        "Tools for a desktop running the Fabric framework (https://github.com/"
        "fabric-desktop/fabric): audio streams & volume, notifications, power "
        "profiles, bluetooth, and i3/Sway/Hyprland/Niri window management. "
        "Tools degrade gracefully: each reports which part of the desktop is "
        "available. Start with `fabric_status`."
    ),
)


def _err(e: Exception) -> dict:
    return {"error": f"{type(e).__name__}: {e}"}


def _ok(data: Any) -> dict:
    return data if isinstance(data, dict) else {"result": data}


# --------------------------------------------------------------------- status


@mcp.tool()
def fabric_status() -> dict:
    """Probe the environment: fabric version, detected window manager, and
    which fabric services (audio, power profiles, bluetooth) can be loaded.
    Always start here."""
    from gi.repository import GLib

    import fabric

    report: dict[str, Any] = {
        "python": GLib._version if hasattr(GLib, "_version") else None,
        "fabric": getattr(fabric, "__version__", "unknown"),
        "window_manager": detect_window_manager(),
        "services_loaded": context.loaded_services,
    }

    try:
        from importlib.metadata import version

        report["fabric"] = version("fabric")
    except Exception:
        pass

    # Cvc (audio) typelib
    try:
        gi_cvc = __import__("gi.repository", fromlist=["Cvc"])
        report["audio_available"] = hasattr(gi_cvc, "Cvc")
    except Exception:
        report["audio_available"] = False

    # GNOME Bluetooth typelib
    try:
        __import__("gi.repository", fromlist=["GnomeBluetooth"])
        report["bluetooth_available"] = True
    except Exception:
        report["bluetooth_available"] = False

    # PowerProfiles on the system bus
    try:
        from gi.repository import Gio

        bus = context.system_bus()
        has_owner = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", ("net.hadess.PowerProfiles",)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            2000,
        ).unpack()[0]
        report["power_profiles_available"] = bool(has_owner)
    except Exception:
        report["power_profiles_available"] = None

    return report


@mcp.tool()
def dbus_fabric_services() -> dict:
    """List the Fabric D-Bus names currently owned on the session bus
    (org.Fabric.fabric.* — i.e. which services a running fabric-desktop
    has registered)."""
    from gi.repository import GLib, Gio

    try:
        bus = context.session_bus()
        names = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ListNames",
            None,
            GLib.VariantType("(as)"),
            Gio.DBusCallFlags.NONE,
            2000,
        ).unpack()[0]
        fabric_names = sorted(n for n in names if n.startswith("org.Fabric.fabric"))
        return {"fabric_bus_names": fabric_names, "count": len(fabric_names)}
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------------- audio


def _stream_to_dict(stream) -> dict:
    return {
        "id": stream.id,
        "type": type(stream).__name__,
        "name": stream.name,
        "description": stream.description,
        "application_id": stream.application_id,
        "volume": round(stream.volume),
        "muted": stream.muted,
        "icon": stream.icon_name,
    }


def _all_streams() -> list:
    audio = context.audio()
    return [
        *audio.speakers,
        *audio.microphones,
        *audio.applications,
        *audio.recorders,
    ]


def _resolve_stream(target: str):
    """Resolve a target: 'speaker', 'microphone', a stream id, or
    'app:<substring>' (case-insensitive match on stream name)."""
    audio = context.audio()
    if target in ("speaker", "microphone"):
        stream = audio.speaker if target == "speaker" else audio.microphone
        if stream is None:
            raise RuntimeError(f"no default {target} stream")
        return stream

    if target.isdigit():
        for stream in _all_streams():
            if stream.id == int(target):
                return stream
        raise RuntimeError(f"no stream with id {target}")

    if target.startswith("app:"):
        needle = target[4:].lower()
        for stream in _all_streams():
            if needle in (stream.name or "").lower():
                return stream
        raise RuntimeError(f"no stream matching app:{needle}")

    raise RuntimeError(
        "target must be 'speaker', 'microphone', a numeric stream id, or 'app:<name>'"
    )


@mcp.tool()
def audio_list_streams() -> dict:
    """List all audio streams (speakers, microphones, applications,
    recorders) with their volume and mute state."""
    try:
        audio = context.audio()
        return {
            "state": audio.state,
            "max_volume": audio.max_volume,
            "default_speaker": (
                _stream_to_dict(audio.speaker) if audio.speaker else None
            ),
            "default_microphone": (
                _stream_to_dict(audio.microphone) if audio.microphone else None
            ),
            "streams": [_stream_to_dict(s) for s in _all_streams()],
        }
    except Exception as e:
        return _err(e)


@mcp.tool()
def audio_set_volume(target: str, volume: int) -> dict:
    """Set the volume (0-100) of a stream.

    target: 'speaker', 'microphone', a numeric stream id, or 'app:<name>'
    (substring match on the stream's name).
    """
    try:
        stream = _resolve_stream(target)
        stream.volume = max(0, min(100, volume))
        return _stream_to_dict(stream)
    except Exception as e:
        return _err(e)


@mcp.tool()
def audio_set_muted(target: str, muted: bool) -> dict:
    """Mute/unmute a stream.

    target: 'speaker', 'microphone', a numeric stream id, or 'app:<name>'.
    """
    try:
        stream = _resolve_stream(target)
        stream.muted = muted
        return _stream_to_dict(stream)
    except Exception as e:
        return _err(e)


# -------------------------------------------------------------- notifications


@mcp.tool()
def notify_send(
    summary: str,
    body: str = "",
    app_name: str = "fabric-mcp",
    icon: str = "",
    urgency: str = "normal",
    timeout_ms: int = -1,
) -> dict:
    """Send a desktop notification through the freedesktop notification
    daemon (whatever is running — typically fabric-desktop).

    urgency: 'low', 'normal' or 'critical'. timeout_ms: -1 uses the daemon
    default. Returns the notification id (use it with notify_close).
    """
    from gi.repository import GLib, Gio

    try:
        urgency_map = {"low": 0, "normal": 1, "critical": 2}
        bus = context.session_bus()
        result = bus.call_sync(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "Notify",
            GLib.Variant(
                "(susssasa{sv}i)",
                (
                    app_name,
                    0,  # replaces_id
                    icon,
                    summary,
                    body,
                    [],  # actions
                    {"urgency": GLib.Variant("s", urgency)},
                    timeout_ms,
                ),
            ),
            GLib.VariantType("(u)"),
            Gio.DBusCallFlags.NONE,
            5000,
        )
        return {"id": result.unpack()[0], "summary": summary, "urgency": urgency}
    except Exception as e:
        return _err(e)


@mcp.tool()
def notify_close(notification_id: int) -> dict:
    """Close a notification by its id (as returned by notify_send)."""
    from gi.repository import GLib, Gio

    try:
        bus = context.session_bus()
        bus.call_sync(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "CloseNotification",
            GLib.Variant("(u)", (notification_id,)),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
        )
        return {"closed": notification_id}
    except Exception as e:
        return _err(e)


# --------------------------------------------------------------------- power


@mcp.tool()
def power_profiles_status() -> dict:
    """Show power profiles: available profiles, the active one, and holds
    (e.g. 'performance' held by a daemon)."""
    try:
        pp = context.power_profiles()
        return {
            "active_profile": pp.active_profile,
            "profiles": pp.profiles,
            "battery_aware": pp.battery_aware,
            "actions": pp.actions,
            "active_profile_holds": pp.active_profile_holds,
            "performance_degraded": pp.performance_degraded,
            "performance_inhibited": pp.performance_inhibited,
        }
    except Exception as e:
        return _err(e)


@mcp.tool()
def power_profiles_set(profile: str) -> dict:
    """Set the active power profile ('performance', 'balanced' or
    'power-saver'). Use power_profiles_status to see what's available."""
    try:
        pp = context.power_profiles()
        pp.active_profile = profile
        return {"active_profile": pp.active_profile}
    except Exception as e:
        return _err(e)


# ------------------------------------------------------------------ bluetooth


def _bt_device_to_dict(device) -> dict:
    return {
        "address": device.address,
        "name": device.name,
        "alias": device.alias,
        "type": device.type,
        "icon": device.icon_name,
        "paired": device.paired,
        "trusted": device.trusted,
        "connected": device.connected,
        "battery_level": device.battery_level,
    }


@mcp.tool()
def bluetooth_status() -> dict:
    """Adapter state: powered, scanning, address and device count."""
    try:
        bt = context.bluetooth()
        return {
            "state": bt.state,
            "powered": bt.powered,
            "scanning": bt.scanning,
            "address": bt.address,
            "device_count": len(bt.devices),
            "connected_count": len(bt.connected_devices),
        }
    except Exception as e:
        return _err(e)


@mcp.tool()
def bluetooth_devices() -> dict:
    """List known bluetooth devices with pairing/connection state and
    battery level (when reported)."""
    try:
        bt = context.bluetooth()
        return {"devices": [_bt_device_to_dict(d) for d in bt.devices]}
    except Exception as e:
        return _err(e)


@mcp.tool()
def bluetooth_power(power: bool) -> dict:
    """Turn the bluetooth adapter on or off."""
    try:
        bt = context.bluetooth()
        bt.powered = power
        return {"powered": bt.powered, "state": bt.state}
    except Exception as e:
        return _err(e)


@mcp.tool()
def bluetooth_scan(scan: bool = True) -> dict:
    """Start or stop device discovery."""
    try:
        bt = context.bluetooth()
        bt.scanning = scan
        return {"scanning": bt.scanning}
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------- window managers


@mcp.tool()
def wm_workspaces_tool() -> dict:
    """List workspaces of the detected window manager (i3/Sway, Hyprland
    or Niri), including which one is active."""
    try:
        wm, workspaces = wm_workspaces()
        if wm is None:
            return {"error": "no supported window manager detected"}
        return {"window_manager": wm, "workspaces": workspaces}
    except Exception as e:
        return _err(e)


@mcp.tool()
def wm_windows() -> dict:
    """List open windows of the detected window manager (id, title, app,
    focused state, workspace)."""
    from fabric.hyprland.service import Hyprland
    from fabric.i3.service import I3

    try:
        wm = detect_window_manager()
        if wm == "hyprland":
            clients = hyprctl(["clients"])
            windows = [
                {
                    "address": c.get("address"),
                    "class": c.get("class"),
                    "title": c.get("title"),
                    "pid": c.get("pid"),
                    "workspace": c.get("workspace", {}).get("name")
                    if isinstance(c.get("workspace"), dict)
                    else c.get("workspace"),
                    "focused": bool(c.get("focused")),
                    "fullscreen": bool(c.get("fullscreen")),
                    "urgent": bool(c.get("urgent")),
                }
                for c in clients
            ]
            return {"window_manager": "hyprland", "windows": windows}

        if wm == "i3":
            reply = I3.send_command("tree")
            windows = []

            def walk(node, workspace: str):
                if node.get("type") == "workspace":
                    workspace = node.get("name", workspace)
                for child in node.get("nodes", []) + node.get(
                    "floating_nodes", []
                ):
                    walk(child, workspace)
                if node.get("window") is not None:
                    windows.append(
                        {
                            "id": node.get("id"),
                            "name": node.get("name"),
                            "app_id": (node.get("window_properties") or {}).get(
                                "class"
                            ),
                            "workspace": workspace,
                            "focused": bool(node.get("focused")),
                            "urgent": bool(node.get("urgent")),
                        }
                    )

            for node in reply.reply:
                walk(node)
            return {"window_manager": "i3", "windows": windows}

        if wm == "niri":
            reply = context.niri().send_command({"Windows": None})
            windows = []
            if reply.is_ok:
                data = json.loads(bytes(reply.reply).decode())
                for item in data.get("Ok", []):
                    window = item.get("Window", item)
                    windows.append(
                        {
                            "id": window.get("id"),
                            "title": window.get("title"),
                            "app_id": window.get("app_id"),
                            "workspace_id": window.get("workspace_id"),
                            "is_focused": window.get("is_focused"),
                            "is_floating": window.get("is_floating"),
                        }
                    )
            return {"window_manager": "niri", "windows": windows}

        return {"error": "no supported window manager detected"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def wm_focus_workspace(workspace: str) -> dict:
    """Switch to a workspace by name/number on the detected window manager."""
    from fabric.hyprland.service import Hyprland
    from fabric.i3.service import I3

    try:
        wm = detect_window_manager()
        if wm == "hyprland":
            # Hyprland >= 0.55 (Lua configs) only accepts Lua dispatcher
            # expressions: `hyprctl dispatch workspace N` becomes the invalid
            # Lua `return hl.dispatch(workspace N)`.
            ok = hyprland_dispatch(
                f'hl.dsp.focus({{ workspace = "{workspace}" }})',
                f"workspace {workspace}",
            )
            return {"window_manager": "hyprland", "ok": ok}
        if wm == "i3":
            reply = I3.send_command(f'workspace "{workspace}"')
            return {"window_manager": "i3", "ok": reply.is_ok}
        if wm == "niri":
            reply = context.niri().send_command(
                {"Action": {"FocusWorkspace": {"reference": {"Name": workspace}}}}
            )
            return {"window_manager": "niri", "ok": reply.is_ok}
        return {"error": "no supported window manager detected"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def wm_command(command: str, window_manager: str = "auto") -> dict:
    """Send a raw command to the window manager.

    - i3:      an i3-msg command, e.g. `workspace next`, `kill`,
               `focus left`, `exec firefox`
    - hyprland: a hyprctl command, e.g. `killactive`,
               `movetoworkspace 3`. NOTE: on Hyprland >= 0.55 with a Lua
               config, `dispatch` needs Lua dispatcher syntax:
               `dispatch hl.dsp.focus({ workspace = "2" })`
    - niri:    a JSON string of a niri IPC request, e.g.
               '{"Action": {"Spawn": {"command": "firefox"}}}'
    """
    from fabric.hyprland.service import Hyprland
    from fabric.i3.service import I3

    try:
        wm = window_manager if window_manager != "auto" else detect_window_manager()
        if wm is None:
            return {"error": "no supported window manager detected"}

        if wm == "hyprland":
            reply = Hyprland.send_command(command)
            return {
                "window_manager": "hyprland",
                "ok": reply.is_ok,
                "reply": bytes(reply.reply).decode(errors="replace"),
            }
        if wm == "i3":
            reply = I3.send_command(command)
            return {"window_manager": "i3", "ok": reply.is_ok, "reply": reply.reply}
        if wm == "niri":
            reply = context.niri().send_command(json.loads(command))
            return {
                "window_manager": "niri",
                "ok": reply.is_ok,
                "reply": json.loads(bytes(reply.reply).decode()),
            }
        return {"error": f"unknown window manager '{wm}'"}
    except Exception as e:
        return _err(e)


def _wm_dispatch(lua_key: str, legacy: str, i3_command: str, niri_action: dict) -> dict:
    """Dispatch one action on the detected WM.

    ``lua_key`` indexes :data:`_LUA_DISPATCH` (lua expression + legacy
    form); the i3/niri columns are the equivalents for the other WMs.
    """
    wm = detect_window_manager()
    if wm is None:
        return {"error": "no supported window manager detected"}
    if wm == "hyprland":
        lua, legacy_form = _LUA_DISPATCH[lua_key]
        return {"window_manager": wm, "ok": hyprland_dispatch(lua, legacy_form)}
    if wm == "i3":
        from fabric.i3.service import I3

        reply = I3.send_command(i3_command)
        return {"window_manager": wm, "ok": reply.is_ok}
    if wm == "niri":
        reply = context.niri().send_command({"Action": niri_action})
        return {"window_manager": wm, "ok": reply.is_ok}
    return {"error": f"unknown window manager '{wm}'"}


@mcp.tool()
def wm_close_active() -> dict:
    """Close (kill) the focused window."""
    try:
        return _wm_dispatch("close", "killactive", "kill", {"CloseWindow": None})
    except Exception as e:
        return _err(e)


@mcp.tool()
def wm_fullscreen() -> dict:
    """Toggle fullscreen on the focused window.

    (Niri's IPC can only report/enable fullscreen, not query it, so there
    this enables fullscreen; use wm_command to leave it.)
    """
    try:
        return _wm_dispatch(
            "fullscreen", "fullscreen toggle", "fullscreen toggle",
            {"Fullscreen": {"fullscreen": True}},
        )
    except Exception as e:
        return _err(e)


@mcp.tool()
def wm_toggle_floating() -> dict:
    """Toggle floating mode on the focused window."""
    try:
        return _wm_dispatch(
            "float", "togglefloating", "floating toggle",
            {"ToggleWindowFloating": None},
        )
    except Exception as e:
        return _err(e)


@mcp.tool()
def wm_move_active_to_workspace(workspace: str) -> dict:
    """Move the focused window to another workspace (without following)."""
    try:
        return _move_active(workspace)
    except Exception as e:
        return _err(e)


def _move_active(workspace: str) -> dict:
    wm = detect_window_manager()
    if wm is None:
        return {"error": "no supported window manager detected"}
    if wm == "hyprland":
        ok = hyprland_dispatch(
            f'hl.dsp.window.move({{ workspace = "{workspace}" }})',
            f"movetoworkspace {workspace}",
        )
        return {"window_manager": wm, "ok": ok}
    if wm == "i3":
        from fabric.i3.service import I3

        reply = I3.send_command(f'move window to workspace "{workspace}"')
        return {"window_manager": wm, "ok": reply.is_ok}
    if wm == "niri":
        reply = context.niri().send_command(
            {"Action": {"MoveWindowToWorkspace": {"reference": {"Name": workspace}}}}
        )
        return {"window_manager": wm, "ok": reply.is_ok}
    return {"error": f"unknown window manager '{wm}'"}


@mcp.tool()
def wm_monitors() -> dict:
    """List monitors/displays: name, resolution, scale and the active
    workspace on each (Hyprland; i3/Niri report workspace geometry/output
    instead)."""
    try:
        wm = detect_window_manager()
        if wm == "hyprland":
            monitors = [
                {
                    "id": m.get("id"),
                    "name": m.get("name"),
                    "description": m.get("description"),
                    "width": m.get("width"),
                    "height": m.get("height"),
                    "refresh_rate": m.get("refreshRate"),
                    "x": m.get("x"),
                    "y": m.get("y"),
                    "scale": m.get("scale"),
                    "focused": bool(m.get("focused")),
                    "active_workspace": (m.get("activeWorkspace") or {}).get("id"),
                }
                for m in hyprctl(["monitors"])
            ]
            return {"window_manager": "hyprland", "monitors": monitors}
        if wm == "i3":
            from fabric.i3.service import I3

            reply = I3.send_command("workspaces")
            return {
                "window_manager": "i3",
                "workspaces": [
                    {
                        "name": w.get("name"),
                        "focused": bool(w.get("focused")),
                        "rect": w.get("rect"),
                    }
                    for w in reply.reply
                ],
            }
        if wm == "niri":
            _, workspaces = wm_workspaces()
            return {
                "window_manager": "niri",
                "outputs": sorted(
                    {
                        w.get("output")
                        for w in workspaces
                        if isinstance(w, dict) and w.get("output")
                    }
                ),
                "workspaces": workspaces,
            }
        return {"error": "no supported window manager detected"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def wm_active_window() -> dict:
    """The focused window and the active workspace of the detected WM."""
    try:
        wm = detect_window_manager()
        if wm == "hyprland":
            window = hyprctl(["activewindow"])
            workspace = hyprctl(["activeworkspace"])
            return {
                "window_manager": wm,
                "window": (
                    {
                        "address": window.get("address"),
                        "class": window.get("class"),
                        "title": window.get("title"),
                        "pid": window.get("pid"),
                        "workspace": (window.get("workspace") or {}).get("name"),
                        "fullscreen": bool(window.get("fullscreen")),
                        "floating": bool(window.get("floating")),
                    }
                    if isinstance(window, dict)
                    else window
                ),
                "workspace": (
                    {
                        "id": workspace.get("id"),
                        "name": workspace.get("name"),
                        "monitor": workspace.get("monitor"),
                    }
                    if isinstance(workspace, dict)
                    else workspace
                ),
            }
        if wm == "i3":
            from fabric.i3.service import I3

            reply = I3.send_command("tree")
            found: dict = {}

            def walk(node, workspace: str):
                if node.get("type") == "workspace":
                    workspace = node.get("name", workspace)
                if node.get("focused") and node.get("window") is not None:
                    found.update(
                        {
                            "id": node.get("id"),
                            "name": node.get("name"),
                            "app_id": (node.get("window_properties") or {}).get(
                                "class"
                            ),
                            "workspace": workspace,
                        }
                    )
                for child in node.get("nodes", []) + node.get(
                    "floating_nodes", []
                ):
                    walk(child, workspace)

            for node in reply.reply:
                walk(node)
            return {"window_manager": wm, "window": found or None}
        if wm == "niri":
            reply = context.niri().send_command({"Windows": None})
            if reply.is_ok:
                data = json.loads(bytes(reply.reply).decode())
                for item in data.get("Ok", []):
                    window = item.get("Window", item)
                    if window.get("is_focused"):
                        return {"window_manager": wm, "window": window}
            return {"window_manager": wm, "window": None}
        return {"error": "no supported window manager detected"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def spawn(command: str, args: list[str] | None = None) -> dict:
    """Spawn a process detached from the MCP server (e.g. `spawn("firefox")`
    or `spawn("alacritty", ["-e", "htop"])`). The WM picks it up like any
    other Wayland/X11 client."""
    import subprocess

    try:
        cmd = [command, *(args or [])]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        return {"pid": proc.pid, "command": cmd}
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------------- dbus


def _dbus_sig(value: Any) -> str:
    if isinstance(value, bool):
        return "b"
    if isinstance(value, int):
        return "i"
    if isinstance(value, float):
        return "d"
    if isinstance(value, str):
        return "s"
    if isinstance(value, dict):
        return "a{sv}"
    if isinstance(value, list):
        return "as" if all(isinstance(v, str) for v in value) else "aa{sv}"
    return "s"


def _dbus_params_variant(params: list):
    """Build a GLib.Variant from a JSON-decoded list of arguments.

    A single argument is passed bare; several are packed into a tuple.
    """
    from gi.repository import GLib

    if len(params) == 1:
        return GLib.Variant(_dbus_sig(params[0]), params[0])
    sig = "".join(_dbus_sig(p) for p in params)
    return GLib.Variant(f"({sig})", params)


@mcp.tool()
def dbus_call(
    destination: str,
    object_path: str,
    interface: str,
    method: str,
    params: str = "",
    reply_type: str = "",
    bus: str = "session",
) -> dict:
    """Call a D-Bus method on any bus and return the unpacked reply.

    - params: JSON array of arguments, e.g. ``'["HDMI-A-1", 1920]'`` or
      ``'[1, "name"]'``; ints map to i, floats to d, strings to s, bools to
      b, dicts to a{sv}, lists of strings to as. Empty = no parameters.
    - reply_type: expected GVariant type of the reply, e.g. ``"s"`` or
      ``"(susssasa{sv}i)"``; empty = whatever comes back.
    - bus: "session" or "system".

    Example: list Fabric services without the fabric-specific tool::

        dbus_call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                  "org.freedesktop.DBus", "ListNames")
    """
    from gi.repository import GLib, Gio

    try:
        conn = context.session_bus() if bus != "system" else context.system_bus()
        param_variant = _dbus_params_variant(json.loads(params)) if params else None
        result = conn.call_sync(
            destination,
            object_path,
            interface,
            method,
            param_variant,
            GLib.VariantType(reply_type) if reply_type else None,
            Gio.DBusCallFlags.NONE,
            5000,
        )
        return {"reply": json.loads(json.dumps(result.unpack(), default=str))}
    except Exception as e:
        return _err(e)


# -------------------------------------------------------- screenshots & clipboard


@mcp.tool()
def screenshot(path: str = "", region: bool = False) -> dict:
    """Take a screenshot with grim (Wayland) and save it as a PNG.

    region=True selects an area interactively via slurp. path: destination
    file (default: a timestamped file in the system temp dir). Returns the
    path — feed it to an image-capable tool to view it.
    """
    import os
    import subprocess
    import tempfile
    import time

    try:
        if not path:
            path = os.path.join(
                tempfile.gettempdir(), f"fabric-mcp-{int(time.time())}.png"
            )
        if region:
            geometry = subprocess.run(
                ["slurp"], capture_output=True, text=True, check=True
            ).stdout.strip()
            if not geometry:
                return {"error": "slurp: no region selected"}
            subprocess.run(["grim", "-g", geometry, path], check=True)
        else:
            subprocess.run(["grim", path], check=True)
        return {"path": path, "bytes": os.path.getsize(path)}
    except Exception as e:
        return _err(e)


@mcp.tool()
def clipboard_set(text: str) -> dict:
    """Copy text into the Wayland clipboard (wl-copy)."""
    import subprocess

    try:
        subprocess.run(["wl-copy"], input=text, text=True, check=True)
        return {"copied": len(text), "preview": text[:120]}
    except Exception as e:
        return _err(e)


@mcp.tool()
def clipboard_get(max_chars: int = 2000) -> dict:
    """Read the current Wayland clipboard contents (wl-paste)."""
    import subprocess

    try:
        text = subprocess.run(
            ["wl-paste", "--no-newline"], capture_output=True, text=True, check=True
        ).stdout
        return {"text": text[:max_chars], "truncated": len(text) > max_chars}
    except Exception as e:
        return _err(e)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()