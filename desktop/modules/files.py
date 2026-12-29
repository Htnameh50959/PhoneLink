"""File EasyShare: what the phone has sent, and what is moving right now."""

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

import hub  # noqa: E402
import theme  # noqa: E402
from workspaces import (  # noqa: E402
    Page, confirm, list_row, open_path, reveal_path,
)

try:  # thumbnails are optional: the page still works without GdkPixbuf
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
except (ValueError, ImportError):  # pragma: no cover - depends on the system
    GdkPixbuf = None

KINDS = (
    ("all", "All files", "folder-symbolic"),
    ("photo", "Photos", "image-x-generic-symbolic"),
    ("video", "Videos", "video-x-generic-symbolic"),
    ("audio", "Audio", "audio-x-generic-symbolic"),
    ("document", "Documents", "x-office-document-symbolic"),
)


class FilesPage(Page):
    module_id = "files"

    def __init__(self, window):
        super().__init__(
            window,
            "File EasyShare",
            "Browse and manage the phone's storage, and everything it has sent here.",
            suffix=theme.button("Send files to phone", "document-send-symbolic",
                                css="suggested-action",
                                on_click=lambda _b: self.window.send_files()),
        )
        self.kind = "all"
        self.sort = "newest"
        self.view = "list"
        self.query = ""

        toolbar = Gtk.Box(spacing=8, css_classes=["pl-toolbar"])
        self.search = Gtk.SearchEntry(placeholder_text="Search received files", hexpand=True)
        self.search.connect("search-changed", self._searched)
        toolbar.append(self.search)

        self.sort_combo = Gtk.ComboBoxText(tooltip_text="Sort")
        for key, label in (("newest", "Newest first"), ("name", "Name"), ("size", "Largest first")):
            self.sort_combo.append(key, label)
        self.sort_combo.set_active_id("newest")
        self.sort_combo.connect("changed", self._sorted)
        toolbar.append(self.sort_combo)

        self.view_button = theme.button(icon_name="view-grid-symbolic", css="flat",
                                        tooltip="Switch to grid view",
                                        on_click=self._toggle_view)
        toolbar.append(self.view_button)
        toolbar.append(theme.button(icon_name="view-refresh-symbolic", css="flat",
                                    tooltip="Refresh",
                                    on_click=lambda _b: self.refresh()))
        toolbar.append(theme.button(icon_name="folder-open-symbolic", css="flat",
                                    tooltip="Open the received folder",
                                    on_click=lambda _b: self._open_folder()))
        self.body.append(toolbar)

        columns = Gtk.Box(spacing=16, vexpand=True)

        left = theme.panel(width=224, vexpand=True)
        left.append(theme.panel_header("Library"))
        self.kind_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                                 margin_start=6, margin_end=6, margin_bottom=10)
        left.append(self.kind_list)
        columns.append(left)

        centre = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, hexpand=True)
        self.crumbs = theme.label(hub.RECEIVED_DIR, "pl-crumb", selectable=True)
        self.crumbs.set_ellipsize(1)  # start: keep the folder name, drop the prefix
        centre.append(self.crumbs)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        centre.append(theme.scroll(self.content))
        columns.append(centre)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        right.set_size_request(290, -1)
        transfer = theme.panel()
        transfer.append(theme.panel_header("Transfer"))
        self.transfer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                                    margin_start=14, margin_end=14, margin_bottom=14)
        transfer.append(self.transfer_box)
        right.append(transfer)

        usage = theme.panel()
        usage.append(theme.panel_header("Received storage"))
        self.usage_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                                 margin_start=6, margin_end=6, margin_bottom=10)
        usage.append(self.usage_box)
        right.append(usage)
        columns.append(right)

        self.body.append(columns)

        # Two views: the phone's own storage (default) and what it sent here.
        received = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, vexpand=True)
        while (child := self.body.get_first_child()) is not None:
            self.body.remove(child)
            received.append(child)
        from modules.phone_files import PhoneStorageView
        self.phone_view = PhoneStorageView(self)
        self.views = Adw.ViewStack(vexpand=True)
        self.views.add_titled_with_icon(self.phone_view, "phone", "Phone storage", "phone-symbolic")
        self.views.add_titled_with_icon(received, "received", "Received on this PC",
                                        "folder-download-symbolic")
        self.views.connect("notify::visible-child-name", lambda *_a: self.on_show())
        switcher = Adw.ViewSwitcher(stack=self.views, policy=Adw.ViewSwitcherPolicy.WIDE,
                                    halign=Gtk.Align.START)
        self.body.append(switcher)
        self.body.append(self.views)
        self.refresh()
        self.on_tick(hub.status())

    def on_show(self):
        if self.views.get_visible_child_name() == "phone":
            self.phone_view.on_show()
        else:
            self.refresh()

    # -------------------------------------------------------------- controls
    def _searched(self, entry):
        self.query = entry.get_text().strip().casefold()
        self.refresh()

    def _sorted(self, combo):
        self.sort = combo.get_active_id() or "newest"
        self.refresh()

    def _toggle_view(self, _button):
        self.view = "grid" if self.view == "list" else "list"
        self.view_button.set_icon_name("view-list-symbolic" if self.view == "grid"
                                       else "view-grid-symbolic")
        self.refresh()

    def _open_folder(self):
        os.makedirs(hub.RECEIVED_DIR, exist_ok=True)
        if not open_path(hub.RECEIVED_DIR):
            self.toast("No application can open the folder")

    # ------------------------------------------------------------------ data
    def refresh(self):
        files = hub.received_files()
        counted = {kind: 0 for kind, _label, _icon in KINDS}
        counted["all"] = len(files)
        sizes = {kind: 0 for kind, _label, _icon in KINDS}
        for item in files:
            kind = hub.media_kind(item["name"])
            counted[kind] = counted.get(kind, 0) + 1
            sizes[kind] = sizes.get(kind, 0) + item["size"]
            sizes["all"] += item["size"]

        self._fill_kinds(counted)
        self._fill_usage(files, counted, sizes)

        shown = [item for item in files
                 if (self.kind == "all" or hub.media_kind(item["name"]) == self.kind)]
        if self.query:
            shown = [item for item in shown if self.query in item["name"].casefold()]
        if self.sort == "name":
            shown.sort(key=lambda item: item["name"].casefold())
        elif self.sort == "size":
            shown.sort(key=lambda item: item["size"], reverse=True)

        while (child := self.content.get_first_child()) is not None:
            self.content.remove(child)
        if not shown:
            self.content.append(theme.empty_state(
                "folder-download-symbolic", "Nothing here yet",
                "Send a file from the phone with Share → PhoneLink; it appears here as "
                "soon as it arrives."))
            return
        if self.view == "grid":
            self.content.append(self._grid(shown))
        else:
            for item in shown:
                self.content.append(self._row(item))

    def _fill_kinds(self, counted):
        while (child := self.kind_list.get_first_child()) is not None:
            self.kind_list.remove(child)
        for kind, label, icon in KINDS:
            active = kind == self.kind
            button = Gtk.Button(css_classes=["pl-row"] + (["pl-row-active"] if active else []))
            content = Gtk.Box(spacing=10)
            content.append(Gtk.Image(icon_name=icon, pixel_size=16))
            content.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            content.append(Gtk.Label(label=str(counted.get(kind, 0)), css_classes=["pl-dim"]))
            button.set_child(content)
            button.connect("clicked", lambda _b, k=kind: self._set_kind(k))
            self.kind_list.append(button)

    def _set_kind(self, kind):
        self.kind = kind
        self.refresh()

    def _fill_usage(self, files, counted, sizes):
        while (child := self.usage_box.get_first_child()) is not None:
            self.usage_box.remove(child)
        if not files:
            self.usage_box.append(theme.label("Nothing received yet", "pl-dim"))
            return
        for kind, label, icon in KINDS[1:]:
            if not counted.get(kind):
                continue
            self.usage_box.append(list_row(
                label, f"{counted[kind]} file(s) · {hub.human_size(sizes.get(kind, 0))}",
                icon, "accent"))
        self.usage_box.append(theme.separator())
        self.usage_box.append(list_row(
            "Total", f"{len(files)} file(s) · {hub.human_size(sizes.get('all', 0))}",
            "drive-harddisk-symbolic", "good"))

    # ------------------------------------------------------------------ items
    def _row(self, item):
        row = Gtk.Box(spacing=12, css_classes=["pl-row"])
        kind = hub.media_kind(item["name"])
        icon = {"photo": "image-x-generic-symbolic", "video": "video-x-generic-symbolic",
                "audio": "audio-x-generic-symbolic"}.get(kind, "x-office-document-symbolic")
        row.append(theme.icon_tile(icon, "accent", 18, 34))

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        text.append(Gtk.Label(label=item["name"], xalign=0, ellipsize=3))
        text.append(Gtk.Label(
            label=f"{hub.human_size(item['size'])} · {hub.when(_iso(item['mtime']))}",
            xalign=0, css_classes=["pl-dim"]))
        row.append(text)

        row.append(theme.button(icon_name="document-open-symbolic", css="flat",
                                tooltip="Open",
                                on_click=lambda _b, p=item["path"]: self._open(p)))
        row.append(theme.button(icon_name="folder-open-symbolic", css="flat",
                                tooltip="Show in folder",
                                on_click=lambda _b, p=item["path"]: reveal_path(p)
                                or self.toast("Could not open the containing folder")))
        row.append(theme.button(icon_name="edit-copy-symbolic", css="flat",
                                tooltip="Copy path",
                                on_click=lambda _b, p=item["path"]: self._copy(p)))
        row.append(theme.button(icon_name="user-trash-symbolic", css="flat",
                                tooltip="Delete from this computer",
                                on_click=lambda _b, i=item: self._delete(i)))
        return row

    def _grid(self, files):
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=12,
                           row_spacing=12, max_children_per_line=5,
                           min_children_per_line=2, homogeneous=True,
                           margin_top=4, margin_bottom=12)
        for item in files:
            card = Gtk.Button(css_classes=["pl-quick"])
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.append(self._thumb(item))
            name = Gtk.Label(label=item["name"], wrap=True, max_width_chars=18,
                             justify=Gtk.Justification.CENTER, ellipsize=3)
            box.append(name)
            box.append(Gtk.Label(label=hub.human_size(item["size"]), css_classes=["pl-dim"]))
            card.set_child(box)
            card.connect("clicked", lambda _b, p=item["path"]: self._open(p))
            flow.append(card)
        return flow

    def _thumb(self, item):
        frame = Gtk.Box(css_classes=["pl-thumb"], width_request=140, height_request=100,
                        valign=Gtk.Align.CENTER)
        texture = _texture_for(item["path"])
        if texture is not None:
            picture = Gtk.Picture(paintable=texture, content_fit=Gtk.ContentFit.COVER,
                                  hexpand=True, vexpand=True, can_shrink=True)
            picture.set_size_request(140, 100)
            frame.append(picture)
        else:
            kind = hub.media_kind(item["name"])
            icon = {"photo": "image-x-generic-symbolic", "video": "video-x-generic-symbolic",
                    "audio": "audio-x-generic-symbolic"}.get(kind, "x-office-document-symbolic")
            frame.append(Gtk.Image(icon_name=icon, pixel_size=30, hexpand=True,
                                   vexpand=True, opacity=0.6))
        return frame

    # ---------------------------------------------------------------- actions
    def _open(self, path):
        if not open_path(path):
            self.toast("No application is registered for this file")

    def _copy(self, path):
        ok, error = hub.clip_write(path)
        self.toast("Path copied" if ok else error)

    def _delete(self, item):
        def remove():
            try:
                os.remove(item["path"])
            except OSError as error:
                self.toast(f"Could not delete: {error.strerror}")
                return
            self.toast(f"Deleted {item['name']}")
            self.refresh()

        confirm(self.window, "Delete this file?",
               f"{item['name']} is removed from this computer. It stays on the phone.",
               remove)

    # ------------------------------------------------------------------- tick
    def on_tick(self, data):
        while (child := self.transfer_box.get_first_child()) is not None:
            self.transfer_box.remove(child)
        progress = data.get("progress")
        if not progress:
            self.transfer_box.append(theme.label("No transfer running", "pl-dim"))
            self.transfer_box.append(theme.label(
                "Send files with the button above, or share from the phone.", "pl-dim",
                wrap=True))
            return
        total = progress.get("total") or 0
        done = progress.get("done") or 0
        fraction = done / total if total else 0.0
        direction = "To phone" if progress.get("direction") == "send" else "From phone"
        heading = "Finished" if progress.get("finished") else direction
        self.transfer_box.append(theme.label(heading, "pl-section-title"))
        self.transfer_box.append(theme.label(
            f"{int(fraction * 100)}% · {progress.get('files', 1)} file(s)", "pl-dim"))
        self.transfer_box.append(theme.meter(fraction))
        self.transfer_box.append(theme.label(
            f"{progress.get('speed') or '—'}"
            + (f" · about {progress['seconds_left']} s left"
               if progress.get("seconds_left") else ""), "pl-dim"))
        if not progress.get("finished"):
            self.transfer_box.append(theme.button(
                "Cancel transfer", css="destructive-action",
                on_click=lambda _b: self.command({"cmd": "cancel_transfer"},
                                                 "Transfer cancelled")))


def _iso(mtime):
    import datetime

    return datetime.datetime.fromtimestamp(mtime).isoformat(timespec="seconds")


def _texture_for(path):
    if GdkPixbuf is None or hub.media_kind(path) != "photo":
        return None
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 280, 200, True)
    except Exception:  # noqa: BLE001 - a broken picture must not break the page
        return None
    try:
        from gi.repository import Gdk

        return Gdk.Texture.new_for_pixbuf(pixbuf)
    except Exception:  # noqa: BLE001
        return None
