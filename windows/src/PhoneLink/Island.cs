using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json.Nodes;

namespace PhoneLinkApp;

/// <summary>Tells the Island app, if it's running, about transfers, copies and notifications from the phone.</summary>
static class Island
{
    static readonly SemaphoreSlim One = new(1);
    static DateTime _notBefore;
    public static async void Tell(JsonObject m, bool must = false)
    {
        if (DateTime.UtcNow < _notBefore || !await One.WaitAsync(must ? 1000 : 0)) return;
        try
        {
            await using var p = new NamedPipeClientStream(".", "staad.Island", PipeDirection.Out, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
            await p.ConnectAsync(80); await p.WriteAsync(Encoding.UTF8.GetBytes(m.ToJsonString() + "\n")); await p.FlushAsync();
        }
        catch (Exception e) when (e is IOException or TimeoutException or UnauthorizedAccessException) { _notBefore = DateTime.UtcNow.AddSeconds(5); }        // not running
        finally { One.Release(); }
    }
    static readonly SemaphoreSlim Turn = new(1);
    /// <summary>Offers a notification to the island. False when there is no island, or it isn't showing any now.</summary>
    /// <param name="act">open, dismiss or reply, chosen on the island.</param>
    /// <param name="gone">Takes the notification back.</param>
    public static async Task<bool> Show(PhoneNote n, Action<string> act, CancellationToken gone)
    {
        var p = new NamedPipeClientStream(".", "staad.Island.notes", PipeDirection.InOut, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly); bool shown = false;
        await Turn.WaitAsync();     // one after the other, so they stay in order
        try
        {
            var note = new JsonObject { ["app"] = n.App, ["title"] = n.Title, ["text"] = n.Text, ["icon"] = n.Icon is { } i ? Convert.ToBase64String(i) : "", ["reply"] = n.Reply, ["open"] = n.Open, ["dismiss"] = n.Dismiss };
            using var patience = CancellationTokenSource.CreateLinkedTokenSource(gone); await p.ConnectAsync(80, gone); patience.CancelAfter(1500);
            await p.WriteAsync(Encoding.UTF8.GetBytes(note.ToJsonString() + "\n"), patience.Token);
            var r = new StreamReader(p); shown = await r.ReadLineAsync(patience.Token) == "shown"; if (shown) _ = Listen(r);
            return shown;
        }
        catch (Exception e) when (e is IOException or TimeoutException or UnauthorizedAccessException or OperationCanceledException) { return false; }
        finally { Turn.Release(); if (!shown) p.Dispose(); }

        async Task Listen(StreamReader r)
        {
            using (p) try
                {
                    using var end = CancellationTokenSource.CreateLinkedTokenSource(gone); end.CancelAfter(TimeSpan.FromMinutes(10));
                    if (await r.ReadLineAsync(end.Token) is { } what && what is ("open" or "dismiss" or "reply")) act(what);
                }
                catch (Exception e) when (e is IOException or OperationCanceledException) { }
        }
    }
    public static string Cut(string t, int max) => t.Length <= max ? t : t[..(char.IsHighSurrogate(t[max - 1]) ? max - 1 : max)];
}
