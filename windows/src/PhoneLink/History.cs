using System.IO;
using System.Text.Json;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

public sealed record Kept(DateTime At, string Kind, string Text, string From);

/// <summary>What was copied and handed off, kept on this computer. Passwords, keys and card numbers are never kept.</summary>
public sealed class History
{
    const int Most = 100, Longest = 20_000;
    sealed class Saved { public List<Kept> Clipboard { get; set; } = []; public List<Kept> Handoffs { get; set; } = []; }
    readonly Saved _all;
    public History() { try { _all = JsonSerializer.Deserialize<Saved>(File.ReadAllText(FilePath)) ?? new(); } catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException) { _all = new(); } }
    static string FilePath => Path.Combine(AppHost.DataDir, "history.json");
    public IReadOnlyList<Kept> Clipboard => _all.Clipboard;
    public IReadOnlyList<Kept> Handoffs => _all.Handoffs;
    public event Action? Changed;

    /// <summary>False when it looked like a secret, so it wasn't kept.</summary>
    public bool Copied(string text, string from)
    {
        if (text.Trim().Length == 0 || Secrets.Reason(text) != null) return false;
        Put(_all.Clipboard, new(DateTime.Now, "text", Island.Cut(text, Longest), from)); return true;
    }
    public void HandedOff(string kind, string text) { if (Secrets.Reason(text) == null) Put(_all.Handoffs, new(DateTime.Now, kind, Island.Cut(text, Longest), "PC")); }
    void Put(List<Kept> l, Kept k) { l.RemoveAll(x => x.Text == k.Text && x.Kind == k.Kind); l.Insert(0, k); if (l.Count > Most) l.RemoveRange(Most, l.Count - Most); Save(); }
    public void Remove(Kept k) { if (_all.Clipboard.Remove(k) | _all.Handoffs.Remove(k)) Save(); }
    public void ClearClipboard() { _all.Clipboard.Clear(); Save(); }
    public void ClearHandoffs() { _all.Handoffs.Clear(); Save(); }
    void Save() { AppHost.Try("saving the history", () => File.WriteAllText(FilePath, JsonSerializer.Serialize(_all))); Changed?.Invoke(); }
}
