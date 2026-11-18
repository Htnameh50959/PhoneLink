"""Desktop notification actions and their corresponding phone commands."""

import subprocess
import threading
from urllib.parse import urlsplit

import dbus


class NotificationPopups:
    def __init__(self, send, log, settings):
        self.send = send
        self.log = log
        self.settings = settings
        self.lock = threading.RLock()
        self.ids = {}
        self.by_id = {}
        self.action_invoked_ids = set()
        self.bus = dbus.SessionBus()
        self.interface = dbus.Interface(
            self.bus.get_object("org.freedesktop.Notifications", "/org/freedesktop/Notifications"),
            "org.freedesktop.Notifications",
        )
        self.bus.add_signal_receiver(
            self._action_invoked,
            signal_name="ActionInvoked",
            dbus_interface="org.freedesktop.Notifications",
            bus_name="org.freedesktop.Notifications",
        )
        self.bus.add_signal_receiver(
            self._notification_closed,
            signal_name="NotificationClosed",
            dbus_interface="org.freedesktop.Notifications",
            bus_name="org.freedesktop.Notifications",
        )

    def show(self, note, phone, icon="phone"):
        key = str(note.get("key") or "")
        identity = (phone, key)
        actions = []
        action_map = {}
        if note.get("canDismiss", True):
            actions.extend(("dismiss", "Dismiss"))
            action_map["dismiss"] = ("phone", "dismiss")
        if note.get("canOpen"):
            actions.extend(("default", "Open on phone"))
            action_map["default"] = ("phone", "open")
            actions.extend(("open", "Open on phone"))
            action_map["open"] = ("phone", "open")
        canned_replies = self.settings().get("canned_replies") or []
        if note.get("canReply") and isinstance(canned_replies, list):
            for index, reply in enumerate(canned_replies):
                reply = " ".join(str(reply).split())[:80]
                if not reply:
                    continue
                action_id = f"reply{index}"
                actions.extend((action_id, reply))
                action_map[action_id] = ("phone", "reply", reply)

        link = note.get("url")
        try:
            parsed_link = urlsplit(str(link or ""))
        except ValueError:
            parsed_link = None
        if parsed_link and parsed_link.scheme in ("http", "https") and parsed_link.netloc:
            actions.extend(("open_link", "Open link on PC"))
            action_map["open_link"] = ("pc", "open_link", link)

        app = str(note.get("app") or note.get("package") or "Phone")
        title = str(note.get("title") or app)
        summary = title if title == app else f"{app} · {title}"
        body = str(note.get("text") or "")[:1000]
        with self.lock:
            replace_id = self.ids.get(identity, 0)
        try:
            notification_id = int(self.interface.Notify(
                f"{app} (phone)", dbus.UInt32(replace_id), icon,
                summary, body, actions, dbus.Dictionary({}, signature="sv"), 10_000,
            ))
        except dbus.DBusException as error:
            self.log(f"Desktop notification failed: {error.get_dbus_message()}")
            return False
        with self.lock:
            old_id = self.ids.get(identity)
            if old_id is not None and old_id != notification_id:
                self.by_id.pop(old_id, None)
            self.ids[identity] = notification_id
            self.by_id[notification_id] = (identity, action_map)
        return True

    def close(self, phone, key):
        with self.lock:
            notification_id = self.ids.pop((phone, str(key)), None)
            if notification_id is not None:
                self.by_id.pop(notification_id, None)
        if notification_id is None:
            return
        try:
            self.interface.CloseNotification(dbus.UInt32(notification_id))
        except dbus.DBusException as error:
            self.log(f"Couldn't dismiss desktop notification: {error.get_dbus_message()}")

    def _action_invoked(self, notification_id, action_id):
        with self.lock:
            notification_id = int(notification_id)
            entry = self.by_id.get(notification_id)
        if not entry:
            return
        identity, action_map = entry
        action = action_map.get(str(action_id))
        if not action:
            return
        with self.lock:
            self.action_invoked_ids.add(notification_id)
        _, command, *values = action
        if command == "open_link":
            try:
                subprocess.Popen(["xdg-open", values[0]])
            except OSError as error:
                self.log(f"Couldn't open notification link: {error}")
            return
        message = {"type": "notification_action", "key": identity[1], "action": command}
        if values:
            message["text"] = values[0]
        if not self.send(message, identity[0]):
            self.log(f"Couldn't send notification action to {identity[0]}: phone is disconnected")

    def _notification_closed(self, notification_id, reason):
        notification_id = int(notification_id)
        with self.lock:
            entry = self.by_id.pop(notification_id, None)
            invoked = notification_id in self.action_invoked_ids
            self.action_invoked_ids.discard(notification_id)
            if entry and self.ids.get(entry[0]) == notification_id:
                self.ids.pop(entry[0], None)
        if entry and int(reason) == 2 and not invoked:
            identity, _actions = entry
            if not self.send({"type": "notification_action", "key": identity[1], "action": "dismiss"},
                             identity[0]):
                self.log(f"Couldn't sync dismissed notification to {identity[0]}: phone is disconnected")
