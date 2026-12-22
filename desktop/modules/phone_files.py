"""File EasyShare: the phone's own storage, browsed and edited from the PC.

Everything goes through :mod:`phone_client` (HTTP to the phone's PhoneApi with
the key the receiver hands out). Network calls run on worker threads; the UI
only ever updates on the GTK thread.
"""

import datetime
import os
import time
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

import hub  # noqa: E402
import phone_client  # noqa: E402
import theme  # noqa: E402
from workspaces import confirm, open_path  # noqa: E402

PLACES = (
    ("", "Internal storage", "drive-harddisk-symbolic"),
    ("Download", "Downloads", "folder-download-symbolic"),
    ("Documents", "Documents", "folder-documents-symbolic"),
    ("DCIM/Camera", "Camera", "camera-photo-symbolic"),
    ("Pictures", "Pictures", "folder-pictures-symbolic"),
    ("Movies", "Videos", "folder-videos-symbolic"),
    ("Music", "Audio", "folder-music-symbolic"),
)
HISTORY_PATH = os.path.join(hub.DATA_DIR, "transfer-history.json")


def run_async(work, done):
    """Run ``work()`` off the GTK thread, then ``done(result, error)`` on it."""
    def runner():
        try:
            result, error = work(), None
        except Exception as exc:  # noqa: BLE001 - shown to the user
            result, error = None, exc
        GLib.idle_add(lambda: done(result, error) and False)
    threading.Thread(target=runner, daemon=True).start()


def icon_for(entry):
    if entry.get("dir"):
        return "folder-symbolic"
    kind = hub.media_kind(entry.get("name", ""))
    return {"photo": "image-x-generic-symbolic", "video": "video-x-generic-symbolic",
            "audio": "audio-x-generic-symbolic"}.get(kind, "text-x-generic-symbolic")


def hue_for(entry):
    """The file's colour, Office Kit style: folders orange, media by kind."""
    if entry.get("dir"):
        return "orange"
    kind = hub.media_kind(entry.get("name", ""))
    return {"photo": "green", "video": "red", "audio": "purple"}.get(kind, "blue")


def join(folder, name):
    return f"{folder.rstrip('/')}/{name}" if folder else name


class PhoneStorageView(Gtk.Box):
    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        self.page = page
        self.path = ""
        self.entries = []
        self.selected = set()
        self.query = ""
        self.sort = "name"
        self.grid = False
        self.client = None
        self.client_phone = None
        self.queue = None
        self.loading = False
        self._jobs_signature = None
        self._link_progress = None      # the receiver's Bluetooth/Wi-Fi transfer (phone-started)
        self._link_polling = False
        self._link_seen = 0.0
        self._incoming = None       # files the phone wants to send: Accept / Decline here
        self._keepalive_at = 0

        toolbar = Gtk.Box(spacing=6, css_classes=["pl-toolbar"])
        self.up_button = theme.button(icon_name="go-up-symbolic", css="flat", tooltip="Up one folder",
                                      on_click=lambda _b: self.open_folder(os.path.dirname(self.path)))
        toolbar.append(self.up_button)
        self.crumbs = Gtk.Box(spacing=0, hexpand=True)
        crumb_scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True,
                                          child=self.crumbs)
        crumb_scroll.set_min_content_height(34)
        toolbar.append(crumb_scroll)
        self.search = Gtk.SearchEntry(placeholder_text="Filter this folder", width_chars=16)
        self.search.connect("search-changed", self._searched)
        toolbar.append(self.search)
        self.sort_choice = Gtk.DropDown.new_from_strings(["Name", "Newest", "Largest"])
        self.sort_choice.connect("notify::selected", self._sorted)
        toolbar.append(self.sort_choice)
        self.view_button = theme.button(icon_name="view-grid-symbolic", css="flat",
                                        tooltip="Grid view", on_click=lambda _b: self._toggle_view())
        toolbar.append(self.view_button)
        toolbar.append(theme.button(icon_name="view-refresh-symbolic", css="flat", tooltip="Refresh",
                                    on_click=lambda _b: self.reload()))
        self.append(toolbar)

        actions = Gtk.Box(spacing=6)
        self.action_buttons = {}
        for key, text, icon, handler in (
                ("upload", "Upload files", "document-send-symbolic", self._upload_files),
                ("upload_dir", "Upload folder", "folder-new-symbolic", self._upload_folder),
                ("download", "Download", "folder-download-symbolic", self._download_selected),
                ("mkdir", "New folder", "list-add-symbolic", self._new_folder),
                ("rename", "Rename", "document-edit-symbolic", self._rename),
                ("delete", "Delete", "user-trash-symbolic", self._delete),
                ("all", "Select all", "edit-select-all-symbolic", self._select_all)):
            button = theme.button(text, icon, css="flat", on_click=lambda _b, h=handler: h())
            self.action_buttons[key] = button
            actions.append(button)
        self.selection_label = theme.label("", "pl-dim")
        actions.append(Gtk.Box(hexpand=True))
        actions.append(self.selection_label)
        self.append(actions)

        self.banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self.banner)

        columns = Gtk.Box(spacing=14, vexpand=True)
        places = theme.panel(width=200, vexpand=True)
        places.append(theme.panel_header("Phone"))
        place_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=6,
                            margin_end=6)
        for path, label, icon in PLACES:
            button = Gtk.Button(css_classes=["pl-row"])
            row = Gtk.Box(spacing=10)
            row.append(Gtk.Image(icon_name=icon))
            row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            button.set_child(row)
            button.connect("clicked", lambda _b, p=path: self.open_folder(p))
            place_box.append(button)
        places.append(place_box)
        self.storage_label = theme.label("", "pl-dim", wrap=True)
        self.storage_label.set_margin_start(14)
        self.storage_label.set_margin_end(14)
        self.storage_label.set_margin_top(10)
        places.append(self.storage_label)
        self.storage_meter = Gtk.Box()
        self.storage_meter.set_margin_start(14)
        self.storage_meter.set_margin_end(14)
        places.append(self.storage_meter)
        columns.append(places)

        listing = theme.panel(vexpand=True, hexpand=True)
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=6,
                                margin_end=6, margin_top=6, margin_bottom=6)
        listing.append(theme.scroll(self.list_box))
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._dropped)
        listing.add_controller(drop)
        columns.append(listing)

        transfers = theme.panel(width=300, vexpand=True)
        transfers.append(theme.panel_header(
            "Transfers", theme.button(icon_name="edit-clear-all-symbolic", css="flat",
                                      tooltip="Clear finished",
                                      on_click=lambda _b: self.queue and self.queue.clear_finished())))
        self.jobs_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=8,
                                margin_end=8, margin_bottom=8)
        transfers.append(theme.scroll(self.jobs_box))
        columns.append(transfers)
        self.append(columns)
        self._render_listing()
        GLib.timeout_add(600, self._tick_jobs)

    # ------------------------------------------------------------- client
    def ensure_client(self):
        phone = self.page.phone()
        if phone is None:
            return None
        if self.client is None or self.client_phone != phone:
            self.client = phone_client.PhoneClient(phone)
            self.client_phone = phone
            if self.queue is not None:
                self.queue.close()
            from notification_policy import load_settings
            self.queue = phone_client.TransferQueue(
                self.client, HISTORY_PATH, parallel=2,
                duplicates=load_settings().get("duplicates", "rename"),
                on_batch=phone_client.notify_batch)
        return self.client

    def on_show(self):
        if self.ensure_client() is None:
            self._show_banner("Connect a phone to browse its storage.", None)
            self.entries = []
            self._render_listing()
            return
        self.reload()
        run_async(self.client.status, self._status_loaded)

    def _status_loaded(self, status, error):
        if error or not status:
            return
        storage = status.get("storage") or {}
        total, free = storage.get("total") or 0, storage.get("free") or 0
        if total:
            used = total - free
            self.storage_label.set_label(f"{hub.human_size(used)} used of {hub.human_size(total)}")
            while (child := self.storage_meter.get_first_child()) is not None:
                self.storage_meter.remove(child)
            self.storage_meter.append(theme.meter(used / total))

    # ---------------------------------------------------------- navigation
    def open_folder(self, path):
        self.path = (path or "").strip("/")
        self.selected.clear()
        self.reload()

    def reload(self):
        client = self.ensure_client()
        if client is None or self.loading:
            return
        self.loading = True
        path = self.path
        self._render_crumbs()
        run_async(lambda: client.list(path), self._loaded)

    def _loaded(self, listing, error):
        self.loading = False
        if error is not None:
            self.entries = []
            self._render_listing()
            permission = getattr(error, "permission", None)
            self._show_banner(str(error), permission)
            return
        self._show_banner(None, None)
        self.entries = listing.get("entries") or []
        self.path = listing.get("path", self.path) or ""
        self._render_crumbs()
        self._render_listing()

    def _show_banner(self, text, permission):
        while (child := self.banner.get_first_child()) is not None:
            self.banner.remove(child)
        if not text:
            return
        box = Gtk.Box(spacing=10)
        box.append(theme.alert(text, "warn" if permission else "error"))
        box.get_first_child().set_hexpand(True)
        if permission:
            box.append(theme.button("Ask on the phone", "phone-symbolic", css="suggested-action",
                                    on_click=lambda _b: self._ask_permission(permission)))
        self.banner.append(box)

    def _ask_permission(self, name):
        response = hub.control({"cmd": "request_permission", "phone": self.page.phone(),
                                "name": name})
        self.page.toast("Tap the notification on the phone to allow it" if response.get("ok")
                        else response.get("error"))

    def _render_crumbs(self):
        while (child := self.crumbs.get_first_child()) is not None:
            self.crumbs.remove(child)
        parts = [p for p in self.path.split("/") if p]
        trail = [("", "Phone")] + [("/".join(parts[:i + 1]), part) for i, part in enumerate(parts)]
        for index, (path, label) in enumerate(trail):
            if index:
                self.crumbs.append(Gtk.Label(label="›", css_classes=["pl-dim"]))
            button = Gtk.Button(label=label, css_classes=["flat"])
            button.connect("clicked", lambda _b, p=path: self.open_folder(p))
            self.crumbs.append(button)
        self.up_button.set_sensitive(bool(parts))

    # -------------------------------------------------------------- listing
    def _searched(self, entry):
        self.query = entry.get_text().strip().casefold()
        self._render_listing()

    def _sorted(self, dropdown, _param):
        self.sort = ("name", "newest", "size")[dropdown.get_selected()]
        self._render_listing()

    def _toggle_view(self):
        self.grid = not self.grid
        self.view_button.set_icon_name("view-list-symbolic" if self.grid else "view-grid-symbolic")
        self._render_listing()

    def _visible(self):
        items = [e for e in self.entries if not self.query or self.query in e["name"].casefold()]
        if self.sort == "newest":
            items.sort(key=lambda e: (not e.get("dir"), -e.get("mtime", 0)))
        elif self.sort == "size":
            items.sort(key=lambda e: (not e.get("dir"), -e.get("size", 0)))
        return items

    def _render_listing(self):
        while (child := self.list_box.get_first_child()) is not None:
            self.list_box.remove(child)
        items = self._visible()
        if not items:
            self.list_box.append(theme.empty_state(
                "folder-symbolic", "Nothing here" if self.client else "No phone",
                "Drop files here to upload them to this folder." if self.client
                else "Connect a phone to browse its storage."))
        elif self.grid:
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                               max_children_per_line=8, min_children_per_line=2,
                               column_spacing=8, row_spacing=8)
            for entry in items:
                flow.append(self._tile(entry))
            self.list_box.append(flow)
        else:
            for entry in items:
                self.list_box.append(self._row(entry))
        self._update_actions()

    def _row(self, entry):
        row = Gtk.Box(spacing=10, css_classes=["pl-row"] + (["pl-row-active"] if entry["name"]
                                                            in self.selected else []))
        check = Gtk.CheckButton(active=entry["name"] in self.selected, valign=Gtk.Align.CENTER)
        check.connect("toggled", self._checked, entry["name"])
        row.append(check)
        row.append(theme.hue_icon(icon_for(entry), hue_for(entry), 34, 17))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        text.append(Gtk.Label(label=entry["name"], xalign=0, ellipsize=3))
        when = datetime.datetime.fromtimestamp(entry.get("mtime", 0)).strftime("%d %b %Y %H:%M")
        detail = f"{entry.get('items', 0)} items" if entry.get("dir") else hub.human_size(entry.get("size"))
        text.append(Gtk.Label(label=f"{detail} · {when}", xalign=0, css_classes=["pl-dim"]))
        row.append(text)
        click = Gtk.GestureClick()
        click.connect("released", lambda g, n, *_a, e=entry: n == 2 and self._activate(e))
        row.add_controller(click)
        return row

    def _tile(self, entry):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["pl-row"]
                      + (["pl-row-active"] if entry["name"] in self.selected else []))
        icon = theme.hue_icon(icon_for(entry), hue_for(entry), 64, 30)
        icon.set_halign(Gtk.Align.CENTER)
        box.append(icon)
        box.append(Gtk.Label(label=entry["name"], ellipsize=2, max_width_chars=14))
        click = Gtk.GestureClick()
        click.connect("released", lambda g, n, *_a, e=entry: self._activate(e) if n == 2
                      else self._checked(None, e["name"]))
        box.add_controller(click)
        return box

    def _checked(self, check, name):
        if check is None:
            (self.selected.discard if name in self.selected else self.selected.add)(name)
            self._render_listing()
            return
        (self.selected.add if check.get_active() else self.selected.discard)(name)
        self._update_actions()

    def _select_all(self):
        names = {e["name"] for e in self._visible()}
        self.selected = set() if names and names <= self.selected else names
        self._render_listing()

    def _update_actions(self):
        count = len(self.selected)
        online = self.client is not None
        for key, button in self.action_buttons.items():
            needs = {"download": count > 0, "rename": count == 1, "delete": count > 0}.get(key, True)
            button.set_sensitive(online and needs)
        self.selection_label.set_label(f"{count} selected" if count else "")

    def _activate(self, entry):
        if entry.get("dir"):
            self.open_folder(join(self.path, entry["name"]))
            return
        # Open a file: download it into ~/Downloads/Phone, then open it.
        job = self.queue.add_download(join(self.path, entry["name"]), entry.get("size", 0),
                                      hub.RECEIVED_DIR)
        job.open_when_done = True
        self.page.toast(f"Downloading {entry['name']} to open it…")

    # -------------------------------------------------------------- actions
    def _entries(self, names):
        return [e for e in self.entries if e["name"] in names]

    def _download_selected(self):
        chosen = self._entries(self.selected)
        dest = hub.RECEIVED_DIR

        def work():
            count = 0
            for entry in chosen:
                path = join(self.path, entry["name"])
                if entry.get("dir"):
                    count += self.queue.add_folder_download(path, dest)
                else:
                    self.queue.add_download(path, entry.get("size", 0), dest)
                    count += 1
            return count

        run_async(work, lambda n, e: self.page.toast(
            str(e) if e else f"Downloading {n} file{'s' if n != 1 else ''} to {dest}"))

    def _upload_files(self):
        dialog = Gtk.FileDialog(title="Upload to the phone", modal=True)

        def chosen(d, result):
            try:
                files = d.open_multiple_finish(result)
            except GLib.Error:
                return
            self._upload_paths([f.get_path() for f in files if f.get_path()])

        dialog.open_multiple(self.page.window, None, chosen)

    def _upload_folder(self):
        dialog = Gtk.FileDialog(title="Upload a folder to the phone", modal=True)

        def chosen(d, result):
            try:
                folder = d.select_folder_finish(result)
            except GLib.Error:
                return
            if folder and folder.get_path():
                self._upload_paths([folder.get_path()])

        dialog.select_folder(self.page.window, None, chosen)

    def _upload_paths(self, paths):
        if not paths or self.ensure_client() is None:
            return
        target = self.path

        def work():
            count = 0
            for path in paths:
                if os.path.isdir(path):
                    count += self.queue.add_folder_upload(path, target)
                elif os.path.isfile(path):
                    self.queue.add_upload(path, target)
                    count += 1
            return count

        run_async(work, lambda n, e: self.page.toast(
            str(e) if e else f"Uploading {n} file{'s' if n != 1 else ''} to {target or 'the phone'}"))

    def _dropped(self, _target, value, _x, _y):
        self._upload_paths([f.get_path() for f in value.get_files() if f.get_path()])
        return True

    def _new_folder(self):
        self._ask_name("New folder", "Create", "New folder",
                       lambda name: self.client.mkdir(self.path, name))

    def _rename(self):
        if len(self.selected) != 1:
            return
        old = next(iter(self.selected))
        self._ask_name("Rename", "Rename", old,
                       lambda name: self.client.rename(join(self.path, old), name))

    def _ask_name(self, heading, verb, initial, action):
        dialog = Adw.MessageDialog(transient_for=self.page.window, modal=True, heading=heading)
        entry = Gtk.Entry(text=initial, activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("ok", verb)
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("ok")

        def responded(_d, response):
            name = entry.get_text().strip()
            if response != "ok" or not name:
                return
            run_async(lambda: action(name), self._after_change)

        dialog.connect("response", responded)
        dialog.present()

    def _delete(self):
        chosen = self._entries(self.selected)
        if not chosen:
            return
        folders = sum(1 for e in chosen if e.get("dir"))

        def remove():
            def work():
                for entry in chosen:
                    self.client.delete(join(self.path, entry["name"]), recursive=bool(entry.get("dir")))
            run_async(work, self._after_change)

        confirm(self.page.window, f"Delete {len(chosen)} item{'s' if len(chosen) != 1 else ''} "
                                  "from the phone?",
                "This deletes them on the phone itself" + (", including everything inside the "
                                                           "selected folders" if folders else "")
                + ". It cannot be undone.", remove)

    def _after_change(self, _result, error):
        if error:
            self.page.toast(str(error))
        self.selected.clear()
        self.reload()

    # ---------------------------------------------------------------- jobs
    def _poll_link(self):
        """What the phone is moving through the receiver (it asked from its Computer files)."""
        if self._link_polling:
            return
        self._link_polling = True

        def work():
            status = hub.control({"cmd": "status"}, timeout=2)
            progress = status.get("progress") if status.get("ok") else None
            asking = hub.control({"cmd": "incoming_request"}, timeout=2)
            GLib.idle_add(done, progress, asking.get("request") if asking.get("ok") else None)

        def done(progress, request=None):
            self._link_polling = False
            self._incoming = request
            now = time.monotonic()
            if progress and not progress.get("finished"):
                self._link_progress, self._link_seen = progress, now
            elif progress and self._link_progress:
                self._link_progress = progress          # the final numbers, shown briefly
            # Between two files (or a missed poll) nothing is "live" for a moment:
            # keep the card steady instead of letting it blink away and back.
            if self._link_progress and now - self._link_seen > 5:
                self._link_progress = None
            return False

        threading.Thread(target=work, daemon=True).start()

    def _tick_jobs(self):
        self._poll_link()
        queue = self.queue
        link = self._link_progress
        link_key = (link.get("done"), link.get("files_done"), link.get("active"), link.get("current"),
                    link.get("finished"), link.get("paused")) if link else None
        incoming = self._incoming
        link_key = (link_key, incoming["id"] if incoming else None)
        if queue is None:
            if link_key != self._jobs_signature:
                self._jobs_signature = link_key
                while (child := self.jobs_box.get_first_child()) is not None:
                    self.jobs_box.remove(child)
                if incoming:
                    self.jobs_box.append(self._incoming_card(incoming))
                if link:
                    self.jobs_box.append(self._link_card(link))
            return True
        jobs = list(queue.jobs)
        signature = tuple((j.id, j.state, int(j.fraction() * 100), int(j.speed // 50_000))
                          for j in jobs) + (len(queue.history), link_key)
        active = [j for j in jobs if j.state in ("queued", "running")]
        if active and GLib.get_monotonic_time() / 1e6 - self._keepalive_at > 30:
            self._keepalive_at = GLib.get_monotonic_time() / 1e6
            threading.Thread(target=lambda: hub.control({"cmd": "keepalive"}), daemon=True).start()
        for job in jobs:
            if job.state == "done" and getattr(job, "open_when_done", False):
                job.open_when_done = False
                open_path(os.path.join(job.target, job.name))
        finished_upload = any(j.state == "done" and j.kind == "upload" and not getattr(j, "seen", False)
                              for j in jobs)
        if finished_upload:
            for j in jobs:
                j.seen = True
            self.reload()
        if signature == self._jobs_signature:
            return True
        self._jobs_signature = signature
        while (child := self.jobs_box.get_first_child()) is not None:
            self.jobs_box.remove(child)
        summary = queue.summary()
        if incoming:
            self.jobs_box.append(self._incoming_card(incoming))
        if link:
            self.jobs_box.append(self._link_card(link))
        # One live card for the whole batch, not a row per file.
        if summary["live"] or summary["failed"]:
            self.jobs_box.append(self._batch_card(summary))
            for job in summary["failed_jobs"]:
                self.jobs_box.append(self._failed_row(job))
        elif not queue.history and not link:
            self.jobs_box.append(theme.label("No transfers yet. Downloads go to "
                                             f"{hub.RECEIVED_DIR}.", "pl-dim", wrap=True))
        batches = self._history_batches(queue.history)[:8]
        if batches:
            heading = theme.label("RECENT", "pl-overline")
            heading.set_margin_top(8)
            self.jobs_box.append(heading)
            for batch in batches:
                self.jobs_box.append(self._history_row(batch))
        return True

    def _batch_card(self, s):
        """'7 selected · 2 transferring · 3 done', one bar, speed, time left, what's moving."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["pl-row"])
        if s["downloads"] and s["uploads"]:
            verb = "Transferring"
        else:
            verb = "Downloading from phone" if s["downloads"] else "Uploading to phone"
        pct = int(s["moved"] * 100 / s["size"]) if s["size"] else 0
        top = Gtk.Box(spacing=6)
        title = Gtk.Label(label=f"{verb} · {pct}%" if s["live"] else "Some files failed",
                          xalign=0, ellipsize=3, hexpand=True, css_classes=["heading"])
        top.append(title)
        if s["running"] or s["queued"]:
            top.append(theme.button(icon_name="media-playback-pause-symbolic", css="flat",
                                    tooltip="Pause all", on_click=lambda _b: self.queue.pause_all()))
        if s["paused"] or s["failed"]:
            top.append(theme.button(icon_name="media-playback-start-symbolic", css="flat",
                                    tooltip="Resume / retry all", on_click=lambda _b: self.queue.resume_all()))
        top.append(theme.button(icon_name="process-stop-symbolic", css="flat", tooltip="Cancel all",
                                on_click=lambda _b: self.queue.cancel_all()))
        box.append(top)
        parts = [f"{s['files']} selected"]
        for key, word in (("running", "transferring"), ("queued", "waiting"), ("paused", "paused"),
                          ("done", "done"), ("failed", "failed"), ("cancelled", "cancelled")):
            if s[key] or key == "done":
                parts.append(f"{s[key]} {word}")
        box.append(Gtk.Label(label=" · ".join(parts), xalign=0, wrap=True, css_classes=["accent"]))
        box.append(Gtk.ProgressBar(fraction=min(1.0, s["moved"] / s["size"]) if s["size"] else 0.0))
        detail = f"{hub.human_size(s['moved'])} of {hub.human_size(s['size'])}"
        if s["speed"] > 1:
            detail += f" · {hub.human_size(s['speed'])}/s"
            left = (s["size"] - s["moved"]) / s["speed"]
            detail += f" · about {int(left)} s left" if left < 90 else f" · about {int(left // 60)} min left"
        box.append(Gtk.Label(label=detail, xalign=0, css_classes=["pl-dim"], wrap=True))
        if s["now"]:
            now = s["now"][0] + (f" +{len(s['now']) - 1} more" if len(s["now"]) > 1 else "")
            box.append(Gtk.Label(label=f"Now: {now}", xalign=0, ellipsize=3, css_classes=["pl-dim"]))
        if s["verified"]:
            box.append(Gtk.Label(label=f"{s['verified']} of {s['done']} SHA-256 verified", xalign=0,
                                 css_classes=["pl-dim"]))
        return box

    def _link_card(self, p):
        """A transfer the phone started: it's downloading from or uploading to this computer."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["pl-row"])
        phone = p.get("peer") or "Phone"
        verb = f"{phone} is downloading from this computer" if p.get("direction") == "send" \
            else f"{phone} is uploading to this computer"
        total, moved = int(p.get("total") or 0), int(p.get("done") or 0)
        pct = int(moved * 100 / total) if total else 0
        if p.get("finished"):
            verb = f"{phone} finished" + (" with problems" if p.get("failed") else "")
            pct = 100 if not p.get("failed") else pct
        elif p.get("paused"):
            verb = f"Paused · {verb}"
        top = Gtk.Box(spacing=6)
        top.append(Gtk.Label(label=f"{verb} · {pct}%", xalign=0, wrap=True, hexpand=True,
                             css_classes=["heading"]))
        if not p.get("finished"):
            paused = bool(p.get("paused"))
            top.append(theme.button(
                icon_name="media-playback-start-symbolic" if paused else "media-playback-pause-symbolic",
                css="flat", tooltip="Resume" if paused else "Pause",
                on_click=lambda _b: self._link_control({"cmd": "pause_transfer", "paused": not paused})))
            top.append(theme.button(icon_name="process-stop-symbolic", css="flat", tooltip="Cancel",
                                    on_click=lambda _b: self._link_control({"cmd": "cancel_transfer"})))
        box.append(top)
        files, files_done = int(p.get("files") or 0), int(p.get("files_done") or 0)
        moving = int(p.get("active") or 0)            # files really moving right now
        waiting = max(0, files - files_done - moving)
        parts = [f"{files} file{'s' if files != 1 else ''}"]
        if moving:
            parts.append(f"{moving} transferring")
        if waiting and not p.get("finished"):
            parts.append(f"{waiting} waiting")
        parts.append(f"{files_done} done")
        box.append(Gtk.Label(label=" · ".join(parts), xalign=0, css_classes=["accent"]))
        box.append(Gtk.ProgressBar(fraction=min(1.0, moved / total) if total else 0.0))
        detail = f"{hub.human_size(moved)} of {hub.human_size(total)}"
        if p.get("speed"):
            detail += f" · {p['speed']}"
        if p.get("seconds_left") is not None:
            secs = int(p["seconds_left"])
            detail += f" · about {secs} s left" if secs < 90 else f" · about {secs // 60} min left"
        box.append(Gtk.Label(label=detail, xalign=0, css_classes=["pl-dim"], wrap=True))
        if p.get("current"):
            box.append(Gtk.Label(label=f"Now: {p['current']}", xalign=0, ellipsize=3, css_classes=["pl-dim"]))
        return box

    def _incoming_card(self, request):
        """The phone wants to send files: Accept / Decline right here (like the phone app)."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["pl-row", "card"])
        names = request.get("names") or []
        count = request.get("files") or len(names)
        what = names[0] if count == 1 and names else f"{count} files"
        box.append(Gtk.Label(label=f"{request.get('sender') or 'Your phone'} wants to send you {what}",
                             xalign=0, wrap=True, css_classes=["heading"]))
        box.append(Gtk.Label(label=f"{hub.human_size(request.get('total') or 0)} · "
                                   f"{count} file{'s' if count != 1 else ''}",
                             xalign=0, wrap=True, css_classes=["pl-dim"]))
        if count > 1:
            listing = "\n".join(names[:5]) + (f"\n+{count - 5} more" if count > 5 else "")
            box.append(Gtk.Label(label=listing, xalign=0, ellipsize=3, css_classes=["pl-dim"]))
        buttons = Gtk.Box(spacing=8, homogeneous=True, margin_top=4)

        def answer(accept):
            self._incoming = None
            self._jobs_signature = None
            self._link_control({"cmd": "answer_transfer", "id": request["id"], "accept": accept})
        decline = Gtk.Button(label="Decline", css_classes=["destructive-action"])
        decline.connect("clicked", lambda _b: answer(False))
        accept = Gtk.Button(label="Accept", css_classes=["suggested-action"])
        accept.connect("clicked", lambda _b: answer(True))
        buttons.append(decline)
        buttons.append(accept)
        box.append(buttons)
        return box

    def _link_control(self, request):
        threading.Thread(target=lambda: hub.control(request), daemon=True).start()
        self._jobs_signature = None   # redraw on the next tick

    def _failed_row(self, job):
        row = Gtk.Box(spacing=6, css_classes=["pl-row"])
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        col.append(Gtk.Label(label=job.name, xalign=0, ellipsize=3))
        col.append(Gtk.Label(label=job.error or "Failed", xalign=0, ellipsize=3, css_classes=["error"]))
        row.append(col)
        row.append(theme.button(icon_name="view-refresh-symbolic", css="flat", tooltip="Retry",
                                on_click=lambda _b: self.queue.resume(job.id)))
        return row

    @staticmethod
    def _history_batches(history):
        """Group the per-file history into batches: same direction, finished close together."""
        batches = []
        for item in history:
            at = item.get("finished") or 0
            last = batches[-1] if batches else None
            if last and last["kind"] == item.get("kind") and abs(last["oldest"] - at) < 120:
                last["items"].append(item)
                last["oldest"] = at
            else:
                batches.append({"kind": item.get("kind"), "newest": at, "oldest": at, "items": [item]})
        return batches

    def _history_row(self, batch):
        items = batch["items"]
        done = [i for i in items if i.get("state") == "done"]
        failed = sum(1 for i in items if i.get("state") == "failed")
        arrow = "↓" if batch["kind"] == "download" else "↑"
        size = sum(int(i.get("size") or 0) for i in done)
        what = items[0].get("name") if len(items) == 1 else f"{len(items)} files"
        when = time.strftime("%H:%M", time.localtime(batch["newest"])) if batch["newest"] else ""
        detail = " · ".join(p for p in (hub.human_size(size) if done else "",
                                        f"{failed} failed" if failed else "", when) if p)
        return theme.kv(f"{arrow} {what}", detail, dim=True)
