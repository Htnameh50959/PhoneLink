"""Notes sync, photo backup and reminders against the protocol-faithful fake phone."""

import datetime
import sqlite3

import pytest

import phone_client as pc
import sync_engine as se
from fake_phone import FakePhone

NOTES_DDL = """
CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT 'General',
  favorite INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
CREATE TABLE note_versions (id INTEGER PRIMARY KEY AUTOINCREMENT, note_id INTEGER NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL, saved_at TEXT NOT NULL);
CREATE TABLE calendar_events (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
  starts_at TEXT NOT NULL, ends_at TEXT, location TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
"""


@pytest.fixture
def env(tmp_path):
    db = tmp_path / "w.sqlite3"
    con = sqlite3.connect(db)
    con.executescript(NOTES_DDL)
    con.commit()
    con.close()
    (tmp_path / "phone").mkdir()
    fake = FakePhone(str(tmp_path / "phone"))
    client = pc.PhoneClient(endpoint=fake.endpoint, control=lambda *_a, **_k: {"ok": False})
    yield db, fake, client
    fake.close()


def ui(db):
    """What the Notes page does: plain SQL, no knowledge of sync."""
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return con


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def test_new_pc_note_reaches_phone_and_phone_note_reaches_pc(env):
    db, fake, client = env
    con = ui(db)
    se.ensure_schema(con)
    con.execute("INSERT INTO notes(title, body, updated_at) VALUES ('Groceries', 'milk', ?)", (now(),))
    con.commit()
    fake.notes.append({"id": "phone-1", "title": "From phone", "body": "hi", "category": "General",
                       "favorite": False, "deleted": False, "updated": 1_700_000_000_000, "version": 3})
    counts = se.sync_notes(client, db)
    assert counts["pushed"] == 1
    assert {n["title"] for n in fake.notes} == {"Groceries", "From phone"}
    rows = {r["title"]: r for r in con.execute("SELECT * FROM notes")}
    assert rows["From phone"]["base"] == 3 and rows["From phone"]["dirty"] == 0
    assert rows["Groceries"]["dirty"] == 0 and rows["Groceries"]["base"] == 1
    assert se.sync_notes(client, db)["pushed"] == 0          # nothing left to send


def test_edit_and_delete_from_the_ui_are_tracked(env):
    db, fake, client = env
    con = ui(db)
    se.ensure_schema(con)
    con.execute("INSERT INTO notes(title, body, updated_at) VALUES ('Plan', 'v1', ?)", (now(),))
    con.commit()
    se.sync_notes(client, db)
    con.execute("UPDATE notes SET body = 'v2', updated_at = ? WHERE title = 'Plan'", (now(),))
    con.commit()
    assert con.execute("SELECT dirty FROM notes").fetchone()[0] == 1
    se.sync_notes(client, db)
    assert fake.notes[0]["body"] == "v2" and fake.notes[0]["version"] == 2
    con.execute("DELETE FROM notes WHERE title = 'Plan'")
    con.commit()
    se.sync_notes(client, db)
    assert fake.notes[0]["deleted"] is True
    assert con.execute("SELECT COUNT(*) FROM note_tombstones").fetchone()[0] == 0


def test_edits_on_both_sides_make_a_conflict_copy(env):
    db, fake, client = env
    con = ui(db)
    se.ensure_schema(con)
    con.execute("INSERT INTO notes(title, body, updated_at) VALUES ('Trip', 'base', ?)", (now(),))
    con.commit()
    se.sync_notes(client, db)
    fake.notes[0].update(body="phone edit", version=fake.notes[0]["version"] + 1)
    con.execute("UPDATE notes SET body = 'pc edit', updated_at = ? WHERE title = 'Trip'", (now(),))
    con.commit()
    counts = se.sync_notes(client, db)
    assert counts["conflicts"] == 1
    bodies = {r["title"]: r["body"] for r in con.execute("SELECT title, body FROM notes")}
    assert bodies["Trip"] == "phone edit"
    assert bodies["Trip (conflict from computer)"] == "pc edit"
    # Both texts survive: the phone's in the note, the PC's in the conflict copy, on both sides.
    assert {n["body"] for n in fake.notes} == {"phone edit", "pc edit"}


def test_phone_edit_saves_a_version_and_phone_delete_removes(env):
    db, fake, client = env
    con = ui(db)
    se.ensure_schema(con)
    con.execute("INSERT INTO notes(title, body, updated_at) VALUES ('Log', 'one', ?)", (now(),))
    con.commit()
    se.sync_notes(client, db)
    fake.notes[0].update(body="two", version=fake.notes[0]["version"] + 1)
    se.sync_notes(client, db)
    assert con.execute("SELECT body FROM notes").fetchone()[0] == "two"
    assert con.execute("SELECT body FROM note_versions").fetchone()[0] == "one"
    fake.notes[0].update(deleted=True, version=fake.notes[0]["version"] + 1)
    se.sync_notes(client, db)
    assert con.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM note_tombstones").fetchone()[0] == 0


def test_photo_backup_is_incremental_and_skips_duplicates(env, tmp_path):
    _db, fake, client = env
    for index in range(3):
        fake.media.append({"id": index, "kind": "image", "name": f"IMG_{index}.jpg",
                           "album": "Camera", "size": 1000 + index, "taken": 1_700_000_000,
                           "modified": 1_700_000_000, "data": bytes([index]) * (1000 + index)})
    fake.media.append({"id": 9, "kind": "image", "name": "IMG_0.jpg", "album": "Camera",
                       "size": 1000, "taken": 1, "modified": 1, "data": b"\0" * 1000})  # same file again
    folder = tmp_path / "backup"
    ledger = str(tmp_path / "backup.sqlite3")
    first = se.backup_photos(client, "vivo", str(folder), db_path=ledger)
    assert first["copied"] == 3 and first["duplicates"] == 1 and first["failed"] == 0
    assert (folder / "vivo" / "Camera" / "IMG_2.jpg").stat().st_size == 1002
    fake.media.append({"id": 4, "kind": "image", "name": "IMG_4.jpg", "album": "Screenshots",
                       "size": 10, "taken": 1, "modified": 1, "data": b"s" * 10})
    second = se.backup_photos(client, "vivo", str(folder), db_path=ledger)
    assert second["copied"] == 1 and second["duplicates"] == 0
    summary = se.backup_summary(ledger, str(folder))
    assert summary["items"] == 4 and len(summary["runs"]) == 2
    assert summary["folder_bytes"] == 1000 + 1001 + 1002 + 10


def test_reminders_fire_once(env):
    db, _fake, _client = env
    con = ui(db)
    se.ensure_schema(con)
    soon = (datetime.datetime.now() + datetime.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")
    later = (datetime.datetime.now() + datetime.timedelta(hours=5)).strftime("%Y-%m-%d %H:%M")
    con.execute("INSERT INTO calendar_events(title, starts_at, created_at, reminder) "
                "VALUES ('Standup', ?, ?, 10)", (soon, now()))
    con.execute("INSERT INTO calendar_events(title, starts_at, created_at, reminder) "
                "VALUES ('Dinner', ?, ?, 10)", (later, now()))
    con.commit()
    assert [e["title"] for e in se.due_reminders(db)] == ["Standup"]
    assert se.due_reminders(db) == []
