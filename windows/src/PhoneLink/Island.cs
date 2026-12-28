using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Text.Json.Nodes;

namespace PhoneLinkApp;

/// <summary>Tells the Island app, if it's running, about transfers and copies from the phone.</summary>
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
    public static string Cut(string t, int max) => t.Length <= max ? t : t[..(char.IsHighSurrogate(t[max - 1]) ? max - 1 : max)];
}
