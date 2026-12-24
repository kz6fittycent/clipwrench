"""Opening a folder in the file manager, from inside the snap or outside it."""

import os
import subprocess
from pathlib import Path


def _ask_portal(folder: Path) -> bool:
    """A strict snap may not start programs outside itself; the desktop's portal does it for us."""
    from jeepney import DBusAddress, new_method_call
    from jeepney.io.blocking import open_dbus_connection
    from jeepney.wrappers import MessageType

    portal = DBusAddress("/org/freedesktop/portal/desktop", "org.freedesktop.portal.Desktop",
                         "org.freedesktop.portal.OpenURI")  # fmt: skip
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with open_dbus_connection(bus="SESSION", enable_fds=True) as bus:
            message = new_method_call(portal, "OpenDirectory", "sha{sv}", ("", descriptor, {}))
            reply = bus.send_and_get_reply(message, timeout=5)
            return bool(reply.header.message_type is MessageType.method_return)
    finally:
        os.close(descriptor)


def open_folder(folder: Path) -> bool:
    """True if the desktop took the request. Without a desktop, such as over SSH, it can't."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        if os.environ.get("SNAP"):
            return _ask_portal(folder)
        done = subprocess.run(["xdg-open", str(folder)], stdin=subprocess.DEVNULL,  # noqa: S603, S607
                              capture_output=True, timeout=10, check=False)  # fmt: skip
    except Exception:
        return False
    return done.returncode == 0
