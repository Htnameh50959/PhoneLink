using System.Collections.Concurrent;
using System.Text;
using System.Text.Json.Nodes;

namespace PhoneLink.Core;

/// <summary>The phone's file and photo service over the message link, for when the two share no network.
/// Lists, thumbnails and small changes only: file contents would hold up calls and the touchpad.</summary>
public sealed class Tunnel(Func<JsonObject, bool> send)
{
    const int MaxReply = 6 * 1024 * 1024;
    static readonly HashSet<string> Contents = ["files/get", "media/file", "files/put", "media/upload"];
    sealed class Waiting { public readonly SortedDictionary<int, byte[]> Parts = []; public int Size; public readonly TaskCompletionSource<byte[]> Done = new(TaskCreationOptions.RunContinuationsAsynchronously); }
    readonly ConcurrentDictionary<int, Waiting> _open = new(); readonly SemaphoreSlim _two = new(2); int _id;
    public static bool Fits(string route) => !Contents.Contains(route) && !route.Contains("..") && !route.StartsWith('/');

    /// <returns>The status and body of the phone's answer.</returns>
    public async Task<(int Status, byte[] Body)> Call(string method, string route, string key, string query, byte[]? body = null, double seconds = 30)
    {
        if (!Fits(route)) throw new IOException("Files don't travel over Bluetooth. Connect both to the same Wi-Fi.");
        if (!await _two.WaitAsync(TimeSpan.FromSeconds(seconds))) throw new IOException("The Bluetooth link is busy. Try again.");
        int id = Interlocked.Increment(ref _id); var w = _open[id] = new Waiting();
        try
        {
            var q = new JsonObject { ["key"] = key };
            foreach (var part in query.Split('&', StringSplitOptions.RemoveEmptyEntries)) { int eq = part.IndexOf('='); if (eq > 0) q[Uri.UnescapeDataString(part[..eq])] = Uri.UnescapeDataString(part[(eq + 1)..]); }
            if (!send(new() { ["type"] = "phone_api_call", ["id"] = id, ["method"] = method, ["route"] = route, ["query"] = q, ["body"] = Convert.ToBase64String(body ?? []) })) throw new IOException("The phone isn't connected.");
            if (await Task.WhenAny(w.Done.Task, Task.Delay(TimeSpan.FromSeconds(seconds))) != w.Done.Task) throw new IOException("The phone didn't answer over Bluetooth.");
            return Parse(await w.Done.Task);
        }
        finally { _open.TryRemove(id, out _); _two.Release(); }
    }

    public void Reply(JsonObject m)
    {
        if (!_open.TryGetValue(m.Int("id"), out var w)) return; byte[] data; try { data = Convert.FromBase64String(m.Str("data")); } catch (FormatException) { return; }
        lock (w)
        {
            w.Parts[m.Int("seq")] = data; w.Size += data.Length;
            if (w.Size > MaxReply) w.Done.TrySetException(new IOException("The phone's answer was too large for Bluetooth."));
            else if (m.Bool("last")) w.Done.TrySetResult([.. w.Parts.Values.SelectMany(x => x)]);
        }
    }
    /// <summary>The link dropped: nobody should wait for the time-out.</summary>
    public void Fail() { foreach (var w in _open.Values) w.Done.TrySetException(new IOException("The phone disconnected.")); }

    public static (int, byte[]) Parse(byte[] raw)
    {
        int at = raw.AsSpan().IndexOf("\r\n\r\n"u8); var head = Encoding.Latin1.GetString(raw, 0, Math.Max(0, at)).Split("\r\n"); var first = head[0].Split(' ');
        if (at < 0 || first.Length < 2 || !int.TryParse(first[1], out int status)) throw new IOException("The phone sent an unreadable answer.");
        var body = raw[(at + 4)..]; var length = head.Skip(1).FirstOrDefault(h => h.StartsWith("content-length:", StringComparison.OrdinalIgnoreCase));
        return (status, length != null && int.TryParse(length[15..], out int n) && n >= 0 && n < body.Length ? body[..n] : body);
    }
}
