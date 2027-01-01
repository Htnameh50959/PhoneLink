"""The phone's settings and clipboard history (Prefs.java, ClipHistory.java), run with a stand-in for Android:
names given on the phone, what a computer said it can do, one switch per direction, and the computer's answer."""
import glob
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).parents[2] / "android/app/src/main/java/com/notifybridge"
SDK = os.environ.get("ANDROID_HOME") or os.path.expanduser("~/Android/Sdk")
ANDROID = sorted(glob.glob(f"{SDK}/platforms/android-*/android.jar"))
JSON = sorted(glob.glob(os.path.expanduser("~/.gradle/caches/modules-2/files-2.1/org.json/json/*/*/json-*[0-9].jar")))
pytestmark = pytest.mark.skipif(not (shutil.which("javac") and ANDROID and JSON), reason="needs a JDK and the Android SDK")

STANDINS = {
    "android/content/SharedPreferences.java": """package android.content;
        public class SharedPreferences {
            public final java.util.Map<String, Object> all = new java.util.HashMap<>();
            Object or(String k, Object d) { Object v = all.get(k); return v == null ? d : v; }
            public String getString(String k, String d) { return (String) or(k, d); }
            public boolean getBoolean(String k, boolean d) { return (Boolean) or(k, d); }
            public int getInt(String k, int d) { return (Integer) or(k, d); }
            public long getLong(String k, long d) { return (Long) or(k, d); }
            public boolean contains(String k) { return all.containsKey(k); }
            public Editor edit() { return new Editor(); }
            public class Editor {
                public Editor putString(String k, String v) { all.put(k, v); return this; }
                public Editor putBoolean(String k, boolean v) { all.put(k, v); return this; }
                public Editor putInt(String k, int v) { all.put(k, v); return this; }
                public Editor putLong(String k, long v) { all.put(k, v); return this; }
                public Editor remove(String k) { all.remove(k); return this; }
                public Editor clear() { all.clear(); return this; }
                public void apply() { } public boolean commit() { return true; }
            } }""",
    "android/content/Context.java": """package android.content;
        public class Context { public static final int MODE_PRIVATE = 0;
            final SharedPreferences one = new SharedPreferences();
            public SharedPreferences getSharedPreferences(String n, int m) { return one; }
            public <T> T getSystemService(Class<T> of) { return null; }
            public java.io.File getFilesDir() { return new java.io.File(System.getProperty("java.io.tmpdir")); } }""",
    "android/os/Build.java": """package android.os;
        public class Build { public static final String MANUFACTURER = "Acme".trim(), MODEL = "One".trim(); }""",
    "android/text/TextUtils.java": """package android.text;
        public class TextUtils { public static String join(CharSequence by, Iterable<?> of) {
            StringBuilder s = new StringBuilder(); for (Object o : of) s.append(s.length() > 0 ? by : "").append(o); return s.toString(); } }""",
    "com/notifybridge/Others.java": """package com.notifybridge;
        class FileTransfer { static final int PORT = 1; static String randomHex(int n) { return "00"; } }
        class BluetoothSender { static org.json.JSONObject sent; static BluetoothSender get(android.content.Context c) { return new BluetoothSender(); }
            boolean sendLive(org.json.JSONObject j) { sent = j; return true; } }
        class ClipHistoryActivity { static void onReply(boolean ok, java.util.List<ClipHistory.Item> i, String e) { } }""",
}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    folder = tmp_path_factory.mktemp("phone")
    for name, text in STANDINS.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    path = os.pathsep.join([str(folder), JSON[-1], ANDROID[-1]])     # the real org.json before Android's empty one

    def go(body):
        main = folder / "com/notifybridge/Ask.java"
        main.write_text("package com.notifybridge; class Ask { static void show(Object o) { System.out.println(o); }\n"
                        "public static void main(String[] args) throws Exception { "
                        f"android.content.Context c = new android.content.Context(); {body} }} }}")
        subprocess.run(["javac", "-nowarn", "-cp", path, "-d", folder, *map(str, folder.rglob("*.java")),
                        *(SOURCE / f"{n}.java" for n in ("Prefs", "ComputerSystem", "Rules", "SpareKeys", "ClipHistory"))],
                       check=True)
        return subprocess.run(["java", "-cp", path, "com.notifybridge.Ask"], check=True, capture_output=True,
                              text=True).stdout.splitlines()
    return go


def test_a_computers_name_on_the_phone(run):
    assert run("""
        Prefs.setDevice(c, "AA:01", "laptop"); Prefs.setNickname(c, "aa:01", " Work\\n PC ");
        show(Prefs.deviceName(c) + "/" + Prefs.ownName(c));
        Prefs.setDevice(c, "AA:02", "desktop"); show(Prefs.deviceName(c)); show(Prefs.computers(c)); show(Prefs.ownNames(c));
        Prefs.setDevice(c, "AA:01", "laptop"); show(Prefs.deviceName(c));          // chosen again
        Prefs.setDevice(c, "AA:01", "new-name"); show(Prefs.deviceName(c) + "/" + Prefs.ownName(c));   // scanned again
        Prefs.setNickname(c, "AA:01", ""); show(Prefs.deviceName(c));
        Prefs.setNickname(c, "AA:01", "x"); Prefs.clearDevice(c); Prefs.setDevice(c, "AA:01", "laptop"); show(Prefs.deviceName(c));
        Prefs.setNickname(c, "AA:02", "y"); Prefs.forgetComputer(c, "AA:02"); show(Prefs.computers(c));
    """) == ["Work PC/laptop", "desktop", "{AA:01=Work PC, AA:02=desktop}", "{AA:01=laptop, AA:02=desktop}", "Work PC",
             "Work PC/new-name", "new-name", "laptop", "{AA:01=laptop}"]


def test_the_phones_name(run):
    assert run("""
        show(Prefs.phoneName(c)); Prefs.setPhoneName(c, "\\u202e My\\n phone"); show(Prefs.phoneName(c));
        Prefs.setPhoneName(c, "  "); show(Prefs.phoneName(c));
    """) == ["Acme One", "My phone", "Acme One"]


def test_what_a_computer_can_do_is_its_own(run):
    assert run("""
        Prefs.setDevice(c, "AA:01", "new"); Prefs.setPcCapabilities(c, java.util.List.of("open_url", "files")); Prefs.setOpenArrivals(c, true);
        show(Prefs.pcCan(c, "open_url") + " " + Prefs.pcCan(c, "open") + " " + Prefs.openArrivals(c));
        Prefs.setDevice(c, "AA:02", "old"); show(Prefs.pcCan(c, "open_url") + " " + Prefs.openArrivals(c));
        Prefs.setDevice(c, "AA:01", "new"); show(Prefs.pcCan(c, "open_url") + " " + Prefs.openArrivals(c));
        Prefs.setPcCapabilities(c, java.util.List.of()); show(Prefs.pcCan(c, "open_url"));       // went back to an older version
        Prefs.clearDevice(c); Prefs.setDevice(c, "AA:01", "new"); show(Prefs.openArrivals(c));
    """) == ["true false true", "false false", "true true", "false", "false"]


def test_directions_follow_the_old_switch(run):
    assert run("""
        c.getSharedPreferences("", 0).edit().putBoolean("clipboard_image", false);
        show(Prefs.sendText(c) + " " + Prefs.receiveText(c) + " " + Prefs.sendPictures(c) + " " + Prefs.receivePictures(c));
        Prefs.setSendText(c, false); Prefs.setReceivePictures(c, true);
        show(Prefs.sendText(c) + " " + Prefs.receiveText(c) + " " + Prefs.sendPictures(c) + " " + Prefs.receivePictures(c));
        Prefs.setReceiveText(c, false); show(Prefs.clipboardOut(c) + " " + Prefs.clipboardSync(c));
    """) == ["true true false false", "false true false true", "false true"]


def test_the_history_a_computer_sends(run):
    assert run("""
        ClipHistory.ask(c); show(BluetoothSender.sent.optString("type") + BluetoothSender.sent.has("action"));
        ClipHistory.pin(c, 7, true); show(BluetoothSender.sent.optString("action") + BluetoothSender.sent.optLong("id") + BluetoothSender.sent.optBoolean("pinned"));
        show(ClipHistory.items(null).size());
        org.json.JSONArray a = new org.json.JSONArray("[1, null, \\"x\\", [], {}, {\\"text\\": \\"\\"}, {\\"text\\": 5, \\"id\\": \\"no\\", \\"at\\": \\"x\\", \\"pinned\\": 3},"
            + "{\\"text\\": \\"hi\\", \\"id\\": 4, \\"at\\": 9, \\"pinned\\": true, \\"from\\": \\"\\u202eP\\\\nC\\"}]");
        for (ClipHistory.Item i : ClipHistory.items(a)) show(i.id + "|" + i.text + "|" + i.at + "|" + i.pinned + "|" + i.from + "|" + i.soon);
        a = new org.json.JSONArray(); for (int i = 0; i < 500; i++) a.put(new org.json.JSONObject().put("text", "y".repeat(30000)));
        java.util.List<ClipHistory.Item> l = ClipHistory.items(a); show(l.size() + " " + l.get(0).text.length() + " " + l.get(0).cut);
    """) == ["clip_historyfalse", "pin7true", "0", "0|5|0|false||false", "4|hi|9000|true|P C|false", "60 20000 true"]


def test_each_system_on_one_computer_keeps_its_keys(run):
    """Linux and Windows on one laptop: going from one to the other and back loses nothing."""
    show = """show(Prefs.system(c) + " " + Prefs.pairingSecret(c) + " " + Prefs.remoteKey(c) + " " + Prefs.pcLink(c)
        + " " + Prefs.pcFingerprint(c));"""
    assert run("""
        Prefs.setDevice(c, "AA:01", "laptop");
        Prefs.setPairingSecret(c, "lin"); Prefs.setComputer(c, "FL", 10, java.util.List.of()); Prefs.setSystem(c, ComputerSystem.GLEAMOS);
        Prefs.setRemote(c, "keyL", ""); Prefs.setPcLink(c, 53321);""" + show + """
        Prefs.pickSystem(c, ComputerSystem.WINDOWS);""" + show + """       // never seen: only the words change
        Prefs.setPairingSecret(c, "win"); Prefs.setComputer(c, "FW", 20, java.util.List.of());""" + show + """
        Prefs.setSystem(c, ComputerSystem.WINDOWS); Prefs.setRemote(c, "keyW", "https://r"); Prefs.setPcLink(c, 53322);
        Prefs.pickSystem(c, ComputerSystem.GLEAMOS);""" + show + """       // seen before: all of it is back
        show(Prefs.remoteRelay(c) + "|" + Prefs.pcPort(c));
        java.util.List<Prefs.Pc> l = Prefs.pcs(c);                         // it doesn't answer: look for the other one
        show(l.get(0).fp + l.get(0).key + " " + l.get(1).fp + l.get(1).key + l.get(1).relay + l.get(1).link + "/" + l.get(1).port);""" + show + """
        show(Prefs.found(c, "FL", l.get(1), 53399));""" + show + """       // it is that one
        show(Prefs.nextPairingSecret(c, java.util.Set.of("win")) + " " + Prefs.pairingSecret(c));
        Prefs.setComputer(c, "FL", 11, java.util.List.of());""" + show + """
        Prefs.setDevice(c, "AA:02", "other");""" + show + """
        show(Prefs.pcs(c).size() + " " + Prefs.found(c, "FL", l.get(1), 1));             // another computer was chosen meanwhile
        Prefs.setDevice(c, "AA:01", "laptop"); l = Prefs.pcs(c);
        Prefs.setComputer(c, "FW", 21, java.util.List.of());                             // Bluetooth said hello meanwhile
        show(Prefs.found(c, "FL", l.get(0), 1));""" + show) == [
        "GLEAMOS lin keyL 53321 FL",
        "WINDOWS lin keyL 53321 FL",
        "WINDOWS win null 0 FW",
        "GLEAMOS win keyL 53321 FL",
        "null|10",
        "FLkeyL FWkeyWhttps://r53322/20", "GLEAMOS win keyL 53321 FL",
        "true", "WINDOWS win keyW 53399 FW",
        "true lin", "GLEAMOS lin keyL 53321 FL",
        "null null null 0 null",
        "0 false",
        "false", "WINDOWS lin keyW 53399 FW",
    ]
