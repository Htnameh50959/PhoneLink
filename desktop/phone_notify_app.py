#!/usr/bin/env python3
"""PhoneLink — the desktop suite window.

One shell for every module: a persistent sidebar, a live home dashboard, and a
workspace page per capability. Every value shown comes from the running
receiver, the local state files or the local database; anything the phone cannot
report yet is labelled as unknown rather than filled with sample data.
"""

import datetime
import os
import socket
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

import errorlog  # noqa: E402
import hub  # noqa: E402
import session as session_layer  # noqa: E402
import updates  # noqa: E402
from notification_policy import load_settings  # noqa: E402
from device_window import DeviceWindow, send_files_dialog  # noqa: E402
import theme  # noqa: E402
from workspaces import (  # noqa: E402
    confirm, connect_db, make_workspace, preference, set_preference,
)

APP_ID = "com.notifybridge.PhoneNotify"
SERVICE = "phone-notify.service"
RAIL_WIDE = 88
RAIL_NARROW = 66
COMPACT_BELOW = 1360    # px; narrower windows reflow multi-column pages
ASSET_ICON = os.path.join(os.path.dirname(os.path.realpath(__file__)),
                          "data", "com.notifybridge.PhoneNotify.svg")

# Every module: id, name, icon, colour, one-line caption. Grouped for the
# "All features" page; the rail and the home grid pick from it.
FEATURE_GROUPS = (
    ("Connect", (
        ("mirror", "Screen Mirroring", "phone-symbolic", "blue", "Your phone screen, live"),
        ("files", "File EasyShare", "folder-symbolic", "orange", "Browse and send files"),
        ("clipboard", "Super Clipboard", "edit-paste-symbolic", "teal", "Copy here, paste there"),
        ("extension", "Screen Extension", "video-display-symbolic", "cyan",
         "A second screen"),
        ("handoff", "Task Handoff", "mail-send-symbolic", "purple", "Continue on the other device"),
        ("infinite", "Infinite Collaboration", "network-workgroup-symbolic", "blue",
         "Arrange your devices"),
    )),
    ("Create", (
        ("gallery", "Gallery", "image-x-generic-symbolic", "green", "Photos from your phone"),
        ("camera", "Camera & Mic", "camera-photo-symbolic", "red", "For Zoom, Meet and more"),
        ("calendar", "Calendar", "x-office-calendar-symbolic", "orange", "Your schedule"),
    )),
    ("Control", (
        ("calls", "Calls", "call-start-symbolic", "green", "Answer, reply or dial"),
        ("messages", "Messages", "mail-unread-symbolic", "blue", "Read and answer SMS"),
        ("notifications", "Notifications", "preferences-system-notifications-symbolic", "pink",
         "Alerts and calls"),
        ("remote", "Remote PC", "input-mouse-symbolic", "teal", "Drive this computer"),
        ("media", "Media", "audio-x-generic-symbolic", "purple", "Playback and volume"),
        ("settings", "Settings", "emblem-system-symbolic", "cyan", "Preferences and privacy"),
    )),
)
FEATURES = {item[0]: item for _group, items in FEATURE_GROUPS for item in items}

# Devices and pairing: opened from Home and the top-bar menu, so without a tile of its own.
PAGES = {**FEATURES, "devices": ("devices", "Devices", "bluetooth-active-symbolic", "indigo",
                                 "Devices and pairing")}

# The slim rail: the everyday features, then "All features"; Settings sits at the bottom.
RAIL = (
    ("home", "Home", "go-home-symbolic"),
    ("mirror", "Mirror", "phone-symbolic"),
    ("files", "Files", "folder-symbolic"),
    ("clipboard", "Clipboard", "edit-paste-symbolic"),
    ("notifications", "Alerts", "preferences-system-notifications-symbolic"),
    ("gallery", "Gallery", "image-x-generic-symbolic"),
    ("apps", "All", "view-app-grid-symbolic"),
)

# The feature grid on Home.
HOME_TILES = ("mirror", "files", "clipboard", "notifications",
              "calls", "camera", "remote", "gallery")


def greeting():
    hour = datetime.datetime.now().hour
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def brand_image(pixel=30):
    if os.path.exists(ASSET_ICON):
        image = Gtk.Image.new_from_file(ASSET_ICON)
        image.set_pixel_size(pixel)
        return image
    return Gtk.Image(icon_name=APP_ID, pixel_size=pixel)


FIRST_SIZE = 1100, 700      # until the person gives the window another size


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="PhoneLink")
        self.add_css_class("pl-root")
        self.set_size_request(1100, 560)

        self.database = connect_db()
        self.compact = False
        self.device_windows = {}    # device key -> DeviceWindow
        self.pages = {}
        self._pending_workspace_loads = {}
        self.current = "home"
        self._history = []          # pages to go back through, oldest first
        self.collapsed = preference(self.database, "sidebar_collapsed", "0") == "1"
        self._phone_signature = None
        self._updating_phone = False
        self._syncing_nav = False
        self._activity_signature = object()  # never equal: first refresh always builds
        self._activity = []
        self._restore_geometry()

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView(top_bar_style=Adw.ToolbarStyle.FLAT)
        header = Adw.HeaderBar(css_classes=["pl-headerbar"])

        self.back_button = theme.button(icon_name="go-previous-symbolic", css="flat circular",
                                        tooltip="Back (Alt+Left)", on_click=lambda _b: self.go_back())
        self.back_button.set_visible(False)
        header.pack_start(self.back_button)
        brand = Gtk.Box(spacing=10, margin_start=10, valign=Gtk.Align.CENTER)
        brand.append(brand_image(28))
        brand.append(Gtk.Label(label="PhoneLink", css_classes=["pl-brand-name"]))
        header.pack_start(brand)
        # The page name is in the window title (taskbar, screen readers), not centred
        # in the bar: the canvas stays clean, as in Office Kit.
        self.title_widget = Adw.WindowTitle(title="PhoneLink", subtitle="Home")
        header.set_title_widget(Gtk.Box())

        self.notification_button = theme.button(
            icon_name="preferences-system-notifications-symbolic", css="flat circular",
            tooltip="Notifications", on_click=lambda _b: self.navigate("notifications"))
        header.pack_end(self.notification_button)

        chip = Gtk.Box(spacing=6, css_classes=["pl-header-chip"], valign=Gtk.Align.CENTER)
        self.status_pill = theme.pill("Connecting…", "off")
        chip.append(self.status_pill)
        self.phone_selector = Gtk.ComboBoxText(tooltip_text="Active phone")
        self.phone_selector.set_size_request(180, -1)
        self.phone_selector.connect("changed", self._phone_selected)
        chip.append(self.phone_selector)
        header.pack_end(chip)

        view.add_top_bar(header)

        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        root.append(self._build_sidebar())

        # Not homogeneous: otherwise the widest page's minimum width applies to
        # every page and narrow windows clip the content.
        self.stack = Gtk.Stack(
            hexpand=True, vexpand=True, hhomogeneous=False, vhomogeneous=False,
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=170,
            css_classes=["pl-content"],
        )
        root.append(self.stack)
        view.set_content(root)
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        home = self._build_home()
        wrapper = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                     vexpand=True, hexpand=True)
        wrapper.set_child(Adw.Clamp(maximum_size=1320, tightening_threshold=1200, child=home))
        self.stack.add_named(wrapper, "home")

        # The mouse's own Back button
        mouse_back = Gtk.GestureClick(button=8, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        mouse_back.connect("pressed", lambda *_: self.go_back())
        self.add_controller(mouse_back)

        self.add_action(Gio.SimpleAction.new("back", None))
        self.add_action(Gio.SimpleAction.new("home", None))
        self.add_action(Gio.SimpleAction.new("settings", None))
        self.add_action(Gio.SimpleAction.new("notifications", None))
        self.add_action(Gio.SimpleAction.new("files", None))
        self.add_action(Gio.SimpleAction.new("mirror", None))
        self.add_action(Gio.SimpleAction.new("pair", None))
        self.add_action(Gio.SimpleAction.new("toggle-sidebar", None))
        self.add_action(Gio.SimpleAction.new("quit", None))
        for name, handler in (
            ("back", lambda *_: self.go_back()),
            ("home", lambda *_: self.navigate("home")),
            ("settings", lambda *_: self.navigate("settings")),
            ("notifications", lambda *_: self.navigate("notifications")),
            ("files", lambda *_: self.navigate("files")),
            ("mirror", lambda *_: self.start_mirroring()),
            ("pair", lambda *_: self.show_pairing()),
            ("toggle-sidebar", lambda *_: self.toggle_sidebar()),
            ("quit", lambda *_: self.close()),
        ):
            self.lookup_action(name).connect("activate", handler)

        breakpoint = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f"max-width: {COMPACT_BELOW}px"))
        breakpoint.connect("apply", lambda _b: self._set_compact(True))
        breakpoint.connect("unapply", lambda _b: self._set_compact(False))
        self.add_breakpoint(breakpoint)

        self.connect("close-request", self._on_close)
        self._apply_collapsed()
        self._navigate_buttons("home")
        self.refresh()
        GLib.timeout_add_seconds(2, self._tick)
        # Accept / Decline for files from the phone, inside the window (like the phone app)
        self._asking = None
        self._ask_polling = False
        GLib.timeout_add(1000, self._poll_incoming)
        threading.Thread(target=self._look_for_windows, daemon=True).start()
        self.updating = False
        if load_settings()["check_updates"] and updates.due():
            self.look_for_update()

    # ------------------------------------------------------------------- rail
    def _build_sidebar(self):
        self.sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                               css_classes=["pl-sidebar", "pl-rail"])
        self.sidebar.set_size_request(RAIL_WIDE, -1)
        # The rail buttons are hexpand; without this the rail grows with the window.
        self.sidebar.set_hexpand(False)

        nav_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                        vexpand=True, css_classes=["pl-nav-scroll"])
        nav = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.nav_items = {}
        self.nav_labels = {}
        first = None
        for item_id, label, icon_name in RAIL:
            button = self._rail_button(item_id, label, icon_name)
            if first is None:
                first = button
            else:
                button.set_group(first)
            nav.append(button)
        nav_scroll.set_child(nav)
        self.sidebar.append(nav_scroll)

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        settings = self._rail_button("settings", "Settings", "emblem-system-symbolic")
        settings.set_group(first)
        footer.append(settings)
        self.rail_status = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=4, margin_bottom=4,
                                   tooltip_text="Starting…")
        self.sidebar_dot = theme.dot("warn")
        self.rail_status.append(self.sidebar_dot)
        footer.append(self.rail_status)
        # Kept for code that reads it; the rail shows the state as a dot + tooltip.
        self.sidebar_status = Gtk.Label(label="Starting…", visible=False)
        footer.append(self.sidebar_status)
        self.sidebar.append(footer)
        return self.sidebar

    def _rail_button(self, item_id, label, icon_name):
        full = FEATURES[item_id][1] if item_id in FEATURES else (
            "All features" if item_id == "apps" else label)
        button = Gtk.ToggleButton(css_classes=["pl-rail-item"], hexpand=True, tooltip_text=full)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                          halign=Gtk.Align.CENTER)
        icon_box = Gtk.Box(css_classes=["pl-rail-icon"], halign=Gtk.Align.CENTER)
        icon_box.append(Gtk.Image(icon_name=icon_name, pixel_size=19, hexpand=True,
                                  halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
        content.append(icon_box)
        text = Gtk.Label(label=label, css_classes=["pl-rail-label"])
        content.append(text)
        button.set_child(content)
        button.connect("toggled", self._nav_toggled, item_id, full)
        button.connect("clicked", self._nav_clicked, item_id, full)
        self.nav_items[item_id] = button
        self.nav_labels[item_id] = text
        return button

    def _nav_toggled(self, button, item_id, label):
        if self._syncing_nav or not button.get_active():
            return
        self.navigate(item_id, label)

    def _nav_clicked(self, _button, item_id, label):
        """"All" is already lit on a page opened from it, so clicking it doesn't toggle it."""
        if self.current != item_id:
            self.navigate(item_id, label)

    def go_back(self):
        if self._history:
            self.navigate(self._history.pop(), back=True)

    def _navigate_buttons(self, item_id):
        # Modules without their own rail entry light up "All features".
        button = self.nav_items.get(item_id) or self.nav_items.get("apps")
        if button is not None and not button.get_active():
            self._syncing_nav = True
            button.set_active(True)
            self._syncing_nav = False

    def toggle_sidebar(self):
        self.collapsed = not self.collapsed
        self._apply_collapsed()
        set_preference(self.database, "sidebar_collapsed", "1" if self.collapsed else "0")

    def _apply_collapsed(self):
        for label in self.nav_labels.values():
            label.set_visible(not self.collapsed)
        self.sidebar.set_size_request(RAIL_NARROW if self.collapsed else RAIL_WIDE, -1)

    def _set_compact(self, compact):
        """Below COMPACT_BELOW the multi-column pages stack their side columns."""
        self.compact = compact
        self.home_lower.set_orientation(
            Gtk.Orientation.VERTICAL if compact else Gtk.Orientation.HORIZONTAL)
        self.home_devices_panel.set_size_request(-1 if compact else 300, -1)
        for page in self.pages.values():
            setter = getattr(page, "set_compact", None)
            if setter is not None:
                setter(compact)

    # ------------------------------------------------------------ device windows
    def open_device_window(self, key=None, name=None):
        """Show one phone in its own window (re-presents it if already open)."""
        if key is None:
            rows = hub.known_devices(hub.status())
            wanted = self.selected_phone()
            row = next((r for r in rows if r.get("id") == wanted), None) or \
                next((r for r in rows if r["online"]), None) or (rows[0] if rows else None)
            if row is None:
                self.show_pairing()
                return None
            key, name = row["key"], row["name"]
        window = self.device_windows.get(key)
        if window is None:
            window = DeviceWindow(self.get_application(), key, name or "Phone",
                                  on_closed=lambda k: self.device_windows.pop(k, None))
            self.device_windows[key] = window
        window.present()
        return window

    # ------------------------------------------------------------------- home
    def _build_home(self):
        home = theme.page_margins(Gtk.Box(spacing=26, css_classes=["pl-page"]))
        home.append(self._build_stage())

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20, hexpand=True)
        header = Gtk.Box(spacing=14, margin_top=4)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        text.append(Gtk.Label(label=datetime.datetime.now().strftime("%A, %d %B").upper(),
                              xalign=0, css_classes=["pl-overline"]))
        text.append(Gtk.Label(label=f"{greeting()}", xalign=0, css_classes=["pl-page-title"]))
        text.append(Gtk.Label(label="Your phone and this computer, working as one.",
                              xalign=0, css_classes=["pl-page-sub"]))
        header.append(text)
        links = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        self.home_pair_button = theme.button("Pair a device", "list-add-symbolic", css="pl-soft",
                                             on_click=lambda _b: self.show_pairing())
        links.append(self.home_pair_button)
        links.append(theme.button("Manage devices", "bluetooth-active-symbolic", css="pl-soft",
                                  on_click=lambda _b: self.navigate("devices")))
        header.append(links)
        right.append(header)

        features = Gtk.Box(spacing=8, margin_top=4)
        features.append(theme.label("Features", "pl-section-title"))
        features.append(Gtk.Box(hexpand=True))
        features.append(theme.button("All features ›", css="flat",
                                     on_click=lambda _b: self.navigate("apps")))
        right.append(features)

        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=2, max_children_per_line=4,
                           column_spacing=16, row_spacing=16)
        for module in HOME_TILES:
            _id, title, icon_name, hue, caption = FEATURES[module]
            grid.append(theme.feature_tile(title, caption, icon_name, hue,
                                           on_click=lambda _b, m=module: self.navigate(m),
                                           width=150))
        right.append(grid)

        self.home_lower = Gtk.Box(spacing=18)
        activity_panel = theme.panel(vexpand=True, hexpand=True)
        activity_panel.append(theme.panel_header(
            "Recent activity",
            theme.button("See all", css="flat",
                         on_click=lambda _b: self.navigate("notifications"))))
        self.home_activity = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                     margin_start=6, margin_end=6, margin_bottom=8)
        activity_panel.append(self.home_activity)
        self.home_lower.append(activity_panel)

        self.home_devices_panel = theme.panel(width=300)
        self.home_devices_panel.append(theme.panel_header("My devices"))
        self.home_devices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                    margin_start=6, margin_end=6, margin_bottom=4)
        self.home_devices_panel.append(self.home_devices)
        self.home_trusted = theme.label("", "pl-dim", wrap=True)
        self.home_trusted.set_margin_start(18)
        self.home_trusted.set_margin_end(14)
        self.home_trusted.set_margin_bottom(14)
        self.home_devices_panel.append(self.home_trusted)
        self.home_lower.append(self.home_devices_panel)
        right.append(self.home_lower)

        home.append(right)
        return home

    def _build_stage(self):
        """The connected phone, front and centre: mockup, name, state, actions."""
        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                        css_classes=["pl-stage"], valign=Gtk.Align.START, hexpand=False)
        stage.set_size_request(316, -1)
        stage.append(self._device_art())

        self.home_name = Gtk.Label(label="No phone connected", wrap=True,
                                   justify=Gtk.Justification.CENTER, margin_top=8,
                                   css_classes=["pl-device-name"])
        stage.append(self.home_name)
        self.home_state = Gtk.Label(label="Pair your phone to start", wrap=True,
                                    justify=Gtk.Justification.CENTER, max_width_chars=34,
                                    css_classes=["pl-dim"])
        stage.append(self.home_state)
        self.home_pills = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        stage.append(self.home_pills)

        stats = Gtk.Box(spacing=8, homogeneous=True, margin_top=4)
        self.home_battery = theme.stat_cell("Battery", "—")
        self.home_signal = theme.stat_cell("Signal", "—")
        self.home_sync = theme.stat_cell("Last sync", "Never")
        for cell in (self.home_battery, self.home_signal, self.home_sync):
            stats.append(cell)
        stage.append(stats)

        self.home_primary_content = Adw.ButtonContent(label="Pair a device",
                                                      icon_name="list-add-symbolic")
        self.home_mirror = Gtk.Button(child=self.home_primary_content,
                                      css_classes=["suggested-action"], margin_top=6)
        self.home_mirror.connect("clicked", lambda _b: self._stage_primary())
        stage.append(self.home_mirror)
        row = Gtk.Box(spacing=8, homogeneous=True)
        self.home_connect = theme.button("Open device", "window-new-symbolic", css="pl-soft",
                                         on_click=lambda _b: self._home_primary())
        self.home_files = theme.button("Send files", "document-send-symbolic", css="pl-soft",
                                       on_click=lambda _b: self.send_files())
        row.append(self.home_connect)
        row.append(self.home_files)
        stage.append(row)
        return stage

    def _device_art(self):
        """The shared phone mockup; its lock screen keeps its own clock."""
        self.home_phone = theme.phone_mockup(176, 352, "PhoneLink")
        self.home_art_label = self.home_phone.caption
        return self.home_phone

    def _stage_primary(self):
        if hub.phones(hub.status()):
            self.start_mirroring()
        else:
            self.show_pairing()

    def _build_apps(self):
        """Every feature as a tile, grouped (the rail's "All" entry)."""
        page = theme.page_margins(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                                          css_classes=["pl-page"]))
        page.append(theme.page_header("All features",
                                      "Everything PhoneLink can do with your phone.",
                                      icon_name="view-app-grid-symbolic", hue="indigo"))
        for group, items in FEATURE_GROUPS:
            title = Gtk.Box(spacing=10, margin_top=12)
            title.append(theme.label(group, "pl-section-title"))
            title.append(theme.pill(str(len(items)), "accent"))
            page.append(title)
            grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                               min_children_per_line=2, max_children_per_line=5,
                               column_spacing=16, row_spacing=16)
            for module, label, icon_name, hue, caption in items:
                grid.append(theme.feature_tile(label, caption, icon_name, hue,
                                               on_click=lambda _b, m=module: self.navigate(m),
                                               width=170))
            page.append(grid)
        holder = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vexpand=True, hexpand=True)
        holder.set_child(Adw.Clamp(maximum_size=1320, tightening_threshold=1200, child=page))
        return holder

    def _home_primary(self):
        if hub.phones(hub.status()):
            self.open_device_window()
        else:
            self.show_pairing()

    # -------------------------------------------------------------- navigation
    def navigate(self, item_id, label=None, back=False):
        if item_id != self.current and not back:
            self._history = [*self._history[-29:], self.current]
        defer_workspace = False
        if item_id == "home":
            self.stack.set_visible_child_name("home")
            if label is None:
                label = "Home"
        elif item_id == "apps":
            if self.stack.get_child_by_name("apps") is None:
                self.stack.add_named(self._build_apps(), "apps")
            self.stack.set_visible_child_name("apps")
            if label is None:
                label = "All features"
        else:
            if item_id not in self.pages:
                if item_id not in self._pending_workspace_loads:
                    # Draw a useful placeholder before constructing a page. Some
                    # first visits build large GTK trees or load local state.
                    holder = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                vexpand=True, hexpand=True)
                    holder.set_child(self._workspace_loading(_label_for(item_id)))
                    self.stack.add_named(holder, item_id)
                    token = object()
                    self._pending_workspace_loads[item_id] = (holder, token)
                    GLib.timeout_add(100, self._load_workspace, item_id, token)
                defer_workspace = True
            self.stack.set_visible_child_name(item_id)
            if not defer_workspace:
                self.pages[item_id].on_show()
            if label is None:
                label = _label_for(item_id)
        self.current = item_id
        self.back_button.set_visible(bool(self._history))
        self.title_widget.set_subtitle(label)
        self.title_widget.set_title("PhoneLink")
        self.set_title(f"PhoneLink · {label}" if item_id != "home" else "PhoneLink")
        self._navigate_buttons(item_id)
        if item_id == "notifications":
            set_preference(self.database, "notifications_seen",
                           datetime.datetime.now().isoformat(timespec="seconds"))
            self._update_notification_button()

    def _workspace_loading(self, title):
        center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                         hexpand=True, vexpand=True)
        card = theme.panel(spacing=16, width=440)
        card.set_margin_top(24)
        card.set_margin_bottom(24)
        card.set_margin_start(24)
        card.set_margin_end(24)

        heading = Gtk.Box(spacing=12, valign=Gtk.Align.CENTER)
        spinner = Gtk.Spinner(spinning=True)
        heading.append(spinner)
        heading.append(Gtk.Label(label=f"Loading {title}…", css_classes=["pl-section-title"],
                                 xalign=0, hexpand=True))
        card.append(heading)
        for width in (340, 285, 220):
            bar = Gtk.Box(css_classes=["pl-skeleton"])
            bar.set_size_request(width, 13)
            bar.set_halign(Gtk.Align.START)
            card.append(bar)
        center.append(card)
        return center

    def _load_workspace(self, item_id, token):
        pending = self._pending_workspace_loads.get(item_id)
        if pending is None or pending[1] is not token:
            return GLib.SOURCE_REMOVE
        if self.current != item_id:
            self.stack.remove(pending[0])
            self._pending_workspace_loads.pop(item_id, None)
            return GLib.SOURCE_REMOVE

        page = make_workspace(item_id, self)
        self.pages[item_id] = page
        if item_id in PAGES and hasattr(page, "set_header_icon"):
            _id, _title, icon_name, hue, _caption = PAGES[item_id]
            page.set_header_icon(icon_name, hue)
        page.on_tick(hub.status())
        page.on_show()
        pending[0].set_child(page)
        self._pending_workspace_loads.pop(item_id, None)
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------------ toast
    def toast(self, message):
        if not message:
            return
        self.toasts.add_toast(Adw.Toast(title=str(message), timeout=4))

    def show_error_log(self, version=""):
        ErrorLogDialog(self, version).present()

    # ---------------------------------------------------------------- updates
    def look_for_update(self, asked=False):
        """``asked``: by the button in Settings, so it also says when there is nothing."""
        def work():
            try:
                found, problem = updates.check(), ""
            except (OSError, ValueError) as error:
                found, problem = None, f"Couldn't ask GitHub for a new version: {error}"
            GLib.idle_add(done, found, problem)

        def done(found, problem):
            if found and asked:
                self.show_update(found)
            elif found:
                toast = Adw.Toast(title=f"PhoneLink {found['version']} is available", button_label="See",
                                  timeout=0)
                toast.connect("button-clicked", lambda _t: self.show_update(found))
                self.toasts.add_toast(toast)
            elif asked:
                self.toast(problem or f"PhoneLink {updates.current()} is the newest version")
            return False

        threading.Thread(target=work, daemon=True).start()

    def show_update(self, update):
        here = updates.packaged()
        dialog = Adw.MessageDialog(
            transient_for=self, modal=True, heading=f"PhoneLink {update['version']}",
            body=f"You have {updates.current()}. " + (
                "The update asks for your password, then PhoneLink opens again. The phone reconnects by itself."
                if here else "PhoneLink runs from its project folder here: update it with git pull, or install the package."))
        notes = theme.label(updates.plain(update["notes"]), wrap=True)
        if notes.get_text():
            scroller = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=260,
                                          hscrollbar_policy=Gtk.PolicyType.NEVER)
            scroller.set_child(notes)
            dialog.set_extra_child(scroller)
        dialog.add_response("later", "Later")
        dialog.add_response("go", "Update" if here else "Open the page")
        dialog.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("go")
        dialog.set_close_response("later")
        dialog.connect("response", lambda _d, answer: answer == "go" and (
            self._install_update(update) if here else Gtk.show_uri(self, update["page"], Gdk.CURRENT_TIME)))
        dialog.present()

    def _install_update(self, update):
        if self.updating:
            return
        self.updating = True
        self.toast("Downloading the update…")

        def work():
            path = None
            try:
                path = updates.download(update)
                result = subprocess.run(updates.install_command(path, update), capture_output=True,
                                        text=True, timeout=900, check=False)
                if result.returncode in (126, 127):
                    return "Update cancelled"
                if result.returncode:
                    lines = (result.stderr or result.stdout).strip().splitlines()
                    return f"The update failed: {lines[-1] if lines else result.returncode}"
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                return f"The update failed: {error}"
            finally:
                if path:
                    os.unlink(path)
            return ""

        def done(problem):
            self.updating = False
            if problem:
                errorlog.add(problem)
                self.toast(problem)
                return False
            # Once this copy is gone, or the new one would only bring this window to the front
            subprocess.Popen(["sh", "-c", 'while kill -0 "$1" 2>/dev/null; do sleep 0.2; done; exec phonelink',
                              "sh", str(os.getpid())], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._on_close()
            self.get_application().quit()
            return False

        threading.Thread(target=lambda: GLib.idle_add(done, work()), daemon=True).start()

    # -------------------------------------------------------------- dual boot
    def _look_for_windows(self):
        """Windows on this computer too: offer once to share the Bluetooth pairing with it."""
        if hub.dualboot_ready() or os.path.exists(DUALBOOT_ASKED) or not hub.has_windows():
            return
        GLib.timeout_add_seconds(2, self._offer_dualboot)

    def _offer_dualboot(self):
        os.makedirs(hub.DATA_DIR, exist_ok=True)
        with open(DUALBOOT_ASKED, "w", encoding="utf-8"):
            pass
        confirm(self, "Windows is on this computer too",
                "Pairing the phone in Windows breaks it in Linux, and the other way round. PhoneLink can "
                "fix that by itself at every start of Linux. It asks for your password once.\n\n"
                "Later: Settings › Setup guide.", self.set_up_dualboot, destructive=False)
        return False

    def set_up_dualboot(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "install-dualboot.sh")
        self.toast("Setting up…")

        def work():
            try:
                result = subprocess.run(["pkexec", "bash", script], capture_output=True, text=True,
                                        timeout=300, check=False)
            except (OSError, subprocess.SubprocessError) as error:
                return str(error)
            if result.returncode in (126, 127):
                return "Cancelled"
            lines = (result.stderr if result.returncode else result.stdout).strip().splitlines()
            if result.returncode:
                return f"Not done yet: {lines[-1] if lines else result.returncode}"
            return "Done. Now pair the phone in Windows once, then restart into Linux"

        threading.Thread(target=lambda: GLib.idle_add(lambda text: self.toast(text) and False, work()),
                         daemon=True).start()

    # ------------------------------------------------------------------ phone
    def selected_phone(self):
        phone_id = self.phone_selector.get_active_id()
        return phone_id or None

    def select_phone(self, phone_id):
        self._updating_phone = True
        if phone_id:
            self.phone_selector.set_active_id(str(phone_id))
        self._updating_phone = False
        response = hub.control({"cmd": "select_phone", "phone": phone_id})
        if not response.get("ok"):
            self.toast(response.get("error") or "Could not select the phone")

    def _phone_selected(self, _combo):
        if self._updating_phone:
            return
        phone_id = self.phone_selector.get_active_id()
        if phone_id:
            response = hub.control({"cmd": "select_phone", "phone": phone_id})
            if not response.get("ok"):
                self.toast(response.get("error") or "Could not select the phone")

    # ---------------------------------------------------------------- actions
    def start_mirroring(self, phone=None):
        response = hub.control({"cmd": "phone_screen", "phone": phone or self.selected_phone()})
        if response.get("ok"):
            self.toast("Approve the screen-sharing request on your phone")
        else:
            self.toast(response.get("error") or "The phone did not answer")

    def send_files(self, phone=None):
        send_files_dialog(self, phone or self.selected_phone(), self.toast)

    def show_pairing(self):
        PairingDialog(self).present()

    # ------------------------------------------------------------- refreshment
    def refresh(self):
        data = hub.status()
        self._refresh_status(data)
        self._refresh_home(data)
        self.refresh_activity()
        page = self.pages.get(self.current)
        if page is not None:
            page.on_tick(data)

    def _refresh_status(self, data):
        phones = hub.phones(data)
        roles = ("pl-dot-good" if phones else "pl-dot-warn")
        for candidate in ("pl-dot-good", "pl-dot-warn", "pl-dot-off"):
            self.sidebar_dot.remove_css_class(candidate)
        self.sidebar_dot.add_css_class(roles)
        for candidate in ("pl-pill-good", "pl-pill-off", "pl-pill-warn"):
            self.status_pill.remove_css_class(candidate)
        if phones:
            self.status_pill.set_label(hub.route_name(phones[0]))
            self.status_pill.add_css_class("pl-pill-good")
        elif data.get("ok"):
            self.status_pill.set_label("Waiting for phone")
            self.status_pill.add_css_class("pl-pill-warn")
        else:
            self.status_pill.set_label("Receiver off")
            self.status_pill.add_css_class("pl-pill-off")
        state = phones[0]["name"] if phones else (
            "Receiver running · no phone" if data.get("ok") else "Receiver stopped")
        self.sidebar_status.set_label(state)
        self.rail_status.set_tooltip_text(state)
        self._sync_phone_selector(phones)

    def _sync_phone_selector(self, phones):
        signature = tuple((phone["id"], phone["name"]) for phone in phones)
        if signature == self._phone_signature:
            return
        self._phone_signature = signature
        previous = self.phone_selector.get_active_id() or ""
        self._updating_phone = True
        self.phone_selector.remove_all()
        if not phones:
            self.phone_selector.append("", "No phone")
            self.phone_selector.set_active_id("")
            self.phone_selector.set_sensitive(False)
        else:
            self.phone_selector.set_sensitive(True)
            for phone in phones:
                self.phone_selector.append(phone["id"], phone["name"])
            keep = previous if previous in {phone["id"] for phone in phones} else phones[0]["id"]
            self.phone_selector.set_active_id(keep)
        self._updating_phone = False

    def _refresh_home(self, data):
        phones = hub.phones(data)
        phone = next((candidate for candidate in phones
                      if candidate["id"] == self.selected_phone()), None)
        if phone is None and phones:
            phone = phones[0]
        while (child := self.home_pills.get_first_child()) is not None:
            self.home_pills.remove(child)
        if phone is None:
            self.home_phone.set_online(False)
            self.home_art_label.set_label("Not connected")
            self.home_name.set_label("No phone connected")
            self.home_state.set_label(
                "Open PhoneLink on your phone and pair once; it reconnects by itself after that.")
            self.home_pills.append(theme.pill("Waiting", "warn"))
            self.home_battery.value.set_label("—")
            self.home_signal.value.set_label("—")
            self.home_sync.value.set_label(hub.last_sync_text(self._activity))
            self.home_primary_content.set_label("Pair a device")
            self.home_primary_content.set_icon_name("list-add-symbolic")
            for button in (self.home_connect, self.home_files):
                button.set_sensitive(False)
        else:
            report = phone["status"]
            battery = report.get("battery")
            battery_text = f"{battery}%" if battery not in (None, "") else "—"
            self.home_phone.set_online(True)
            self.home_art_label.set_label(
                f"Linked · {battery_text}" if battery_text != "—" else "Linked")
            self.home_name.set_label(phone["name"])
            self.home_state.set_label(hub.route_text(phone))
            self.home_pills.append(theme.pill("Connected", "good"))
            if report.get("charging"):
                self.home_pills.append(theme.pill("Charging", "accent"))
            if data.get("wifi_direct"):
                self.home_pills.append(theme.pill("Wi-Fi Direct", "accent"))
            self.home_battery.value.set_label(battery_text)
            signal = report.get("signal")
            self.home_signal.value.set_label(
                f"{signal} / 4" if signal not in (None, "") else "—")
            self.home_sync.value.set_label(hub.last_sync_text(self._activity))
            self.home_primary_content.set_label("Mirror phone screen")
            self.home_primary_content.set_icon_name("phone-symbolic")
            for button in (self.home_connect, self.home_files):
                button.set_sensitive(True)

        while (child := self.home_devices.get_first_child()) is not None:
            self.home_devices.remove(child)
        if phones:
            for candidate in phones:
                self.home_devices.append(_device_row(candidate))
        else:
            self.home_devices.append(_pc_row())
        trusted = hub.trusted()
        if not trusted:
            text = "No trusted phone yet — pair once to enable reconnection"
        else:
            text = f"{len(trusted)} trusted phone(s) reconnect automatically"
        self.home_trusted.set_label(text)

    def refresh_activity(self):
        try:
            stat = os.stat(hub.LOG_PATH)
            signature = (stat.st_size, stat.st_mtime)
        except OSError:
            signature = None
        if signature == self._activity_signature:
            return
        self._activity_signature = signature
        self._activity = hub.activity(200)
        while (child := self.home_activity.get_first_child()) is not None:
            self.home_activity.remove(child)
        if not self._activity:
            self.home_activity.append(theme.empty_state(
                "mail-unread-symbolic", "No activity yet",
                "Notifications, transfers and mirrors from your phone show up here."))
        else:
            for item in self._activity[:6]:
                title = item.get("title") or item.get("app") or "Notification"
                detail = item.get("text") or item.get("device") or ""
                suffix = Gtk.Label(label=hub.when(item.get("received")),
                                   css_classes=["pl-dim"])
                self.home_activity.append(_activity_row(title, detail, suffix))
        self._update_notification_button()

    def _update_notification_button(self):
        seen = preference(self.database, "notifications_seen", "")
        unread = 0
        if seen:
            unread = sum(1 for item in self._activity
                         if str(item.get("received") or "") > seen)
        else:
            unread = len(self._activity)
        if unread:
            self.notification_button.add_css_class("accent")
            self.notification_button.set_tooltip_text(f"{unread} new notification(s)")
        else:
            self.notification_button.remove_css_class("accent")
            self.notification_button.set_tooltip_text("Notifications")

    def _tick(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    # ------------------------------------------------------ incoming files
    def _poll_incoming(self):
        if not self._ask_polling:
            self._ask_polling = True

            def work():
                reply = hub.control({"cmd": "incoming_request"}, timeout=2)
                GLib.idle_add(self._show_incoming, reply.get("request") if reply.get("ok") else None)
            threading.Thread(target=work, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def _show_incoming(self, request):
        """Files from the phone: open File EasyShare, where its Transfers panel asks."""
        self._ask_polling = False
        if request is None:
            self._asking = None
            return False
        if self._asking != request["id"]:
            self._asking = request["id"]
            self.navigate("files")
            self.present()
        return False

    # ------------------------------------------------------------- persistence
    def _restore_geometry(self):
        saved = preference(self.database, "window_size", "")
        if saved == "1440x900":     # the first size up to 1.7, which filled most of a laptop's screen
            saved = ""
        try:
            width, height = (int(part) for part in saved.split("x"))
        except ValueError:
            width, height = FIRST_SIZE
        self.set_default_size(*theme.fit_screen(max(1100, width), max(560, height)))

    def _on_close(self, *_args):
        width = self.get_width() or FIRST_SIZE[0]
        height = self.get_height() or FIRST_SIZE[1]
        set_preference(self.database, "window_size", f"{width}x{height}")
        set_preference(self.database, "last_module", self.current)
        return False


def _label_for(item_id):
    if item_id in PAGES:
        return PAGES[item_id][1]
    return {"home": "Home", "apps": "All features"}.get(item_id, item_id)


def _device_row(phone):
    row = Gtk.Box(spacing=12, css_classes=["pl-row"])
    row.append(theme.hue_icon("phone-symbolic", "blue", 36, 17))
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
    text.append(Gtk.Label(label=phone["name"], xalign=0, ellipsize=3))
    report = phone["status"]
    detail = hub.route_text(phone)
    if report.get("battery") not in (None, ""):
        detail += f" · {hub.battery_text(report)}"
    text.append(Gtk.Label(label=detail, xalign=0, ellipsize=3, css_classes=["pl-dim"]))
    row.append(text)
    row.append(theme.dot("good"))
    return row


def _pc_row():
    row = Gtk.Box(spacing=12, css_classes=["pl-row"])
    row.append(theme.hue_icon("computer-symbolic", "indigo", 36, 17))
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
    text.append(Gtk.Label(label="This computer", xalign=0))
    text.append(Gtk.Label(label="Waiting for a paired phone", xalign=0,
                          css_classes=["pl-dim"]))
    row.append(text)
    row.append(theme.dot("warn"))
    return row


def _activity_row(title, detail, suffix):
    row = Gtk.Box(spacing=12, css_classes=["pl-row"])
    row.append(theme.hue_icon("preferences-system-notifications-symbolic", "pink", 34, 16))
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
    text.append(Gtk.Label(label=title, xalign=0, ellipsize=3))
    if detail:
        text.append(Gtk.Label(label=str(detail)[:90], xalign=0, css_classes=["pl-dim"],
                              ellipsize=3, max_width_chars=60))
    row.append(text)
    row.append(suffix)
    return row


DUALBOOT_ASKED = os.path.join(hub.DATA_DIR, "dualboot-asked")


class ErrorLogDialog(Adw.Window):
    """What went wrong, to read, copy or clear."""

    def __init__(self, window, version=""):
        super().__init__(transient_for=window, modal=True, title="Error log",
                         default_width=760, default_height=560)
        self.add_css_class("pl-root")
        self.window, self.version = window, version
        view = Adw.ToolbarView()
        header = Gtk.HeaderBar(css_classes=["pl-headerbar"])
        view.add_top_bar(header)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=4, margin_bottom=18,
                      margin_start=18, margin_end=18)
        box.append(theme.label("Connection problems and crashes. ⚠ marks a problem. Your notifications' "
                               "text is never in it, but device and file names can be.", "pl-dim", wrap=True))
        self.text = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                 wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=10, bottom_margin=10,
                                 left_margin=12, right_margin=12)
        self.scroller = Gtk.ScrolledWindow(vexpand=True, css_classes=["pl-card"])
        self.scroller.set_child(self.text)
        box.append(self.scroller)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        buttons.append(theme.button("Clear", css="destructive-action", on_click=self._clear))
        buttons.append(theme.button("Refresh", css="pl-soft", on_click=lambda _b: self.fill()))
        buttons.append(theme.button("Copy", css="suggested-action", on_click=self._copy))
        box.append(buttons)
        view.set_content(box)
        self.set_content(view)
        self.fill()

    def fill(self):
        self.report = errorlog.report(self.version)
        buffer = self.text.get_buffer()
        buffer.set_text(self.report)
        GLib.idle_add(lambda: self.text.scroll_to_iter(buffer.get_end_iter(), 0, False, 0, 0) and False)

    def _copy(self, _button):
        ok, error = hub.clip_write(self.report)
        self.window.toast("Error log copied" if ok else error)

    def _clear(self, _button):
        errorlog.clear()
        self.fill()


class PairingDialog(Adw.Window):
    """One-time pairing: shows a code that installs a session key, and its live state.

    The dialog polls trusted.json (through hub.code_state) once a second, so
    "waiting" turns into "paired" only when the receiver has actually verified a
    response from the phone. Nothing here reports success on its own.
    """

    TTL = session_layer.DEFAULT_TTL

    def __init__(self, window):
        super().__init__(transient_for=window, modal=True, title="Pair with PhoneLink",
                         default_width=440, default_height=780)
        self.add_css_class("pl-root")
        self.window = window
        self.address = _bluetooth_address()
        self.code = None
        self.paired = None      # address of the phone that used this code
        self.timer = None

        view = Adw.ToolbarView()
        header = Gtk.HeaderBar(css_classes=["pl-headerbar"])
        header.set_title_widget(Gtk.Box())
        view.add_top_bar(header)

        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                               margin_top=0, margin_bottom=22, margin_start=22, margin_end=22,
                               css_classes=["pl-page"])
        intro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                        halign=Gtk.Align.CENTER)
        badge = theme.hue_icon("phone-symbolic", "blue", 52, 24)
        badge.set_halign(Gtk.Align.CENTER)
        intro.append(badge)
        intro.append(Gtk.Label(label="Pair with PhoneLink", css_classes=["pl-device-name"],
                               margin_top=6))
        intro.append(Gtk.Label(label="One scan installs the session key",
                               css_classes=["pl-page-sub"]))
        self.content.append(intro)
        self.status_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content.append(self.status_holder)

        self.qr_frame = Gtk.Box(css_classes=["pl-card", "pl-qr"], halign=Gtk.Align.CENTER,
                                margin_top=4)
        self.qr_image = Gtk.Image()
        self.qr_image.set_pixel_size(240)
        self.qr_frame.append(self.qr_image)
        self.content.append(self.qr_frame)

        self.hint = theme.label(
            "In PhoneLink on the phone choose “Add a computer → Scan a QR code”, or type "
            "the code below. The session key is installed once; after that the phone "
            "reconnects and authenticates on its own.", "pl-dim", wrap=True)
        self.content.append(self.hint)

        self.code_label = Gtk.Label(label="", selectable=True, wrap=True,
                                    justify=Gtk.Justification.CENTER,
                                    css_classes=["pl-code"])
        self.content.append(self.code_label)

        self.countdown = theme.label("", "pl-dim", wrap=True)
        self.countdown.set_halign(Gtk.Align.CENTER)
        self.content.append(self.countdown)

        self.copy_button = theme.button("Copy code", icon_name="edit-copy-symbolic",
                                        css="pl-soft", on_click=self._copy)
        self.regenerate_button = theme.button("New code", icon_name="view-refresh-symbolic",
                                              css="pl-soft", on_click=self._regenerate)
        self.revoke_button = theme.button("Remove pairing", css="destructive-action",
                                          on_click=self._revoke)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        buttons.append(self.copy_button)
        buttons.append(self.regenerate_button)
        self.content.append(buttons)
        closing = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, margin_top=2)
        closing.append(self.revoke_button)
        closing.append(theme.button("Done", css="suggested-action",
                                    on_click=lambda _b: self.close()))
        self.content.append(closing)

        view.set_content(theme.scroll(theme.clamp(self.content, 380)))
        self.set_content(view)

        if self.address is None:
            self._status("error", "Bluetooth address unavailable. Turn Bluetooth on, "
                                  "then reopen this dialog.")
            self._show_code(False)
        else:
            self._generate()

        self.connect("close-request", self._on_close)

    # ------------------------------------------------------------------ code
    def _generate(self):
        if self.address is None:
            return
        try:
            self.code = session_layer.PairingCode(
                self.address, socket.gethostname(), ttl=self.TTL)
        except ValueError as error:
            self._status("error", f"Could not create a pairing code: {error}")
            return
        hub.save_trusted_entry(self.address, self.code.entry())
        self.paired = None
        self.code_label.set_label(self.code.payload())
        self._show_code(True)
        text = "Waiting for the phone to scan this code."
        older = [entry.get("name") or address for address, entry in hub.trusted().items()
                 if isinstance(entry, dict) and not entry.get("secret")]
        if older:
            text += (f" {', '.join(older)} already works here without a key. To give it one, "
                     "remove it under Devices first, then scan.")
        self._status("info", text)
        self._render_qr()
        if self.timer is None:
            self.timer = GLib.timeout_add(1000, self._tick)

    def _render_qr(self):
        try:
            import qrcode
        except ImportError:
            self.qr_frame.set_visible(False)
            self._status("warn", "QR support is missing: install python3-qrcode, or "
                                 "type the code below into the phone app.")
            return
        os.makedirs(hub.DATA_DIR, exist_ok=True)
        path = os.path.join(hub.DATA_DIR, f"pairing-{self.code.secret[:8]}.png")
        try:
            qrcode.make(self.code.payload()).save(path)
        except (OSError, ValueError) as error:
            self.qr_frame.set_visible(False)
            self._status("error", f"Could not write the QR image: {error}")
            return
        for name in os.listdir(hub.DATA_DIR):
            if name.startswith("pairing-") and name.endswith(".png") \
                    and name not in (os.path.basename(path), "pairing-qr.png"):
                try:
                    os.remove(os.path.join(hub.DATA_DIR, name))
                except OSError:
                    pass
        self.qr_image.set_from_file(path)
        self.qr_frame.set_visible(True)

    def _show_code(self, visible):
        for widget in (self.qr_frame, self.hint, self.code_label, self.countdown,
                       self.copy_button):
            widget.set_visible(visible)
        self.regenerate_button.set_visible(self.address is not None)
        self.revoke_button.set_visible(self.paired is not None)

    def _status(self, tone, text):
        while (child := self.status_holder.get_first_child()) is not None:
            self.status_holder.remove(child)
        self.status_holder.append(theme.alert(text, tone))

    # --------------------------------------------------------------- actions
    def _copy(self, _button):
        if not self.code:
            return
        ok, error = hub.clip_write(self.code.payload())
        self.window.toast("Pairing code copied" if ok else error)

    def _regenerate(self, _button):
        if self.address is None:
            self._status("error", "Bluetooth address unavailable. Turn Bluetooth on, "
                                  "then reopen this dialog.")
            return
        self._generate()
        self.window.toast("New pairing code created")

    def _revoke(self, _button):
        if self.paired is None:
            return

        def remove():
            hub.remove_trusted(self.paired)
            self.paired = None
            self._show_code(False)
            self._status("warn", "Pairing removed. The phone will be rejected until it "
                                 "pairs again.")
            self.window.toast("Phone removed from trusted devices")

        confirm(self, "Remove this pairing?",
                "The phone must scan a new code before it can connect again.", remove)

    # ------------------------------------------------------------------ tick
    def _tick(self):
        state = hub.code_state(self.code)
        if state["state"] == "verified":
            self.paired = state["address"]
            self._status("info", "Paired. The phone proved the session key, so this "
                                 "connection is authenticated and reconnects are trusted.")
            self._show_code(False)
            self.window.toast("Phone paired with a session key")
            self.timer = None
            return False
        if state["state"] == "none":
            self._status("warn", "This code was replaced or removed. Create a new one to "
                                 "pair a phone.")
            self._show_code(False)
            self.timer = None
            return False
        if state["state"] == "expired":
            self._status("warn", "This code expired before the phone used it. Press New "
                                 "code to start again.")
            self._show_code(False)
            self.timer = None
            return False
        left = self.code.seconds_left()
        if left is None:
            self.countdown.set_label("Waiting for the phone…")
        else:
            self.countdown.set_label(
                f"Waiting for the phone · {left // 60}:{left % 60:02d} until this code expires")
        return True

    def _on_close(self, *_args):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        return False


def _bluetooth_address():
    try:
        with open("/sys/class/bluetooth/hci0/address", encoding="ascii") as handle:
            address = handle.read().strip().upper()
            if address:
                return address
    except OSError:
        pass
    try:
        result = subprocess.run(["bluetoothctl", "show"], capture_output=True, text=True,
                                timeout=5)
        for line in result.stdout.splitlines():
            if "Controller" in line:
                address = line.split()[1].strip().upper()
                if address:
                    return address
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


class App(Adw.Application):
    def __init__(self):
        # Command lines go to the running window: "--page calls" from the top-bar menu
        # switches the open window to that page instead of starting a second copy.
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option("page", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Open this page (calls, files, mirror, settings…)", "PAGE")

    def do_command_line(self, command_line):
        options = command_line.get_options_dict().end().unpack()
        self.activate()
        page = options.get("page")
        window = self.get_active_window()
        if page and isinstance(window, Window):
            window.navigate(page if page in PAGES or page in ("home", "apps") else "home")
        return 0

    def do_startup(self):
        Adw.Application.do_startup(self)
        theme.install(Gdk.Display.get_default())
        try:
            saved = preference(connect_db(), "color_scheme", theme.DEFAULT_SCHEME)
        except Exception:  # noqa: BLE001 - a broken database must not stop startup
            saved = theme.DEFAULT_SCHEME
        Adw.StyleManager.get_default().set_color_scheme(theme.color_scheme(saved))
        for action, accels in (
            ("back", ["<Alt>Left"]),
            ("home", ["<Control>1"]),
            ("files", ["<Control>2"]),
            ("notifications", ["<Control>3"]),
            ("settings", ["<Control>comma"]),
            ("pair", ["<Control>p"]),
            ("mirror", ["<Control>m"]),
            ("toggle-sidebar", ["F9"]),
            ("quit", ["<Control>q"]),
        ):
            self.set_accels_for_action(f"win.{action}", accels)

    def do_activate(self):
        window = self.get_active_window() or Window(self)
        window.present()


if __name__ == "__main__":
    errorlog.catch_crashes("PhoneLink window")
    sys.exit(App().run(sys.argv))
