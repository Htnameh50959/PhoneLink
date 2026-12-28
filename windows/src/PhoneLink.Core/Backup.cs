using System.Text.Json;
using System.Text.Json.Nodes;

namespace PhoneLink.Core;

public sealed record BackupRun(string Phone, DateTime Started, int Copied, int Duplicates, int Failed, long Bytes, string Error);

/// <summary>Copies the phone's photos into a folder for each album, each one once. What was copied is kept in a list,
/// so a photo deleted or moved here doesn't come back.</summary>
public sealed class PhotoBackup
{
    sealed record Copied(string Phone, string Key, string Name, long Size, string Path, bool Twin);
    readonly string _list, _runsFile; readonly HashSet<(string, string)> _have = []; readonly Dictionary<(string, string, long), string> _byName = []; readonly List<BackupRun> _runs = []; readonly Lock _lock = new();
    public int Items { get; private set; }
    public long Bytes { get; private set; }
    public IReadOnlyList<BackupRun> Runs { get { lock (_lock) return [.. _runs]; } }

    public PhotoBackup(string folder)
    {
        _list = Path.Combine(folder, "backup.jsonl"); _runsFile = Path.Combine(folder, "backup-runs.json");
        try { foreach (var line in File.ReadLines(_list)) try { if (JsonSerializer.Deserialize<Copied>(line) is { } c) Add(c); } catch (JsonException) { } using var f = File.Open(_list, FileMode.Open); if (f.Length > 0) { f.Position = f.Length - 1; if (f.ReadByte() != 10) f.WriteByte(10); } } catch (IOException) { }      // a line cut short by a power cut: that photo is looked at again
        try { _runs = JsonSerializer.Deserialize<List<BackupRun>>(File.ReadAllText(_runsFile)) ?? []; } catch (Exception e) when (e is IOException or JsonException) { }
    }
    void Add(Copied c) { lock (_lock) { if (!_have.Add((c.Phone, c.Key))) return; _byName.TryAdd((c.Phone, c.Name, c.Size), c.Path); if (!c.Twin) { Items++; Bytes += c.Size; } } }
    void Keep(Copied c) { File.AppendAllText(_list, JsonSerializer.Serialize(c) + "\n"); Add(c); }

    /// <param name="id">Tells phones with the same name apart.</param>
    /// <param name="list">A page of the phone's media, by kind and offset.</param>
    /// <param name="save">Copies one item (kind, id) to a path and returns its size.</param>
    public async Task<BackupRun> Run(string id, string phone, string folder, bool videos, Func<string, int, Task<JsonObject>> list, Func<string, string, string, Task<long>> save, CancellationToken stop)
    {
        var began = DateTime.Now; int copied = 0, twins = 0, failed = 0, inRow = 0; long bytes = 0; string error = "";
        try
        {
            foreach (var kind in videos ? new[] { "image", "video" } : ["image"])
                for (int at = 0; ;)
                {
                    var items = ((await list(kind, at))["items"] as JsonArray ?? []).OfType<JsonObject>().ToList(); if (items.Count == 0) break; at += items.Count;
                    foreach (var i in items)
                    {
                        stop.ThrowIfCancellationRequested(); string item = i.Str("id"), key = $"{kind}:{item}"; lock (_lock) if (_have.Contains((id, key))) continue;
                        string name = Transfer.SafeName(i.Str("name") is { Length: > 0 } n ? n : $"{kind}-{item}"), album = Transfer.SafeName(i.Str("album") is { Length: > 0 } a ? a : "Camera"); long size = (long)i.Num("size");
                        var into = Path.Combine(folder, Transfer.SafeName(phone.Length > 0 ? phone : "Phone"), album); var path = Path.Combine(into, name); string? twin; lock (_lock) _byName.TryGetValue((id, name, size), out twin);
                        if (twin == null && size > 0 && new FileInfo(path) is { Exists: true } there && there.Length == size) twin = path;
                        if (twin != null) { Keep(new(id, key, name, size, twin, true)); twins++; continue; }
                        try
                        {
                            Directory.CreateDirectory(into); path = Transfer.Free(into, name); long got = await save(kind, item, path); inRow = 0;
                            if (size > 0 && got != size) { File.Delete(path); failed++; error = $"{name}: its size differs from the phone's"; continue; }
                            if (i.Num("taken") is > 0 and < 32503680000 and var t) try { File.SetLastWriteTimeUtc(path, DateTimeOffset.FromUnixTimeSeconds((long)t).UtcDateTime); } catch (IOException) { }
                            Keep(new(id, key, name, got, path, false)); copied++; bytes += got;
                        }
                        catch (Transfer.PhoneSaidNo e) { failed++; error = e.Message; }       // this one only: it may have been deleted meanwhile
                        catch (HttpRequestException e) when (inRow++ < 2) { failed++; error = e.Message; }
                    }
                }
        }
        catch (OperationCanceledException) { error = "Stopped"; }
        catch (Exception e) when (e is IOException or HttpRequestException or UnauthorizedAccessException) { error = e.Message; }
        var run = new BackupRun(phone, began, copied, twins, failed, bytes, error);
        lock (_lock) { _runs.Insert(0, run); if (_runs.Count > 10) _runs.RemoveRange(10, _runs.Count - 10); try { File.WriteAllText(_runsFile, JsonSerializer.Serialize(_runs)); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { } }
        return run;
    }
}

public sealed record PcEvent(string Id, string Title, DateTime Start, DateTime? End, string Location, int Reminder, bool Reminded = false);

/// <summary>This computer's own calendar, beside the phone's.</summary>
public sealed class PcCalendar
{
    readonly string _file; readonly List<PcEvent> _all;
    public PcCalendar(string file) { _file = file; try { _all = JsonSerializer.Deserialize<List<PcEvent>>(File.ReadAllText(file)) ?? []; } catch (Exception e) when (e is IOException or JsonException) { _all = []; } }
    public IReadOnlyList<PcEvent> All => _all;
    /// <summary>Adds an event, or replaces the one with its Id; it reminds again then.</summary>
    public void Put(PcEvent e) { int at = _all.FindIndex(x => x.Id == e.Id); if (at < 0) _all.Add(e); else _all[at] = e; Save(); }
    public void Remove(string id) { _all.RemoveAll(e => e.Id == id); Save(); }
    /// <summary>Events whose reminder is due, each once: from its time until half an hour after the start.</summary>
    public List<PcEvent> Due(DateTime now)
    {
        var due = _all.Where(e => e.Reminder >= 0 && !e.Reminded && e.Start.AddMinutes(-e.Reminder) <= now && now < e.Start.AddMinutes(30)).ToList();
        foreach (var e in due) _all[_all.IndexOf(e)] = e with { Reminded = true }; if (due.Count > 0) Save(); return due;
    }
    void Save() { var t = _file + ".tmp"; File.WriteAllText(t, JsonSerializer.Serialize(_all)); File.Move(t, _file, true); }
}
