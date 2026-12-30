"""File EasyShare client and transfer queue against a protocol-faithful fake phone."""

import os
import time

import pytest

import phone_client as pc
from fake_phone import FakePhone


@pytest.fixture
def phone(tmp_path):
    root = tmp_path / "phone"
    (root / "Download").mkdir(parents=True)
    (root / "Download" / "report.pdf").write_bytes(os.urandom(700_000))
    (root / "DCIM" / "Camera").mkdir(parents=True)
    (root / "DCIM" / "Camera" / "a.jpg").write_bytes(b"jpeg-a" * 1000)
    fake = FakePhone(str(root))
    yield fake
    fake.close()


def client(phone):
    return pc.PhoneClient(endpoint=phone.endpoint, control=lambda *_a, **_k: {"ok": False})


def wait(queue, states=("done", "failed", "cancelled", "paused"), timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if all(job.state in states for job in queue.jobs):
            return
        time.sleep(0.02)
    raise AssertionError([(j.name, j.state, j.error) for j in queue.jobs])


def test_list_and_folder_operations(phone):
    c = client(phone)
    names = [e["name"] for e in c.list("")["entries"]]
    assert names == ["DCIM", "Download"]
    c.mkdir("Download", "Work")
    c.rename("Download/Work", "Projects")
    assert "Projects" in [e["name"] for e in c.list("Download")["entries"]]
    with pytest.raises(pc.PhoneError) as missing:
        c.list("nope")
    assert missing.value.status == 404
    c.delete("Download/Projects")
    assert "Projects" not in [e["name"] for e in c.list("Download")["entries"]]


def test_path_escape_is_refused(phone):
    with pytest.raises(pc.PhoneError):
        client(phone).list("../../etc")


def test_missing_permission_is_reported(phone):
    phone.permissions["files"] = False
    with pytest.raises(pc.PhoneError) as error:
        client(phone).list("")
    assert error.value.permission == "files"


def test_download_is_verified_and_duplicates_skipped(phone, tmp_path):
    dest = tmp_path / "pc"
    queue = pc.TransferQueue(client(phone), str(tmp_path / "history.json"))
    queue.add_download("Download/report.pdf", 700_000, str(dest))
    wait(queue)
    job = queue.jobs[0]
    assert job.state == "done" and job.verified is True
    assert (dest / "report.pdf").read_bytes() == (tmp_path / "phone/Download/report.pdf").read_bytes()
    queue.add_download("Download/report.pdf", 700_000, str(dest))
    wait(queue)
    assert queue.jobs[1].note == "Already on this computer"
    assert not (dest / "report (1).pdf").exists()
    assert len(queue.history) == 2


def test_download_resumes_from_partial_file(phone, tmp_path):
    dest = tmp_path / "pc"
    dest.mkdir()
    original = (tmp_path / "phone/Download/report.pdf").read_bytes()
    (dest / "report.pdf.part").write_bytes(original[:300_000])
    queue = pc.TransferQueue(client(phone))
    queue.add_download("Download/report.pdf", 700_000, str(dest))
    wait(queue)
    assert queue.jobs[0].verified
    gets = [q for m, r, q in phone.requests if r == "files/get"]
    assert gets[-1]["offset"] == "300000"
    assert (dest / "report.pdf").read_bytes() == original


def test_upload_conflict_rename_and_verification(phone, tmp_path):
    local = tmp_path / "notes.txt"
    local.write_bytes(b"hello phone" * 5000)
    queue = pc.TransferQueue(client(phone))
    queue.add_upload(str(local), "Download")
    queue.add_upload(str(local), "Download")
    wait(queue)
    assert [j.state for j in queue.jobs] == ["done", "done"]
    assert all(j.verified for j in queue.jobs)
    assert sorted(os.listdir(tmp_path / "phone/Download")) == ["notes (1).txt", "notes.txt",
                                                               "report.pdf"]
    queue.duplicates = "skip"
    queue.add_upload(str(local), "Download")
    wait(queue)
    assert queue.jobs[2].note.startswith("Skipped")


def test_upload_resumes_after_mismatched_offset(phone, tmp_path):
    local = tmp_path / "big.bin"
    data = os.urandom(600_000)
    local.write_bytes(data)
    (tmp_path / "phone/Download/big.bin.phonelink-part").write_bytes(data[:250_000])
    reply = client(phone).upload(str(local), "Download", offset=100_000)   # wrong guess
    assert reply["complete"] and (tmp_path / "phone/Download/big.bin").read_bytes() == data


def test_folder_transfers_keep_structure(phone, tmp_path):
    queue = pc.TransferQueue(client(phone))
    assert queue.add_folder_download("DCIM", str(tmp_path / "pc")) == 1
    wait(queue)
    assert (tmp_path / "pc/DCIM/Camera/a.jpg").exists()
    src = tmp_path / "album"
    (src / "sub").mkdir(parents=True)
    (src / "x.txt").write_text("x")
    (src / "sub" / "y.txt").write_text("y")
    assert queue.add_folder_upload(str(src), "Download") == 2
    wait(queue)
    assert (tmp_path / "phone/Download/album/sub/y.txt").read_text() == "y"


def test_cancel_and_pause(phone, tmp_path):
    big = tmp_path / "phone/Download/huge.bin"
    big.write_bytes(os.urandom(4_000_000))
    queue = pc.TransferQueue(client(phone), parallel=1)
    job = queue.add_download("Download/huge.bin", 4_000_000, str(tmp_path / "pc"))
    queue.pause(job.id)                     # queued → paused before it starts
    time.sleep(0.2)
    assert job.state == "paused"
    queue.resume(job.id)
    wait(queue, ("done",))
    assert job.verified
    second = queue.add_download("Download/report.pdf", 700_000, str(tmp_path / "pc2"))
    queue.cancel(second.id)
    wait(queue)
    assert second.state in ("cancelled", "done")
    assert not os.path.exists(tmp_path / "pc2" / "report.pdf.part")


def test_media_download(phone, tmp_path):
    phone.media.append({"id": 7, "kind": "image", "name": "IMG_1.jpg", "album": "Camera",
                        "size": 5000, "taken": 1, "data": b"x" * 5000})
    c = client(phone)
    listing = c.media_list("image")
    assert listing["total"] == 1 and listing["items"][0]["album"] == "Camera"
    queue = pc.TransferQueue(c)
    queue.add_media_download("image", 7, "IMG_1.jpg", 5000, str(tmp_path / "pc"))
    wait(queue)
    assert queue.jobs[0].state == "done" and queue.jobs[0].verified


def test_one_notice_per_batch(phone, tmp_path):
    told = []
    queue = pc.TransferQueue(client(phone), on_batch=lambda title, body: told.append((title, body)))
    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name)
    queue.pause_all()
    with queue.lock:       # all three in before the first one can finish
        queue.jobs += [pc.Job("upload", str(tmp_path / n), "Download", n, 5) for n in ("a.txt", "b.txt", "c.txt")]
        queue.wake.notify_all()
    wait(queue)
    end = time.time() + 3
    while not told and time.time() < end:
        time.sleep(0.02)
    assert told == [("Sent to phone", "3 files")]
    queue.add_download("Download/nothing-here.txt", 5, str(tmp_path / "pc"))
    wait(queue)
    while len(told) < 2 and time.time() < end + 3:
        time.sleep(0.02)
    assert len(told) == 2 and told[1][0] == "Transfer didn't finish"


def test_chats_are_read_and_answered(phone):
    server, chats = phone, client(phone)
    server.sms = [{"thread": 4, "address": "+919876543210", "name": "Asha", "text": "Hi", "date": 1000, "mine": False},
                  {"thread": 5, "address": "AD-BANK", "name": "", "text": "Paid", "date": 2000, "mine": False}]
    assert [t["id"] for t in chats.call("GET", "sms/threads")["threads"]] == [5, 4]
    chats.call("POST", "sms/send", payload={"address": "+919876543210", "text": "Hello"}, timeout=45)
    assert [m["text"] for m in chats.call("GET", "sms/messages", {"thread": 4})["messages"]] == ["Hi", "Hello"]
    assert sum(r[1] == "sms/send" for r in server.requests) == 1
    server.permissions["sms"] = False
    with pytest.raises(pc.PhoneError) as refused:
        chats.call("GET", "sms/threads")
    assert refused.value.permission == "sms"


def test_only_numbers_can_be_answered_and_times_are_short():
    import datetime
    from modules import messages
    assert [messages.can_answer(a) for a in ("+91 98765 43210", "121", "AD-HDFCBK", "", "+", "98765\n43210")] == [
        True, True, False, False, False, False]
    now = datetime.datetime(2026, 3, 2, 12)
    ago = [datetime.timedelta(hours=3), datetime.timedelta(hours=13), datetime.timedelta(days=9), datetime.timedelta(days=365)]
    assert [messages.when((now - a).timestamp() * 1000, now) for a in ago] == ["09:00", "Yesterday", "21 Feb", "02 Mar 2025"]
