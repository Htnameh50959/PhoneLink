"""Client for the phone's own data API (android …/PhoneApi.java), and the
File EasyShare transfer queue built on it.

The receiver hands out where the phone's server is and the per-session key
(control command ``phone_api``; the key travels only over the authenticated
Bluetooth link). Everything after that is plain HTTP to the phone:

* streaming downloads and uploads in 256 KB chunks (never whole files in memory),
* resume from the bytes already transferred (``.part`` files / the phone's
  409 + offset reply),
* SHA-256 verification against the phone's ``files/hash`` after every transfer,
* duplicate detection (same name, size and hash → skipped, not copied twice).

No GTK here: the UI drives a :class:`TransferQueue` and reads its jobs.
"""

import hashlib
import http.client
import json
import os
import threading
import time
import urllib.parse

CHUNK = 256 * 1024
HISTORY_MAX = 200


class PhoneError(Exception):
    """A failed phone request; ``permission`` names a missing Android permission."""

    def __init__(self, message, status=None, permission=None):
        super().__init__(message)
        self.status = status
        self.permission = permission


class Interrupted(Exception):
    """A transfer was paused or cancelled by the user."""


def sha256_file(path, cancel=None):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            if cancel and cancel():
                raise Interrupted()
            block = handle.read(1 << 20)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def unique_path(path):
    """``name (1).ext`` style alternative when ``path`` exists."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    for index in range(1, 1000):
        candidate = f"{stem} ({index}){ext}"
        if not os.path.exists(candidate):
            return candidate
    return f"{stem} {int(time.time())}{ext}"


class PhoneClient:
    def __init__(self, phone=None, control=None, endpoint=None):
        if control is None:
            import hub
            control = hub.control
        self.phone = phone
        self.control = control
        self._endpoint = endpoint       # {"base", "key"} (tests pass one in)
        self.lock = threading.Lock()

    # ------------------------------------------------------------ endpoint
    def endpoint(self, refresh=False):
        with self.lock:
            if self._endpoint and not refresh:
                return self._endpoint
        reply = self.control({"cmd": "phone_api", "phone": self.phone, "refresh": refresh},
                             timeout=60)
        if not reply.get("ok"):
            raise PhoneError(reply.get("error") or "The phone is not reachable")
        with self.lock:
            self._endpoint = {"base": reply["base"], "key": reply["key"]}
            return self._endpoint

    def _url(self, route, params, refresh=False):
        point = self.endpoint(refresh)
        query = {"key": point["key"]}
        query.update({k: v for k, v in (params or {}).items() if v is not None})
        parsed = urllib.parse.urlsplit(point["base"] + route)
        return parsed, f"{parsed.path}?{urllib.parse.urlencode(query)}"

    def _open(self, method, route, params=None, body=None, length=None, timeout=30,
              headers=None, _retry=True):
        """Start a request; returns the live response (caller reads it)."""
        parsed, target = self._url(route, params)
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
        try:
            connection.putrequest(method, target)
            send_headers = dict(headers or {})
            if body is not None or method == "POST":
                if length is None:
                    length = len(body) if isinstance(body, (bytes, bytearray)) else 0
                send_headers["Content-Length"] = str(length)
            for key, value in send_headers.items():
                connection.putheader(key, value)
            connection.endheaders()
            if isinstance(body, (bytes, bytearray)):
                connection.send(body)
            elif body is not None:
                for block in body:
                    connection.send(block)
            response = connection.getresponse()
        except Interrupted:
            connection.close()
            raise
        except OSError as error:
            connection.close()
            with self.lock:
                self._endpoint = None   # the address may have changed: ask again next time
            raise PhoneError(f"Can't reach the phone: {error}") from error
        response.connection_ref = connection
        if response.status == 403 and _retry:
            data = _read_json(response)
            connection.close()
            if data.get("permission"):
                raise PhoneError(data.get("message") or "Permission needed", 403, data["permission"])
            # A stale key (the phone app restarted): fetch a fresh one once.
            self.endpoint(refresh=True)
            if body is not None and not isinstance(body, (bytes, bytearray)):
                raise PhoneError("The phone asked to start again", 403)
            return self._open(method, route, params, body, length, timeout, headers, _retry=False)
        return response

    def call(self, method, route, params=None, payload=None, timeout=30):
        """A JSON request; returns the decoded reply or raises PhoneError."""
        body = json.dumps(payload).encode() if payload is not None else None
        response = self._open(method, route, params, body, timeout=timeout)
        try:
            data = _read_json(response)
        finally:
            response.connection_ref.close()
        if response.status >= 400:
            raise PhoneError(data.get("message") or f"The phone answered {response.status}",
                             response.status, data.get("permission"))
        return data

    def raw(self, route, params=None, timeout=30):
        response = self._open("GET", route, params, timeout=timeout)
        try:
            data = response.read()
        finally:
            response.connection_ref.close()
        if response.status >= 400:
            try:
                info = json.loads(data or b"{}")
            except ValueError:
                info = {}
            raise PhoneError(info.get("message") or f"The phone answered {response.status}",
                             response.status, info.get("permission"))
        return data

    # ------------------------------------------------------------- simple
    def status(self):
        return self.call("GET", "status", timeout=10)

    def list(self, path=""):
        return self.call("GET", "files/list", {"path": path})

    def hash(self, path):
        return self.call("GET", "files/hash", {"path": path}, timeout=600)["sha256"]

    def mkdir(self, path, name):
        return self.call("POST", "files/mkdir", {"path": path, "name": name})

    def rename(self, path, name):
        return self.call("POST", "files/rename", {"path": path, "name": name})

    def delete(self, path, recursive=False):
        return self.call("POST", "files/delete", {"path": path, "recursive": "1" if recursive else None})

    def media_list(self, kind="image", offset=0, limit=200, album=None):
        return self.call("GET", "media/list", {"kind": kind, "offset": offset, "limit": limit,
                                                "album": album})

    def thumb(self, kind, media_id):
        return self.raw("media/thumb", {"kind": kind, "id": media_id}, timeout=20)

    def media_upload(self, local):
        """A photo or video into the phone's Pictures/PhoneLink (or Movies/PhoneLink)."""
        size = os.path.getsize(local)

        def blocks():
            with open(local, "rb") as handle:
                while block := handle.read(CHUNK):
                    yield block

        response = self._open("POST", "media/upload", {"name": os.path.basename(local)}, blocks(),
                              length=size, timeout=120)
        try:
            data = _read_json(response)
        finally:
            response.connection_ref.close()
        if response.status >= 400:
            raise PhoneError(data.get("message") or f"The phone answered {response.status}",
                             response.status, data.get("permission"))
        return data

    def calendars(self):
        return self.call("GET", "calendar/calendars")["calendars"]

    def events(self, start_ms, end_ms):
        return self.call("GET", "calendar/events", {"from": int(start_ms), "to": int(end_ms)})["events"]

    def event_create(self, event):
        return self.call("POST", "calendar/create", payload=event)

    def event_update(self, event_id, event):
        return self.call("POST", "calendar/update", {"id": event_id}, payload=event)

    def event_delete(self, event_id):
        return self.call("POST", "calendar/delete", {"id": event_id})

    def notes_list(self):
        return self.call("GET", "notes/list")["notes"]

    def notes_push(self, notes):
        return self.call("POST", "notes/push", payload={"notes": notes})

    # ---------------------------------------------------------- streaming
    def download(self, route, params, dest, progress=None, interrupt=None):
        """Stream to ``dest`` (via ``dest.part``), resuming a partial download.
        Returns the final size."""
        part = dest + ".part"
        offset = os.path.getsize(part) if os.path.exists(part) else 0
        response = self._open("GET", route, {**params, "offset": offset}, timeout=60)
        try:
            if response.status >= 400:
                data = _read_json(response)
                raise PhoneError(data.get("message") or f"The phone answered {response.status}",
                                 response.status, data.get("permission"))
            total = int(response.getheader("X-Size") or response.getheader("Content-Length") or 0)
            start = int(response.getheader("X-Offset") or 0)
            mode = "ab" if start and start == offset else "wb"
            done = start if mode == "ab" else 0
            with open(part, mode) as handle:
                while True:
                    if interrupt and interrupt():
                        raise Interrupted()
                    block = response.read(CHUNK)
                    if not block:
                        break
                    handle.write(block)
                    done += len(block)
                    if progress:
                        progress(done, total)
        finally:
            response.connection_ref.close()
        if total and done < total:
            raise PhoneError(f"The download stopped at {done} of {total} bytes")
        os.replace(part, dest)
        return done

    def upload(self, local, phone_dir, name=None, conflict="rename", progress=None,
               interrupt=None, offset=0):
        """Stream a file into a phone folder, resuming at ``offset``.
        Returns the phone's reply ({"complete", "name", …})."""
        size = os.path.getsize(local)
        name = name or os.path.basename(local)
        params = {"dir": phone_dir, "name": name, "size": size, "offset": offset,
                  "conflict": conflict}

        def blocks():
            with open(local, "rb") as handle:
                handle.seek(offset)
                sent = offset
                while True:
                    if interrupt and interrupt():
                        raise Interrupted()
                    block = handle.read(CHUNK)
                    if not block:
                        break
                    sent += len(block)
                    yield block
                    if progress:
                        progress(sent, size)

        try:
            response = self._open("POST", "files/put", params, blocks(), length=size - offset,
                                  timeout=120)
        except Interrupted:
            raise
        try:
            data = _read_json(response)
        finally:
            response.connection_ref.close()
        if response.status == 409 and "offset" in data:
            return self.upload(local, phone_dir, name, conflict, progress, interrupt,
                               int(data["offset"]))
        if response.status >= 400:
            raise PhoneError(data.get("message") or f"The phone answered {response.status}",
                             response.status, data.get("permission"))
        return data


def _read_json(response):
    try:
        return json.loads(response.read() or b"{}")
    except ValueError:
        return {}


# ======================================================================= queue
class Job:
    FIELDS = ("id", "kind", "source", "target", "name", "size", "done", "state", "error",
              "verified", "note", "started", "finished")

    def __init__(self, kind, source, target, name, size=0):
        self.id = f"{time.time():.6f}-{id(self) & 0xffff:x}"
        self.kind = kind            # "download" (phone → PC) or "upload" (PC → phone)
        self.source = source
        self.target = target        # download: local folder; upload: phone folder
        self.name = name
        self.size = size
        self.done = 0
        self.state = "queued"       # queued, running, paused, done, failed, cancelled
        self.error = ""
        self.verified = None
        self.note = ""
        self.started = None
        self.finished = None
        self.speed = 0.0
        self._last = (time.monotonic(), 0)
        self.flag = None            # "pause" | "cancel" while running

    def progress(self, done, total):
        self.done = done
        if total:
            self.size = total
        now = time.monotonic()
        then, before = self._last
        if now - then >= 0.5:
            rate = (done - before) / (now - then)
            self.speed = rate if not self.speed else 0.6 * self.speed + 0.4 * rate
            self._last = (now, done)

    def fraction(self):
        return min(1.0, self.done / self.size) if self.size else (1.0 if self.state == "done" else 0.0)

    def to_dict(self):
        return {key: getattr(self, key) for key in self.FIELDS}


class TransferQueue:
    """Downloads and uploads with a few running at once, pause/resume/cancel/
    retry, verification and a persisted history."""

    def __init__(self, client, history_path=None, parallel=2, duplicates="rename",
                 on_change=None):
        self.client = client
        self.history_path = history_path
        self.parallel = max(1, int(parallel))
        self.duplicates = duplicates
        self.on_change = on_change or (lambda: None)
        self.jobs = []
        self.lock = threading.Lock()
        self.wake = threading.Condition(self.lock)
        self.history = self._load_history()
        self.closed = False
        for index in range(self.parallel):
            threading.Thread(target=self._worker, name=f"transfer-{index}", daemon=True).start()

    # -------------------------------------------------------------- adding
    def add_download(self, phone_path, size, dest_dir):
        job = Job("download", phone_path, dest_dir, os.path.basename(phone_path), size)
        return self._add(job)

    def add_media_download(self, kind, media_id, name, size, dest_dir):
        job = Job("download", f"media:{kind}:{media_id}", dest_dir, name, size)
        return self._add(job)

    def add_upload(self, local_path, phone_dir):
        job = Job("upload", local_path, phone_dir, os.path.basename(local_path),
                  os.path.getsize(local_path))
        return self._add(job)

    def add_folder_download(self, phone_dir, dest_dir):
        """Every file under a phone folder, keeping the structure."""
        base = os.path.join(dest_dir, os.path.basename(phone_dir.rstrip("/")) or "Phone")
        count = 0
        stack = [(phone_dir, base)]
        while stack:
            remote, local = stack.pop()
            listing = self.client.list(remote)
            for entry in listing.get("entries", []):
                child = f"{remote.rstrip('/')}/{entry['name']}" if remote else entry["name"]
                if entry.get("dir"):
                    stack.append((child, os.path.join(local, entry["name"])))
                else:
                    self.add_download(child, entry.get("size", 0), local)
                    count += 1
        return count

    def add_folder_upload(self, local_dir, phone_dir):
        """A local folder into a phone folder (folders are created on the phone)."""
        top = os.path.basename(os.path.normpath(local_dir))
        count = 0
        for dirpath, dirnames, filenames in os.walk(local_dir):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            relative = os.path.relpath(dirpath, local_dir)
            remote = "/".join(part for part in (phone_dir.rstrip("/"), top,
                                                "" if relative == "." else relative) if part)
            parent, name = remote.rsplit("/", 1) if "/" in remote else ("", remote)
            try:
                self.client.mkdir(parent, name)
            except PhoneError as error:
                if error.status != 409:     # already there is fine
                    raise
            for filename in filenames:
                if not filename.startswith("."):
                    self.add_upload(os.path.join(dirpath, filename), remote)
                    count += 1
        return count

    def _add(self, job):
        with self.lock:
            self.jobs.append(job)
            self.wake.notify_all()
        self.on_change()
        return job

    # ------------------------------------------------------------ controls
    def find(self, job_id):
        with self.lock:
            return next((job for job in self.jobs if job.id == job_id), None)

    def pause(self, job_id):
        job = self.find(job_id)
        if job is None:
            return False
        if job.state == "running":
            job.flag = "pause"
        elif job.state == "queued":
            job.state = "paused"
        self.on_change()
        return True

    def resume(self, job_id):
        job = self.find(job_id)
        if job is None or job.state not in ("paused", "failed"):
            return False
        with self.lock:
            job.state, job.error, job.flag = "queued", "", None
            self.wake.notify_all()
        self.on_change()
        return True

    retry = resume

    def cancel(self, job_id):
        job = self.find(job_id)
        if job is None:
            return False
        if job.state == "running":
            job.flag = "cancel"
        elif job.state in ("queued", "paused", "failed"):
            self._finish(job, "cancelled")
            self._drop_partial(job)
        self.on_change()
        return True

    def clear_finished(self):
        with self.lock:
            self.jobs = [job for job in self.jobs
                         if job.state not in ("done", "cancelled", "failed")]
        self.on_change()

    def active(self):
        with self.lock:
            return [job for job in self.jobs if job.state in ("queued", "running", "paused")]

    def close(self):
        with self.lock:
            self.closed = True
            for job in self.jobs:
                if job.state == "running":
                    job.flag = "pause"
            self.wake.notify_all()

    # -------------------------------------------------------------- worker
    def _next(self):
        with self.lock:
            while not self.closed:
                # Two transfers to the same destination would share one partial
                # file (the phone's ".phonelink-part"): run those one at a time.
                busy = {(j.kind, j.target, j.name) for j in self.jobs if j.state == "running"}
                job = next((j for j in self.jobs if j.state == "queued"
                            and (j.kind, j.target, j.name) not in busy), None)
                if job is not None:
                    job.state = "running"
                    job.flag = None
                    job.started = job.started or time.time()
                    return job
                self.wake.wait(1.0)
        return None

    def _worker(self):
        while True:
            job = self._next()
            if job is None:
                return
            self.on_change()
            try:
                if job.kind == "download":
                    self._download(job)
                else:
                    self._upload(job)
            except Interrupted:
                if job.flag == "cancel":
                    self._drop_partial(job)
                    self._finish(job, "cancelled")
                else:
                    job.state = "paused"
            except (PhoneError, OSError) as error:
                job.error = str(error)
                self._finish(job, "failed")
            job.flag = None
            self.on_change()

    def _interrupt(self, job):
        return lambda: job.flag is not None

    def _download(self, job):
        os.makedirs(job.target, exist_ok=True)
        dest = os.path.join(job.target, job.name)
        media = job.source.startswith("media:")
        phone_hash = None
        if os.path.exists(dest) and not os.path.exists(dest + ".part"):
            same_size = os.path.getsize(dest) == job.size
            if same_size and not media:
                phone_hash = self.client.hash(job.source)
                if sha256_file(dest, self._interrupt(job)) == phone_hash:
                    job.done, job.verified, job.note = job.size, True, "Already on this computer"
                    self._finish(job, "done")
                    return
            elif same_size and media:
                job.done, job.note = job.size, "Already on this computer"
                self._finish(job, "done")
                return
            dest = unique_path(dest)
            job.name = os.path.basename(dest)
        if media:
            _prefix, kind, media_id = job.source.split(":", 2)
            self.client.download("media/file", {"kind": kind, "id": media_id}, dest,
                                 job.progress, self._interrupt(job))
            job.verified = os.path.getsize(dest) == job.size if job.size else None
            job.note = "Size checked" if job.verified else ""
        else:
            self.client.download("files/get", {"path": job.source}, dest, job.progress,
                                 self._interrupt(job))
            phone_hash = phone_hash or self.client.hash(job.source)
            local_hash = sha256_file(dest)
            job.verified = local_hash == phone_hash
            if not job.verified:
                os.replace(dest, dest + ".corrupt")
                raise PhoneError("Checksum mismatch: the copy differs from the phone's file "
                                 f"(kept as {os.path.basename(dest)}.corrupt)")
            job.note = "SHA-256 verified"
        self._finish(job, "done")

    def _upload(self, job):
        reply = self.client.upload(job.source, job.target, job.name, self.duplicates,
                                   job.progress, self._interrupt(job), offset=job.done if
                                   job.state == "running" and job.done else 0)
        if reply.get("skipped"):
            job.done, job.note = job.size, "Skipped: already on the phone"
            self._finish(job, "done")
            return
        final = reply.get("name") or job.name
        remote = f"{job.target.rstrip('/')}/{final}" if job.target else final
        job.verified = self.client.hash(remote) == sha256_file(job.source)
        if not job.verified:
            raise PhoneError("Checksum mismatch after upload; the phone's copy differs")
        if final != job.name:
            job.note = f"Saved as {final} (a file with that name existed)"
        else:
            job.note = "SHA-256 verified"
        job.done = job.size
        self._finish(job, "done")

    def _drop_partial(self, job):
        if job.kind == "download":
            try:
                os.remove(os.path.join(job.target, job.name) + ".part")
            except OSError:
                pass

    def _finish(self, job, state):
        job.state = state
        job.finished = time.time()
        if state in ("done", "failed", "cancelled"):
            self.history.insert(0, job.to_dict())
            del self.history[HISTORY_MAX:]
            self._save_history()

    # ------------------------------------------------------------- history
    def _load_history(self):
        if not self.history_path:
            return []
        try:
            with open(self.history_path, encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save_history(self):
        if not self.history_path:
            return
        try:
            os.makedirs(os.path.dirname(self.history_path), exist_ok=True)
            temporary = self.history_path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(self.history, handle, indent=1)
            os.replace(temporary, self.history_path)
        except OSError:
            pass

    def clear_history(self):
        self.history = []
        self._save_history()
