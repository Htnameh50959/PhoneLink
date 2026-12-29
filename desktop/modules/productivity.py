"""Calendar, Task Handoff and Super Clipboard."""

import datetime
import re
import urllib.parse

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402
from url_utils import first_link  # noqa: E402
from workspaces import (  # noqa: E402
    Page, connect_db, confirm, iso_now, list_row, preference, remember, run_quiet,
    set_preference,
)

SENSITIVE = re.compile(r"\b\d{5,8}\b")


def looks_sensitive(text):
    return bool(SENSITIVE.search(str(text)))


def mask(text):
    return SENSITIVE.sub("•" * 6, str(text))


class CalendarPage(Page):
    """The phone's calendar and a local one, together: view, search, create,
    edit and delete events on either, with reminders."""

    module_id = "calendar"
    REMINDERS = (("None", -1), ("At start", 0), ("5 minutes before", 5),
                 ("15 minutes before", 15), ("30 minutes before", 30), ("1 hour before", 60),
                 ("1 day before", 1440))

    def __init__(self, window):
        super().__init__(
            window,
            "Calendar",
            "Your phone's calendar and this computer's, in one place.",
        )
        self.database = connect_db()
        self.editing = None          # ("pc", id) or ("phone", id)
        self.phone_events = []
        self.phone_error = ""
        self.query = ""

        form = theme.card(spacing=10)
        head = Gtk.Box(spacing=8)
        self.form_title = theme.label("New event", "pl-section-title")
        self.form_title.set_hexpand(True)
        head.append(self.form_title)
        self.target = Gtk.DropDown.new_from_strings(["On the phone", "On this computer"])
        head.append(theme.label("Save", "pl-dim"))
        head.append(self.target)
        form.append(head)
        row = Gtk.Box(spacing=8)
        self.title_entry = Gtk.Entry(placeholder_text="Title", hexpand=True)
        self.start_entry = Gtk.Entry(placeholder_text="Start  YYYY-MM-DD HH:MM", width_chars=19)
        self.end_entry = Gtk.Entry(placeholder_text="End (optional)", width_chars=16)
        row.append(self.title_entry)
        row.append(self.start_entry)
        row.append(self.end_entry)
        form.append(row)
        row2 = Gtk.Box(spacing=8)
        self.location_entry = Gtk.Entry(placeholder_text="Location", hexpand=True)
        self.reminder = Gtk.DropDown.new_from_strings([label for label, _m in self.REMINDERS])
        self.reminder.set_selected(3)
        self.save_button = theme.button("Add event", css="suggested-action",
                                        on_click=lambda _b: self._save())
        self.cancel_button = theme.button("Cancel", css="flat", on_click=lambda _b: self._clear_form())
        self.cancel_button.set_visible(False)
        row2.append(self.location_entry)
        row2.append(self.reminder)
        row2.append(self.cancel_button)
        row2.append(self.save_button)
        form.append(row2)
        self.body.append(form)

        events = theme.panel(vexpand=True)
        bar = Gtk.Box(spacing=6)
        self.search = Gtk.SearchEntry(placeholder_text="Search events", width_chars=18)
        self.search.connect("search-changed", self._searched)
        bar.append(self.search)
        bar.append(theme.button(icon_name="view-refresh-symbolic", css="flat", tooltip="Refresh",
                                on_click=lambda _b: self.on_show()))
        events.append(theme.panel_header("Upcoming and recent", bar))
        self.phone_state = theme.label("", "pl-dim", wrap=True)
        self.phone_state.set_margin_start(16)
        self.phone_state.set_margin_end(16)
        events.append(self.phone_state)
        self.event_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                  margin_start=6, margin_end=6, margin_bottom=8)
        events.append(theme.scroll(self.event_list))
        self.body.append(events)
        self._refresh()

    # ---------------------------------------------------------------- phone
    def _client(self):
        import phone_client
        phone = self.phone()
        return phone_client.PhoneClient(phone) if phone else None

    def on_show(self):
        client = self._client()
        if client is None:
            self.phone_events, self.phone_error = [], "Connect a phone to see its calendar."
            self._refresh()
            return
        now = datetime.datetime.now()
        start = (now - datetime.timedelta(days=14)).timestamp() * 1000
        end = (now + datetime.timedelta(days=120)).timestamp() * 1000
        from modules.phone_files import run_async
        run_async(lambda: client.events(start, end), self._phone_loaded)

    def _phone_loaded(self, events, error):
        self.phone_events = events or []
        self.phone_error = str(error) if error else ""
        self.permission = getattr(error, "permission", None)
        self._refresh()

    # ----------------------------------------------------------------- form
    @staticmethod
    def _parse(text):
        return datetime.datetime.strptime(text, "%Y-%m-%d %H:%M")

    def _save(self):
        title = self.title_entry.get_text().strip()
        starts = self.start_entry.get_text().strip()
        ends = self.end_entry.get_text().strip()
        location = self.location_entry.get_text().strip()
        minutes = self.REMINDERS[self.reminder.get_selected()][1]
        if not title or not starts:
            self.toast("A title and start time are required")
            return
        try:
            start_dt = self._parse(starts)
            end_dt = self._parse(ends) if ends else start_dt + datetime.timedelta(hours=1)
        except ValueError:
            self.toast("Use YYYY-MM-DD HH:MM for times")
            return
        if end_dt < start_dt:
            self.toast("The end is before the start")
            return
        on_phone = self.editing[0] == "phone" if self.editing else self.target.get_selected() == 0
        if on_phone:
            client = self._client()
            if client is None:
                self.toast("Connect a phone first")
                return
            event = {"title": title, "start": int(start_dt.timestamp() * 1000),
                     "end": int(end_dt.timestamp() * 1000), "location": location,
                     "reminder_minutes": minutes}
            editing = self.editing

            def work():
                if editing:
                    return client.event_update(editing[1], event)
                return client.event_create(event)

            from modules.phone_files import run_async
            run_async(work, lambda _r, e: (self.toast(str(e) if e else "Saved on the phone"),
                                           None if e else (self._clear_form(), self.on_show())))
            return
        if self.editing is None:
            self.database.execute(
                "INSERT INTO calendar_events(title, starts_at, ends_at, location, notes, created_at,"
                " reminder, reminded) VALUES (?, ?, ?, ?, '', ?, ?, 0)",
                (title, starts, ends or None, location, iso_now(), minutes))
            remember(self.database, "calendar", "Event created", title)
            message = "Event created"
        else:
            self.database.execute(
                "UPDATE calendar_events SET title=?, starts_at=?, ends_at=?, location=?, reminder=?,"
                " reminded=0 WHERE id=?", (title, starts, ends or None, location, minutes,
                                           self.editing[1]))
            message = "Event updated"
        self.database.commit()
        self._clear_form()
        self._refresh()
        self.toast(message)

    def _clear_form(self):
        self.editing = None
        self.form_title.set_label("New event")
        self.save_button.set_label("Add event")
        self.cancel_button.set_visible(False)
        self.target.set_sensitive(True)
        for entry in (self.title_entry, self.start_entry, self.end_entry, self.location_entry):
            entry.set_text("")

    def _edit(self, item):
        self.editing = (item["source"], item["id"])
        self.form_title.set_label("Edit event" + (" on the phone" if item["source"] == "phone"
                                                  else " on this computer"))
        self.title_entry.set_text(item["title"])
        self.start_entry.set_text(item["start"].strftime("%Y-%m-%d %H:%M"))
        self.end_entry.set_text(item["end"].strftime("%Y-%m-%d %H:%M") if item.get("end") else "")
        self.location_entry.set_text(item.get("location") or "")
        self.save_button.set_label("Save changes")
        self.cancel_button.set_visible(True)
        self.target.set_sensitive(False)

    def _delete(self, item):
        def remove():
            if item["source"] == "phone":
                client = self._client()
                from modules.phone_files import run_async
                run_async(lambda: client.event_delete(item["id"]),
                          lambda _r, e: (self.toast(str(e) if e else "Deleted on the phone"),
                                         self.on_show()))
                return
            self.database.execute("DELETE FROM calendar_events WHERE id=?", (item["id"],))
            self.database.commit()
            self._refresh()
            self.toast("Event deleted")

        where = "the phone's calendar" if item["source"] == "phone" else "this computer's calendar"
        confirm(self.window, "Delete this event?", f"It is removed from {where}.", remove)

    # ----------------------------------------------------------------- list
    def _searched(self, entry):
        self.query = entry.get_text().strip().casefold()
        self._refresh()

    def _items(self):
        items = []
        for row in self.database.execute(
                "SELECT id, title, starts_at, ends_at, location, reminder FROM calendar_events"):
            try:
                start = self._parse(row["starts_at"])
                end = self._parse(row["ends_at"]) if row["ends_at"] else None
            except (TypeError, ValueError):
                continue
            items.append({"source": "pc", "id": row["id"], "title": row["title"], "start": start,
                          "end": end, "location": row["location"], "reminder": row["reminder"],
                          "calendar": "This computer"})
        for event in self.phone_events:
            start = datetime.datetime.fromtimestamp(event["start"] / 1000)
            end = datetime.datetime.fromtimestamp(event["end"] / 1000) if event.get("end") else None
            items.append({"source": "phone", "id": event["id"], "title": event.get("title") or "(no title)",
                          "start": start, "end": end, "location": event.get("location") or "",
                          "calendar": event.get("calendar") or "Phone",
                          "all_day": event.get("all_day"), "recurring": event.get("recurring")})
        if self.query:
            items = [i for i in items if self.query in f"{i['title']} {i['location']} "
                                                       f"{i['calendar']}".casefold()]
        items.sort(key=lambda i: i["start"])
        return items

    def _refresh(self):
        while (child := self.event_list.get_first_child()) is not None:
            self.event_list.remove(child)
        state = self.phone_error or (f"{len(self.phone_events)} event(s) from the phone"
                                     if self.phone_events else "")
        self.phone_state.set_label(state)
        items = self._items()
        if not items:
            self.event_list.append(theme.empty_state(
                "x-office-calendar-symbolic", "No events",
                "Add one above, on the phone or on this computer."))
            if getattr(self, "permission", None):
                self.event_list.append(theme.button(
                    "Ask the phone for calendar access", "phone-symbolic", css="suggested-action",
                    on_click=lambda _b: self.command({"cmd": "request_permission", "name": "calendar",
                                                      "phone": self.phone()},
                                                     "Tap the notification on the phone")))
            return
        day = None
        for item in items:
            if item["start"].date() != day:
                day = item["start"].date()
                label = theme.label(item["start"].strftime("%A, %d %B %Y").upper(), "pl-overline")
                label.set_margin_start(10)
                label.set_margin_top(10)
                self.event_list.append(label)
            buttons = Gtk.Box(spacing=2)
            if not item.get("recurring"):
                buttons.append(theme.button(icon_name="document-edit-symbolic", css="flat",
                                            tooltip="Edit", on_click=lambda _b, i=item: self._edit(i)))
            buttons.append(theme.button(icon_name="user-trash-symbolic", css="flat", tooltip="Delete",
                                        on_click=lambda _b, i=item: self._delete(i)))
            buttons.prepend(theme.pill("Phone" if item["source"] == "phone" else "PC",
                                       "accent" if item["source"] == "phone" else "off"))
            when = "All day" if item.get("all_day") else item["start"].strftime("%H:%M")
            if item.get("end") and not item.get("all_day"):
                when += f" – {item['end'].strftime('%H:%M')}"
            detail = f"{when} · {item['calendar']}"
            if item.get("location"):
                detail += f" · {item['location']}"
            if item.get("recurring"):
                detail += " · repeats (edit on the phone)"
            self.event_list.append(list_row(item["title"], detail, "x-office-calendar-symbolic",
                                            "accent" if item["source"] == "phone" else "good", buttons))


class HandoffPage(Page):
    """Task Handoff: continue a link, text, picture or file on the phone."""

    module_id = "handoff"
    HINTS = {"url": "https://example.com", "text": "Text for the phone's clipboard"}

    def __init__(self, window):
        super().__init__(
            window,
            "Task Handoff",
            "Continue a link, text, a picture or a file on the phone.",
        )
        self.database = connect_db()

        form = theme.card(spacing=10)
        form.append(theme.label("Continue on the phone", "pl-section-title"))
        row = Gtk.Box(spacing=8)
        self.kind_combo = Gtk.ComboBoxText()
        self.kind_combo.append("url", "Link")
        self.kind_combo.append("text", "Text")
        self.kind_combo.set_active_id("url")
        self.kind_combo.connect("changed", lambda c: self.content_entry.set_placeholder_text(
            self.HINTS[c.get_active_id()]))
        row.append(self.kind_combo)
        self.content_entry = Gtk.Entry(placeholder_text=self.HINTS["url"], hexpand=True)
        self.content_entry.connect("activate", lambda _e: self._send())
        row.append(self.content_entry)
        row.append(theme.button("Paste", icon_name="edit-paste-symbolic", css="flat",
                                on_click=lambda _b: self._paste()))
        row.append(theme.button("Send", icon_name="mail-send-symbolic",
                                css="suggested-action", on_click=lambda _b: self._send()))
        form.append(row)
        more = Gtk.Box(spacing=8)
        more.append(theme.button("What I copied", icon_name="edit-copy-symbolic",
                                 tooltip="A link, text, a picture or files, whatever is on the clipboard",
                                 on_click=lambda _b: self._continue()))
        more.append(theme.button("File…", icon_name="document-send-symbolic",
                                 on_click=lambda _b: self._pick_file()))
        form.append(more)
        form.append(theme.label(
            "Links open in the phone's browser and text goes on its clipboard. A file is sent, and opens "
            "by itself only if you turned that on in the phone app.", "pl-dim", wrap=True))
        self.body.append(form)

        self.arrival = theme.panel()
        self.arrival.append(theme.panel_header("From the phone"))
        self.arrival_form = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.arrival.append(self.arrival_form)
        self.arrival_rows = []
        self.body.append(self.arrival)

        history = theme.panel(vexpand=True)
        history.append(theme.panel_header(
            "Recent handoffs",
            theme.button(icon_name="user-trash-symbolic", css="flat", tooltip="Clear history",
                         on_click=lambda _b: self._clear())))
        self.history_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                                    margin_start=6, margin_end=6, margin_bottom=8)
        history.append(theme.scroll(self.history_list))
        self.body.append(history)
        self._refresh()

    def on_show(self):
        self._refresh()

    # ------------------------------------------------------ open on arrival
    def _fill_arrival(self):
        from notification_policy import load_settings
        for row in self.arrival_rows:
            self.arrival_form.remove(row)
        self.arrival_rows = []
        allowed = load_settings().get("open_on_arrival") or []
        phones = (hub.control({"cmd": "status"}) or {}).get("phones") or []
        for phone in phones:
            key = hub.device_key(phone)
            row = Adw.SwitchRow(
                title=f"Open what {hub.display_name(phone.get('address'), phone.get('name') or 'this phone')} continues here",
                subtitle="A picture or PDF sent with Continue on computer opens when it arrives. Other files never do")
            row.set_active(key in allowed)
            row.connect("notify::active", self._save_arrival, key)
            self.arrival_form.add(row)
            self.arrival_rows.append(row)
        self.arrival.set_visible(bool(phones))

    def _save_arrival(self, row, _pspec, key):
        from notification_policy import load_settings, save_settings
        settings = load_settings()
        allowed = [k for k in settings.get("open_on_arrival") or [] if k != key]
        settings["open_on_arrival"] = allowed + ([key] if row.get_active() else [])
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")

    # ------------------------------------------------------------- sending
    def _paste(self):
        text, error = hub.clip_read()
        if text:
            self.content_entry.set_text(text.strip()[:2000])
        elif error:
            self.toast(error)

    def _continue(self):
        from modules.phone_files import run_async
        phone = self.phone()
        run_async(lambda: hub.control({"cmd": "continue", "phone": phone}), self._continued)

    def _continued(self, response, error):
        if error or not response.get("ok"):
            self.toast(str(error or response.get("error") or "The phone did not answer"))
            return
        self.toast(f"Continued on the phone: {response.get('sent')}")
        self._refresh()

    def _pick_file(self):
        def chosen(dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except Exception:  # noqa: BLE001 - closed without choosing
                return
            if path:
                self.command({"cmd": "send_files", "paths": [path], "phone": self.phone(), "open": True},
                             "Sending to the phone")
        Gtk.FileDialog(title="Continue a file on the phone").open(self.window, None, chosen)

    def _send(self):
        content = self.content_entry.get_text().strip()
        kind = self.kind_combo.get_active_id()
        if not content:
            self.toast("Enter something to hand off")
            return
        if kind == "url":
            candidate = content if "://" in content else "https://" + content
            parsed = urllib.parse.urlparse(candidate)
            if parsed.scheme not in ("http", "https"):
                self.toast("Only HTTP and HTTPS links can be handed off")
                return
            response = hub.control({"cmd": "open_url", "url": candidate,
                                    "phone": self.phone()})
        else:
            response = hub.control({"cmd": "clipboard", "text": content,
                                    "phone": self.phone()})
        if not response.get("ok"):
            self.toast(response.get("error") or "The phone did not accept the handoff")
            return
        hub.record_handoff(kind, content)
        remember(self.database, "handoff", f"Handed off a {'link' if kind == 'url' else 'text'}")
        self.content_entry.set_text("")
        self._refresh()
        self.toast("Handed off to the phone")

    def _refresh(self):
        self._fill_arrival()
        while (child := self.history_list.get_first_child()) is not None:
            self.history_list.remove(child)
        rows = hub.handoff_rows(self.database)
        if not rows:
            self.history_list.append(theme.empty_state(
                "mail-send-symbolic", "Nothing handed off yet",
                "Links and text you send appear here."))
            return
        for row in rows:
            buttons = Gtk.Box(spacing=2)
            buttons.append(theme.button(icon_name="mail-send-symbolic", css="flat",
                                        tooltip="Send again",
                                        on_click=lambda _b, r=row: self._again(r)))
            buttons.append(theme.button(icon_name="user-trash-symbolic", css="flat",
                                        tooltip="Remove",
                                        on_click=lambda _b, i=row["id"]: self._remove(i)))
            icon = "insert-link-symbolic" if row["kind"] == "url" else "edit-paste-symbolic"
            self.history_list.append(list_row(
                row["content"][:90], f"{'link' if row['kind'] == 'url' else row['kind']} · {hub.when(row['created_at'])}",
                icon, "accent", buttons))

    def _again(self, row):
        if row["kind"] == "url":
            self.command({"cmd": "open_url", "url": row["content"],
                          "phone": self.phone()}, "Opened again on the phone")
        else:
            self.command({"cmd": "clipboard", "text": row["content"],
                          "phone": self.phone()}, "Copied to the phone again")

    def _remove(self, row_id):
        self.database.execute("DELETE FROM handoffs WHERE id=?", (row_id,))
        self.database.commit()
        self._refresh()

    def _clear(self):
        def clear():
            self.database.execute("DELETE FROM handoffs")
            self.database.commit()
            self._refresh()
            self.toast("Handoff history cleared")

        confirm(self.window, "Clear handoff history?", "The records are deleted from this computer.", clear)


def _extension_enabled():
    code, out, _err = run_quiet("gnome-extensions", "info", "phone-link@hemanth", timeout=4)
    return code == 0 and ("ACTIVE" in out or "Enabled: Yes" in out)


class ClipboardPage(Page):
    """Super Clipboard: a real history of what was copied, shareable with the phone."""

    module_id = "clipboard"
    EXPIRY = ((1, "After 1 minute"), (10, "After 10 minutes"), (60, "After 1 hour"), (1440, "After 1 day"),
              (0, "Never"))

    def __init__(self, window):
        super().__init__(
            window,
            "Super Clipboard",
            "Copy on one device, paste on the other. The history is encrypted on this computer.",
        )
        self.database = connect_db()
        self.privacy = preference(self.database, "clipboard_privacy", "1") == "1"

        toolbar = Gtk.Box(spacing=8, css_classes=["pl-toolbar"])
        self.entry = Gtk.Entry(placeholder_text="Add text to the history", hexpand=True)
        self.entry.connect("activate", lambda _e: self._add_entry())
        toolbar.append(self.entry)
        toolbar.append(theme.button("Add", css="suggested-action",
                                    on_click=lambda _b: self._add_entry()))
        toolbar.append(theme.button("From desktop clipboard", "edit-paste-symbolic",
                                    css="flat", on_click=lambda _b: self._from_clipboard()))
        toolbar.append(Gtk.Box(hexpand=True))
        privacy = Gtk.Switch(active=self.privacy, valign=Gtk.Align.CENTER,
                             tooltip_text="Mask codes and long numbers in the list")
        privacy.connect("notify::active", self._toggle_privacy)
        toolbar.append(Gtk.Label(label="Hide sensitive", css_classes=["pl-dim"]))
        toolbar.append(privacy)
        toolbar.append(theme.button(icon_name="user-trash-symbolic", css="flat",
                                    tooltip="Clear all history",
                                    on_click=lambda _b: self._clear()))
        self.body.append(toolbar)

        from notification_policy import load_settings
        settings = load_settings()
        sync = theme.panel()
        sync.append(theme.panel_header("Sync"))
        form = Adw.PreferencesGroup(margin_start=12, margin_end=12, margin_bottom=12)
        self.auto_row = Adw.SwitchRow(
            title="Send the text I copy here to the phone",
            subtitle="By itself, through the PhoneLink top-bar extension (GNOME). On other desktops use "
                     "Send to phone here or in the tray menu")
        self.auto_row.set_active(bool(settings.get("clipboard_auto_sync")))
        self.auto_row.connect("notify::active", self._save_sync)
        form.add(self.auto_row)
        self.filter_row = Adw.SwitchRow(
            title="Never sync anything that looks like a secret",
            subtitle="Card numbers, private keys, API tokens and generated passwords stay on "
                     "this computer and show masked in history")
        self.filter_row.set_active(bool(settings.get("clipboard_filter_sensitive", True)))
        self.filter_row.connect("notify::active", self._save_sync)
        self.from_phone_row = Adw.SwitchRow(
            title="Accept text copied on the phone",
            subtitle="It goes on this computer's clipboard. Sending it is switched on in the phone app")
        self.from_phone_row.set_active(bool(settings.get("clipboard_from_phone", True)))
        self.image_to_row = Adw.SwitchRow(
            title="Send pictures to the phone's clipboard", subtitle="PNG, JPEG and WebP up to 1 MB")
        self.image_to_row.set_active(bool(settings.get("clipboard_image_sync", True)))
        self.image_from_row = Adw.SwitchRow(title="Accept pictures copied on the phone")
        own = settings.get("clipboard_image_from_phone")
        self.image_from_row.set_active(bool(settings.get("clipboard_image_sync", True) if own is None else own))
        self.codes_row = Adw.SwitchRow(
            title="Copy sign-in codes from the phone's notifications",
            subtitle="The code can be pasted here for a minute, then it is cleared unless you copied "
                     "something else")
        self.codes_row.set_active(bool(settings.get("copy_codes", True)))
        self.shared_row = Adw.SwitchRow(
            title="Show this history on the phone", subtitle="Without anything that looks like a secret")
        self.shared_row.set_active(bool(settings.get("clipboard_history_on_phone", True)))
        for row in (self.from_phone_row, self.image_to_row, self.image_from_row, self.codes_row, self.shared_row):
            row.connect("notify::active", self._save_sync)
            form.add(row)
        self.expiry_row = Adw.ComboRow(
            title="Forget codes and private text", subtitle="Pinned entries stay",
            model=Gtk.StringList.new([label for _m, label in self.EXPIRY]))
        minutes = settings.get("clipboard_expire_minutes", 10)
        self.expiry_row.set_selected(next((i for i, (m, _l) in enumerate(self.EXPIRY) if m == minutes), 1))
        self.expiry_row.connect("notify::selected", self._save_sync)
        form.add(self.expiry_row)
        form.add(self.filter_row)
        sync.append(form)
        self.body.append(sync)

        self.locked = theme.label("", "pl-dim", wrap=True)
        self.locked.set_visible(False)
        self.body.append(self.locked)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.body.append(theme.scroll(self.list))
        self._refresh()

    def _save_sync(self, *_args):
        from notification_policy import load_settings, save_settings
        settings = load_settings()
        settings["clipboard_auto_sync"] = self.auto_row.get_active()
        settings["clipboard_filter_sensitive"] = self.filter_row.get_active()
        settings["clipboard_from_phone"] = self.from_phone_row.get_active()
        settings["clipboard_image_sync"] = self.image_to_row.get_active()
        settings["clipboard_image_from_phone"] = self.image_from_row.get_active()
        settings["copy_codes"] = self.codes_row.get_active()
        settings["clipboard_history_on_phone"] = self.shared_row.get_active()
        settings["clipboard_expire_minutes"] = self.EXPIRY[self.expiry_row.get_selected()][0]
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")
            return
        if self.auto_row.get_active() and not _extension_enabled():
            self.toast("Enable the PhoneLink extension (Extensions app) for automatic sync")

    def on_show(self):
        """The receiver adds synced items in the background. The key store may ask for its password."""
        from modules.phone_files import run_async
        import vault
        run_async(lambda: vault.key(prompt=True), lambda _key, _error: self._unlocked())

    def _unlocked(self):
        import vault
        self.locked.set_label(vault.why())
        self.locked.set_visible(bool(vault.why()))
        hub.ensure_clipboard_schema(self.database)     # older entries are encrypted now
        self.database.commit()
        self._refresh()

    def _toggle_privacy(self, switch, _pspec):
        self.privacy = switch.get_active()
        set_preference(self.database, "clipboard_privacy", "1" if self.privacy else "0")
        self._refresh()

    def _from_clipboard(self):
        text, error = hub.clip_read()
        if error:
            self.toast(error)
            return
        if not text.strip():
            self.toast("The desktop clipboard is empty")
            return
        self._store(text)

    def _add_entry(self):
        text = self.entry.get_text().strip()
        if not text:
            self.toast("Type something to add")
            return
        self._store(text)
        self.entry.set_text("")

    def _store(self, text):
        import vault
        try:
            added = hub.record_clipboard(text, "PC")
        except vault.NoKey as error:
            self.toast(str(error))
            return
        self._refresh()
        self.toast("Added to the clipboard history" if added else "It is already the newest entry")

    def _refresh(self):
        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)
        hub.purge_clipboard(self.database)
        self.database.commit()
        rows = hub.clipboard_rows(self.database, 100)
        if not rows:
            self.list.append(theme.empty_state(
                "edit-paste-symbolic", "No clipboard history",
                "Copy something, or add an entry above."))
            return
        for row in rows:
            shown = mask(row["content"]) if self.privacy and looks_sensitive(row["content"]) \
                else row["content"]
            card = theme.card(spacing=8, padding=True)
            text = Gtk.Label(label=shown[:400], xalign=0, wrap=True, selectable=True)
            card.append(text)
            footer = Gtk.Box(spacing=6)
            footer.append(theme.label(f"{row['source']} · {hub.when(row['created_at'])}",
                                      "pl-dim"))
            footer.append(Gtk.Box(hexpand=True))
            link = first_link(row["content"])
            if link:
                footer.append(theme.button("Open", icon_name="web-browser-symbolic", css="flat", tooltip=link[:200],
                                           on_click=lambda _b, u=link: self._open(u)))
                footer.append(theme.button("Open on phone", icon_name="insert-link-symbolic", css="flat",
                                           on_click=lambda _b, u=link: self.command(
                                               {"cmd": "open_url", "url": u, "phone": self.phone()},
                                               "Opened on the phone")))
            footer.append(theme.button("Copy", icon_name="edit-copy-symbolic", css="flat",
                                       on_click=lambda _b, c=row["content"]: self._copy(c)))
            footer.append(theme.button("Send to phone", icon_name="phone-symbolic",
                                       css="flat",
                                       on_click=lambda _b, c=row["content"]: self._send(c)))
            pin = theme.button(icon_name="view-pin-symbolic", css="suggested-action" if row["pinned"] else "flat",
                               tooltip="Unpin" if row["pinned"] else "Pin: stays on top and is never cleared",
                               on_click=lambda _b, r=row: self._pin(r))
            footer.append(pin)
            footer.append(theme.button(icon_name="user-trash-symbolic", css="flat",
                                       tooltip="Delete entry",
                                       on_click=lambda _b, i=row["id"]: self._remove(i)))
            card.append(footer)
            self.list.append(card)

    def _pin(self, row):
        hub.pin_clipboard(self.database, row["id"], not row["pinned"])
        self._refresh()

    def _open(self, link):
        from remote import open_url
        try:
            open_url(link)
        except (OSError, ValueError) as error:
            self.toast(str(error))

    def _copy(self, content):
        ok, error = hub.clip_write(content)
        self.toast("Copied to the desktop clipboard" if ok else error)

    def _send(self, content):
        self.command({"cmd": "clipboard", "text": content, "phone": self.phone()},
                     "Sent to the phone's clipboard")

    def _remove(self, row_id):
        self.database.execute("DELETE FROM clipboard_history WHERE id=?", (row_id,))
        self.database.commit()
        self._refresh()

    def _clear(self):
        def clear():
            self.database.execute("DELETE FROM clipboard_history WHERE pinned=0")
            self.database.commit()
            self._refresh()
            self.toast("Clipboard history cleared")

        confirm(self.window, "Clear clipboard history?",
               "Every entry that isn't pinned is deleted from this computer.", clear)
