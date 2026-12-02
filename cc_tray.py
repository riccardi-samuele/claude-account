"""Event-driven CC indicator for the Ubuntu GNOME panel."""

import ctypes
import os
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from cc_cleanup import STATE, USER_HOME
from cc_panel import account, main, status

ROOT = Path(__file__).resolve().parent
BRIDGE = str(ROOT / "cc_panel.py")
PYTHON = "/usr/bin/python3"


def register_indicator(menu):
    library = ctypes.CDLL("libayatana-appindicator3.so.1")
    library.app_indicator_new.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    library.app_indicator_new.restype = ctypes.c_void_p
    library.app_indicator_set_status.argtypes = [ctypes.c_void_p, ctypes.c_int]
    library.app_indicator_set_status.restype = None
    library.app_indicator_set_title.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    library.app_indicator_set_title.restype = None
    library.app_indicator_set_menu.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    library.app_indicator_set_menu.restype = None
    capsule_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    capsule_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
    capsule_pointer.restype = ctypes.c_void_p

    indicator = library.app_indicator_new(b"cc-panel", os.fsencode(ROOT / "assets/cc.png"), 0)
    if not indicator:
        raise RuntimeError("Could not register the CC indicator.")
    library.app_indicator_set_title(indicator, b"CC")
    library.app_indicator_set_menu(indicator, capsule_pointer(menu.__gpointer__, None))
    library.app_indicator_set_status(indicator, 1)
    return indicator


class Tray:
    def __init__(self):
        self.menu = Gtk.Menu()
        self.active = self.add_item("No active account")
        self.active.set_sensitive(False)
        self.usage = self.add_item("Check usage", lambda: self.run("usage"))
        self.switch = self.add_item("Switch account")
        self.profiles = Gtk.Menu()
        self.switch.set_submenu(self.profiles)
        self.add_item("Add account…", lambda: self.terminal(PYTHON, BRIDGE, "add"))
        self.add_item("Sign out…", lambda: self.terminal(PYTHON, BRIDGE, "logout"))
        self.add_item("Open CC in terminal", lambda: self.terminal(str(ROOT / "claude_account.py")))
        self.menu.append(Gtk.SeparatorMenuItem())
        self.automation = Gtk.CheckMenuItem(label="Auto-approve frame cleanup")
        self.toggle_signal = self.automation.connect("toggled", self.toggle)
        self.menu.append(self.automation)
        self.notice = self.add_item("")
        self.notice.set_no_show_all(True)
        self.account_id = None
        self.in_flight = set()
        self.refresh_pending = False
        self.refresh()
        self.menu.show_all()
        self.indicator = register_indicator(self.menu)
        self.monitors = [
            self.watch(USER_HOME, Path(account.CONFIG).name),
            self.watch(Path(account.STORE)),
            self.watch(STATE.parent, STATE.name),
        ]

    def add_item(self, label, action=None, menu=None):
        item = Gtk.MenuItem(label=label)
        if action:
            item.connect("activate", lambda _item: action())
        (menu or self.menu).append(item)
        return item

    def watch(self, directory, filename=None):
        monitor = Gio.File.new_for_path(str(directory)).monitor_directory(
            Gio.FileMonitorFlags.WATCH_MOVES, None,
        )

        def changed(_monitor, src, dest, _event):
            if filename and not any(file and file.get_basename() == filename for file in (src, dest)):
                return
            if not self.refresh_pending:
                self.refresh_pending = True
                GLib.timeout_add(100, self.refresh)

        monitor.connect("changed", changed)
        return monitor

    def refresh(self):
        self.refresh_pending = False
        try:
            data = status()
        except (OSError, ValueError, KeyError) as error:
            self.report(f"CC status unavailable · {error}")
            return GLib.SOURCE_REMOVE
        self.active.set_label(data["email"] or "No active account")
        self.usage.set_sensitive(bool(data["active"]) and "usage" not in self.in_flight)
        if self.account_id != data["active"]:
            self.usage.set_label("Check usage")
        self.account_id = data["active"]
        self.automation.handler_block(self.toggle_signal)
        self.automation.set_active(data["autoApprove"])
        self.automation.handler_unblock(self.toggle_signal)

        for item in self.profiles.get_children():
            self.profiles.remove(item)
        for profile in data["profiles"]:
            current = profile["id"] == self.account_id
            label = ("✓  " if current else "") + profile["email"]
            action = None if current else lambda uuid=profile["id"]: self.run("switch", uuid)
            self.add_item(label, action, self.profiles).set_sensitive(not current)
        self.switch.set_sensitive("switch" not in self.in_flight and
                                  any(profile["id"] != self.account_id for profile in data["profiles"]))
        self.profiles.show_all()
        return GLib.SOURCE_REMOVE

    def toggle(self, item):
        try:
            main(["automation", "on" if item.get_active() else "off"])
        except OSError as error:
            self.report(str(error))
            self.refresh()

    def report(self, message):
        self.notice.set_label(message.splitlines()[0] if message else "CC command failed.")
        self.notice.set_sensitive(False)
        self.notice.show()

    def terminal(self, *args):
        try:
            Gio.Subprocess.new(["/usr/bin/x-terminal-emulator", "-x", *args], Gio.SubprocessFlags.NONE)
        except GLib.Error as error:
            self.report(str(error))

    def run(self, action, *args):
        if action in self.in_flight:
            return
        self.in_flight.add(action)
        item = self.switch if action == "switch" else self.usage
        item.set_sensitive(False)
        requested_account = self.account_id
        if action == "usage":
            self.usage.set_label("Checking usage…")
        try:
            proc = Gio.Subprocess.new([PYTHON, BRIDGE, action, *args],
                                      Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as error:
            self.in_flight.remove(action)
            self.report(str(error))
            self.refresh()
            return

        def done(process, result):
            self.in_flight.remove(action)
            try:
                _, output, error = process.communicate_utf8_finish(result)
                if not process.get_successful():
                    self.report(error)
                elif action == "switch":
                    self.report(output)
                elif requested_account == self.account_id:
                    self.usage.set_label(output.strip())
            except GLib.Error as error:
                self.report(str(error))
            self.refresh()
            if action == "usage" and self.usage.get_label() == "Checking usage…":
                self.usage.set_label("Check usage")

        proc.communicate_utf8_async(None, None, done)


if __name__ == "__main__":
    tray = Tray()
    Gtk.main()
