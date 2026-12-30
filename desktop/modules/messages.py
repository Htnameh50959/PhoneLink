"""Messages: the phone's SMS chats, to read and answer here.

Nothing is kept on this computer: the page asks the phone (PhoneApi's sms/…) each time. Reading SMS
needs the second phone app, NotifyBridge-messages.apk (android/app/src/sms/AndroidManifest.xml).
"""

import datetime
import re
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import theme  # noqa: E402
from workspaces import Page  # noqa: E402

RELOAD_S = 20       # while the page is open; the phone also shows new ones as notifications
SEND_TIMEOUT_S = 45     # the phone itself waits up to 20 s for the network


def when(ms, now=None):
    """A message's time, as short as it can be said."""
    then = datetime.datetime.fromtimestamp(ms / 1000)
    now = now or datetime.datetime.now()
    if then.date() == now.date():
        return then.strftime("%H:%M")
    if then.date() == now.date() - datetime.timedelta(days=1):
        return "Yesterday"
    return then.strftime("%d %b" if then.year == now.year else "%d %b %Y")


def can_answer(address):
    """Banks and shops write from a name, like AD-HDFCBK: there is nobody to answer."""
    return bool(re.fullmatch(r"\+?[0-9 ()./-]{3,24}", (address or "").strip()))


def matches(thread, query):
    return query.casefold() in f"{thread.get('name')} {thread.get('address')} {thread.get('text')}".casefold()


def problem_text(error):
    if getattr(error, "status", None) == 404:
        return "Update PhoneLink on the phone: SMS chats need phone app 1.11 or newer."
    return str(error)


class MessagesPage(Page):
    """Conversations on the left, the chosen one on the right."""

    module_id = "messages"

    def __init__(self, window):
        super().__init__(window, "Messages", "Read and answer your phone's SMS here.")
        self.threads, self.open, self.shown = [], None, None
        self.loaded_at, self.loading, self.sending = 0, False, False
        self.of = self.client = None

        left = theme.panel(vexpand=True, width=320)
        bar = Gtk.Box(spacing=6)
        bar.append(theme.button(icon_name="list-add-symbolic", css="flat", tooltip="New message",
                                on_click=lambda _b: self._new()))
        bar.append(theme.button(icon_name="view-refresh-symbolic", css="flat", tooltip="Refresh",
                                on_click=lambda _b: self._load()))
        left.append(theme.panel_header("Chats", bar))
        self.search = Gtk.SearchEntry(placeholder_text="Search", margin_start=12, margin_end=12, margin_bottom=8)
        self.search.connect("search-changed", lambda _e: self._fill())
        left.append(self.search)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                            margin_start=6, margin_end=6, margin_bottom=8)
        left.append(theme.scroll(self.list))

        right = theme.panel(vexpand=True, hexpand=True)
        head = Gtk.Box(spacing=8, css_classes=["pl-panel-head"])
        self.title = theme.label("", "pl-section-title")
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        head.append(self.title)
        self.number = Gtk.Entry(placeholder_text="Phone number", hexpand=True, visible=False)
        head.append(self.number)
        right.append(head)
        self.bubbles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                               margin_start=16, margin_end=16, margin_top=8, margin_bottom=8)
        self.scroller = theme.scroll(self.bubbles)
        right.append(self.scroller)
        self.bar = Gtk.Box(spacing=8, margin_start=14, margin_end=14, margin_top=8, margin_bottom=14)
        self.entry = Gtk.Entry(placeholder_text="Text message", hexpand=True, max_length=1600)
        self.entry.connect("activate", lambda _e: self._send())
        self.send = theme.button("Send", "mail-send-symbolic", css="suggested-action", on_click=lambda _b: self._send())
        self.bar.append(self.entry)
        self.bar.append(self.send)
        right.append(self.bar)

        self.chats = Gtk.Box(spacing=14, vexpand=True)
        self.chats.append(left)
        self.chats.append(right)
        self.notice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, visible=False)
        self.body.append(self.chats)
        self.body.append(self.notice)
        self._show_thread(None)

    # ---------------------------------------------------------------- phone
    def on_show(self):
        self._load()

    def on_tick(self, _data):
        if self.phone() != self.of or time.monotonic() - self.loaded_at > RELOAD_S:
            self._load()

    def _client(self):
        import phone_client
        phone = self.phone()
        if self.client is None or self.client[0] != phone:      # it remembers how it reached the phone
            self.client = (phone, phone_client.PhoneClient(phone) if phone else None)
        return self.client[1]

    def _load(self):
        phone = self.phone()
        if phone != self.of:        # never one phone's chats under another's name
            self.of, self.threads = phone, []
            self._show_thread(None)
        elif self.loading:
            return
        client = self._client()
        self.loaded_at = time.monotonic()
        if client is None:
            self._say("No phone connected", "Connect a phone to see its messages.")
            return
        self.loading = True
        from modules.phone_files import run_async

        def done(threads, error):
            self.loading = False
            if phone != self.of:
                return
            if error is not None:
                if not self.threads or getattr(error, "permission", None):
                    self._say("No messages from the phone", problem_text(error), getattr(error, "permission", None))
                return      # a lost connection: keep what's shown
            self._say(None)
            if threads != self.threads or not threads:
                self.threads = threads
                self._fill()
            if self.open and self.open.get("id") is not None:
                self._load_messages()
        run_async(lambda: client.call("GET", "sms/threads")["threads"], done)

    def _load_messages(self):
        thread, client = self.open, self._client()
        if client is None:
            return
        from modules.phone_files import run_async

        def done(messages, error):
            if self.open is not thread:
                return
            if error is not None:
                if self.shown is None:
                    self._bubbles_text(problem_text(error))
                return
            if messages != self.shown:
                self.shown = messages
                self._fill_messages()
        run_async(lambda: client.call("GET", "sms/messages", {"thread": thread["id"]})["messages"], done)

    # ----------------------------------------------------------------- show
    def _say(self, title, text="", permission=None):
        """Instead of the chats, why there are none."""
        while (child := self.notice.get_first_child()) is not None:
            self.notice.remove(child)
        self.notice.set_visible(title is not None)
        self.chats.set_visible(title is None)
        if title is None:
            return
        ask = theme.button("Ask the phone for SMS access", "phone-symbolic", css="suggested-action",
                           on_click=lambda _b: self.command(
                               {"cmd": "request_permission", "name": permission, "phone": self.phone()},
                               "Tap the notification on the phone")) if permission else None
        self.notice.append(theme.empty_state("mail-unread-symbolic", title, text, ask))

    def _fill(self):
        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)
        found = [t for t in self.threads if matches(t, self.search.get_text().strip())]
        for thread in found:
            self.list.append(self._thread_row(thread))
        if not found:
            self.list.append(theme.empty_state("mail-unread-symbolic", "No chats", "SMS on the phone appear here."))

    def _thread_row(self, thread):
        chosen = self.open is not None and self.open.get("id") == thread["id"]
        top = Gtk.Box(spacing=6)
        name = theme.label(thread["name"] or thread["address"] or "Unknown", "pl-strong" if thread["unread"] else None)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        top.append(name)
        if thread["unread"]:
            top.append(theme.pill(str(thread["unread"]), "accent"))
        top.append(theme.label(when(thread["date"]), "pl-dim"))
        text = theme.label(("You: " if thread["mine"] else "") + " ".join(thread["text"].split()), "pl-dim")
        text.set_ellipsize(Pango.EllipsizeMode.END)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.append(top)
        box.append(text)
        button = Gtk.Button(child=box, css_classes=["flat", "pl-row"] + (["pl-row-active"] if chosen else []))
        button.connect("clicked", lambda _b: self._show_thread(thread))
        return button

    def _new(self):
        self._show_thread({"id": None, "name": "", "address": "", "text": ""})
        self.number.grab_focus()

    def _show_thread(self, thread):
        self.open, self.shown = thread, None
        fresh = thread is not None and thread["id"] is None
        self.number.set_visible(fresh)
        self.number.set_text("")
        self.entry.set_text("")
        self.title.set_label("" if thread is None else "To" if fresh else thread["name"] or thread["address"])
        self.title.set_tooltip_text(None if thread is None else thread["address"])
        self.bar.set_visible(thread is not None and (fresh or can_answer(thread["address"])))
        self._bubbles_text("Choose a chat" if thread is None else "" if fresh else "Loading…")
        self._fill()
        if thread is not None and not fresh:
            self._load_messages()
            self.entry.grab_focus()

    def _bubbles_text(self, text):
        while (child := self.bubbles.get_first_child()) is not None:
            self.bubbles.remove(child)
        if text:
            label = theme.label(text, "pl-dim", wrap=True)
            label.set_halign(Gtk.Align.CENTER)
            label.set_margin_top(40)
            self.bubbles.append(label)

    def _fill_messages(self):
        self._bubbles_text("" if self.shown else "No text messages here. Pictures and group chats stay on the phone.")
        day = None
        for message in self.shown:
            date = datetime.datetime.fromtimestamp(message["date"] / 1000)
            if date.date() != day:
                day = date.date()
                label = theme.label(date.strftime("%A, %d %B %Y"), "pl-overline")
                label.set_halign(Gtk.Align.CENTER)
                self.bubbles.append(label)
            text = theme.label(message["text"], wrap=True, selectable=True)
            text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            text.set_max_width_chars(56)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                          css_classes=["pl-bubble", "pl-bubble-mine" if message["mine"] else "pl-bubble-theirs"])
            box.append(text)
            box.append(theme.label(date.strftime("%H:%M") + (" · not sent" if message["failed"] else ""), "pl-bubble-time"))
            box.set_halign(Gtk.Align.END if message["mine"] else Gtk.Align.START)
            self.bubbles.append(box)

        def down():
            adjustment = self.scroller.get_vadjustment()
            adjustment.set_value(adjustment.get_upper())
            return False
        GLib.timeout_add(80, down)      # after the new ones have their height

    # ----------------------------------------------------------------- send
    def _send(self):
        text, client = self.entry.get_text().strip(), self._client()
        if not text or self.sending or self.open is None:
            return
        thread = self.open
        to = thread["address"] if thread["id"] is not None else self.number.get_text().strip()
        if not can_answer(to):
            self.toast("Type a phone number first")
            return
        if client is None:
            self.toast("Connect a phone first")
            return
        self.sending = True
        self.send.set_sensitive(False)
        from modules.phone_files import run_async

        def done(_answer, error):
            self.sending = False
            self.send.set_sensitive(True)
            if error is not None:
                self.toast(problem_text(error))     # the text stays in the box; never sent twice by itself
                return
            self.toast("Sent")
            if self.open is thread:
                self.entry.set_text("")
                if thread["id"] is None:
                    self._show_thread(None)
            self._load()
        run_async(lambda: client.call("POST", "sms/send", payload={"address": to, "text": text},
                                      timeout=SEND_TIMEOUT_S), done)
