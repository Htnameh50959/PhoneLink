"""A stand-in for the phone's PhoneApi (android …/PhoneApi.java) for tests.

Implements the same routes, status codes and resume semantics over a temporary
folder, so the desktop client, transfer queue and sync engines are exercised
against the real protocol without a phone.
"""

import hashlib
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "k" * 64


class FakePhone:
    def __init__(self, root):
        self.root = os.path.realpath(root)
        self.events = []
        self.media = []         # {"id","kind","name","album","size","taken","data"}
        self.permissions = {"files": True, "media": True, "calendar": True, "sms": True}
        self.sms = []           # {"thread", "address", "name", "text", "date", "mine"}
        self.requests = []
        handler = self._handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def endpoint(self):
        return {"base": f"http://127.0.0.1:{self.port}/api/notifybridge/v1/phone/", "key": KEY}

    def close(self):
        self.server.shutdown()

    def resolve(self, relative):
        path = os.path.realpath(os.path.join(self.root, (relative or "").lstrip("/")))
        if path != self.root and not path.startswith(self.root + os.sep):
            return None
        return path

    def _handler(self):
        phone = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _reply(self, code, body=None, raw=None, extra=None):
                data = raw if raw is not None else json.dumps(body or {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json" if raw is None
                                 else "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

            def _route(self, method):
                parsed = urllib.parse.urlsplit(self.path)
                q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                route = parsed.path.split("/phone/", 1)[-1]
                phone.requests.append((method, route, q))
                if q.get("key") != KEY:
                    return self._reply(403, {"message": "Not allowed"})
                area = route.split("/")[0]
                need = {"files": "files", "media": "media", "calendar": "calendar", "sms": "sms"}.get(area)
                if need and not phone.permissions.get(need):
                    self._body()
                    return self._reply(403, {"message": "Permission", "permission": need})
                handler = getattr(self, "r_" + route.replace("/", "_"), None)
                if handler is None:
                    return self._reply(404, {"message": "Unknown request"})
                handler(q)

            # files
            def r_files_list(self, q):
                path = phone.resolve(q.get("path"))
                if not path or not os.path.isdir(path):
                    return self._reply(404, {"message": "No such folder"})
                entries = []
                for name in sorted(os.listdir(path)):
                    if name.endswith(".phonelink-part") or name.startswith("."):
                        continue
                    full = os.path.join(path, name)
                    entries.append({"name": name, "dir": os.path.isdir(full),
                                    "size": 0 if os.path.isdir(full) else os.path.getsize(full),
                                    "mtime": int(os.path.getmtime(full))})
                self._reply(200, {"path": os.path.relpath(path, phone.root).replace(".", "", 1)
                                  if path != phone.root else "", "entries": entries})

            def r_files_get(self, q):
                path = phone.resolve(q.get("path"))
                if not path or not os.path.isfile(path):
                    return self._reply(404, {"message": "No such file"})
                offset = int(q.get("offset") or 0)
                with open(path, "rb") as handle:
                    data = handle.read()
                size = len(data)
                offset = offset if 0 <= offset <= size else 0
                self._reply(200, raw=data[offset:], extra={"X-Size": str(size),
                                                           "X-Offset": str(offset)})

            def r_files_hash(self, q):
                path = phone.resolve(q.get("path"))
                if not path or not os.path.isfile(path):
                    return self._reply(404, {"message": "No such file"})
                with open(path, "rb") as handle:
                    self._reply(200, {"sha256": hashlib.sha256(handle.read()).hexdigest()})

            def r_files_put(self, q):
                folder = phone.resolve(q.get("dir"))
                body = self._body()
                if not folder or not os.path.isdir(folder):
                    return self._reply(404, {"message": "No such folder"})
                name, size, offset = q["name"], int(q["size"]), int(q.get("offset") or 0)
                part = os.path.join(folder, name + ".phonelink-part")
                target = os.path.join(folder, name)
                if offset == 0:
                    if os.path.exists(target) and q.get("conflict") == "skip":
                        return self._reply(200, {"complete": True, "skipped": True, "name": name})
                    if os.path.exists(part):
                        os.remove(part)
                elif not os.path.exists(part) or os.path.getsize(part) != offset:
                    return self._reply(409, {"message": "Resume offset does not match",
                                             "offset": os.path.getsize(part) if os.path.exists(part) else 0})
                with open(part, "ab") as handle:
                    handle.write(body)
                if os.path.getsize(part) >= size:
                    if os.path.exists(target) and q.get("conflict") != "overwrite":
                        stem, ext = os.path.splitext(name)
                        index = 1
                        while os.path.exists(target):
                            target = os.path.join(folder, f"{stem} ({index}){ext}")
                            index += 1
                    os.replace(part, target)
                    return self._reply(200, {"complete": True, "name": os.path.basename(target)})
                self._reply(200, {"complete": False, "received": os.path.getsize(part)})

            def r_files_mkdir(self, q):
                folder = phone.resolve(q.get("path"))
                made = os.path.join(folder, q["name"])
                if os.path.exists(made):
                    return self._reply(409, {"message": "exists"})
                os.mkdir(made)
                self._reply(200, {"message": "Created"})

            def r_files_rename(self, q):
                path = phone.resolve(q.get("path"))
                to = os.path.join(os.path.dirname(path), q["name"])
                if os.path.exists(to):
                    return self._reply(409, {"message": "exists"})
                os.rename(path, to)
                self._reply(200, {"message": "Renamed"})

            def r_files_delete(self, q):
                path = phone.resolve(q.get("path"))
                if not path or path == phone.root or not os.path.exists(path):
                    return self._reply(404, {"message": "No such file"})
                if os.path.isdir(path) and os.listdir(path) and q.get("recursive") != "1":
                    return self._reply(409, {"message": "The folder is not empty"})
                if os.path.isdir(path):
                    import shutil
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                self._reply(200, {"message": "Deleted"})

            # media
            def r_media_list(self, q):
                kind = q.get("kind", "image")
                items = [{k: v for k, v in m.items() if k != "data"} for m in phone.media
                         if m["kind"] == kind and (not q.get("album") or m["album"] == q["album"])]
                offset, limit = int(q.get("offset") or 0), int(q.get("limit") or 200)
                self._reply(200, {"total": len(items), "offset": offset,
                                  "items": items[offset:offset + limit]})

            def r_media_thumb(self, q):
                item = next((m for m in phone.media if str(m["id"]) == q.get("id")), None)
                if item is None:
                    return self._reply(404, {"message": "No thumbnail"})
                self._reply(200, raw=item["data"][:64])

            def r_media_file(self, q):
                item = next((m for m in phone.media if str(m["id"]) == q.get("id")), None)
                if item is None:
                    return self._reply(404, {"message": "No such item"})
                offset = int(q.get("offset") or 0)
                self._reply(200, raw=item["data"][offset:],
                            extra={"X-Size": str(len(item["data"])), "X-Offset": str(offset)})

            # messages
            def r_sms_threads(self, q):
                newest = {}
                for m in sorted(phone.sms, key=lambda m: m["date"]):
                    newest[m["thread"]] = {"id": m["thread"], "address": m["address"], "name": m["name"], "text": m["text"],
                                           "date": m["date"], "mine": m["mine"], "unread": m.get("unread", 0)}
                self._reply(200, {"threads": sorted(newest.values(), key=lambda t: -t["date"])})

            def r_sms_messages(self, q):
                self._reply(200, {"messages": [
                    {"id": i, "text": m["text"], "date": m["date"], "mine": m["mine"], "failed": False}
                    for i, m in enumerate(phone.sms) if str(m["thread"]) == q.get("thread")]})

            def r_sms_send(self, q):
                m = json.loads(self._body() or b"{}")
                known = next((s for s in phone.sms if s["address"] == m["address"]), None)
                phone.sms.append({"thread": known["thread"] if known else 99, "address": m["address"],
                                  "name": known["name"] if known else "", "text": m["text"],
                                  "date": int(time.time() * 1000), "mine": True})
                self._reply(200, {"ok": True})

            # calendar
            def r_calendar_events(self, q):
                start, end = int(q.get("from", 0)), int(q.get("to", 1 << 62))
                self._reply(200, {"events": [e for e in phone.events
                                             if e["end"] >= start and e["start"] <= end]})

            def r_calendar_create(self, q):
                event = json.loads(self._body() or b"{}")
                event["id"] = len(phone.events) + 1
                event.setdefault("end", event["start"] + 3_600_000)
                phone.events.append(event)
                self._reply(200, {"id": event["id"]})

            def r_calendar_update(self, q):
                event = next((e for e in phone.events if str(e["id"]) == q.get("id")), None)
                if event is None:
                    return self._reply(404, {"message": "No such event"})
                event.update(json.loads(self._body() or b"{}"))
                self._reply(200, {"id": event["id"]})

            def r_calendar_delete(self, q):
                before = len(phone.events)
                phone.events = [e for e in phone.events if str(e["id"]) != q.get("id")]
                self._reply(200 if len(phone.events) < before else 404, {"message": "ok"})

        return Handler
