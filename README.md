# fabric-mcp

An [MCP](https://modelcontextprotocol.io) server exposing the desktop
services of the [Fabric framework](https://github.com/fabric-desktop/fabric)
as tools: audio, notifications, power profiles, bluetooth, and window-manager
control (i3/Sway, Hyprland, Niri).

Runs as a stdio MCP server (the default for `mcp.run()`); requires Python
3.11+, PyGObject, and — for the interesting parts — a desktop session with
the relevant pieces (Cvc, PowerProfiles, GNOME Bluetooth, ...) available.

## Install

```sh
cd ~/Projects/fabric-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
```

Fabric itself must be importable (user-site install, a checkout on
`PYTHONPATH`, or a venv created with `--system-site-packages`). The server
also probes a few common user-site paths as a fallback.

## Tools

| Tool | Description |
| --- | --- |
| `fabric_status` | Environment probe: fabric version, detected WM, available backends. **Start here.** |
| `dbus_fabric_services` | `org.Fabric.fabric.*` names owned on the session bus |
| `audio_list_streams` | All speakers/mics/apps/recorders with volume & mute |
| `audio_set_volume` | Set volume 0–100 (`speaker`, `microphone`, stream id, or `app:<name>`) |
| `audio_set_muted` | Mute/unmute a stream (same targeting) |
| `notify_send` | Desktop notification via the freedesktop daemon |
| `notify_close` | Close a notification by id |
| `power_profiles_status` | Profiles, active profile, holds, degradation |
| `power_profiles_set` | `performance` / `balanced` / `power-saver` |
| `bluetooth_status` | Adapter state, powered, scanning |
| `bluetooth_devices` | Known devices with pairing/connection/battery |
| `bluetooth_power` | Adapter on/off |
| `bluetooth_scan` | Start/stop discovery |
| `wm_workspaces_tool` | Workspaces of the detected WM |
| `wm_windows` | Open windows (id, title, app, focused, workspace) |
| `wm_focus_workspace` | Switch workspace |
| `wm_command` | Raw i3-msg / hyprctl / niri-IPC command |

Window-manager tools auto-detect Hyprland (`HYPRLAND_INSTANCE_SIGNATURE`),
Niri (`NIRI_SOCKET`) or i3/Sway (`i3 --get-socketpath`).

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