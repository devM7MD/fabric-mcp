"""Shared context: a GLib main loop + lazily created Fabric services.

Fabric services need a running GLib main loop to keep their signal
subscriptions and D-Bus/GI connections alive, so the context spins one up
on a daemon thread the first time a service is requested.

Services are created lazily and cached; every accessor raises a friendly
RuntimeError (surfaced to the LLM as a tool error) when the underlying
desktop piece (Cvc, GNOME Bluetooth, PowerProfiles, ...) isn't available.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from typing import Any, Callable

import gi

gi.require_version("Gtk", "3.0")

from gi.repository import GLib  # noqa: E402


def _ensure_fabric_importable() -> None:
    """Make sure ``import fabric`` works even from a bare venv.

    The fabric package usually lives in the user-site (``pip install
    --user``) or a local checkout; a venv without ``--system-site-packages``
    would not see it.
    """
    try:
        import fabric  # noqa: F401

        return
    except ImportError:
        pass

    candidates = [
        os.path.expanduser("~/.local/lib/python3.14/site-packages"),
        os.path.expanduser("~/.local/lib/python3.12/site-packages"),
        os.path.expanduser("~/.local/lib/python3.13/site-packages"),
        os.path.expanduser("~/.local/lib/python3.11/site-packages"),
    ]
    for path in candidates:
        if os.path.isdir(os.path.join(path, "fabric")):
            sys.path.append(path)
            return


class FabricContext:
    """Singleton holding the main loop and the lazily created services."""

    def __init__(self) -> None:
        self._loop: GLib.MainLoop | None = None
        self._loop_lock = threading.Lock()
        self._services_lock = threading.Lock()
        self._services: dict[str, Any] = {}
        _ensure_fabric_importable()

    # ------------------------------------------------------------------ loop

    @property
    def loop(self) -> GLib.MainLoop:
        """The GLib main loop all fabric services live on (started lazily)."""
        with self._loop_lock:
            if self._loop is None:
                self._loop = GLib.MainLoop()
                thread = threading.Thread(
                    target=self._loop.run,
                    name="fabric-mcp-glib",
                    daemon=True,
                )
                thread.start()
            return self._loop

    # -------------------------------------------------------------- services

    def _get(self, name: str, factory: Callable[[], Any]) -> Any:
        with self._services_lock:
            if name not in self._services:
                self._services[name] = factory()
            return self._services[name]

    def audio(self):
        """The fabric Audio service (Cvc/PulseAudio mixer control)."""
        from fabric.audio.service import Audio

        def factory():
            self.loop  # make sure the main loop is up first
            service = Audio()
            # give Cvc a moment to open its connection (up to ~2s)
            for _ in range(40):
                if service._control.get_state():
                    break
                GLib.usleep(50_000)
            return service

        return self._get("audio", factory)

    def power_profiles(self):
        """The fabric PowerProfiles service (net.hadess.PowerProfiles proxy)."""
        from fabric.power_profiles.service import PowerProfiles

        return self._get("power_profiles", PowerProfiles)

    def bluetooth(self):
        """The fabric BluetoothClient service (GNOME Bluetooth proxy)."""
        from fabric.bluetooth.service import BluetoothClient

        return self._get("bluetooth", BluetoothClient)

    def niri(self):
        """A commands-only Niri service (its send_command is an instance method)."""
        from fabric.niri.service import Niri

        def factory():
            self.loop
            return Niri(commands_only=True)

        return self._get("niri", factory)

    @property
    def loaded_services(self) -> list[str]:
        with self._services_lock:
            return sorted(self._services)

    # ------------------------------------------------------------------ utils

    @staticmethod
    def session_bus():
        from gi.repository import Gio

        return Gio.bus_get_sync(Gio.BusType.SESSION, None)

    @staticmethod
    def system_bus():
        from gi.repository import Gio

        return Gio.bus_get_sync(Gio.BusType.SYSTEM, None)


#: process-wide context
context = FabricContext()


# ------------------------------------------------------- window manager probe


def detect_window_manager() -> str | None:
    """Detect which supported window manager is currently running.

    Returns ``"hyprland"``, ``"niri"``, ``"i3"`` or ``None``.
    """
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"

    if os.environ.get("NIRI_SOCKET"):
        return "niri"

    # i3/sway: ask the binary for its socket path (same trick fabric uses)
    from fabric.utils import exec_shell_command

    for cmd in ("sway", "i3"):
        try:
            path = exec_shell_command(f"{cmd} --get-socketpath")
        except Exception:
            continue
        if path and path.strip() and os.path.exists(path.strip()):
            return "i3"

    return None


def hyprctl(args: list[str]) -> dict | list | str:
    """Run ``hyprctl -j <args>`` and parse the JSON reply.

    Hyprland's IPC socket replies with hyprctl's text format, so for
    structured data we go through the binary itself.
    """
    import json as _json
    import subprocess

    out = subprocess.run(
        ["hyprctl", "-j", *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    try:
        return _json.loads(out)
    except _json.JSONDecodeError:
        return out


_luap_protocol: bool | None = None


def hyprland_uses_lua_protocol() -> bool:
    """True when the running Hyprland wraps IPC dispatch in Lua.

    Hyprland >= 0.55 with a Lua config (``configProvider: lua`` in
    systeminfo) rejects the legacy ``dispatch workspace N`` string form:
    it evaluates it as ``return hl.dispatch(workspace N)`` which is invalid
    Lua. Only dispatcher expressions like
    ``hl.dsp.focus({ workspace = "N" })`` work.
    """
    global _luap_protocol
    if _luap_protocol is None:
        import subprocess

        try:
            out = subprocess.run(
                ["hyprctl", "systeminfo"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            _luap_protocol = any(
                line.strip().startswith("configProvider:")
                and line.split(":", 1)[1].strip() == "lua"
                for line in out.splitlines()
            )
        except Exception:
            _luap_protocol = False
    return _luap_protocol


def hyprland_dispatch(expression: str, legacy: str) -> bool:
    """Dispatch a command on Hyprland, adapting to the protocol.

    ``expression`` is the Lua dispatcher form (e.g.
    ``hl.dsp.focus({ workspace = "1" })``), ``legacy`` the classic
    string form (e.g. ``workspace 1``). Returns whether it succeeded.
    """
    result = hyprctl(
        ["dispatch", expression if hyprland_uses_lua_protocol() else legacy]
    )
    if isinstance(result, dict):
        return bool(result.get("ok"))
    return not str(result).lstrip().lower().startswith("error")


def wm_workspaces() -> tuple[str, list[dict]]:
    """List workspaces for the detected WM. Returns (wm, workspaces)."""
    from fabric.i3.service import I3

    wm = detect_window_manager()
    if wm == "hyprland":
        return "hyprland", hyprctl(["workspaces"])
    if wm == "i3":
        reply = I3.send_command("workspaces")
        return "i3", reply.reply
    if wm == "niri":
        reply = context.niri().send_command({"ListWorkspaces": None})
        workspaces = []
        if reply.is_ok:
            data = json.loads(bytes(reply.reply).decode())
            for item in data.get("Ok", []):
                workspaces.append(item.get("Workspace", item))
        return "niri", workspaces
    return None, []