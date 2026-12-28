// "unit": rules on their own. "pc <folder>": a computer for phone_test.py to connect to.
using System.Net;
using System.Net.Sockets;
using System.Text.Json.Nodes;
using PhoneLink.Core;

if (args[0] == "pc") { Pc(args[1]); return 0; }
int bad = 0;
void Is<T>(T got, T want, string what) { bool ok = Equals(got, want); if (!ok) bad++; Console.WriteLine($"{(ok ? "PASS" : "FAIL")}  {what}{(ok ? "" : $"  got {got}, wanted {want}")}"); }

foreach (var (n, w) in new[] { ("../../evil.txt", "evil.txt"), (@"..\..\evil.txt", "evil.txt"), ("a:b?.txt", "a_b_.txt"), ("CON.txt", "_CON.txt"), ("..", "file"), ("", "file"), ("x. . ", "x"), ("résumé 😀.pdf", "résumé 😀.pdf") }) Is(Transfer.SafeName(n), w, $"file name \"{n}\" becomes \"{w}\"");
Is(Transfer.SafeName(new string('a', 400) + ".jpg").EndsWith(".jpg"), true, "long names keep their ending");
foreach (var (t, w) in new[] { ("4111 1111 1111 1111", "a card number"), ("4111 1111 1111 1112", null), ("Tr0ub4dor&3x", "a password"), ("hello world", null), ("https://Example.com/A1?b=2", null), ("ghp_" + new string('a', 36), "a GitHub token"), ("AKIAIOSFODNN7EXAMPLE", "an AWS key"), ("someone1@Example.com", null) }) Is(Secrets.Reason(t), w, $"clipboard \"{t[..Math.Min(24, t.Length)]}\": {w ?? "fine"}");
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
Directory.Delete(home, true); Directory.Delete(outside, true);
Console.WriteLine(bad == 0 ? "phonelink rules: all passed" : $"phonelink rules: {bad} FAILED"); return bad;

static void Pc(string dir)
{
    Directory.CreateDirectory(dir);
    void Log(string s) => Console.WriteLine("log " + s);
    var trust = new Trust(Path.Combine(dir, "trusted.json"), () => "AA:BB:CC:DD:EE:FF");
    var files = new Transfer("Test-PC", new string('c', 64), Path.Combine(dir, "in"), trust.IsPartner, Log, 54318) { Ask = o => Task.FromResult(!o.Names.Contains("no.bin")) };
    files.Received += (from, paths, folder) => Console.WriteLine($"received {paths.Count} {folder}");
    PhoneConnection? phone = null;
    var l = new TcpListener(IPAddress.Loopback, 54400); l.Start();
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
    while (Console.ReadLine() is { } line)
    {
        var w = line.Split(' ', 2);
        if (w[0] == "code") Console.WriteLine("code " + trust.NewCode("Test|PC", TimeSpan.FromMinutes(1)));
        if (w[0] == "expect") { Directory.CreateDirectory(w[1]); files.Expect(phone!.Fingerprint, w[1]); Console.WriteLine("ok"); }
        if (w[0] == "send") _ = Task.Run(async () =>
        {
            var to = await files.Find(phone!.Fingerprint, phone.Name, phone.Ips, phone.Port); if (to == null) { Console.WriteLine("sent nobody"); return; }
            var paths = w[1].Split('|'); var b = new Batch { Sending = true, Peer = to.Name, Files = paths.Length, Total = paths.Sum(p => new FileInfo(p).Length) };
            await files.Send(to, paths, b); Console.WriteLine($"sent {(b.Failed ? "failed " + b.Error : "ok")} {b.Done}/{b.Total}");
        });
    }
}
