"""File EasyShare: the phone's own storage, browsed and edited from the PC.

Everything goes through :mod:`phone_client` (HTTP to the phone's PhoneApi with
the key the receiver hands out). Network calls run on worker threads; the UI
only ever updates on the GTK thread.
"""

import datetime
import os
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
                duplicates=load_settings().get("duplicates", "rename"))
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
    def _tick_jobs(self):
        queue = self.queue
        if queue is None:
            return True
        jobs = list(queue.jobs)
        signature = tuple((j.id, j.state, int(j.fraction() * 100), int(j.speed // 50_000))
                          for j in jobs) + (len(queue.history),)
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
        if not jobs and not queue.history:
            self.jobs_box.append(theme.label("No transfers yet. Downloads go to "
                                             f"{hub.RECEIVED_DIR}.", "pl-dim", wrap=True))
        for job in jobs:
            self.jobs_box.append(self._job_row(job))
        finished_ids = {j.id for j in jobs}
        history = [h for h in queue.history if h.get("id") not in finished_ids][:15]
        if history:
            heading = theme.label("HISTORY", "pl-overline")
            heading.set_margin_top(8)
            self.jobs_box.append(heading)
            for item in history:
                arrow = "↓" if item.get("kind") == "download" else "↑"
                detail = item.get("note") or item.get("error") or item.get("state")
                self.jobs_box.append(theme.kv(f"{arrow} {item.get('name')}", str(detail)[:40], dim=True))
        return True

    def _job_row(self, job):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["pl-row"])
        top = Gtk.Box(spacing=6)
        top.append(Gtk.Image(icon_name="go-down-symbolic" if job.kind == "download" else "go-up-symbolic"))
        top.append(Gtk.Label(label=job.name, xalign=0, ellipsize=2, hexpand=True))
        if job.state == "running":
            top.append(theme.button(icon_name="media-playback-pause-symbolic", css="flat",
                                    tooltip="Pause", on_click=lambda _b: self.queue.pause(job.id)))
        if job.state in ("paused", "failed"):
            top.append(theme.button(icon_name="media-playback-start-symbolic" if job.state == "paused"
                                    else "view-refresh-symbolic", css="flat",
                                    tooltip="Resume" if job.state == "paused" else "Retry",
                                    on_click=lambda _b: self.queue.resume(job.id)))
        if job.state in ("queued", "running", "paused", "failed"):
            top.append(theme.button(icon_name="process-stop-symbolic", css="flat", tooltip="Cancel",
                                    on_click=lambda _b: self.queue.cancel(job.id)))
        box.append(top)
        bar = Gtk.ProgressBar(fraction=job.fraction())
        box.append(bar)
        if job.state == "running":
            detail = (f"{hub.human_size(job.done)} of {hub.human_size(job.size)} · "
                      f"{hub.human_size(job.speed)}/s")
        elif job.state == "done":
            detail = job.note or "Done"
        elif job.state == "failed":
            detail = job.error
        else:
            detail = job.state.capitalize()
        box.append(Gtk.Label(label=detail, xalign=0, css_classes=["pl-dim"], wrap=True))
        return box
