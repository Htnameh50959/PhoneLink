using System.IO;
using System.Net.Http;
using System.Windows.Threading;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>What happens by itself: the photo backup every half hour while a phone is here, and reminders for this computer's events.</summary>
public sealed class Sync
{
    readonly Hub _hub; readonly DispatcherTimer _tick = new() { Interval = TimeSpan.FromSeconds(30) }; DateTime _last; CancellationTokenSource? _stop;
    public PcCalendar Calendar { get; } = new(Path.Combine(AppHost.DataDir, "calendar.json"));
    public PhotoBackup Photos { get; } = new(AppHost.DataDir);
    public bool Running => _stop != null;
    public event Action? Changed;

    public Sync(Hub hub) { _hub = hub; _tick.Tick += (_, _) => Round(); _tick.Start(); }
    void Round()
    {
        AppHost.Try("reminders", () => { foreach (var e in Calendar.Due(DateTime.Now)) Cards.Tell(e.Title, $"{e.Start:ddd d MMM, HH:mm}{(e.Location.Length > 0 ? $" · {e.Location}" : "")}"); });
        // never by itself over the internet: that is the phone's mobile data
        if (_hub.Settings.Backup && _hub.Phone is { Internet: false } && DateTime.UtcNow - _last > TimeSpan.FromMinutes(30)) _ = Backup();
    }
    public void Stop() => _stop?.Cancel();
    public async Task Backup()
    {
        if (_stop != null || _hub.Phone is not { } p) return;
        _last = DateTime.UtcNow; using var stop = _stop = new(); Changed?.Invoke(); var s = _hub.Settings;
        try
        {
            var run = await Photos.Run(p.Address, p.Name, s.BackupFolder, s.BackupVideos,
                async (kind, at) => { if (_hub.Phone != p) throw new IOException("The phone disconnected."); var a = await _hub.Ask("GET", "media/list", $"&kind={kind}&offset={at}&limit=200"); return a.Got ?? throw new IOException(a.Problem); },
                (kind, id, path) => _hub.SavePhoto(p, kind, id, path, stop.Token), stop.Token);
            if (run.Copied > 0 || run.Failed > 0) AppHost.Log($"photo backup from {p.Name}: {run.Copied} new, {run.Failed} failed {run.Error}");
        }
        catch (Exception e) { AppHost.Log($"photo backup: {e}"); }
        finally { _stop = null; Changed?.Invoke(); }
    }
}
