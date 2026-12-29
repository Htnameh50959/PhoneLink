using System.Text;
using System.Text.RegularExpressions;

namespace PhoneLink.Core;

/// <summary>Web links that travel between the devices. Only http and https, and checked again by whoever opens them.</summary>
public static partial class WebLink
{
    [GeneratedRegex(@"\b(?:https?://|www\.)[^\s<>""'`]+", RegexOptions.IgnoreCase)] private static partial Regex Look();

    /// <summary>The link ready to open, or null when it isn't a plain web link.</summary>
    public static string? Check(string? text)
    {
        var t = (text ?? "").Trim(); if (t.Length is 0 or > 8000 || t.Any(c => char.IsWhiteSpace(c) || char.IsControl(c))) return null;
        if (!t.Contains("://")) t = "https://" + t;
        return Uri.TryCreate(t, UriKind.Absolute, out var u) && (u.Scheme == Uri.UriSchemeHttp || u.Scheme == Uri.UriSchemeHttps) && u.Host.Length > 0 && u.UserInfo.Length == 0 && !t.Split('/')[2].Contains('@') ? u.AbsoluteUri : null;
    }
    /// <summary>The first web link in a text, or null.</summary>
    public static string? First(string? text)
    {
        var t = text ?? ""; if (t.Length > 20_000) t = t[..20_000];
        foreach (Match m in Look().Matches(t))
        {
            const string end = ".,;:!?…"; var s = m.Value.TrimEnd(end.ToCharArray());
            while (s.Length > 0 && ")]}".IndexOf(s[^1]) is >= 0 and var i && s.Count(c => c == s[^1]) > s.Count(c => c == "([{"[i])) s = s[..^1].TrimEnd(end.ToCharArray());
            if (Check(s) is { } ok) return ok;
        }
        return null;
    }
    /// <summary>The link when the text is a link and nothing else.</summary>
    public static string? Only(string? text) { var t = (text ?? "").Trim(); return Look().Match(t) is { Success: true, Index: 0 } && !t.Any(char.IsWhiteSpace) ? Check(t) : null; }
}

/// <summary>What another device says about itself or sends along, and what this computer makes of it.</summary>
public static class Arrival
{
    static readonly Dictionary<string, byte[][]> Starts = new(StringComparer.OrdinalIgnoreCase)
    {
        [".png"] = [[0x89, .. "PNG\r\n\x1a\n"u8]], [".jpg"] = [[0xff, 0xd8, 0xff]], [".jpeg"] = [[0xff, 0xd8, 0xff]], [".gif"] = ["GIF87a"u8.ToArray(), "GIF89a"u8.ToArray()], [".webp"] = ["RIFF"u8.ToArray()], [".pdf"] = ["%PDF-"u8.ToArray()],
    };
    /// <summary>True for a picture or PDF, by the saved file's own name and first bytes: only these may open by themselves, and only where that was turned on.</summary>
    public static bool MayOpen(string path)
    {
        try
        {
            var f = new FileInfo(path); if (!Starts.TryGetValue(f.Extension, out var starts) || !f.Exists || f.LinkTarget != null) return false;
            var head = new byte[16]; using var s = f.OpenRead(); int n = s.ReadAtLeast(head, 16, false); var h = head.AsSpan(0, n).ToArray();
            return starts.Any(x => h.AsSpan().StartsWith(x)) && (!f.Extension.Equals(".webp", StringComparison.OrdinalIgnoreCase) || n >= 12 && h.AsSpan(8, 4).SequenceEqual("WEBP"u8));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or ArgumentException) { return false; }
    }
    /// <summary>A name another device gives itself: one line, nothing invisible, at most 60 characters.</summary>
    public static string Name(string? given, string or)
    {
        var b = new StringBuilder();
        foreach (var r in (given ?? "").EnumerateRunes())
        {
            if (r.Value is >= 0x200b and <= 0x200f or >= 0x202a and <= 0x202e or >= 0x2060 and <= 0x2069) continue;       // would let a name read as something else
            b.Append(Rune.IsControl(r) || Rune.IsWhiteSpace(r) || r.Value == 0xfffd ? " " : r.ToString());
        }
        var t = string.Join(' ', b.ToString().Split(' ', StringSplitOptions.RemoveEmptyEntries)); if (t.Length > 60) t = t[..(char.IsHighSurrogate(t[59]) ? 59 : 60)].Trim();
        return t.Length > 0 ? t : or;
    }
}
