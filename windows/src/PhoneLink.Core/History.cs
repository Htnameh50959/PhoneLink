using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace PhoneLink.Core;

public sealed record Kept(DateTime At, string Kind, string Text, string From, long Id = 0, bool Pinned = false, DateTime? Until = null);

/// <summary>What was copied and handed off, kept encrypted on this computer. Passwords, keys and card numbers are never kept, and codes only for some minutes.</summary>
/// <param name="seal">Encrypts with a key that Windows keeps for this account.</param>
public sealed partial class History
{
    public const int Most = 100, Longest = 20_000, PageItems = 60, PageTotal = 150_000;
    sealed class Saved { public List<Kept> Clipboard { get; set; } = []; public List<Kept> Handoffs { get; set; } = []; }
    readonly Saved _all = new(); readonly string _file, _old; readonly Func<byte[], byte[]> _seal; readonly Action<string> _log; readonly Func<int> _minutes; readonly Func<DateTime> _now;
    /// <summary>Why nothing is being saved, or empty.</summary>
    public string Problem { get; private set; } = "";

    public History(string folder, Func<byte[], byte[]> seal, Func<byte[], byte[]> open, Func<int> minutes, Action<string> log, Func<DateTime>? now = null)
    {
        (_file, _old, _seal, _log, _minutes, _now) = (Path.Combine(folder, "history.dat"), Path.Combine(folder, "history.json"), seal, log, minutes, now ?? (() => DateTime.Now));
        byte[]? raw = null;
        try { if (File.Exists(_file)) raw = open(File.ReadAllBytes(_file)); }
        catch (Exception e) when (e is not OutOfMemoryException)
        {
            log($"the history can't be read: {e.Message}");        // another account's, or damaged: put aside, never written over
            try { File.Move(_file, _file + ".unreadable", true); } catch (Exception x) when (x is IOException or UnauthorizedAccessException) { Problem = "The history file can't be used"; }
        }
        bool plain = false; try { if (raw == null && File.Exists(_old)) { raw = File.ReadAllBytes(_old); plain = true; } } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        try { if (raw != null && JsonSerializer.Deserialize<Saved>(raw) is { } s) _all = new() { Clipboard = Clean(s.Clipboard), Handoffs = Clean(s.Handoffs) }; } catch (JsonException) { }
        long id = 0; foreach (var l in new[] { _all.Clipboard, _all.Handoffs }) for (int i = l.Count - 1; i >= 0; i--) l[i] = l[i] with { Id = ++id };
        _last = id;
        if (plain && Save()) Wipe(_old);        // up to 1.2.7 it was plain text
    }
    long _last;
    static List<Kept> Clean(List<Kept>? l) => [.. (l ?? []).Where(k => k is { Text: not null, Kind: not null, From: not null })];
    static void Wipe(string file) { try { using (var f = File.OpenWrite(file)) { var none = new byte[f.Length]; f.Write(none); f.Flush(true); } File.Delete(file); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { } }

    /// <summary>Pinned first, then the newest.</summary>
    public IReadOnlyList<Kept> Clipboard { get { Expire(); return [.. _all.Clipboard.OrderByDescending(k => k.Pinned)]; } }
    public IReadOnlyList<Kept> Handoffs => _all.Handoffs;
    public event Action? Changed;

    [GeneratedRegex(@"^(?:[A-Za-z]{1,3}-)?\d{3,4}[ -]?\d{2,4}$")] private static partial Regex Code();
    [GeneratedRegex(@"\b(?:otp|passcode|pin|(?:verification|security|login|one[- ]time)\s+(?:code|password)|code)\b", RegexOptions.IgnoreCase)] private static partial Regex CodeWords();
    [GeneratedRegex(@"(?<!\d)\d{4,8}(?!\d)")] private static partial Regex Digits();
    /// <summary>A one-time code, or a short message with one: useful for minutes, then only a risk.</summary>
    public static bool ShortLived(string text) { var t = text.Trim(); if (Code().IsMatch(t)) return t.Count(char.IsAsciiDigit) is >= 5 and <= 8; return t.Length <= 200 && CodeWords().IsMatch(t) && Digits().IsMatch(t); }

    DateTime? Until(string text, bool sensitive) => _minutes() is > 0 and var m && (sensitive || ShortLived(text)) ? _now().AddMinutes(m) : null;
    void Expire() { if (_all.Clipboard.RemoveAll(k => !k.Pinned && k.Until <= _now()) > 0) Save(); }

    /// <summary>False when it looked like a secret, so it wasn't kept.</summary>
    public bool Copied(string text, string from, bool sensitive = false)
    {
        if (text.Trim().Length == 0 || Secrets.Reason(text) != null) return false;
        Put(_all.Clipboard, new(_now(), "text", Cut(text, Longest), from, ++_last, false, Until(text, sensitive))); return true;
    }
    public void HandedOff(string kind, string text) { if (Secrets.Reason(text) == null && !ShortLived(text)) Put(_all.Handoffs, new(_now(), kind, Cut(text, Longest), "PC", ++_last)); }
    void Put(List<Kept> l, Kept k)
    {
        if (l.Any(x => x.Pinned && x.Text == k.Text && x.Kind == k.Kind)) k = k with { Pinned = true, Until = null };        // copied again: it stays pinned
        l.RemoveAll(x => x.Text == k.Text && x.Kind == k.Kind); l.Insert(0, k);
        while (l.Count(x => !x.Pinned) > Most) l.RemoveAt(l.FindLastIndex(x => !x.Pinned));
        Tell();
    }
    public bool Pin(long id, bool on)
    {
        Expire(); int i = _all.Clipboard.FindIndex(k => k.Id == id); if (i < 0) return false; var was = _all.Clipboard[i];
        _all.Clipboard[i] = was with { Pinned = on, Until = on ? null : Until(was.Text, false) }; Tell(); return true;
    }
    public void Remove(Kept k) { if (_all.Clipboard.RemoveAll(x => x.Id == k.Id) + _all.Handoffs.RemoveAll(x => x.Id == k.Id) > 0) Tell(); }
    /// <summary>Everything that isn't pinned.</summary>
    public void ClearClipboard(bool pinnedToo = false) { _all.Clipboard.RemoveAll(k => pinnedToo || !k.Pinned); Tell(); }
    public void ClearHandoffs() { _all.Handoffs.Clear(); Tell(); }
    void Tell() { Save(); Changed?.Invoke(); }
    bool Save()
    {
        if (Problem == "The history file can't be used") return false;
        try { var next = _file + ".new"; File.WriteAllBytes(next, _seal(JsonSerializer.SerializeToUtf8Bytes(_all))); File.Move(next, _file, true); Problem = ""; return true; }
        catch (Exception e) when (e is not OutOfMemoryException) { Problem = "Windows can't encrypt the history right now, so it isn't saved"; _log($"saving the history: {e.Message}"); return false; }
    }

    /// <summary>Answers the phone's "Clipboard history" page. It can look and pin, nothing else.</summary>
    public JsonObject Answer(JsonObject m, bool shared)
    {
        var r = new JsonObject { ["type"] = "clip_history_reply", ["ok"] = shared, ["items"] = new JsonArray() };
        if (!shared) { r["error"] = "The computer doesn't share its clipboard history (PhoneLink → Super Clipboard)"; return r; }
        if (m.Str("action") == "pin" && !(m["id"] is JsonValue v && v.TryGetValue(out long id) && Pin(id, m.Bool("pinned")))) r["error"] = "That entry is gone";
        var items = new JsonArray(); int total = 0;
        foreach (var k in Clipboard.Take(PageItems))
        {
            if (Secrets.Reason(k.Text) != null) continue; if ((total += k.Text.Length) > PageTotal) break;
            items.Add(new JsonObject { ["id"] = k.Id, ["text"] = k.Text, ["from"] = k.From, ["at"] = new DateTimeOffset(k.At).ToUnixTimeSeconds(), ["pinned"] = k.Pinned, ["soon"] = k.Until != null, ["cut"] = k.Text.Length >= Longest });
        }
        r["items"] = items; return r;
    }
    static string Cut(string s, int n) => s.Length <= n ? s : s[..(char.IsHighSurrogate(s[n - 1]) ? n - 1 : n)];
}
