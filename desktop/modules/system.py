"""Notifications and Settings: real receiver control, filters and diagnostics."""

import os
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import hub  # noqa: E402
import session as session_layer  # noqa: E402
import setup_guide  # noqa: E402
import theme  # noqa: E402
import updates  # noqa: E402
from notification_policy import load_settings, save_settings  # noqa: E402
from workspaces import (  # noqa: E402
    Page, connect_db, confirm, list_row, open_path, preference, run_quiet,
    set_preference, tool_path,
)

VERSION = updates.current()
SERVICE = "phone-notify.service"


def login_unlock_installed():
    """The root login-unlock service runs and GDM's password check accepts it."""
    try:
        active = subprocess.run(["systemctl", "is-active", "phonelink-login.service"],
                                capture_output=True, text=True, timeout=3, check=False).stdout.strip()
        with open("/etc/pam.d/gdm-password", encoding="utf-8") as f:
            pam = "phonelink-login" in f.read()
    except (OSError, subprocess.SubprocessError):
        return False
    return active == "active" and pam


def _systemctl(*args):
    return run_quiet("systemctl", "--user", *args, timeout=8)


def _split(value):
    return [part.strip() for part in str(value).split(",") if part.strip()]


class NotificationsPage(Page):
    """Live notification forwarding, with the receiver and filters in one place."""

    module_id = "notifications"

    def __init__(self, window):
        super().__init__(
            window,
            "Notifications",
            "What your phone sends, and the rules that decide what reaches this screen.",
        )
        self.items = []
        self.log_signature = None
        self.updating_filter = False
        self.updating_receiver = False
        self.settings = load_settings()

        receiver_card = theme.card(spacing=12)
        self.body.append(receiver_card)
        top = Gtk.Box(spacing=12)
        top.append(theme.icon_tile("preferences-system-notifications-symbolic", "accent", 22, 44))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self.receiver_title = Gtk.Label(label="Receiver", xalign=0, css_classes=["title-3"])
        self.receiver_sub = Gtk.Label(label="Checking…", xalign=0, css_classes=["pl-dim"],
                                      wrap=True)
        text.append(self.receiver_title)
        text.append(self.receiver_sub)
        top.append(text)
        self.receiver_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.receiver_switch.connect("notify::active", self._toggle_receiver)
        top.append(self.receiver_switch)
        receiver_card.append(top)

        filters = theme.panel()
        filters.append(theme.panel_header("Rules"))
        form = Adw.PreferencesGroup(margin_start=10, margin_end=10)
        self.allowed_apps = Adw.EntryRow(title="Allowed app packages (empty allows all)")
        self.blocked_keywords = Adw.EntryRow(title="Blocked keywords, comma separated")
        self.quiet_start = Adw.EntryRow(title="Quiet hours start (HH:MM)")
        self.quiet_end = Adw.EntryRow(title="Quiet hours end (HH:MM)")
        self.canned_replies = Adw.EntryRow(title="Canned replies, comma separated")
        for row, key, join in (
            (self.allowed_apps, "allowed_apps", True),
            (self.blocked_keywords, "blocked_keywords", True),
            (self.quiet_start, "quiet_start", False),
            (self.quiet_end, "quiet_end", False),
            (self.canned_replies, "canned_replies", True),
        ):
            value = self.settings.get(key)
            row.set_text(", ".join(value) if join and isinstance(value, list)
                         else str(value or ""))
            row.connect("changed", self._save_rules)
            form.add(row)
        self.image_sync = Adw.SwitchRow(
            title="Sync images through the clipboard",
            subtitle="PNG, JPEG and WebP up to 1 MB")
        self.image_sync.set_active(bool(self.settings.get("clipboard_image_sync", True)))
        self.image_sync.connect("notify::active", self._save_rules)
        form.add(self.image_sync)
        self.privacy_row = Adw.ComboRow(
            title="Notification privacy on this screen",
            subtitle="What desktop popups show; the history keeps the full text",
            model=Gtk.StringList.new(["Show everything", "Hide message text", "App name only"]))
        self.privacy_row.set_selected({"full": 0, "hide_text": 1, "app_only": 2}.get(
            self.settings.get("notification_privacy", "full"), 0))
        self.privacy_row.connect("notify::selected", self._save_rules)
        form.add(self.privacy_row)
        filters.append(form)
        self.body.append(filters)

        history = theme.panel(vexpand=True)
        header_bar = Gtk.Box(spacing=8)
        self.app_filter = Gtk.ComboBoxText(tooltip_text="Filter by app")
        self.app_filter.connect("changed", self._filter_changed)
        header_bar.append(self.app_filter)
        header_bar.append(theme.button(icon_name="user-trash-symbolic", css="flat",
                                       tooltip="Clear history",
                                       on_click=lambda _b: self._clear()))
        history.append(theme.panel_header("History", header_bar))
        self.search = Gtk.SearchEntry(placeholder_text="Search notifications",
                                      margin_start=12, margin_end=12, margin_bottom=8)
        self.search.connect("search-changed", lambda _e: self._render())
        history.append(self.search)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                            margin_start=6, margin_end=6, margin_bottom=8)
        history.append(theme.scroll(self.list))
        self.body.append(history)

        self.refresh()

    # ------------------------------------------------------------- receiver
    def _toggle_receiver(self, switch, _pspec):
        if self.updating_receiver:
            return
        wanted = switch.get_active()
        args = ("enable", "--now", SERVICE) if wanted else ("disable", "--now", SERVICE)
        code, _out, err = _systemctl(*args)
        if code != 0:
            self.toast(err or "Could not change the receiver")
        else:
            self.toast("Receiver on — starts at every login" if wanted else "Receiver off")
        self.refresh()

    def _save_rules(self, *_args):
        self.settings = load_settings()
        self.settings["allowed_apps"] = _split(self.allowed_apps.get_text())
        self.settings["blocked_keywords"] = _split(self.blocked_keywords.get_text())
        self.settings["quiet_start"] = self.quiet_start.get_text().strip()
        self.settings["quiet_end"] = self.quiet_end.get_text().strip()
        self.settings["canned_replies"] = _split(self.canned_replies.get_text())[:5]
        self.settings["clipboard_image_sync"] = self.image_sync.get_active()
        self.settings["notification_privacy"] = ("full", "hide_text", "app_only")[
            self.privacy_row.get_selected()]
        try:
            save_settings(self.settings)
        except OSError as error:
            self.toast(f"Could not save the rules: {error.strerror}")

    def refresh(self):
        active = hub.receiver_active()
        self.updating_receiver = True
        self.receiver_switch.set_active(active)
        self.updating_receiver = False
        self.receiver_title.set_label("Receiver running" if active else "Receiver stopped")
        self.receiver_sub.set_label(
            "Notifications from the phone appear here and on the desktop."
            if active else
            "Turn it on to receive notifications; it also starts at every login.")
        self._refresh_history()

    def _refresh_history(self):
        try:
            stat = os.stat(hub.LOG_PATH)
            signature = (stat.st_size, stat.st_mtime)
        except OSError:
            signature = None
        if signature == self.log_signature:
            return
        self.log_signature = signature
        self.items = hub.activity(400)
        self._render()

    def _filter_changed(self, _combo):
        if self.updating_filter:
            return
        self._render()

    def _render(self):
        selected = self.app_filter.get_active_id() or ""
        packages = {}
        for item in self.items:
            package = item.get("package") or ""
            if package:
                packages[package] = item.get("app") or package
        self.updating_filter = True
        self.app_filter.remove_all()
        self.app_filter.append("", "All apps")
        for package, label in sorted(packages.items(), key=lambda pair: pair[1].casefold()):
            self.app_filter.append(package, label)
        self.app_filter.set_active_id(selected if selected in packages else "")
        self.updating_filter = False

        query = self.search.get_text().strip().casefold()
        items = self.items
        if selected:
            items = [item for item in items if (item.get("package") or "") == selected]
        if query:
            items = [item for item in items if query in " ".join(
                str(item.get(field) or "") for field in
                ("app", "package", "title", "text", "device", "phone")).casefold()]

        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)
        if not items:
            self.list.append(theme.empty_state(
                "mail-unread-symbolic", "Nothing received yet",
                "Tap “Send test” in the PhoneLink phone app to check the connection."))
            return
        for item in items[:150]:
            app = item.get("app") or item.get("package") or "Phone"
            title = item.get("title") or app
            detail = " · ".join(part for part in
                                (item.get("device") or item.get("phone"),
                                 app, item.get("text")) if part)
            actions = Gtk.Box(spacing=2)
            if item.get("canOpen"):
                actions.append(theme.button("Open", css="flat",
                                            on_click=lambda _b, n=item: self._action(n, "open")))
            if item.get("canReply"):
                actions.append(theme.button("Reply", css="flat",
                                            on_click=lambda _b, n=item: self._reply(n)))
            if item.get("key") and item.get("canDismiss", True):
                actions.append(theme.button(icon_name="window-close-symbolic", css="flat",
                                            tooltip="Dismiss on the phone",
                                            on_click=lambda _b, n=item: self._action(n, "dismiss")))
            suffix = Gtk.Box(spacing=8)
            suffix.append(Gtk.Label(label=hub.when(item.get("received")),
                                    css_classes=["pl-dim"]))
            suffix.append(actions)
            self.list.append(list_row(title, detail or app,
                                      "preferences-system-notifications-symbolic", "accent",
                                      suffix))

    def _action(self, item, action, text=""):
        response = hub.control({
            "cmd": "notification_action", "phone": item.get("phone_id") or item.get("phone"),
            "key": item.get("key"), "action": action, "text": text,
        })
        if not response.get("ok"):
            self.toast(response.get("error") or "The phone did not answer")

    def _reply(self, item):
        dialog = Adw.MessageDialog(transient_for=self.window, modal=True,
                                   heading="Reply from this computer")
        entry = Gtk.Entry(placeholder_text="Write a reply", margin_top=6)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("send", "Send")
        dialog.set_response_appearance("send", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("send")

        def responded(_dialog, response):
            if response == "send":
                text = entry.get_text().strip()
                if text:
                    self._action(item, "reply", text)
                    self.toast("Reply sent")

        dialog.connect("response", responded)
        dialog.present()

    def _clear(self):
        def clear():
            try:
                open(hub.LOG_PATH, "w").close()
            except OSError as error:
                self.toast(f"Could not clear history: {error.strerror}")
                return
            self.log_signature = None
            self._refresh_history()
            self.toast("Notification history cleared")

        confirm(self.window, "Clear notification history?",
               "The saved notifications on this computer are deleted.", clear)

    def on_tick(self, data):
        active = bool(data.get("ok"))
        if active != self.receiver_switch.get_active():
            self.updating_receiver = True
            self.receiver_switch.set_active(active)
            self.updating_receiver = False
            self.receiver_title.set_label("Receiver running" if active else "Receiver stopped")
            self.receiver_sub.set_label(
                "Notifications from the phone appear here and on the desktop."
                if active else
                "Turn it on to receive notifications; it also starts at every login.")
        self._refresh_history()


class SettingsPage(Page):
    """Settings: appearance, startup, trust, diagnostics and data."""

    module_id = "settings"

    def __init__(self, window):
        super().__init__(window, "Settings", "How PhoneLink runs on this computer.")
        self.database = connect_db()
        self.scroller = theme.scroll(self._build())
        self.body.append(self.scroller)
        # The title scrolls with the settings and lines up with their column.
        self.remove(self.header)
        self._content.prepend(self.header)

    def _build(self):
        content = self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        general = Adw.PreferencesGroup(
            title="General", description="Appearance and startup on this computer")
        scheme_row = Adw.ActionRow(title="Colour scheme",
                                   subtitle="Light by default; System follows the desktop")
        self.scheme = Gtk.ComboBoxText(valign=Gtk.Align.CENTER)
        for key, label in (("system", "System"), ("light", "Light"), ("dark", "Dark")):
            self.scheme.append(key, label)
        self.scheme.set_active_id(preference(self.database, "color_scheme",
                                             theme.DEFAULT_SCHEME))
        self.scheme.connect("changed", self._set_scheme)
        scheme_row.add_suffix(self.scheme)
        general.add(scheme_row)

        self.startup_row = Adw.SwitchRow(
            title="Start PhoneLink at login",
            subtitle="Keeps the receiver available to your phone")
        self.startup_row.set_active(self._unit_enabled())
        self.startup_row.connect("notify::active", self._set_startup)
        general.add(self.startup_row)

        folder = Adw.ActionRow(title="Received files folder",
                               subtitle=hub.RECEIVED_DIR, activatable=True)
        folder.add_suffix(theme.button(icon_name="folder-open-symbolic", css="flat",
                                       tooltip="Open", on_click=lambda _b: open_path(
                                           hub.RECEIVED_DIR)))
        general.add(folder)
        content.append(general)

        content.append(self._lock_group())

        content.append(self._internet_group())

        devices = Adw.PreferencesGroup(
            title="Trusted devices",
            description="Phones allowed to connect. Remove one to require pairing again.")
        self.trust_group = devices
        self.trust_rows = []
        self._fill_trusted()
        content.append(devices)

        history = Adw.PreferencesGroup(
            title="Reconnects and rejected attempts",
            description="Written by the receiver for every link event, newest first")
        self.history_group = history
        self.history_rows = []
        self._fill_history()
        content.append(history)

        connection = Adw.PreferencesGroup(
            title="Connection", description="Checked live when you run diagnostics")
        diagnose = Adw.ActionRow(title="Run connection diagnostics",
                                 subtitle="Bluetooth, receiver, Wi-Fi Direct and video path")
        diagnose.add_suffix(theme.button("Run", css="flat", on_click=self._diagnose))
        connection.add(diagnose)
        content.append(connection)
        self.diag_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        content.append(self.diag_box)

        data = Adw.PreferencesGroup(
            title="Data", description="Everything PhoneLink stores stays on this computer")
        clear_notifications = Adw.ActionRow(
            title="Clear notification history", activatable=True,
            subtitle="Deletes the saved notifications log")
        clear_notifications.connect("activated", lambda _r: self._clear_notifications())
        data.add(clear_notifications)
        clear_workspace = Adw.ActionRow(
            title="Clear clipboard, handoffs and calendar", activatable=True,
            subtitle="Deletes the local workspace database rows")
        clear_workspace.connect("activated", lambda _r: self._clear_workspace())
        data.add(clear_workspace)
        content.append(data)

        content.append(self._guide_group())

        about = Adw.PreferencesGroup(title="About")
        version = Adw.ActionRow(title="PhoneLink desktop", subtitle=f"Version {VERSION}")
        version.add_suffix(theme.pill("GPL-2.0-or-later", "accent"))
        version.add_suffix(theme.button("Check for updates", css="flat",
                                        on_click=lambda _b: self.window.look_for_update(asked=True)))
        about.add(version)
        self.updates_row = Adw.SwitchRow(
            title="Look for updates by itself",
            subtitle="Asks GitHub once a day, when PhoneLink opens. Nothing about you is sent")
        self.updates_row.set_active(bool(load_settings()["check_updates"]))
        self.updates_row.connect("notify::active", self._save_update_setting)
        about.add(self.updates_row)
        runtime = Adw.ActionRow(
            title="Runtime",
            subtitle="Python " + ".".join(str(part) for part in _python_version())
                     + " · GTK " + _gtk_version() + " · libadwaita " + _adw_version())
        about.add(runtime)
        errors = Adw.ActionRow(title="Error log", activatable=True,
                               subtitle="Connection problems and crashes, to read or copy")
        errors.connect("activated", lambda _r: self.window.show_error_log(VERSION))
        about.add(errors)
        logs = Adw.ActionRow(title="Receiver log", activatable=True,
                             subtitle="journalctl --user -u phone-notify.service")
        logs.connect("activated", lambda _r: _open_journal())
        about.add(logs)
        content.append(about)

        return theme.clamp(content, 820)

    def _save_update_setting(self, switch, _pspec):
        settings = load_settings()
        settings["check_updates"] = switch.get_active()
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")

    # ------------------------------------------------------- lock & unlock
    def _lock_group(self):
        group = Adw.PreferencesGroup(
            title="Lock &amp; unlock",
            description="Lock and unlock this computer from the phone")
        settings = load_settings()
        remote = settings.get("remote") if isinstance(settings.get("remote"), dict) else {}
        self.unlock_row = Adw.SwitchRow(
            title="Allow unlocking from the phone",
            subtitle="The phone asks for its fingerprint or PIN first")
        self.unlock_row.set_active(bool(remote.get("unlock", True)))
        self.unlock_row.connect("notify::active", self._save_lock_settings)
        group.add(self.unlock_row)
        self.awake_row = Adw.SwitchRow(
            title="Keep this computer awake while the phone is connected",
            subtitle="The screen still turns off and locks, and closing the lid still sleeps. "
                     "Uses more battery")
        self.awake_row.set_active(bool(settings.get("stay_awake_with_phone", False)))
        self.awake_row.connect("notify::active", self._save_lock_settings)
        group.add(self.awake_row)
        self.walk_away_row = Adw.SwitchRow(
            title="Lock this computer when the phone disconnects",
            subtitle="A Bluetooth interruption can also trigger it")
        self.walk_away_row.set_active(bool(settings.get("lock_on_disconnect")))
        self.walk_away_row.connect("notify::active", self._save_lock_settings)
        group.add(self.walk_away_row)

        on = login_unlock_installed()
        login = self.login_row = Adw.ActionRow(
            title="Unlock at the login screen",
            subtitle=("On: approve on the phone, then click your name" if on else
                      "Not set up: use Setup guide › Unlock at the login screen below"))
        login.set_subtitle_lines(0)
        self.login_pill = theme.pill("On" if on else "Not set up", "good" if on else "warn")
        login.add_suffix(self.login_pill)
        group.add(login)
        return group

    def _save_lock_settings(self, *_args):
        settings = load_settings()
        remote = dict(settings.get("remote") or {})
        remote["unlock"] = self.unlock_row.get_active()
        settings["remote"] = remote
        settings["stay_awake_with_phone"] = self.awake_row.get_active()
        settings["lock_on_disconnect"] = self.walk_away_row.get_active()
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")

    # ------------------------------------------------------ internet access
    def _internet_group(self):
        group = Adw.PreferencesGroup(
            title="Internet access",
            description="Stay connected from anywhere while the phone is out of Bluetooth range "
                        "(phone notifications only come over Bluetooth)")
        settings = load_settings()
        self.internet_row = Adw.SwitchRow(
            title="Reach this computer over the internet",
            subtitle="Through your Cloudflare account, encrypted between the phone and this computer. "
                     "The phone gets its key over Bluetooth the next time it's nearby")
        self.internet_row.set_active(bool(settings.get("remote_access")))
        self.internet_row.connect("notify::active", self._save_internet_settings)
        group.add(self.internet_row)
        self.internet_awake_row = Adw.SwitchRow(
            title="Don't sleep while internet access is on",
            subtitle="Only while plugged in. A sleeping computer can't be reached; closing the lid still sleeps")
        self.internet_awake_row.set_active(bool(settings.get("remote_access_awake")))
        self.internet_awake_row.connect("notify::active", self._save_internet_settings)
        group.add(self.internet_awake_row)
        return group

    def _save_internet_settings(self, *_args):
        on = self.internet_row.get_active()
        if on and not (hub.read_json(os.path.expanduser("~/.local/share/phone-notify/remote.json"))
                       or {}).get("relay"):
            self.toast("Set it up first: ./setup.sh remote in the PhoneLink folder")
            self.internet_row.set_active(False)
            return
        settings = load_settings()
        settings["remote_access"] = on
        settings["remote_access_awake"] = self.internet_awake_row.get_active()
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")

    # ---------------------------------------------------------- setup guide
    def _guide_group(self):
        group = Adw.PreferencesGroup(
            title="Setup guide",
            description="How to set up and use each feature")
        for title, icon, steps, actions in setup_guide.SECTIONS:
            row = Adw.ExpanderRow(title=title)
            row.add_prefix(Gtk.Image(icon_name=icon))
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_start=12,
                          margin_end=12, margin_top=8, margin_bottom=12)
            text = Gtk.Label(label="\n".join(f"• {step}" for step in steps), wrap=True, xalign=0,
                             selectable=True)
            text.add_css_class("dim-label")
            box.append(text)
            mine = [(label, action[3:]) for label, action in actions if action.startswith("pc:")]
            if mine:
                buttons = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                                      column_spacing=8, row_spacing=8, homogeneous=False)
                for i, (label, action) in enumerate(mine):
                    buttons.append(theme.button(label, css="suggested-action" if i == 0 else None,
                                                on_click=lambda _b, a=action: self._guide_action(a)))
                box.append(buttons)
            row.add_row(box)
            group.add(row)
        return group

    def _guide_action(self, action):
        """A setup button in the guide (setup_guide.py "pc:" actions)."""
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if action.startswith("page:"):
            self.window.navigate(action[len("page:"):])
        elif action == "pair":
            self.window.show_pairing()
        elif action == "received":
            open_path(hub.RECEIVED_DIR)
        elif action == "lock_settings":
            self.unlock_row.grab_focus()
        elif action == "internet_settings":
            self.internet_row.grab_focus()
        elif action == "diagnostics":
            self._diagnose(None)
        elif action == "error_log":
            self.window.show_error_log(VERSION)
        elif action == "log":
            _open_journal()
        elif action == "adb_clipboard":
            self._run_steps("Clipboard permissions", [
                ["adb", "shell", "pm", "grant", "com.notifybridge", "android.permission.READ_LOGS"],
                ["adb", "shell", "appops", "set", "com.notifybridge", "SYSTEM_ALERT_WINDOW", "allow"],
                ["adb", "shell", "pm", "grant", "com.notifybridge",
                 "android.permission.WRITE_SECURE_SETTINGS"]],
                hint="Plug the phone in with USB debugging on, then try again")
        elif action == "wifi_direct":
            self._run_steps("Wi-Fi Direct helper",
                            [["pkexec", "bash", os.path.join(here, "install-wifi-direct.sh")]])
        elif action == "dualboot":
            self.window.set_up_dualboot()
        elif action == "login_install":
            self._run_steps("Login unlock", [["pkexec", "bash", os.path.join(here, "login", "install.sh")]],
                            then=self._refresh_login_row)
        elif action == "login_enroll":
            if not os.path.exists("/usr/local/sbin/phonelink-login"):
                self.toast("Do step 1 (Install) first")
                return
            self._run_steps("Registering the phone",
                            [["pkexec", "/usr/local/sbin/phonelink-login", "enroll"]],
                            done="Now on the phone: Unlock laptop › Set up (within 2 minutes)")
        elif action == "login_pam":
            self._run_steps("Login screen unlock",
                            [["pkexec", "bash", os.path.join(here, "login", "install.sh"), "--pam"]],
                            then=self._refresh_login_row)

    def _run_steps(self, what, commands, hint=None, done=None, then=None):
        """Run commands off the main thread (pkexec asks for the password in a dialog)."""
        def work():
            for command in commands:
                try:
                    result = subprocess.run(command, capture_output=True, text=True, timeout=300,
                                            check=False)
                except (OSError, subprocess.SubprocessError) as error:
                    return f"{what}: {error}"
                if result.returncode:
                    if command[0] == "pkexec" and result.returncode in (126, 127):
                        return f"{what}: cancelled"
                    reason = (result.stderr or result.stdout).strip().splitlines()
                    return f"{what} failed: {reason[-1] if reason else result.returncode}" + (
                        f". {hint}" if hint else "")
            return done or f"{what}: done"

        def finish(message):
            self.toast(message)
            if then:
                then()
            return False

        threading.Thread(target=lambda: GLib.idle_add(finish, work()), daemon=True).start()

    def _refresh_login_row(self):
        on = login_unlock_installed()
        self.login_row.set_subtitle("On: approve on the phone, then click your name" if on else
                                    "Not set up: use Setup guide › Unlock at the login screen below")
        theme.set_pill(self.login_pill, "On" if on else "Not set up", "good" if on else "warn")

    # ------------------------------------------------------------- general
    def _set_scheme(self, combo):
        choice = combo.get_active_id() or theme.DEFAULT_SCHEME
        Adw.StyleManager.get_default().set_color_scheme(theme.color_scheme(choice))
        set_preference(self.database, "color_scheme", choice)

    def _unit_enabled(self):
        code, out, _err = _systemctl("is-enabled", SERVICE)
        return code == 0 and out.strip() in ("enabled", "static", "enabled-runtime")

    def _set_startup(self, switch, _pspec):
        args = ("enable", SERVICE) if switch.get_active() else ("disable", SERVICE)
        code, _out, err = _systemctl(*args)
        if code != 0:
            self.toast(err or "Could not change the login setting")

    # ------------------------------------------------------------- trusted
    def _fill_trusted(self):
        for row in self.trust_rows:
            self.trust_group.remove(row)
        self.trust_rows.clear()
        trusted = hub.trusted()
        if not trusted:
            row = Adw.ActionRow(title="No trusted phone yet",
                                subtitle="Pair once with the QR code; the first phone is pinned")
            self.trust_group.add(row)
            self.trust_rows.append(row)
            return
        for address, info in sorted(trusted.items()):
            info = info if isinstance(info, dict) else {}
            name = info.get("name") or address
            if session_layer.trust_mode(info) == "session":
                verified = info.get("verified")
                state = "Session key" + (f", verified {hub.when(verified)}" if verified else "")
            else:
                state = "Address trust only"
            row = Adw.ActionRow(title=name,
                                subtitle=f"{address} · {state} · added {info.get('added', 'unknown')}")
            row.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
            mode = session_layer.trust_mode(info)
            row.add_suffix(theme.pill(
                "Key" if mode == "session" else "Address",
                "good" if mode == "session" else "warn"))
            row.add_suffix(theme.button(
                "Remove", css="destructive-action",
                on_click=lambda _b, a=address: self._forget(a)))
            self.trust_group.add(row)
            self.trust_rows.append(row)

    def _fill_history(self):
        for row in self.history_rows:
            self.history_group.remove(row)
        self.history_rows.clear()
        events = hub.session_history(limit=12)
        if not events:
            row = Adw.ActionRow(
                title="No session recorded yet",
                subtitle="Connect a phone to start the reconnect ledger")
            self.history_group.add(row)
            self.history_rows.append(row)
            return
        labels = {"connected": "Connected", "disconnected": "Disconnected",
                  "auth_ok": "Session key verified", "auth_failed": "Authentication failed",
                  "rejected": "Rejected", "reconnect_requested": "Reconnect requested"}
        for event in events:
            name = event.get("name") or event.get("address") or "Phone"
            detail = labels.get(event.get("event"), event.get("event") or "Event")
            extra = " · " + str(event["detail"]) if event.get("detail") else ""
            row = Adw.ActionRow(
                title=f"{detail} — {name}",
                subtitle=f"{hub.when(event.get('at'))} · {event.get('address') or 'no address'}{extra}")
            row.add_prefix(Gtk.Image(
                icon_name="emblem-ok-symbolic" if event.get("event") in ("connected", "auth_ok")
                else "dialog-warning-symbolic"))
            self.history_group.add(row)
            self.history_rows.append(row)

    def _forget(self, address):
        def remove():
            hub.remove_trusted(address)
            self._fill_trusted()
            self._fill_history()
            self.toast("Device removed from trusted phones")

        confirm(self.window, "Forget this phone?",
               "It must pair again before it can send notifications here.", remove)

    # --------------------------------------------------------- diagnostics
    def _diagnose(self, _button):
        while (child := self.diag_box.get_first_child()) is not None:
            self.diag_box.remove(child)
        checks = diagnostics()
        for title, ok, detail in checks:
            self.diag_box.append(list_row(
                title, detail, "emblem-ok-symbolic" if ok else "dialog-warning-symbolic",
                "good" if ok else "warn",
                theme.pill("OK" if ok else "Check", "good" if ok else "warn")))
        ready = sum(1 for _t, ok, _d in checks if ok)
        self.toast(f"{ready} of {len(checks)} checks passed")

    # ---------------------------------------------------------------- data
    def _clear_notifications(self):
        def clear():
            try:
                open(hub.LOG_PATH, "w").close()
            except OSError as error:
                self.toast(f"Could not clear: {error.strerror}")
                return
            self.toast("Notification history cleared")

        confirm(self.window, "Clear notification history?", "The log file is emptied.", clear)

    def _clear_workspace(self):
        def clear():
            for table in ("notes", "note_versions", "clipboard_history", "handoffs",
                          "calendar_events", "activity"):
                self.database.execute(f"DELETE FROM {table}")
            self.database.commit()
            self.toast("Workspace data cleared")

        confirm(self.window, "Clear workspace data?",
               "Clipboard history, handoffs and calendar events are deleted (and any old notes).", clear)


def diagnostics():
    """Real checks, safe to run from the UI."""
    results = []
    results.append(("Receiver socket", os.path.exists(hub.socket_path()),
                    hub.socket_path()))
    code, out, _err = _systemctl("is-active", SERVICE)
    results.append(("Receiver service", code == 0 and out.strip() == "active",
                    out.strip() or "not running"))
    path = tool_path("bluetoothctl")
    if path:
        code, out, err = run_quiet(path, "show", timeout=6)
        controller = next((line.strip() for line in out.splitlines()
                           if "Controller" in line), "") if code == 0 else ""
        results.append(("Bluetooth controller", bool(controller),
                        controller or err or "no controller"))
    else:
        results.append(("Bluetooth controller", False, "bluetoothctl is not installed"))
    code, out, _err = _systemctl("is-active", "notifybridge-p2p.service")
    results.append(("Wi-Fi Direct helper", code == 0 and out.strip() == "active",
                    out.strip() or "not installed (optional, needs sudo once)"))
    code, out, _err = run_quiet("gst-inspect-1.0", "avdec_h264", timeout=8)
    results.append(("H.264 decoder", code == 0 and "avdec_h264" in out,
                    "available" if code == 0 else "gst-libav is missing"))
    try:
        import qrcode  # noqa: F401

        results.append(("QR pairing support", True, "python3-qrcode is installed"))
    except ImportError:
        results.append(("QR pairing support", False, "install python3-qrcode"))
    results.append(("Desktop clipboard", hub.clip_tool() is not None,
                    hub.clip_tool() or "install wl-clipboard or xclip"))
    if path := tool_path("playerctl"):
        results.append(("Media control", True, path))
    else:
        results.append(("Media control", False, "install playerctl for media buttons"))
    return results


def _python_version():
    import sys

    return sys.version_info[:3]


def _gtk_version():
    return f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}"


def _adw_version():
    return f"{Adw.MAJOR_VERSION}.{Adw.MINOR_VERSION}"


def _open_journal():
    try:
        import subprocess

        subprocess.Popen(["gnome-terminal", "--", "journalctl", "--user", "-u", SERVICE, "-f"])
    except OSError:
        pass
