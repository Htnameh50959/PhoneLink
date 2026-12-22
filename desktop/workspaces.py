"""Workspace registry and the pieces every module page shares.

Each sidebar entry resolves to a real page object built by :func:`make_workspace`.
A page may only display values it can read from the receiver, the local state
files or the local database; where a capability does not exist yet the page says
so instead of showing invented data.
"""

import os
import shutil
import sqlite3
import subprocess

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'General',
    favorite INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS note_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clipboard_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'text',
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'PC',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT 'phone',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calendar_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT,
    location TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device_layout (
    device_key TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect_db():
    os.makedirs(hub.DATA_DIR, exist_ok=True)
    database = sqlite3.connect(hub.WORKSPACE_DB)
    database.row_factory = sqlite3.Row
    database.executescript(SCHEMA)
    database.commit()
    import sync_engine   # sync columns and triggers, so UI edits are tracked for the phone
    sync_engine.ensure_schema(database)
    return database


def iso_now():
    import datetime

    return datetime.datetime.now().isoformat(timespec="seconds")


def remember(database, kind, title, detail=""):
    database.execute(
        "INSERT INTO activity(kind, title, detail, created_at) VALUES (?, ?, ?, ?)",
        (kind, title, detail, iso_now()),
    )
    database.commit()


def preference(database, key, default=""):
    row = database.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_preference(database, key, value):
    database.execute(
        "INSERT INTO preferences(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    database.commit()


class Page(Gtk.Box):
    """A module page: header, a body box, and a command helper."""

    module_id = ""

    def __init__(self, window, title, subtitle=None, suffix=None):
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            css_classes=["pl-page"],
        )
        theme.page_margins(self)
        self.window = window
        self.header = theme.page_header(title, subtitle, suffix)
        self.append(self.header)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, vexpand=True)
        self.append(self.body)

    # -- shared behaviour ---------------------------------------------------
    def set_header_icon(self, icon_name, hue="blue"):
        """Show the feature's round icon next to the page title."""
        self.header.set_icon(icon_name, hue)

    def toast(self, message):
        self.window.toast(message)

    def phone(self):
        return self.window.selected_phone()

    def command(self, payload, ok_message=None):
        """Send one receiver command and report the real result."""
        response = hub.control(payload)
        if response.get("ok"):
            if ok_message:
                self.toast(ok_message)
        else:
            self.toast(response.get("error") or "The phone did not answer")
        self.refresh()
        return response

    def refresh(self):
        """Reload the page from its real source; pages override as needed."""

    def on_tick(self, data):
        """Called with receiver status while the page is visible."""

    def on_show(self):
        """Called each time the page becomes visible."""


# --------------------------------------------------------------------- helpers
def confirm(window, heading, body, on_confirm, destructive=True):
    dialog = Adw.MessageDialog(
        transient_for=window, heading=heading, body=body, modal=True,
    )
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("confirm", "Remove" if destructive else "Continue")
    dialog.set_response_appearance(
        "confirm",
        Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED,
    )
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")

    def responded(_dialog, response):
        if response == "confirm":
            on_confirm()

    dialog.connect("response", responded)
    dialog.present()


def open_path(path):
    try:
        Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)
        return True
    except GLib.Error:
        try:
            subprocess.Popen(["xdg-open", path])
            return True
        except OSError:
            return False


def reveal_path(path):
    try:
        Gio.AppInfo.launch_default_for_uri(
            Gio.File.new_for_path(os.path.dirname(path)).get_uri(), None)
        return True
    except GLib.Error:
        return False


def tool_path(name):
    return shutil.which(name)


def run_quiet(*command, timeout=8, text=True):
    """Run a helper command; returns (returncode, stdout, stderr)."""
    try:
        result = subprocess.run(command, capture_output=True, text=text, timeout=timeout)
        return result.returncode, (result.stdout or "").strip(), (result.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"{command[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"{command[0]} did not answer in time"


def capability_row(available, title, detail):
    row = Adw.ActionRow(title=title, subtitle=detail)
    row.add_prefix(Gtk.Image(
        icon_name="emblem-ok-symbolic" if available else "dialog-warning-symbolic",
        css_classes=["success"] if available else ["warning"],
    ))
    row.add_suffix(theme.pill("Ready" if available else "Unavailable",
                              "good" if available else "warn"))
    return row


def capability_group(title, description, checks):
    group = Adw.PreferencesGroup(title=title, description=description)
    for label, probe in checks:
        available, detail = probe()
        group.add(capability_row(available, label, detail))
    return group


def stat_strip(*stats):
    row = Gtk.Box(spacing=26)
    for item in stats:
        row.append(item)
    return row


def list_row(title, subtitle=None, icon=None, tone=None, suffix=None):
    row = Gtk.Box(spacing=12, css_classes=["pl-row"])
    if icon:
        row.append(theme.icon_tile(icon, tone or "accent", 18, 34))
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
    text.append(Gtk.Label(label=title, xalign=0, ellipsize=3))
    if subtitle:
        text.append(Gtk.Label(label=subtitle, xalign=0, css_classes=["pl-dim"],
                              ellipsize=3, max_width_chars=52))
    row.append(text)
    if suffix is not None:
        row.append(suffix)
    return row


# --------------------------------------------------------------------- registry
def make_workspace(module_id, window):
    """Build the page for a sidebar id. Imports stay lazy to avoid cycles."""
    from modules import collab, files, media, phone_calls, productivity, system

    builders = {
        "devices": collab.DevicesPage,
        "mirror": collab.MirrorPage,
        "extension": collab.ExtensionPage,
        "infinite": collab.InfinitePage,
        "remote": collab.RemotePage,
        "files": files.FilesPage,
        "calendar": productivity.CalendarPage,
        "handoff": productivity.HandoffPage,
        "clipboard": productivity.ClipboardPage,
        "assistant": productivity.AssistantPage,
        "gallery": media.GalleryPage,
        "camera": media.CameraPage,
        "media": media.MediaPage,
        "calls": phone_calls.CallsPage,
        "notifications": system.NotificationsPage,
        "settings": system.SettingsPage,
    }
    builder = builders.get(module_id)
    if builder is None:
        page = Page(window, "PhoneLink", "This module is not part of the current build")
        page.body.append(theme.alert("Unknown module id: " + module_id, "error"))
        return page
    return builder(window)
