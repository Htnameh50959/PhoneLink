"""Notes, Calendar, Task Handoff, Super Clipboard and the local assistant."""

import datetime
import os
import re
import urllib.parse

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402
from workspaces import (  # noqa: E402
    Page, connect_db, confirm, iso_now, list_row, preference, remember, run_quiet,
    set_preference,
)

SENSITIVE = re.compile(r"\b\d{5,8}\b")


def looks_sensitive(text):
    return bool(SENSITIVE.search(str(text)))


def mask(text):
    return SENSITIVE.sub("•" * 6, str(text))


class NotesPage(Page):
    """Split-view notes with local version history."""

    module_id = "notes"

    def __init__(self, window):
        super().__init__(
            window,
            "Notes",
            "Write here or on the phone; notes sync both ways while PhoneLink is connected.",
        )
        self.database = connect_db()
        self.selected_id = None
        self.loading = False
        self.syncing = False
        self.save_source = None
        self.search_text = ""

        sync_bar = Gtk.Box(spacing=8, css_classes=["pl-toolbar"])
        sync_bar.append(Gtk.Image(icon_name="emblem-synchronizing-symbolic"))
        self.sync_label = theme.label("", "pl-dim")
        self.sync_label.set_hexpand(True)
        self.sync_label.set_ellipsize(3)
        sync_bar.append(self.sync_label)
        sync_bar.append(theme.button("Sync now", "view-refresh-symbolic", css="flat",
                                     on_click=lambda _b: self._sync_now()))
        self.body.append(sync_bar)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, vexpand=True,
                          wide_handle=True, position=300)
        paned.set_resize_start_child(False)
        paned.set_shrink_start_child(False)

        left = theme.panel(vexpand=True)
        left.append(theme.panel_header(
            "Library",
            theme.button(icon_name="list-add-symbolic", css="flat", tooltip="New note",
                         on_click=lambda _b: self._new())))
        self.search = Gtk.SearchEntry(placeholder_text="Search notes", margin_start=12,
                                      margin_end=12, margin_bottom=8)
        self.search.connect("search-changed", self._searched)
        left.append(self.search)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                css_classes=["boxed-list"], margin_start=8,
                                margin_end=8, margin_bottom=8)
        self.list.connect("row-selected", self._selected)
        left.append(theme.scroll(self.list))
        paned.set_start_child(left)

        editor = theme.card(spacing=10, padding=True)
        top = Gtk.Box(spacing=8)
        self.title_entry = Gtk.Entry(placeholder_text="Note title", hexpand=True,
                                     css_classes=["title-3"])
        self.favorite_button = Gtk.ToggleButton(icon_name="starred-symbolic",
                                                tooltip_text="Favorite")
        self.favorite_button.connect("toggled", self._toggle_favorite)
        top.append(self.title_entry)
        top.append(self.favorite_button)
        editor.append(top)

        meta = Gtk.Box(spacing=8)
        self.category_entry = Gtk.Entry(placeholder_text="Category", width_chars=18)
        self.updated_label = theme.label("New note", "pl-dim")
        meta.append(self.category_entry)
        meta.append(Gtk.Box(hexpand=True))
        meta.append(self.updated_label)
        editor.append(meta)

        self.body_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD, vexpand=True,
                                      top_margin=6, bottom_margin=6, left_margin=4,
                                      right_margin=4)
        self.body_view.get_buffer().connect("changed", self._edited)
        editor.append(theme.scroll(self.body_view))

        actions = Gtk.Box(spacing=8)
        actions.append(theme.button("Save", css="suggested-action",
                                    on_click=lambda _b: self._save(quiet=False)))
        actions.append(theme.button("Version history", "document-open-recent-symbolic",
                                    css="flat", on_click=lambda _b: self._history()))
        actions.append(theme.button("Continue on phone", "phone-symbolic", css="flat",
                                    tooltip="Sync, then open this note on the phone",
                                    on_click=lambda _b: self._open_on_phone()))
        actions.append(Gtk.Box(hexpand=True))
        actions.append(theme.button("Delete", icon_name="user-trash-symbolic",
                                    css="destructive-action",
                                    on_click=lambda _b: self._delete()))
        editor.append(actions)
        paned.set_end_child(editor)

        self.body.append(paned)
        self._refresh()
        self._show_sync()
        GLib.timeout_add_seconds(5, self._sync_tick)

    # ------------------------------------------------------------------ sync
    def _sync_tick(self):
        if self.get_mapped():
            self._show_sync()
            # Notes the receiver pulled from the phone appear without a manual refresh.
            stamp = (__import__("sync_engine").read_status().get("notes") or {}).get("at")
            if stamp and stamp != getattr(self, "_last_sync_seen", None):
                self._last_sync_seen = stamp
                if not self.loading and self.save_source is None:
                    self._refresh()
        return True

    def _show_sync(self):
        import sync_engine
        status = sync_engine.read_status().get("notes") or {}
        pending = self.database.execute("SELECT COUNT(*) FROM notes WHERE dirty = 1").fetchone()[0]
        if not status:
            text = "Not synced yet. Notes sync with the phone app's Notes while PhoneLink is connected."
        elif status.get("ok"):
            text = (f"Synced with {status.get('phone')} {hub.when(status.get('at'))}"
                    + (f" · {status['conflicts']} conflict copy" if status.get("conflicts") else ""))
        else:
            text = f"Last sync failed: {status.get('error')}"
        if pending:
            text += f" · {pending} change{'s' if pending != 1 else ''} waiting"
        self.sync_label.set_label(text)

    def _sync_now(self):
        self._save(quiet=True) if self.selected_id is not None else None
        self.command({"cmd": "sync_now", "what": "notes"}, "Syncing notes with the phone…")

    def _open_on_phone(self):
        if self.selected_id is None:
            self.toast("Select a note first")
            return
        self._save(quiet=True)
        row = self.database.execute("SELECT uuid, dirty FROM notes WHERE id=?",
                                    (self.selected_id,)).fetchone()
        hub.control({"cmd": "sync_now", "what": "notes"})

        def open_later():
            # Give the sync a moment so the phone has the latest text.
            self.command({"cmd": "open_note", "id": row["uuid"], "phone": self.phone()},
                         "Opening the note on the phone")
            return False

        GLib.timeout_add(2500 if row["dirty"] else 200, open_later)

    # ------------------------------------------------------------------ list
    def _searched(self, entry):
        self.search_text = entry.get_text().strip().casefold()
        self._refresh()

    def _refresh(self):
        self.list.remove_all()
        rows = self.database.execute(
            "SELECT id, title, category, favorite, updated_at FROM notes "
            "ORDER BY favorite DESC, updated_at DESC"
        ).fetchall()
        if self.search_text:
            rows = [row for row in rows
                    if self.search_text in f"{row['title']} {row['category']}".casefold()]
        if not rows:
            placeholder = Adw.ActionRow(title="No notes yet",
                                        subtitle="Create one with the + button")
            placeholder.set_activatable(False)
            self.list.append(placeholder)
            return
        for row in rows:
            prefix = Gtk.Image(icon_name="starred-symbolic" if row["favorite"]
                               else "accessories-text-editor-symbolic")
            prefix.add_css_class("accent")
            item = Adw.ActionRow(title=row["title"] or "Untitled",
                                 subtitle=f"{row['category']} · {hub.when(row['updated_at'])}")
            item.add_prefix(prefix)
            item.note_id = row["id"]
            self.list.append(item)
            if row["id"] == self.selected_id:
                self.syncing = True
                self.list.select_row(item)
                self.syncing = False

    def _selected(self, _list, row):
        if self.syncing:
            return
        note_id = getattr(row, "note_id", None)
        if note_id is None:
            return
        note = self.database.execute(
            "SELECT id, title, body, category, favorite, updated_at FROM notes WHERE id=?",
            (note_id,),
        ).fetchone()
        if note is None:
            return
        self.selected_id = note["id"]
        self.loading = True
        self.title_entry.set_text(note["title"])
        self.category_entry.set_text(note["category"])
        self.body_view.get_buffer().set_text(note["body"])
        self.loading = False
        self.favorite_button.set_active(bool(note["favorite"]))
        self.updated_label.set_label(f"Saved {hub.when(note['updated_at'])}")
        self._schedule_marker()

    def _schedule_marker(self):
        if self.save_source is not None:
            GLib.source_remove(self.save_source)
            self.save_source = None

    def _edited(self, _buffer):
        if self.loading or self.selected_id is None:
            return
        if self.save_source is not None:
            GLib.source_remove(self.save_source)
        self.updated_label.set_label("Unsaved changes")
        self.save_source = GLib.timeout_add(1200, self._autosave)

    def _autosave(self):
        self.save_source = None
        self._save(quiet=True)
        return GLib.SOURCE_REMOVE

    # ---------------------------------------------------------------- actions
    def _new(self):
        cursor = self.database.execute(
            "INSERT INTO notes(title, body, category, updated_at) VALUES (?, '', 'General', ?)",
            ("Untitled", iso_now()),
        )
        self.database.commit()
        self.selected_id = cursor.lastrowid
        self.loading = True
        self.title_entry.set_text("Untitled")
        self.category_entry.set_text("General")
        self.body_view.get_buffer().set_text("")
        self.loading = False
        self._refresh()
        self.title_entry.grab_focus()
        self.title_entry.select_region(0, -1)
        self.toast("Note created")

    def _save(self, quiet=False):
        buffer = self.body_view.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        title = self.title_entry.get_text().strip() or "Untitled"
        category = self.category_entry.get_text().strip() or "General"
        if self.selected_id is None:
            cursor = self.database.execute(
                "INSERT INTO notes(title, body, category, updated_at) VALUES (?, ?, ?, ?)",
                (title, text, category, iso_now()),
            )
            self.selected_id = cursor.lastrowid
            self.database.commit()
        else:
            previous = self.database.execute(
                "SELECT title, body FROM notes WHERE id=?", (self.selected_id,)
            ).fetchone()
            if previous is not None and (previous["title"] != title or previous["body"] != text):
                self.database.execute(
                    "INSERT INTO note_versions(note_id, title, body, saved_at) VALUES (?, ?, ?, ?)",
                    (self.selected_id, previous["title"], previous["body"], iso_now()),
                )
            self.database.execute(
                "UPDATE notes SET title=?, body=?, category=?, updated_at=? WHERE id=?",
                (title, text, category, iso_now(), self.selected_id),
            )
            self.database.commit()
        self.updated_label.set_label("Saved just now")
        self._refresh()
        if not quiet:
            self.toast("Note saved")

    def _toggle_favorite(self, button):
        if self.selected_id is None or self.loading:
            return
        self.database.execute("UPDATE notes SET favorite=? WHERE id=?",
                              (1 if button.get_active() else 0, self.selected_id))
        self.database.commit()
        self._refresh()

    def _delete(self):
        if self.selected_id is None:
            self.toast("Select a note first")
            return

        def remove():
            self.database.execute("DELETE FROM notes WHERE id=?", (self.selected_id,))
            self.database.execute("DELETE FROM note_versions WHERE note_id=?",
                                  (self.selected_id,))
            self.database.commit()
            self.selected_id = None
            self.loading = True
            self.title_entry.set_text("")
            self.category_entry.set_text("")
            self.body_view.get_buffer().set_text("")
            self.loading = False
            self._refresh()
            self.toast("Note deleted")

        confirm(self.window, "Delete this note?", "Its version history is deleted too.", remove)

    def _history(self):
        if self.selected_id is None:
            self.toast("Select a note first")
            return
        versions = self.database.execute(
            "SELECT id, title, saved_at FROM note_versions WHERE note_id=? "
            "ORDER BY saved_at DESC LIMIT 30", (self.selected_id,)
        ).fetchall()
        dialog = Adw.Window(transient_for=self.window, modal=True,
                            title="Version history", default_width=420, default_height=460)
        header = Gtk.HeaderBar()
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                          margin_top=14, margin_bottom=14, margin_start=14,
                          margin_end=14)
        if not versions:
            content.append(theme.empty_state(
                "document-open-recent-symbolic", "No earlier versions",
                "A version is stored each time you save over a change."))
        for version in versions:
            row = list_row(version["title"] or "Untitled",
                           f"Saved {hub.when(version['saved_at'])}",
                           "document-open-recent-symbolic", "accent",
                           theme.button("Restore", css="flat",
                                        on_click=lambda _b, v=version["id"],
                                        d=dialog: self._restore(v, d)))
            content.append(row)
        view.set_content(theme.scroll(content))
        dialog.set_content(view)
        dialog.present()

    def _restore(self, version_id, dialog):
        version = self.database.execute(
            "SELECT title, body FROM note_versions WHERE id=?", (version_id,)
        ).fetchone()
        if version is None:
            return
        self.loading = True
        self.title_entry.set_text(version["title"])
        self.body_view.get_buffer().set_text(version["body"])
        self.loading = False
        self._save(quiet=True)
        dialog.close()
        self.toast("Version restored")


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
    """Task Handoff: send a URL or text to the phone, and keep a real history."""

    module_id = "handoff"

    def __init__(self, window):
        super().__init__(
            window,
            "Task Handoff",
            "Continue a link or a piece of text on the phone.",
        )
        self.database = connect_db()

        form = theme.card(spacing=10)
        form.append(theme.label("Send to phone", "pl-section-title"))
        row = Gtk.Box(spacing=8)
        self.kind_combo = Gtk.ComboBoxText()
        self.kind_combo.append("url", "Link")
        self.kind_combo.append("text", "Text")
        self.kind_combo.set_active_id("url")
        row.append(self.kind_combo)
        self.content_entry = Gtk.Entry(placeholder_text="https://example.com", hexpand=True)
        self.content_entry.connect("activate", lambda _e: self._send())
        row.append(self.content_entry)
        row.append(theme.button("Paste", icon_name="edit-paste-symbolic", css="flat",
                                on_click=lambda _b: self._paste()))
        row.append(theme.button("Send", icon_name="mail-send-symbolic",
                                css="suggested-action", on_click=lambda _b: self._send()))
        form.append(row)
        form.append(theme.label(
            "Links open in the phone's browser. Text is copied into the phone's clipboard "
            "when clipboard sync is enabled in the phone app.", "pl-dim", wrap=True))
        self.body.append(form)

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

    def _paste(self):
        text, error = hub.clip_read()
        if text:
            self.content_entry.set_text(text.strip()[:2000])
        elif error:
            self.toast(error)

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
        self.database.execute(
            "INSERT INTO handoffs(kind, content, target, created_at) VALUES (?, ?, 'phone', ?)",
            (kind, content, iso_now()),
        )
        remember(self.database, "handoff", f"Handed off a {kind}", content[:120])
        self.database.commit()
        self.content_entry.set_text("")
        self._refresh()
        self.toast("Handed off to the phone")

    def _refresh(self):
        while (child := self.history_list.get_first_child()) is not None:
            self.history_list.remove(child)
        rows = self.database.execute(
            "SELECT id, kind, content, created_at FROM handoffs ORDER BY created_at DESC LIMIT 40"
        ).fetchall()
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
                row["content"][:90], f"{row['kind']} · {hub.when(row['created_at'])}",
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

    def __init__(self, window):
        super().__init__(
            window,
            "Super Clipboard",
            "Copy on one device, paste on the other — with a local history.",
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
            title="Send what I copy on this computer to the phone",
            subtitle="Automatic, through the PhoneLink top-bar extension (GNOME). Copies on "
                     "the phone come here when clipboard sync is on in the phone app.")
        self.auto_row.set_active(bool(settings.get("clipboard_auto_sync")))
        self.auto_row.connect("notify::active", self._save_sync)
        form.add(self.auto_row)
        self.filter_row = Adw.SwitchRow(
            title="Never sync anything that looks like a secret",
            subtitle="Card numbers, private keys, API tokens and generated passwords stay on "
                     "this computer and show masked in history")
        self.filter_row.set_active(bool(settings.get("clipboard_filter_sensitive", True)))
        self.filter_row.connect("notify::active", self._save_sync)
        form.add(self.filter_row)
        sync.append(form)
        self.body.append(sync)

        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.body.append(theme.scroll(self.list))
        self._refresh()

    def _save_sync(self, *_args):
        from notification_policy import load_settings, save_settings
        settings = load_settings()
        settings["clipboard_auto_sync"] = self.auto_row.get_active()
        settings["clipboard_filter_sensitive"] = self.filter_row.get_active()
        try:
            save_settings(settings)
        except OSError as error:
            self.toast(f"Could not save: {error.strerror}")
            return
        if self.auto_row.get_active() and not _extension_enabled():
            self.toast("Enable the PhoneLink extension (Extensions app) for automatic sync")

    def on_show(self):
        self._refresh()   # the receiver adds synced items in the background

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
        self.database.execute(
            "INSERT INTO clipboard_history(kind, content, source, created_at) "
            "VALUES ('text', ?, 'PC', ?)", (text, iso_now()))
        self.database.commit()
        self._refresh()
        self.toast("Added to the clipboard history")

    def _refresh(self):
        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)
        rows = self.database.execute(
            "SELECT id, kind, content, source, created_at FROM clipboard_history "
            "ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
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
            footer.append(theme.button("Copy", icon_name="edit-copy-symbolic", css="flat",
                                       on_click=lambda _b, c=row["content"]: self._copy(c)))
            footer.append(theme.button("Send to phone", icon_name="phone-symbolic",
                                       css="flat",
                                       on_click=lambda _b, c=row["content"]: self._send(c)))
            footer.append(theme.button(icon_name="user-trash-symbolic", css="flat",
                                       tooltip="Delete entry",
                                       on_click=lambda _b, i=row["id"]: self._remove(i)))
            card.append(footer)
            self.list.append(card)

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
            self.database.execute("DELETE FROM clipboard_history")
            self.database.commit()
            self._refresh()
            self.toast("Clipboard history cleared")

        confirm(self.window, "Clear clipboard history?",
               "Every saved entry is deleted from this computer.", clear)


class AssistantPage(Page):
    """A consent-first assistant. Only local search is live in this build."""

    module_id = "assistant"

    def __init__(self, window):
        super().__init__(
            window,
            "AI Assistant",
            "Search your own notes, clipboard and files — locally, by default.",
        )
        self.database = connect_db()
        self.consent = preference(self.database, "ai_consent", "0") == "1"
        self.endpoint = os.environ.get("PHONELINK_AI_ENDPOINT", "")

        self.body.append(theme.alert(
            "No external AI provider is configured, so nothing leaves this computer. "
            "Local search below is real; provider chat is Phase 11 work.", "info"))

        search_row = Gtk.Box(spacing=8, css_classes=["pl-toolbar"])
        self.query = Gtk.SearchEntry(placeholder_text="Search notes, clipboard and files",
                                     hexpand=True)
        self.query.connect("search-changed", lambda _e: self._search())
        search_row.append(self.query)
        search_row.append(theme.button("Search", css="suggested-action",
                                       on_click=lambda _b: self._search()))
        self.body.append(search_row)

        results = theme.panel(vexpand=True)
        results.append(theme.panel_header("Results"))
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0,
                               margin_start=6, margin_end=6, margin_bottom=8)
        results.append(theme.scroll(self.results))
        self.body.append(results)

        consent_panel = theme.panel()
        consent_panel.append(theme.panel_header("External provider"))
        consent_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                               margin_start=14, margin_end=14, margin_bottom=14)
        consent_body.append(list_row(
            "Provider endpoint",
            self.endpoint or "Not configured (set PHONELINK_AI_ENDPOINT)",
            "network-server-symbolic", "good" if self.endpoint else "warn",
            theme.pill("Set" if self.endpoint else "Unset",
                       "good" if self.endpoint else "off")))
        switch_row = Gtk.Box(spacing=10, css_classes=["pl-row"])
        switch_row.append(Gtk.Label(label="Allow sending my content to a provider",
                                    xalign=0, hexpand=True))
        consent = Gtk.Switch(active=self.consent, valign=Gtk.Align.CENTER)
        consent.connect("notify::active", self._consent)
        switch_row.append(consent)
        consent_body.append(switch_row)
        consent_panel.append(consent_body)
        self.body.append(consent_panel)
        self._search()

    def _consent(self, switch, _pspec):
        self.consent = switch.get_active()
        set_preference(self.database, "ai_consent", "1" if self.consent else "0")
        self.toast("Consent saved" if self.consent else "External sharing disabled")

    def _search(self):
        query = self.query.get_text().strip().casefold()
        while (child := self.results.get_first_child()) is not None:
            self.results.remove(child)
        if not query:
            self.results.append(theme.label(
                "Type a word to search your local notes, clipboard history and received "
                "files.", "pl-dim"))
            return
        hits = 0
        for row in self.database.execute(
            "SELECT id, title, body, updated_at FROM notes "
            "WHERE lower(title) LIKE ? OR lower(body) LIKE ? ORDER BY updated_at DESC LIMIT 15",
            (f"%{query}%", f"%{query}%"),
        ):
            snippet = row["body"].replace("\n", " ")[:120] or "Empty note"
            self.results.append(list_row(row["title"], snippet,
                                         "accessories-text-editor-symbolic", "accent",
                                         theme.pill("Note", "accent")))
            hits += 1
        for row in self.database.execute(
            "SELECT content, created_at FROM clipboard_history WHERE lower(content) LIKE ? "
            "ORDER BY created_at DESC LIMIT 8", (f"%{query}%",)
        ):
            self.results.append(list_row(row["content"][:90],
                                         f"Clipboard · {hub.when(row['created_at'])}",
                                         "edit-paste-symbolic", "good",
                                         theme.pill("Clipboard", "good")))
            hits += 1
        for item in hub.received_files(limit=300):
            if query in item["name"].casefold():
                self.results.append(list_row(item["name"],
                                             f"{hub.human_size(item['size'])} · {item['path']}",
                                             "folder-symbolic", "warn",
                                             theme.pill("File", "warn")))
                hits += 1
        if not hits:
            self.results.append(theme.empty_state(
                "system-search-symbolic", "No matches",
                "Nothing in your notes, clipboard history or received files matches that word."))
