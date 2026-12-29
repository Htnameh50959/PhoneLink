using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace PhoneLink.Core;

/// <summary>Things that shouldn't travel by clipboard or stay in the history.</summary>
public static partial class Secrets
{
    static readonly (string What, Regex Look)[] Tokens =
    [
        ("an API key", new(@"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}\b")), ("a GitHub token", new(@"\bgh[pousr]_[A-Za-z0-9]{30,}\b")), ("an AWS key", new(@"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
        ("a Slack token", new(@"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")), ("a Google API key", new(@"\bAIza[0-9A-Za-z_-]{35}\b")), ("a web token", new(@"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ];
    public static string? Reason(string text)
    {
        var t = text.Length > 20000 ? text[..20000] : text;
        if (Regex.IsMatch(t, "-----BEGIN [A-Z ]*PRIVATE KEY-----")) return "a private key";
        foreach (var (what, look) in Tokens) if (look.IsMatch(t)) return what;
        foreach (Match m in Regex.Matches(t, @"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"))
        {
            var d = new string([.. m.Value.Where(char.IsAsciiDigit)]);
            if (d.Length is >= 13 and <= 19 && d.Distinct().Count() > 1 && Luhn(d)) return "a card number";
        }
        var w = t.Trim();
        if (w.Length is >= 10 and <= 64 && !w.Any(char.IsWhiteSpace) && !Regex.IsMatch(w, "^(https?://|www\\.)") && !w.Trim('@').Contains('@')
            && w.Any(char.IsLower) && w.Any(char.IsUpper) && w.Any(char.IsDigit) && w.Any(c => !char.IsLetterOrDigit(c))) return "a password";
        return null;
    }
    static bool Luhn(string d) => d.Reverse().Select((c, i) => (c - '0') * (i % 2 + 1)).Sum(v => v > 9 ? v - 9 : v) % 10 == 0;
}

public sealed class NoteRules
{
    public List<string> Blocked { get; set; } = [];          // package names
    public List<string> Keywords { get; set; } = [];
    public string QuietFrom { get; set; } = ""; public string QuietTo { get; set; } = "";
    public DateTime MuteUntil { get; set; }

    static readonly HashSet<string> CallerId = ["com.truecaller", "com.eyecon.global", "com.callapp.contacts", "com.webascender.callerid", "com.hiya.star", "app.showcaller", "com.syncme.syncmeapp"];
    static readonly Regex Live = new(@"^(incoming (voice |video )?call|call from|calling)\b|identified by truecaller", RegexOptions.IgnoreCase);

    /// <summary>A caller-ID app's "Call from …" while it rings: the call card already says so.</summary>
    static bool IsCallerId(string package, string title, string text) => CallerId.Contains(package) && !title.StartsWith("missed", StringComparison.OrdinalIgnoreCase) && (Live.IsMatch(title.Trim()) || Live.IsMatch(text.Trim()));

    public bool Show(JsonObject n, DateTime now)
    {
        string p = n.Str("package"), title = n.Str("title"), text = n.Str("text");
        if (now < MuteUntil || Blocked.Contains(p) || IsCallerId(p, title, text)) return false;
        if (Keywords.Any(k => k.Trim().Length > 0 && (title + "\n" + text).Contains(k.Trim(), StringComparison.OrdinalIgnoreCase))) return false;
        if (TimeOnly.TryParse(QuietFrom, out var a) && TimeOnly.TryParse(QuietTo, out var b) && a != b)
        {
            var t = TimeOnly.FromDateTime(now);
            if (a < b ? t >= a && t < b : t >= a || t < b) return false;
        }
        return true;
    }
}

/// <summary>This computer's files for the phone. The phone thinks in /-paths, so C:\Users\me is /C:/Users/me, and / lists the drives.</summary>
public sealed class ComputerFiles(string home, Action<IReadOnlyList<string>> recycle)
{
    public const int Page = 400, MaxGet = 200;
    readonly bool _win = OperatingSystem.IsWindows();
    readonly string _home = Path.GetFullPath(home);

    public string Out(string p) => _win ? "/" + p.Replace('\\', '/').TrimEnd('/') : p;
    string In(string p)
    {
        p = p.Trim(); if (p.Length == 0) return _home;
        if (!_win) return Path.GetFullPath(p, _home);
        if (!p.StartsWith('/')) return Path.GetFullPath(p, _home);
        p = p[1..].Replace('/', '\\');
        // Only drive paths: \\server\share would make Windows sign in to whatever computer the phone names.
        if (!Regex.IsMatch(p, @"^[A-Za-z]:(\\|$)")) throw new IOException("Not found");
        return Path.GetFullPath(p.Length == 2 ? p + "\\" : p);
    }

    static string Real(string p)
    {
        // follow links in every part of the path, so a link inside home can't lead out of it
        var full = Path.GetFullPath(p); var root = Path.GetPathRoot(full)!; var at = root;
        foreach (var part in full[root.Length..].Split(Path.DirectorySeparatorChar, StringSplitOptions.RemoveEmptyEntries))
        {
            at = Path.Combine(at, part);
            FileSystemInfo i = Directory.Exists(at) ? new DirectoryInfo(at) : new FileInfo(at);
            if (i.Exists && i.ResolveLinkTarget(true) is { } t) at = t.FullName;
        }
        return at;
    }
    bool InHome(string p)
    {
        var c = _win ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal; var (r, h) = (Real(p), Real(_home));
        return r.Equals(h, c) || r.StartsWith(h + Path.DirectorySeparatorChar, c);
    }
    bool IsHome(string p) => Real(p).Equals(Real(_home), _win ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal);
    /// <summary>For renaming and the Recycle Bin: the thing itself, so the folder it is in must be inside home too. (A link elsewhere that points into home isn't.)</summary>
    string MyItem(string p) { var f = Mine(p); return IsHome(f) || InHome(Path.GetDirectoryName(f.TrimEnd(Path.DirectorySeparatorChar))!) ? f : throw new UnauthorizedAccessException("Changes are allowed only inside your home folder"); }
    string Mine(string p) { var f = In(p); return InHome(f) ? f : throw new UnauthorizedAccessException("Changes are allowed only inside your home folder"); }
    static string Name(string n) => n.Trim() is { Length: > 0 and <= 255 } t && Transfer.SafeName(t) == t ? t : throw new IOException("That isn't a valid name");

    public JsonObject List(string path, bool hidden, int offset)
    {
        if (_win && path.Trim() == "/")
        {
            var drives = new JsonArray([.. DriveInfo.GetDrives().Where(d => d.IsReady).Select(d => (JsonNode)new JsonObject { ["n"] = d.Name.TrimEnd('\\'), ["d"] = true, ["s"] = 0, ["m"] = 0 })]);
            return new() { ["path"] = "/", ["parent"] = "", ["home"] = Out(_home), ["offset"] = 0, ["total"] = drives.Count, ["more"] = false, ["entries"] = drives, ["writable"] = false };
        }
        var dir = new DirectoryInfo(In(path)); if (!dir.Exists) throw new IOException("Not found");
        var all = dir.EnumerateFileSystemInfos("*", new EnumerationOptions { IgnoreInaccessible = true, AttributesToSkip = 0 })
            .Where(e => hidden || !e.Name.StartsWith('.') && (e.Attributes & (FileAttributes.Hidden | FileAttributes.System)) == 0)
            .Select(e => (e.Name, Dir: (e.Attributes & FileAttributes.Directory) != 0, Info: e)).OrderBy(e => !e.Dir).ThenBy(e => e.Name, StringComparer.CurrentCultureIgnoreCase).ToList();
        offset = Math.Clamp(offset, 0, all.Count); var page = new JsonArray();
        foreach (var e in all.Skip(offset).Take(Page))
        {
            long size = 0, m = 0; try { if (e.Info is FileInfo f) size = f.Length; m = new DateTimeOffset(e.Info.LastWriteTimeUtc).ToUnixTimeSeconds(); } catch (Exception x) when (x is IOException or UnauthorizedAccessException) { }
            page.Add(new JsonObject { ["n"] = e.Name, ["d"] = e.Dir, ["s"] = size, ["m"] = m });
        }
        return new() { ["path"] = Out(dir.FullName) is { Length: > 0 } o ? o : "/", ["parent"] = dir.Parent is { } up ? Out(up.FullName) is { Length: > 0 } u ? u : "/" : _win ? "/" : "", ["home"] = Out(_home), ["offset"] = offset, ["total"] = all.Count, ["more"] = offset + page.Count < all.Count, ["entries"] = page, ["writable"] = InHome(dir.FullName) };
    }

    /// <summary>Answers one request. <paramref name="send"/> sends files to the phone, <paramref name="expect"/> prepares for its upload.</summary>
    public JsonObject Handle(JsonObject m, Func<IReadOnlyList<string>, int> send, Func<string, bool> expect)
    {
        var action = m.Str("action"); var reply = new JsonObject { ["type"] = "pc_files_reply", ["id"] = m["id"]?.DeepClone(), ["action"] = action };
        try
        {
            JsonObject r;
            switch (action)
            {
                case "list": r = List(m.Str("path"), m.Bool("hidden"), m.Int("offset")); break;
                case "get":
                    var want = m.Strings("paths").Take(MaxGet).Select(In).ToList(); var files = want.Where(File.Exists).ToList();
                    if (files.Count == 0) throw new IOException("Pick files to download: folders can't be sent");
                    r = new() { ["count"] = send(files), ["skipped"] = want.Count - files.Count }; break;
                case "upload":
                    var to = Mine(m.Str("dir")); if (!Directory.Exists(to)) throw new IOException("Not a folder");
                    if (!expect(to)) throw new IOException("This phone isn't set up for file transfer yet");
                    r = new() { ["dir"] = Out(to) }; break;
                case "mkdir":
                    var parent = Mine(m.Str("path")); var made = Path.Combine(parent, Name(m.Str("name")));
                    if (Path.Exists(made)) throw new IOException("Something with that name is already there");
                    Directory.CreateDirectory(made); r = new() { ["path"] = Out(parent) }; break;
                case "rename":
                    var old = MyItem(m.Str("path")); if (!Path.Exists(old)) throw new IOException("It isn't there any more"); if (IsHome(old)) throw new UnauthorizedAccessException("Your home folder can't be renamed");
                    var into = Path.Combine(Path.GetDirectoryName(old)!, Name(m.Str("name"))); if (Path.Exists(into)) throw new IOException("Something with that name is already there");
                    if (Directory.Exists(old)) Directory.Move(old, into); else File.Move(old, into);
                    r = new() { ["path"] = Out(Path.GetDirectoryName(old)!) }; break;
                case "trash":
                    var gone = m.Strings("paths").Take(MaxGet).Select(MyItem).ToList(); if (gone.Count == 0) throw new IOException("Nothing to move to Trash");
                    if (gone.Any(IsHome)) throw new UnauthorizedAccessException("Your home folder can't be moved to Trash");
                    recycle(gone); r = new() { ["count"] = gone.Count, ["path"] = Out(Path.GetDirectoryName(gone[0])!) }; break;
                default: throw new IOException($"Unknown request: {action}");
            }
            foreach (var (k, v) in r) reply[k] = v?.DeepClone();
            reply["ok"] = true;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or System.Security.SecurityException)
        { reply["ok"] = false; reply["error"] = e is UnauthorizedAccessException && e.Message.StartsWith("Access") ? "Permission denied" : e.Message; }
        return reply;
    }
}
