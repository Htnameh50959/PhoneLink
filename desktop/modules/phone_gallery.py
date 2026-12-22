"""Gallery: the phone's photos and videos, and automatic photo backup.

Lists come from the phone's MediaStore (PhoneApi media/list), thumbnails are
fetched lazily and cached in ~/.cache/phone-notify/thumbs, and full pictures
are downloaded on demand for the viewer. Backup runs in the receiver
(sync_engine.backup_photos); this view controls and reports it.
"""

import concurrent.futures
import datetime
import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

import hub  # noqa: E402
import phone_client  # noqa: E402
import sync_engine  # noqa: E402
import theme  # noqa: E402
from modules.phone_files import run_async  # noqa: E402
from workspaces import open_path  # noqa: E402

CACHE = os.path.expanduser("~/.cache/phone-notify")
PAGE = 120


class PhoneGalleryView(Gtk.Box):
    def __init__(self, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        self.page = page
        self.kind = "image"
        self.album = None
        self.items = []
        self.total = 0
        self.selected = set()
        self.selecting = False
        self.query = ""
        self.client = None
        self.client_phone = None
        self.queue = None
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
        self.thumb_widgets = {}

        toolbar = Gtk.Box(spacing=6, css_classes=["pl-toolbar"])
        kinds = Gtk.Box(css_classes=["linked"])
        first = None
        for key, label in (("image", "Photos"), ("video", "Videos")):
            button = Gtk.ToggleButton(label=label, active=key == "image")
            if first is None:
                first = button
            else:
                button.set_group(first)
            button.connect("toggled", lambda b, k=key: b.get_active() and self._set_kind(k))
            kinds.append(button)
        toolbar.append(kinds)
        self.album_choice = Gtk.DropDown.new_from_strings(["All albums"])
        self.album_choice.connect("notify::selected", self._album_changed)
        self.albums = []
        toolbar.append(self.album_choice)
        self.search = Gtk.SearchEntry(placeholder_text="Search by name", hexpand=True)
        self.search.connect("search-changed", self._searched)
        toolbar.append(self.search)
        self.select_button = Gtk.ToggleButton(icon_name="selection-mode-symbolic",
                                              tooltip_text="Select several")
        self.select_button.connect("toggled", self._toggle_select)
        toolbar.append(self.select_button)
        self.download_button = theme.button("Download", "folder-download-symbolic", css="flat",
                                            on_click=lambda _b: self._download())
        toolbar.append(self.download_button)
        toolbar.append(theme.button("Upload", "document-send-symbolic", css="flat",
                                    tooltip="Add photos or videos to the phone (Pictures/PhoneLink)",
                                    on_click=lambda _b: self._upload()))
        toolbar.append(theme.button(icon_name="view-refresh-symbolic", css="flat", tooltip="Refresh",
                                    on_click=lambda _b: self.reload()))
        self.append(toolbar)

        self.banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self.banner)

        columns = Gtk.Box(spacing=14, vexpand=True)
        grid_panel = theme.panel(hexpand=True, vexpand=True)
        self.count_label = theme.label("", "pl-dim")
        self.count_label.set_margin_start(14)
        self.count_label.set_margin_top(10)
        grid_panel.append(self.count_label)
        self.timeline = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=10,
                                margin_end=10, margin_bottom=10)
        grid_panel.append(theme.scroll(self.timeline))
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _t, value, _x, _y: self._upload_paths(
            [f.get_path() for f in value.get_files() if f.get_path()]) or True)
        grid_panel.add_controller(drop)
        columns.append(grid_panel)
        columns.append(self._backup_panel())
        self.append(columns)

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
            self.queue = phone_client.TransferQueue(
                self.client, os.path.join(hub.DATA_DIR, "transfer-history.json"),
                on_batch=phone_client.notify_batch)
        return self.client

    def on_show(self):
        self._render_backup()
        if self.ensure_client() is None:
            self._banner("Connect a phone to see its photos.")
            return
        self.reload()

    def _banner(self, text, permission=None):
        while (child := self.banner.get_first_child()) is not None:
            self.banner.remove(child)
        if not text:
            return
        box = Gtk.Box(spacing=10)
        alert = theme.alert(text, "warn")
        alert.set_hexpand(True)
        box.append(alert)
        if permission:
            box.append(theme.button("Ask on the phone", "phone-symbolic", css="suggested-action",
                                    on_click=lambda _b: self.page.command(
                                        {"cmd": "request_permission", "name": permission,
                                         "phone": self.page.phone()},
                                        "Tap the notification on the phone to allow it")))
        self.banner.append(box)

    # ------------------------------------------------------------- loading
    def _set_kind(self, kind):
        self.kind = kind
        self.album = None
        self.reload()

    def _album_changed(self, dropdown, _param):
        index = dropdown.get_selected()
        album = self.albums[index - 1] if index > 0 and index - 1 < len(self.albums) else None
        if album != self.album:
            self.album = album
            self.reload(keep_albums=True)

    def _searched(self, entry):
        self.query = entry.get_text().strip().casefold()
        self._render()

    def reload(self, keep_albums=False):
        client = self.ensure_client()
        if client is None:
            return
        kind, album = self.kind, self.album
        run_async(lambda: client.media_list(kind, 0, PAGE, album),
                  lambda result, error: self._loaded(result, error, keep_albums, append=False))

    def _more(self):
        kind, album, offset = self.kind, self.album, len(self.items)
        run_async(lambda: self.client.media_list(kind, offset, PAGE, album),
                  lambda result, error: self._loaded(result, error, True, append=True))

    def _loaded(self, result, error, keep_albums, append):
        if error is not None:
            self.items, self.total = [], 0
            self._banner(str(error), getattr(error, "permission", None))
            self._render()
            return
        self._banner(None)
        new = result.get("items") or []
        self.items = (self.items + new) if append else new
        self.total = result.get("total", len(self.items))
        if not keep_albums:
            albums = sorted({item.get("album") or "Camera" for item in self.items})
            self.albums = albums
            self.album_choice.set_model(Gtk.StringList.new(["All albums"] + albums))
            self.album_choice.set_selected(0)
        self._render()

    # -------------------------------------------------------------- render
    def _visible(self):
        return [item for item in self.items
                if not self.query or self.query in (item.get("name") or "").casefold()]

    def _render(self):
        while (child := self.timeline.get_first_child()) is not None:
            self.timeline.remove(child)
        self.thumb_widgets = {}
        items = self._visible()
        self.count_label.set_label(f"{len(self.items)} of {self.total} "
                                   f"{'photos' if self.kind == 'image' else 'videos'}"
                                   + (f" in {self.album}" if self.album else ""))
        if not items:
            self.timeline.append(theme.empty_state(
                "emblem-photos-symbolic", "Nothing to show",
                "Photos and videos on the phone appear here. Drop files here to add them to the phone."))
            return
        month, flow = None, None
        for item in items:
            moment = datetime.datetime.fromtimestamp(item.get("taken") or item.get("modified") or 0)
            key = (moment.year, moment.month)
            if key != month:
                month = key
                heading = theme.label(moment.strftime("%B %Y"), "pl-section-title")
                heading.set_margin_top(8)
                self.timeline.append(heading)
                flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                   min_children_per_line=3, max_children_per_line=10,
                                   column_spacing=6, row_spacing=6)
                self.timeline.append(flow)
            flow.append(self._tile(item))
        if len(self.items) < self.total:
            more = theme.button(f"Load more ({self.total - len(self.items)} left)", css="flat",
                                on_click=lambda _b: self._more())
            more.set_halign(Gtk.Align.CENTER)
            self.timeline.append(more)
        self._update_select()

    def _tile(self, item):
        key = f"{item['kind']}:{item['id']}"
        overlay = Gtk.Overlay(css_classes=["pl-thumb"] + (["pl-row-active"] if key in self.selected else []))
        picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        picture.set_size_request(132, 132)
        overlay.set_child(picture)
        if item["kind"] == "video":
            badge = Gtk.Label(label=f"▶ {int(item.get('duration') or 0) // 60}:{int(item.get('duration') or 0) % 60:02d}",
                              halign=Gtk.Align.END, valign=Gtk.Align.END, margin_end=6,
                              margin_bottom=6, css_classes=["osd", "caption"])
            overlay.add_overlay(badge)
        if self.selecting:
            check = Gtk.CheckButton(active=key in self.selected, halign=Gtk.Align.START,
                                    valign=Gtk.Align.START, margin_start=6, margin_top=6)
            check.connect("toggled", lambda c, k=key: (self.selected.add(k) if c.get_active()
                                                       else self.selected.discard(k),
                                                       self._update_select()))
            overlay.add_overlay(check)
        overlay.set_tooltip_text(f"{item.get('name')} · {hub.human_size(item.get('size'))}")
        click = Gtk.GestureClick()
        click.connect("released", lambda *_a, i=item: self._clicked(i))
        overlay.add_controller(click)
        self.thumb_widgets[key] = picture
        self._load_thumb(item, picture)
        return overlay

    def _thumb_path(self, item):
        return os.path.join(CACHE, "thumbs", f"{self.client_phone}-{item['kind']}-{item['id']}.jpg")

    def _load_thumb(self, item, picture):
        path = self._thumb_path(item)
        if os.path.exists(path):
            picture.set_filename(path)
            return
        client = self.client

        def fetch():
            data = client.thumb(item["kind"], item["id"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "wb") as handle:
                handle.write(data)
            os.replace(path + ".tmp", path)
            return path

        future = self.pool.submit(fetch)
        future.add_done_callback(lambda f: GLib.idle_add(
            lambda: (picture.set_filename(f.result()) if not f.exception() else None) and False))

    # ----------------------------------------------------------- selection
    def _toggle_select(self, button):
        self.selecting = button.get_active()
        if not self.selecting:
            self.selected.clear()
        self._render()

    def _update_select(self):
        count = len(self.selected)
        self.download_button.set_sensitive(count > 0 or not self.selecting)
        label = f"Download {count}" if count else ("Download" if self.selecting else "Download all shown")
        self.download_button.get_child().set_label(label) if isinstance(
            self.download_button.get_child(), Adw.ButtonContent) else None

    def _clicked(self, item):
        key = f"{item['kind']}:{item['id']}"
        if self.selecting:
            (self.selected.discard if key in self.selected else self.selected.add)(key)
            self._render()
            return
        Viewer(self, self._visible(), self._visible().index(item)).present()

    # -------------------------------------------------------------- actions
    def _download(self):
        if self.ensure_client() is None:
            return
        wanted = [i for i in self._visible() if not self.selecting
                  or f"{i['kind']}:{i['id']}" in self.selected]
        dest = os.path.join(hub.RECEIVED_DIR, "Gallery")
        for item in wanted:
            self.queue.add_media_download(item["kind"], item["id"], item["name"], item.get("size", 0),
                                          os.path.join(dest, item.get("album") or "Camera"))
        self.page.toast(f"Downloading {len(wanted)} item{'s' if len(wanted) != 1 else ''} to {dest}")

    def _upload(self):
        dialog = Gtk.FileDialog(title="Add photos or videos to the phone", modal=True)

        def chosen(d, result):
            try:
                files = d.open_multiple_finish(result)
            except GLib.Error:
                return
            self._upload_paths([f.get_path() for f in files if f.get_path()])

        dialog.open_multiple(self.page.window, None, chosen)

    def _upload_paths(self, paths):
        media = [p for p in paths if os.path.isfile(p) and hub.media_kind(p) in ("photo", "video")]
        if not media or self.ensure_client() is None:
            if paths:
                self.page.toast("Only photos and videos can go to the phone's gallery")
            return
        client = self.client

        def work():
            for path in media:
                client.media_upload(path)
            return len(media)

        run_async(work, lambda n, e: (self.page.toast(str(e) if e else
                                                      f"Added {n} to the phone's gallery"),
                                      self.reload()))

    # --------------------------------------------------------------- backup
    def _backup_panel(self):
        from notification_policy import load_settings
        backup = load_settings().get("photo_backup") or {}
        panel = theme.panel(width=320, vexpand=True)
        panel.append(theme.panel_header("Photo backup"))
        form = Adw.PreferencesGroup(margin_start=10, margin_end=10)
        self.backup_row = Adw.SwitchRow(title="Back up new photos automatically",
                                        subtitle="Every 30 minutes while connected")
        self.backup_row.set_active(bool(backup.get("enabled")))
        self.backup_row.connect("notify::active", self._save_backup)
        self.videos_row = Adw.SwitchRow(title="Include videos")
        self.videos_row.set_active(bool(backup.get("videos")))
        self.videos_row.connect("notify::active", self._save_backup)
        self.folder_row = Adw.ActionRow(title="Folder", subtitle=os.path.expanduser(
            backup.get("folder") or "~/Pictures/PhoneLink Backup"))
        change = theme.button("Change", css="flat", on_click=lambda _b: self._choose_folder())
        self.folder_row.add_suffix(change)
        for row in (self.backup_row, self.videos_row, self.folder_row):
            form.add(row)
        panel.append(form)
        actions = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_top=8)
        actions.append(theme.button("Back up now", "emblem-synchronizing-symbolic",
                                    css="suggested-action", on_click=lambda _b: self._backup_now()))
        actions.append(theme.button("Open folder", "folder-open-symbolic", css="flat",
                                    on_click=lambda _b: open_path(self.folder_row.get_subtitle())))
        panel.append(actions)
        self.backup_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_start=6,
                                   margin_end=6, margin_top=8, margin_bottom=8)
        panel.append(theme.scroll(self.backup_info))
        GLib.timeout_add_seconds(5, lambda: self._render_backup() or True)
        return panel

    def _save_backup(self, *_args):
        from notification_policy import load_settings, save_settings
        settings = load_settings()
        settings["photo_backup"] = {"enabled": self.backup_row.get_active(),
                                    "videos": self.videos_row.get_active(),
                                    "folder": self.folder_row.get_subtitle()}
        try:
            save_settings(settings)
        except OSError as error:
            self.page.toast(f"Could not save: {error.strerror}")

    def _choose_folder(self):
        dialog = Gtk.FileDialog(title="Backup folder", modal=True)

        def chosen(d, result):
            try:
                folder = d.select_folder_finish(result)
            except GLib.Error:
                return
            if folder and folder.get_path():
                self.folder_row.set_subtitle(folder.get_path())
                self._save_backup()

        dialog.select_folder(self.page.window, None, chosen)

    def _backup_now(self):
        self._save_backup()
        self.page.command({"cmd": "sync_now", "what": "photos"}, "Backing up new photos…")

    def _render_backup(self):
        if not self.get_mapped() and self.backup_info.get_first_child() is not None:
            return
        status = sync_engine.read_status().get("photos") or {}
        summary = sync_engine.backup_summary(folder=self.folder_row.get_subtitle())
        while (child := self.backup_info.get_first_child()) is not None:
            self.backup_info.remove(child)
        state = "Running now…" if status.get("running") else (
            f"Last run {hub.when(status.get('at'))}: {status.get('copied', 0)} new, "
            f"{status.get('duplicates', 0)} duplicates skipped"
            + (f", {status['failed']} failed" if status.get("failed") else "")
            if status.get("at") else "Not run yet")
        self.backup_info.append(theme.kv("Status", state))
        self.backup_info.append(theme.kv("Backed up", f"{summary['items']} items · "
                                                      f"{hub.human_size(summary['bytes'])}"))
        self.backup_info.append(theme.kv("Folder uses", hub.human_size(summary["folder_bytes"])))
        if status.get("error") and status.get("error") != "stopped":
            self.backup_info.append(theme.label(str(status["error"]), "pl-dim", wrap=True))
        if summary["runs"]:
            heading = theme.label("HISTORY", "pl-overline")
            heading.set_margin_top(8)
            heading.set_margin_start(10)
            self.backup_info.append(heading)
            for run in summary["runs"][:8]:
                self.backup_info.append(theme.kv(
                    hub.when(run["started"]),
                    f"{run['copied']} new · {hub.human_size(run['bytes'])}"
                    + (f" · {run['failed']} failed" if run["failed"] else ""), dim=True))


class Viewer(Adw.Window):
    """Full-size viewer with previous/next, fullscreen and slideshow."""

    def __init__(self, view, items, index):
        super().__init__(title="Phone photo", default_width=1000, default_height=720)
        self.view = view
        self.items = items
        self.index = index
        self.slideshow = None
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="", subtitle="")
        header.set_title_widget(self.title)
        for icon, tip, delta in (("go-previous-symbolic", "Previous (←)", -1),
                                 ("go-next-symbolic", "Next (→)", 1)):
            button = Gtk.Button(icon_name=icon, tooltip_text=tip)
            button.connect("clicked", lambda _b, d=delta: self.step(d))
            header.pack_start(button)
        self.play = Gtk.ToggleButton(icon_name="media-playback-start-symbolic",
                                     tooltip_text="Slideshow")
        self.play.connect("toggled", self._slideshow)
        header.pack_end(self.play)
        full = Gtk.Button(icon_name="view-fullscreen-symbolic", tooltip_text="Fullscreen (F11)")
        full.connect("clicked", lambda _b: self.unfullscreen() if self.is_fullscreen() else self.fullscreen())
        header.pack_end(full)
        save = Gtk.Button(icon_name="folder-download-symbolic", tooltip_text="Download")
        save.connect("clicked", lambda _b: self._save())
        header.pack_end(save)
        toolbar.add_top_bar(header)
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True)
        self.spinner = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.spinner.set_size_request(48, 48)
        overlay = Gtk.Overlay(child=self.picture)
        overlay.add_overlay(self.spinner)
        toolbar.set_content(overlay)
        self.set_content(toolbar)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        self.connect("close-request", lambda *_a: self._stop_slideshow() or False)
        self.show_item()

    def _key(self, _c, keyval, _code, _state):
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            self.step(-1 if keyval == Gdk.KEY_Left else 1)
            return True
        if keyval == Gdk.KEY_F11:
            self.unfullscreen() if self.is_fullscreen() else self.fullscreen()
            return True
        if keyval == Gdk.KEY_Escape and self.is_fullscreen():
            self.unfullscreen()
            return True
        return False

    def step(self, delta):
        self.index = (self.index + delta) % len(self.items)
        self.show_item()

    def show_item(self):
        item = self.items[self.index]
        self.title.set_title(item.get("name") or "")
        taken = datetime.datetime.fromtimestamp(item.get("taken") or 0).strftime("%d %b %Y %H:%M")
        self.title.set_subtitle(f"{self.index + 1} of {len(self.items)} · {item.get('album')} · {taken}"
                                f" · {item.get('width')}×{item.get('height')}")
        path = os.path.join(CACHE, "media", f"{self.view.client_phone}-{item['kind']}-{item['id']}"
                            f"{os.path.splitext(item.get('name') or '')[1]}")
        thumb = self.view._thumb_path(item)
        if os.path.exists(thumb):
            self.picture.set_filename(thumb)
        if os.path.exists(path):
            self._show_file(item, path)
            return
        self.spinner.set_visible(True)
        client = self.view.client
        wanted = self.index

        def fetch():
            if client.via() == "bluetooth":
                # No shared network: a big preview over Bluetooth instead of starting
                # Wi-Fi Direct for every photo looked at. Download gets the full file.
                preview = os.path.join(CACHE, "thumbs", f"{self.view.client_phone}-{item['kind']}"
                                                         f"-{item['id']}-1280.jpg")
                if not os.path.exists(preview):
                    data = client.preview(item["kind"], item["id"])
                    os.makedirs(os.path.dirname(preview), exist_ok=True)
                    with open(preview + ".tmp", "wb") as handle:
                        handle.write(data)
                    os.replace(preview + ".tmp", preview)
                return preview, True
            os.makedirs(os.path.dirname(path), exist_ok=True)
            client.download("media/file", {"kind": item["kind"], "id": item["id"]}, path)
            return path, False

        run_async(fetch, lambda r, e: self._fetched(wanted, item, r, e))

    def _fetched(self, wanted, item, result, error):
        if wanted != self.index:
            return
        self.spinner.set_visible(False)
        if error:
            self.title.set_subtitle(str(error))
            return
        path, preview = result
        if preview:
            self.picture.set_filename(path)
            self.title.set_subtitle(self.title.get_subtitle()
                                    + " · Preview over Bluetooth (Download for the full file)")
            return
        self._show_file(item, path)

    def _show_file(self, item, path):
        self.spinner.set_visible(False)
        if item["kind"] == "video":
            open_path(path)       # the system video player plays it
            return
        self.picture.set_filename(path)

    def _save(self):
        item = self.items[self.index]
        self.view.queue.add_media_download(item["kind"], item["id"], item["name"], item.get("size", 0),
                                           os.path.join(hub.RECEIVED_DIR, "Gallery",
                                                        item.get("album") or "Camera"))
        self.view.page.toast(f"Downloading {item['name']}")

    def _slideshow(self, button):
        if button.get_active():
            self.slideshow = GLib.timeout_add_seconds(3, lambda: self.step(1) or True)
        else:
            self._stop_slideshow()

    def _stop_slideshow(self):
        if self.slideshow:
            GLib.source_remove(self.slideshow)
            self.slideshow = None
