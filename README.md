# fabric-mcp

An [MCP](https://modelcontextprotocol.io) server exposing the desktop
services of the [Fabric framework](https://github.com/fabric-development/fabric)
as tools: audio, notifications, power profiles, bluetooth, and window-manager
control (i3/Sway, Hyprland, Niri).

Runs as a stdio MCP server (the default for `mcp.run()`); requires Python
3.11+, PyGObject, and — for the interesting parts — a desktop session with
the relevant pieces (Cvc, PowerProfiles, GNOME Bluetooth, ...) available.

## Install

```sh
cd ~/Projects/fabric-mcp
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e .
```

(`--system-site-packages` so the venv can see PyGObject, the Debian/system
package.) Fabric itself must be importable (user-site install, a checkout on
`PYTHONPATH`, or system site-packages). The server also probes a few common
user-site paths as a fallback.

## Tools

28 tools in six groups:

### Status

| Tool | Description |
| --- | --- |
| `fabric_status` | Environment probe: fabric version, detected WM, available backends. **Start here.** |
| `dbus_fabric_services` | `org.Fabric.fabric.*` names owned on the session bus |

### Audio (Cvc)

| Tool | Description |
| --- | --- |
| `audio_list_streams` | All speakers/mics/apps/recorders with volume & mute |
| `audio_set_volume` | Set volume 0–100 (`speaker`, `microphone`, stream id, or `app:<name>`) |
| `audio_set_muted` | Mute/unmute a stream (same targeting) |

### Notifications & power

| Tool | Description |
| --- | --- |
| `notify_send` | Desktop notification via the freedesktop daemon |
| `notify_close` | Close a notification by id |
| `power_profiles_status` | Profiles, active profile, holds, degradation |
| `power_profiles_set` | `performance` / `balanced` / `power-saver` |

### Bluetooth (GNOME Bluetooth)

| Tool | Description |
| --- | --- |
| `bluetooth_status` | Adapter state, powered, scanning |
| `bluetooth_devices` | Known devices with pairing/connection/battery |
| `bluetooth_power` | Adapter on/off |
| `bluetooth_scan` | Start/stop discovery |

### Window managers

| Tool | Description |
| --- | --- |
| `wm_workspaces_tool` | Workspaces of the detected WM |
| `wm_windows` | Open windows (id, title, app, focused, workspace) |
| `wm_active_window` | Focused window + active workspace |
| `wm_monitors` | Monitors: resolution, scale, active workspace |
| `wm_focus_workspace` | Switch workspace |
| `wm_close_active` | Close the focused window |
| `wm_fullscreen` | Toggle fullscreen on the focused window |
| `wm_toggle_floating` | Toggle floating on the focused window |
| `wm_move_active_to_workspace` | Move the focused window elsewhere (no follow) |
| `wm_command` | Raw i3-msg / hyprctl / niri-IPC command |

### Misc

| Tool | Description |
| --- | --- |
| `spawn` | Launch a detached process (the WM picks it up) |
| `dbus_call` | Call any D-Bus method, return the unpacked reply |
| `screenshot` | grim (optionally + slurp region) → PNG file path |
| `clipboard_set` / `clipboard_get` | Wayland clipboard via wl-clipboard |

Window-manager tools auto-detect Hyprland (`HYPRLAND_INSTANCE_SIGNATURE`),
Niri (`NIRI_SOCKET`) or i3/Sway (`i3 --get-socketpath`).

## Hyprland 0.55+ Lua dispatch protocol

With a Lua config, Hyprland evaluates dispatched commands as Lua
(`return hl.dispatch(<cmd>)`), so the legacy string forms break:
`dispatch workspace 3` becomes the invalid Lua `return hl.dispatch(workspace 3)`
(the same breakage that hit waybar's workspace clicks —
[hyprwm/Hyprland#15887](https://github.com/hyprwm/Hyprland/discussions/15887)).

The server detects `configProvider: lua` via `hyprctl systeminfo` and sends
Lua dispatcher expressions instead:

| Action | Lua form |
| --- | --- |
| Focus workspace | `hl.dsp.focus({ workspace = "2" })` |
| Focus window | `hl.dsp.focus({ window = "0xaddress" })` |
| Close | `hl.dsp.window.close()` |
| Fullscreen | `hl.dsp.window.fullscreen({ action = "toggle" })` |
| Float | `hl.dsp.window.float({ action = "toggle" })` |
| Move window | `hl.dsp.window.move({ workspace = "9" })` |

## Run manually

```sh
.venv/bin/python -m fabric_mcp
```

## OpenCode

```json
{
  "mcp": {
    "fabric": {
      "type": "local",
      "command": ["~/Projects/fabric-mcp/.venv/bin/fabric-mcp"],
      "enabled": true
    }
  }
}
```
