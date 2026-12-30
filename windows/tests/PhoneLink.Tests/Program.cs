// "unit": rules on their own. "pc <folder>": a computer for phone_test.py to connect to.
using System.Net;
using System.Net.Sockets;
using System.Text.Json.Nodes;
using PhoneLink.Core;

if (args[0] == "pc") { Pc(args); return 0; }
if (args[0] == "lan") { WifiLinkTests.Listen(); return 0; }
if (args[0] == "near") { WifiLinkTests.Near(); return 0; }
int bad = 0;
void Is<T>(T got, T want, string what) { bool ok = Equals(got, want); if (!ok) bad++; Console.WriteLine($"{(ok ? "PASS" : "FAIL")}  {what}{(ok ? "" : $"  got {got}, wanted {want}")}"); }

foreach (var (n, w) in new[] { ("../../evil.txt", "evil.txt"), (@"..\..\evil.txt", "evil.txt"), ("a:b?.txt", "a_b_.txt"), ("CON.txt", "_CON.txt"), ("..", "file"), ("", "file"), ("x. . ", "x"), ("résumé 😀.pdf", "résumé 😀.pdf") }) Is(Transfer.SafeName(n), w, $"file name \"{n}\" becomes \"{w}\"");
Is(Transfer.SafeName(new string('a', 400) + ".jpg").EndsWith(".jpg"), true, "long names keep their ending");
foreach (var (t, w) in new[] { ("4111 1111 1111 1111", "a card number"), ("4111 1111 1111 1112", null), ("Tr0ub4dor&3x", "a password"), ("hello world", null), ("https://Example.com/A1?b=2", null), ("ghp_" + new string('a', 36), "a GitHub token"), ("AKIAIOSFODNN7EXAMPLE", "an AWS key"), ("someone1@Example.com", null) }) Is(Secrets.Reason(t), w, $"clipboard \"{t[..Math.Min(24, t.Length)]}\": {w ?? "fine"}");
var lunch = new DateTime(2026, 3, 2, 12, 0, 0); Is(string.Join("|", new[] { lunch.AddHours(-3), lunch.AddHours(-13), lunch.AddDays(-9), lunch.AddYears(-1) }.Select(d => Chats.When(d, lunch))), "09:00|Yesterday|21 Feb|02 Mar 2025", "a chat's time is said shortly");
Is(string.Join("", new[] { "+91 98765 43210", "121", "AD-HDFCBK", "", "+", "98765\n43210" }.Select(a => Chats.CanAnswer(a) ? "y" : "n")), "yynnnn", "only numbers can be answered");
const string Firmware = "\nFirmware Boot Manager\n---------------------\nidentifier              {fwbootmgr}\ndisplayorder            {bootmgr}\n                        {bbbbbbbb-0000-0000-0000-000000000002}\n                        {aaaaaaaa-0000-0000-0000-000000000001}\ntimeout                 1\n\nWindows Boot Manager\n--------------------\nidentifier              {bootmgr}\ndevice                  partition=\\Device\\HarddiskVolume1\npath                    \\EFI\\Microsoft\\Boot\\bootmgfw.efi\ndescription             Windows Boot Manager\n\nFirmware Application (101fffff)\n-------------------------------\nidentifier              {aaaaaaaa-0000-0000-0000-000000000001}\ndevice                  partition=\\Device\\HarddiskVolume1\npath                    \\EFI\\ubuntu\\shimx64.efi\ndescription             ubuntu\n\nFirmware Application (101fffff)\n-------------------------------\nidentifier              {cccccccc-0000-0000-0000-000000000003}\npath                    \\EFI\\ubuntu\\fwupdx64.efi\ndescription             Linux Firmware Updater\n\nFirmware Application (101fffff)\n-------------------------------\nidentifier              {bbbbbbbb-0000-0000-0000-000000000002}\ndevice                  partition=\\Device\\HarddiskVolume1\npath                    \\EFI\\debian\\shimx64.efi\ndescription             debian\n\nFirmware Application (101fffff)\n-------------------------------\nidentifier              {dddddddd-0000-0000-0000-000000000004}\ndescription             USB Drive\n";
Is(BootEntries.Linux(Firmware), new BootEntries.Entry("{bbbbbbbb-0000-0000-0000-000000000002}", @"\EFI\debian\shimx64.efi", "Debian"), "the first Linux in the firmware's order");
Is(BootEntries.Linux(Firmware.Replace("identifier", "Bezeichner").Replace("description", "Beschreibung").Replace("path ", "Pfad ").Replace("displayorder", "Anzeigereihenfolge ").Replace("\n", "\r\n"))?.Name, "Debian", "also in a Windows in another language");
Is(BootEntries.Linux(Firmware.Replace("debian", "Boot").Replace("ubuntu", "Boot").Replace("shimx64", "bootx64")), null, "and nothing that isn't surely Linux");
Is(Convert.ToHexString(SoundFormat.Stereo16(System.Runtime.InteropServices.MemoryMarshal.AsBytes<float>([0.5f, -2f, 9f, 0f, 1f, 9f]), 3, 32, true)), "FF3F01800000FF7F", "the first two of three channels, as 16 bits");
Is(Convert.ToHexString(SoundFormat.Stereo16([0x34, 0x12], 1, 16, false)), "34123412", "one channel goes to both ears");
var charge = new BatteryRule(); Is(string.Join(",", new[] { (30, false), (20, false), (18, false), (22, false), (19, false), (19, true), (100, true), (99, true), (100, true), (100, false), (26, false), (20, false) }.Select(x => charge.Next(x.Item1, x.Item2) ?? "-")), "-,low,-,-,-,-,full,-,-,-,-,low", "a battery is spoken of once when low and once when full"); Is(new BatteryRule().Next(255, false), null, "and not when unknown");
JsonObject N(string p, string title, string text = "") => new() { ["package"] = p, ["title"] = title, ["text"] = text };
var rules = new NoteRules { Blocked = ["com.ads"], Keywords = ["sale"], QuietFrom = "22:00", QuietTo = "07:00" }; var noon = new DateTime(2026, 1, 1, 12, 0, 0);
Is(rules.Show(N("com.chat", "Hi"), noon), true, "ordinary notification shows"); Is(rules.Show(N("com.ads", "Hi"), noon), false, "blocked app doesn't"); Is(rules.Show(N("com.chat", "Big SALE"), noon), false, "blocked word doesn't");
Is(rules.Show(N("com.chat", "Hi"), noon.AddHours(11)), false, "quiet at 23:00"); Is(rules.Show(N("com.chat", "Hi"), noon.AddHours(-6)), false, "and at 06:00, over midnight");
Is(rules.Show(N("com.truecaller", "Call from Mom"), noon), false, "caller-ID copy of a live call hidden"); Is(rules.Show(N("com.truecaller", "Missed call from Mom"), noon), true, "missed call shown");

var home = Directory.CreateTempSubdirectory("plhome").FullName; var outside = Directory.CreateTempSubdirectory("plout").FullName; var binned = new List<string>();
File.WriteAllText(Path.Combine(home, "b.txt"), "12345"); Directory.CreateDirectory(Path.Combine(home, "Zed")); File.WriteAllText(Path.Combine(home, ".secret"), ""); Directory.CreateSymbolicLink(Path.Combine(home, "way-out"), outside);
var files = new ComputerFiles(home, binned.AddRange); var sent = new List<string>(); string? into = null;
JsonObject Do(string a, params (string, JsonNode)[] more) { var m = new JsonObject { ["id"] = 7, ["action"] = a }; foreach (var (k, v) in more) m[k] = v; return files.Handle(m, p => { sent.AddRange(p); return p.Count; }, f => { into = f; return true; }); }
var l = Do("list"); Is(string.Join(",", l["entries"]!.AsArray().Select(e => (string)e!["n"]!)), "way-out,Zed,b.txt", "folders first, hidden files left out"); Is((int)l["id"]!, 7, "answers carry the request's number"); Is(l.Bool("writable"), true, "home can be changed");
Is(Do("list", ("path", outside)).Bool("writable"), false, "other folders can be looked at, not changed");
Is(Do("mkdir", ("path", home), ("name", "New")).Bool("ok") && Directory.Exists(Path.Combine(home, "New")), true, "makes a folder");
Is(Do("mkdir", ("path", home), ("name", "../x")).Bool("ok"), false, "not with a path in its name"); Is(Do("mkdir", ("path", outside), ("name", "x")).Bool("ok"), false, "nor outside home");
Is(Do("mkdir", ("path", Path.Combine(home, "way-out")), ("name", "x")).Bool("ok"), false, "nor through a link that leads out of home"); Is(Do("trash", ("paths", new JsonArray(home + "/../" + Path.GetFileName(outside)))).Bool("ok"), false, "nor with ..");
Is(Do("rename", ("path", home), ("name", "x")).Bool("ok"), false, "home itself can't be renamed"); Is(Do("rename", ("path", Path.Combine(home, "b.txt")), ("name", "New")).Str("error"), "Something with that name is already there", "never renames over something");
Is(Do("trash", ("paths", new JsonArray(Path.Combine(home, "b.txt")))).Bool("ok") && binned.Count == 1, true, "trash goes to the Recycle Bin"); Is(Do("get", ("paths", new JsonArray(Path.Combine(home, "b.txt"), Path.Combine(home, "Zed")))).Int("skipped"), 1, "downloads files, skips folders");
Do("upload", ("dir", Path.Combine(home, "Zed"))); Is(into, Path.Combine(home, "Zed"), "uploads go to the chosen folder"); Is(Do("nonsense").Bool("ok"), false, "unknown requests are refused");

double at = 0; var pic = new ScreenQuality(false, () => at); Is(pic.Now.Width, 1280, "the picture starts modest");
bool Send(double took, int n) { bool any = false; for (int i = 0; i < n; i++) { at += 1.0 / pic.Now.Fps; any |= pic.Sent(took); } return any; }
Is(Send(.01, 200) && pic.Now is { Width: 0, Full: true }, true, "a fast link gets the whole screen in full colour"); Is(pic.Sent(1.2) && pic.Now.Jpeg == 82, true, "one stuck picture is enough to step down");
at += 5; Send(.001, 60); Is(pic.Now.Jpeg, 82, "it waits before trying that step again"); at += 10; Send(.001, 20); Is(pic.Now.Jpeg, 92, "and then does");
at = 0; var win = new LiveWindow(() => at); for (int i = 0; i < 40; i++) { win.Left(win.Size); at += .05; win.Confirmed(win.Size, true); } Is(win.Size, 1 << 20, "the window grows on a quick link");
win.Left(win.Size); at += 2; win.Confirmed(1 << 20, true); Is(win.Size < 1 << 20, true, "and shrinks when data queues");
JsonObject? asked = null; Tunnel? tun = null; tun = new Tunnel(m => { asked = m; var raw = "HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello"u8.ToArray(); foreach (var (part, seq) in new[] { (raw[20..], 1), (raw[..20], 0) }) tun!.Reply(new() { ["id"] = m["id"]!.DeepClone(), ["seq"] = seq, ["last"] = seq == 0, ["data"] = Convert.ToBase64String(part) }); return true; });
var (status, body) = tun.Call("GET", "files/list", "k", "&path=a%20b").Result; Is(status == 200 && System.Text.Encoding.UTF8.GetString(body) == "hello", true, "the phone's service answers over Bluetooth, in pieces"); Is(asked!["query"]!.AsObject().Str("path"), "a b", "with what was asked");
Is(Tunnel.Fits("files/get") || Tunnel.Fits("../x"), false, "but files themselves don't go that way");
Is(System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(asked.Str("body"))), "", "a request without a body says so");

var keep = Path.Combine(outside, "ledger"); Directory.CreateDirectory(keep); var pics = Path.Combine(outside, "pics"); var phoneHas = new List<(string Id, string Name, string Album, int Size)> { ("1", "a.jpg", "Camera", 5), ("2", "b.jpg", "../../up", 6), ("3", "a.jpg", "Camera", 7), ("4", "a.jpg", "Copies", 5), ("5", "bad.jpg", "Camera", 9) }; int fetched = 0; bool broken = false;
Task<JsonObject> Page(string kind, int from) => Task.FromResult(new JsonObject { ["items"] = new JsonArray([.. phoneHas.Skip(from).Take(2).Select(p => (JsonNode)new JsonObject { ["id"] = p.Id, ["name"] = p.Name, ["album"] = p.Album, ["size"] = p.Size, ["taken"] = 1700000000 })]) });
Task<long> Copy(string kind, string id, string to) { if (broken) throw new IOException("the connection was lost"); fetched++; int n = id == "5" ? 3 : phoneHas.First(p => p.Id == id).Size; File.WriteAllBytes(to, new byte[n]); return Task.FromResult((long)n); }
BackupRun Back() => new PhotoBackup(keep).Run("AA", "My: Pixel", pics, false, Page, Copy, default).Result;
var one = Back(); Is($"{one.Copied} {one.Duplicates} {one.Failed} {one.Bytes}", "3 1 1 18", "the backup copies each photo once, skips a twin and reports one that came out short"); var there = string.Join(",", Directory.EnumerateFiles(pics, "*", SearchOption.AllDirectories).Select(p => Path.GetRelativePath(pics, p)).Order(StringComparer.Ordinal));
Is(there.Split(',').Length == 3 && there.Split(',').All(p => p.StartsWith("My_ Pixel" + Path.DirectorySeparatorChar) && !p.Contains("..")) && !there.Contains("bad"), true, "into a folder for the phone and album, nothing outside it or half done"); Is(File.GetLastWriteTimeUtc(Path.Combine(pics, there.Split(',')[0])).Year, 2023, "with the date it was taken");
File.AppendAllText(Path.Combine(keep, "backup.jsonl"), "{\"Phone\":\"A"); fetched = 0; foreach (var p in Directory.EnumerateFiles(pics, "b.jpg", SearchOption.AllDirectories).ToList()) File.Delete(p); one = Back(); Is($"{one.Copied} {fetched}", "0 1", "the next run only tries the failed one, even after a power cut, and leaves deleted photos alone");
phoneHas.Insert(0, ("6", "new.jpg", "Camera", 4)); broken = true; one = Back(); Is($"{one.Copied} {one.Error}", "0 the connection was lost", "a lost link ends the run"); broken = false; Is(Back().Copied, 1, "and the next one goes on"); Is(new PhotoBackup(keep) is { Items: 4, Runs.Count: 4 }, true, "totals and history are kept");
var cal = new PcCalendar(Path.Combine(outside, "cal.json")); cal.Put(new("x", "Dentist", noon, null, "", 15)); Is(cal.Due(noon.AddMinutes(-16)).Count, 0, "no reminder too early"); Is(cal.Due(noon.AddMinutes(-15)).Count, 1, "a reminder on time"); Is(new PcCalendar(Path.Combine(outside, "cal.json")).Due(noon).Count, 0, "only once, also after a restart");
cal.Put(cal.All[0] with { Start = noon.AddDays(1), Reminded = false }); Is(cal.Due(noon.AddDays(1).AddMinutes(31)).Count, 0, "none for what has long started"); cal.Remove("x"); Is(cal.All.Count, 0, "an event can be deleted");
at = 0; var lq = new LinkQuality(() => at); void Pings(int n, double trip) { for (int i = 0; i < n; i++) { var no = lq.Sent(); at += trip; if (trip < 6) { lq.Answered(no); lq.Heard(); } at += 10; } }
Is(lq.Now(0).Label, "Measuring…", "no rating before the first answer"); Pings(6, .3); Is(lq.Now(0) is { Score: 100, Trip: 300 }, true, "a sleepy Bluetooth link is a good link"); Is(lq.Now(2).Score, 84, "drops count against it"); Pings(6, 7); Is(lq.Now(0) is { Lost: 6, Tone: "warn" or "error" }, true, "so do lost pings"); Pings(20, .3); Is(lq.Now(0).Lost, 0, "until enough went well again");

// ---- the Wi-Fi link (1.4)
WifiLinkTests.Vectors((ok, what) => Is(ok, true, "Wi-Fi link, " + what));

foreach (var (t, w) in new[] { ("Radio types supported : 802.11b 802.11g 802.11n 802.11ac 802.11ax", true), ("802.11a 802.11g", true), ("Unterstützte Funktypen : 802.11b 802.11g 802.11n", false), ("", true) }) Is(WifiBands.Has5Ghz(t), w, $"5 GHz or not: {t}");
// ---- calling phones that aren't here
{
    const string A = "AA:AA:AA:AA:AA:AA"; var here = new HashSet<string>(); var calls = new List<long>(); bool answers = false, comes = false; long now = 0;
    PhoneCaller New() { here.Clear(); calls.Clear(); return new(() => [A.ToLowerInvariant()], () => here, (a, wanted) => { calls.Add(now); if (!wanted()) bad++; if (comes) here.Add(a); return answers || comes; }); }
    var c = New(); here.Add(A); c.Tick(0); Is(calls.Count, 0, "a phone that is here isn't called");
    c = New(); c.Hurry(0); for (now = 0; now < 1_200_000; now += 2000) c.Tick(now); Is(calls.Count is >= 14 and <= 20, true, "often at first, then seldom");
    c = New(); answers = true; c.Hurry(0); for (now = 0; now < 590_000; now += 2000) c.Tick(now); Is(calls.Count, 1, "a phone that doesn't come is left alone");
    c = New(); answers = false; comes = true; Is(c.Tick(0), true, "a phone that comes was reached"); c.Tick(2000); here.Clear(); c.Tick(100_000); Is(calls.Count, 1, "one that left may come back by itself first"); c.Tick(131_000); Is(calls.Count, 2, "then it is called");
}

// ---- links, names, arrivals and the history (1.3)
foreach (var (t, w) in new (string, string?)[] { ("https://example.com/a?b=1", "https://example.com/a?b=1"), ("example.com", "https://example.com/"), ("file:///C:/x.exe", null), ("javascript:alert(1)", null), ("ms-settings:x", null), (@"\\evil\share", null), ("https://u:p@bank.com", null), ("https://a.b/ --flag", null), ("", null), ("ftp://a.b", null), ("https://", null), ("https://a.b/\u0000x", null) }) Is(WebLink.Check(t), w, $"link \"{t.Replace('\0', '0')}\": {w ?? "refused"}");
Is(WebLink.Check(null), null, "no link is no link"); Is(WebLink.First("see (https://a.org/x_(y)) now"), "https://a.org/x_(y)", "a link is found in a text"); Is(WebLink.First("www.a.org/b."), "https://www.a.org/b", "without the full stop"); Is(WebLink.First("me@a.org file:///x"), null, "an address or a file isn't one");
Is(WebLink.Only(" https://a.org/x \n"), "https://a.org/x", "a copied link opens"); Is(WebLink.Only("https://a.org and more"), null, "a text with a link in it stays a text");
Is(Arrival.Name("My\u202e\nphone\0", "x"), "My phone", "a phone's name is one clean line"); Is(Arrival.Name("  ", "Pixel"), "Pixel", "an empty one changes nothing"); Is(Arrival.Name(new string('a', 500), "x").Length, 60, "a long one is cut");
var got = Path.Combine(outside, "got"); Directory.CreateDirectory(got); byte[] png = [0x89, .. "PNG\r\n\x1a\nrest of the picture"u8];
foreach (var (n, d, w) in new (string, byte[], bool)[] { ("a.png", png, true), ("a.JPG", [0xff, 0xd8, 0xff, 0xe0], true), ("a.pdf", "%PDF-1.7"u8.ToArray(), true), ("a.webp", "RIFF1234WEBPVP8 "u8.ToArray(), true), ("b.webp", "RIFF1234WAVEfmt "u8.ToArray(), false), ("c.png", "MZ program"u8.ToArray(), false), ("a.exe", png, false), ("a.png.exe", png, false), ("a.lnk", png, false), ("a.html", "<html>"u8.ToArray(), false), ("a.svg", "<svg/>"u8.ToArray(), false) }) { File.WriteAllBytes(Path.Combine(got, n), d); Is(Arrival.MayOpen(Path.Combine(got, n)), w, $"{n} {(w ? "may" : "may never")} open by itself"); }
File.CreateSymbolicLink(Path.Combine(got, "link.png"), Path.Combine(got, "a.png")); Is(Arrival.MayOpen(Path.Combine(got, "link.png")) || Arrival.MayOpen(Path.Combine(got, "none.png")) || Arrival.MayOpen(got), false, "nor a link, a missing file or a folder");

Directory.CreateDirectory(Path.Combine(outside, "docs")); File.CreateSymbolicLink(Path.Combine(outside, "shortcut"), Path.Combine(home, "b.txt")); int binnedBefore = binned.Count;
Is(Do("rename", ("path", Path.Combine(outside, "shortcut")), ("name", "x")).Bool("ok"), false, "a link elsewhere that points into home can't be renamed"); Is(Do("trash", ("paths", new JsonArray(Path.Combine(outside, "shortcut")))).Bool("ok") || binned.Count != binnedBefore, false, "or binned");
foreach (var n in new[] { "../x", "a/b", @"a\b", "..", "", "CON", "a:b" }) Is(Do("rename", ("path", Path.Combine(home, "b.txt")), ("name", n)).Bool("ok"), false, $"renaming to \"{n}\" is refused");
Is(Do("rename", ("path", Path.Combine(home, "none")), ("name", "y")).Bool("ok"), false, "what isn't there can't be renamed"); Is(Do("rename", ("path", Path.Combine(home, "b.txt")), ("name", "c d.txt")).Bool("ok") && File.Exists(Path.Combine(home, "c d.txt")), true, "an ordinary rename works");

var hist = Path.Combine(outside, "hist"); Directory.CreateDirectory(hist); var clock = noon; int forget = 10; byte[] Flip(byte[] b) => [.. b.Select(x => (byte)(x ^ 0x5a))];
File.WriteAllText(Path.Combine(hist, "history.json"), """{"Clipboard":[{"At":"2026-01-01T10:00:00","Kind":"text","Text":"from before","From":"PC"}],"Handoffs":[]}""");
History Open() => new(hist, Flip, Flip, () => forget, _ => { }, () => clock); var h = Open(); string OnDisk() => System.Text.Encoding.UTF8.GetString(File.ReadAllBytes(Path.Combine(hist, "history.dat")));
Is(h.Clipboard[0].Text == "from before" && !File.Exists(Path.Combine(hist, "history.json")) && !OnDisk().Contains("from before"), true, "a plain history from before is encrypted and the plain file is gone");
h.Pin(h.Clipboard[0].Id, true); for (int i = 0; i < 120; i++) h.Copied($"text {i}", "PC"); Is(h.Clipboard.Count == 101 && h.Clipboard[0].Text == "from before", true, "pinned entries stay on top and outlast the limit");
h.Copied("from before", "Phone"); Is(h.Clipboard[0].Pinned, true, "also when copied again"); Is(h.Copied("Tr0ub4dor&3x", "PC"), false, "a password isn't kept");
h.Copied("482 913", "Phone"); h.Copied("my note", "Phone", true); clock = clock.AddMinutes(9); Is(h.Clipboard.Any(k => k.Text == "482 913"), true, "a code stays for some minutes"); clock = clock.AddMinutes(2); Is(h.Clipboard.Any(k => k.Text is "482 913" or "my note"), false, "and goes, like what was marked private");
forget = 0; h.Copied("482 914", "Phone"); clock = clock.AddYears(1); Is(h.Clipboard.Any(k => k.Text == "482 914"), true, "unless that is turned off");
Is(Open().Clipboard.Count, h.Clipboard.Count, "it is all there after a restart"); h.ClearClipboard(); Is(h.Clipboard.Count, 1, "clearing leaves what is pinned");
var ans = h.Answer(new() { ["type"] = "clip_history" }, true); Is(ans.Str("type") == "clip_history_reply" && ans["items"]!.AsArray().Count == 1, true, "the phone can see the history"); Is(h.Answer([], false) is { } no && !no.Bool("ok") && no["items"]!.AsArray().Count == 0, true, "not when that is off");
foreach (var id in new JsonNode?[] { null, "1 OR 1=1", true, -1, 1e300, new JsonObject() }) Is(h.Answer(new() { ["action"] = "pin", ["id"] = id, ["pinned"] = true }, true).Str("error"), "That entry is gone", "an odd entry number does nothing");
h.Answer(new() { ["action"] = "delete", ["id"] = h.Clipboard[0].Id }, true); Is(h.Clipboard.Count, 1, "the phone can't delete"); h.Answer(new() { ["action"] = "pin", ["id"] = h.Clipboard[0].Id, ["pinned"] = false }, true); Is(h.Clipboard[0].Pinned, false, "but can pin and unpin");
for (int i = 0; i < 20; i++) h.Copied(new string('x', 30_000) + i, "PC"); Is(h.Answer([], true)["items"]!.AsArray().Sum(i => i!["text"]!.GetValue<string>().Length) <= History.PageTotal, true, "an answer stays small enough for Bluetooth");
var locked = new History(hist, _ => throw new InvalidOperationException("no key"), _ => throw new InvalidOperationException("no key"), () => 10, _ => { }); locked.Copied("not in plain", "PC"); Is(locked.Problem.Length > 0 && !File.Exists(Path.Combine(hist, "history.dat")) && File.Exists(Path.Combine(hist, "history.dat.unreadable")) && Directory.GetFiles(hist).All(f => !System.Text.Encoding.UTF8.GetString(File.ReadAllBytes(f)).Contains("not in plain")), true, "without a key nothing is written in plain, and the old file is put aside");

Directory.Delete(home, true); Directory.Delete(outside, true);
Console.WriteLine(bad == 0 ? "phonelink rules: all passed" : $"phonelink rules: {bad} FAILED"); return bad;

static void Pc(string[] args)
{
    var dir = args[1]; bool far = args.Length > 4; int more = far ? 20 : 0;       // other ports, so that both tests can run at once
    Directory.CreateDirectory(dir);
    void Log(string s) => Console.WriteLine("log " + s);
    var trust = new Trust(Path.Combine(dir, "trusted.json"), () => "AA:BB:CC:DD:EE:FF");
    var files = new Transfer("Test-PC", new string('c', 64), Path.Combine(dir, "in"), trust.IsPartner, Log, 54318 + more) { Ask = o => Task.FromResult(!o.Names.Contains("no.bin")) };
    files.Received += (from, paths, folder) => Console.WriteLine($"received {paths.Count} {folder}"); files.Arrived += (path, fp) => Console.WriteLine($"arrived {Path.GetFileName(path)}");
    PhoneConnection? phone = null;
    var l = new TcpListener(IPAddress.Loopback, 54400 + more); l.Start();
    new Thread(() =>
    {
        while (true)
        {
            var c = l.AcceptTcpClient();
            new Thread(() =>
            {
                var p = new PhoneConnection(c.GetStream(), "11:22:33:44:55:66", "Pixel", trust, Log);
                p.Ready += x => { phone = x; Console.WriteLine("ready " + x.Name); }; p.Message += (_, m) => Console.WriteLine("message " + m.ToJsonString());
                Console.WriteLine("ended " + p.Run()); p.Dispose();
            }) { IsBackground = true }.Start();
        }
    }) { IsBackground = true }.Start();
    Relay? relay = null;
    if (far)
    {
        var key = new RelayKey(new string('f', 64), "11:22:33:44:55:66", "Pixel", Convert.FromHexString(args[4])); relay = new Relay(Log, () => files.Port, () => [key]);
        relay.Opened = (k, stream, _) => new Thread(() =>
        {
            var p = new PhoneConnection(stream, k.Address, k.Name, trust, Log, true); p.Message += (_, m) => Console.WriteLine("message " + m.ToJsonString());
            p.Ready += x => { Console.WriteLine($"ready {x.Name} {(x.Internet ? "internet" : "bluetooth")} {x.Fingerprint}"); x.Send(new() { ["type"] = "pc_hello" }); if (x.Send(new() { ["type"] = "p2p_offer" })) Console.WriteLine("message leaked"); };
            Console.WriteLine("ended " + p.Run()); p.Dispose();
        }) { IsBackground = true }.Start();
        bool used = false; relay.Changed += () => { if (relay.InUse != used) Console.WriteLine($"use {used = relay.InUse}"); }; relay.Left += () => Console.WriteLine("left"); relay.Start(args[2], args[3]);
    }
    while (Console.ReadLine() is { } line)
    {
        var w = line.Split(' ', 2);
        if (w[0] == "code") Console.WriteLine("code " + trust.NewCode("Test|PC", TimeSpan.FromMinutes(1)));
        if (w[0] == "used") Console.WriteLine($"used {trust.CodeUsedBy ?? "nobody"} {trust.CodeLeft > TimeSpan.Zero}");
        if (w[0] == "phone") Console.WriteLine($"port {relay?.PhonePort(w[1])}");
        if (w[0] == "expect") { Directory.CreateDirectory(w[1]); files.Expect(phone!.Fingerprint, w[1]); Console.WriteLine("ok"); }
        if (w[0] == "send") _ = Task.Run(async () =>
        {
            var to = await files.Find(phone!.Fingerprint, phone.Name, phone.Ips, phone.Port); if (to == null) { Console.WriteLine("sent nobody"); return; }
            var paths = w[1].Split('|'); var b = new Batch { Sending = true, Peer = to.Name, Files = paths.Length, Total = paths.Sum(p => new FileInfo(p).Length) };
            await files.Send(to, paths, b); Console.WriteLine($"sent {(b.Failed ? "failed " + b.Error : "ok")} {b.Done}/{b.Total}");
        });
    }
}
