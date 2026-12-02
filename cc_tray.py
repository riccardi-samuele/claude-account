"""Event-driven CC indicator for the Ubuntu GNOME panel."""

import ctypes
import json
import os
from pathlib import Path
from time import monotonic

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from cc_cleanup import STATE, USER_HOME
from cc_panel import account, main, status, usage_label

ROOT = Path(__file__).resolve().parent
BRIDGE = str(ROOT / "cc_panel.py")
PYTHON = "/usr/bin/python3"
MENU_PATH = "/org/ayatana/NotificationItem/cc_panel/Menu"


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
        self.rows = {}
        self.profile_data = []
        self.account_id = None
        self.limits = {}
        self.refresh_at = 0
        self.in_flight = set()
        self.refresh_pending = False

        self.notice = self.add_item("")
        self.notice.set_no_show_all(True)
        self.menu.append(Gtk.SeparatorMenuItem())
        settings = Gtk.Menu()
        self.add_item("Impostazioni").set_submenu(settings)
        self.add_item("Aggiorna limiti", lambda: self.refresh_usage(force=True), settings)
        self.automation = Gtk.CheckMenuItem(label="Approva automaticamente la pulizia dei frame")
        self.toggle_signal = self.automation.connect("toggled", self.toggle)
        settings.append(self.automation)
        self.sign_out = self.add_item("Disconnetti account…",
                                      lambda: self.terminal(PYTHON, BRIDGE, "logout"), settings)
        self.add_item("Apri CC nel terminale", lambda: self.terminal(str(ROOT / "claude_account.py")), settings)
        self.add_item("+  Aggiungi account…", lambda: self.terminal(PYTHON, BRIDGE, "add"))
        self.refresh()
        self.menu.show_all()
        self.indicator = register_indicator(self.menu)
        self.connection = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.menu_filter = self.connection.add_filter(self.menu_event)
        self.monitors = [
            self.watch(USER_HOME, Path(account.CONFIG).name),
            self.watch(Path(account.STORE)),
            self.watch(STATE.parent, STATE.name),
        ]

    def add_item(self, label, action=None, menu=None):
        item = Gtk.MenuItem(label=label)
        if action:
            item.connect("activate", lambda _item: action())
        (self.menu if menu is None else menu).append(item)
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
        self.account_id = data["active"]
        self.sign_out.set_sensitive(bool(self.account_id))
        self.automation.handler_block(self.toggle_signal)
        self.automation.set_active(data["autoApprove"])
        self.automation.handler_unblock(self.toggle_signal)

        if data["profiles"] != self.profile_data or not self.rows:
            self.profile_data = data["profiles"]
            self.refresh_at = 0
            ids = {profile["id"] for profile in self.profile_data}
            self.limits = {uuid: value for uuid, value in self.limits.items() if uuid in ids}
            for item in self.rows.values():
                self.menu.remove(item)
            self.rows = {}
            for position, profile in enumerate(self.profile_data):
                uuid = profile["id"]
                item = Gtk.MenuItem()
                item.connect("activate", lambda _item, target=uuid: self.run("switch", target))
                self.menu.insert(item, position)
                self.rows[uuid] = item
                item.show()
            if not self.rows:
                empty = Gtk.MenuItem(label="Nessun account")
                empty.set_sensitive(False)
                self.menu.insert(empty, 0)
                self.rows[None] = empty
                empty.show()
        self.update_rows()
        return GLib.SOURCE_REMOVE

    def update_rows(self):
        for profile in self.profile_data:
            uuid = profile["id"]
            active = uuid == self.account_id
            marker = "●" if active else "○"
            name = profile["email"]
            if active:
                name += "  ·  Attivo"
            if uuid in self.limits:
                detail = usage_label(self.limits[uuid])
            elif "usage" in self.in_flight:
                detail = "Aggiornamento limiti…"
            else:
                detail = usage_label({})
            item = self.rows[uuid]
            item.set_label(f"{marker}  {name}\n     {detail}")
            item.set_sensitive(not active and "switch" not in self.in_flight)

    def menu_event(self, _connection, message, incoming, *_data):
        # GNOME exports GTK menus over D-Bus; a remote open does not show the GTK widget.
        if (incoming and message.get_path() == MENU_PATH and
                message.get_interface() == "com.canonical.dbusmenu" and
                message.get_member() == "Event" and message.get_signature() == "isvu"):
            item, event, _, _ = message.get_body().unpack()
            if item == 0 and event == "opened":
                GLib.idle_add(self.refresh_usage)
        return message

    def refresh_usage(self, force=False):
        if self.profile_data and (force or monotonic() >= self.refresh_at):
            self.run("usage")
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
        self.update_rows()
        requested_profiles = self.profile_data
        try:
            proc = Gio.Subprocess.new([PYTHON, BRIDGE, action, *args],
                                      Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as error:
            self.in_flight.remove(action)
            self.report(str(error))
            self.update_rows()
            return

        def done(process, result):
            self.in_flight.remove(action)
            try:
                _, output, error = process.communicate_utf8_finish(result)
                if not process.get_successful():
                    self.report(error)
                elif action == "switch":
                    self.report("Account cambiato. Riapri le sessioni Claude Code per usarlo.")
                elif requested_profiles == self.profile_data:
                    self.limits = json.loads(output)
                    self.refresh_at = monotonic() + (120 if any(self.limits.values()) else 30)
            except (GLib.Error, ValueError) as error:
                self.report(str(error))
            self.refresh()

        proc.communicate_utf8_async(None, None, done)


if __name__ == "__main__":
    tray = Tray()
    Gtk.main()
