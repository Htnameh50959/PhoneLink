using System.IO;
using System.Windows;
using WinCommon;

namespace PhoneLinkApp;

public partial class App : Application
{
    Tray? _tray;
    Hub? _hub;
    MainWindow? _window;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        if (e.Args is ["--camera", var how]) { Shutdown(VirtualCamera.Install(how == "on")); return; }        // started by the app itself, as administrator
        if (e.Args is ["--firewall", var rule]) { Shutdown(Firewall.Run(rule)); return; }
        if (e.Args is ["--switch", var other]) { Shutdown(OtherSystem.Install(other == "on")); return; }
        if (e.Args is ["--wake", var wakes]) { Shutdown(Wake.Install(wakes == "on")); return; }
        bool first = AppHost.Start("PhoneLink", Open);
        if (Array.IndexOf(e.Args, "--send") is >= 0 and var s) AppHost.Try("send to the phone", () => { var f = Path.Combine(AppHost.DataDir, $"send-{Guid.NewGuid():N}"); File.WriteAllLines(f + ".tmp", e.Args[(s + 1)..].Select(Path.GetFullPath)); File.Move(f + ".tmp", f + ".list"); if (!first) using (var wake = EventWaitHandle.OpenExisting(@"Local\PhoneLink-show")) wake.Set(); });
        if (e.Args is ["--do", var task]) { AppHost.Try("taskbar menu", () => { Taskbar.Leave(task); if (!first) using (var wake = EventWaitHandle.OpenExisting(@"Local\PhoneLink-show")) wake.Set(); }); }
        if (!first) { Shutdown(); return; }
        _hub = new Hub(Dispatcher); Ui.Install(_hub.Settings.Scheme);
        _tray = AppHost.AddTray("PhoneLink", Panel, ("Open PhoneLink", Open), ("Send files…", () => { Open(); _window!.PickFiles(); }), ("Show phone screen", () => _hub.ShowPhoneScreen()), ("Continue what I copied on the phone", () => _hub.ContinueCopied()), ("Ring my phone", () => _hub.Ring()), ("-", () => { }), ("Quit", Quit));
        _hub.Changed += () => _tray.Tip = _hub.Phone is { } p ? $"PhoneLink: {p.Name}" : "PhoneLink: no phone connected";
        _hub.Start(); Taskbar.AddMenu(this); ShowIcon();
        if (!e.Args.Contains("--tray")) Open(); _hub.Changed += SendWaiting;
        if (e.Args.Contains("--test-cards") && Bluetooth.TestPort > 0) _hub.TestCards();
        if (Array.IndexOf(e.Args, "--page") is >= 0 and var i && i + 1 < e.Args.Length) _window?.Go(e.Args[i + 1]);
    }

    void Panel() => QuickPanel.Toggle(_hub!, id => { Open(); _window!.Go(id); }, () => { Open(); _window!.PickFiles(); });

    void Open()
    {
        if (_window == null) { _window = new MainWindow(_hub!); _window.Closed += (_, _) => _window = null; _window.Show(); _window.FirstRun(); }
        if (_window.WindowState == WindowState.Minimized) _window.WindowState = WindowState.Normal;
        _window.Activate(); SendWaiting();
        switch (Taskbar.Take()) { case "files": _window.PickFiles(); break; case "screen": _hub!.ShowPhoneScreen(); break; case "continue": _hub!.ContinueCopied(); break; case "ring": _hub!.Ring(); break; case "panel": Panel(); break; }
    }

    /// <summary>Once, a moment after Windows has first seen the icon: next to the clock, not behind the arrow.</summary>
    void ShowIcon()
    {
        if (_hub!.Settings.IconShown) return; int tries = 0; var wait = new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromSeconds(3) };
        wait.Tick += (_, _) => { if (Taskbar.IconInView is { } shown) { if (!shown) Taskbar.IconInView = true; _hub.Settings.IconShown = true; _hub.Settings.Save(); wait.Stop(); } else if (++tries > 10) wait.Stop(); }; wait.Start();
    }

    /// <summary>Files handed over by another start of the app (Explorer's Send to menu), once a phone is here.</summary>
    void SendWaiting()
    {
        if (_hub is not { Phone: not null }) { if (Directory.EnumerateFiles(AppHost.DataDir, "send-*.list").Any()) _window?.Toast("The files go to the phone as soon as it connects"); return; }
        var all = new List<string>(); foreach (var f in Directory.EnumerateFiles(AppHost.DataDir, "send-*.list").ToList()) AppHost.Try("send to the phone", () => { var old = DateTime.UtcNow - File.GetLastWriteTimeUtc(f) > TimeSpan.FromMinutes(15); var lines = File.ReadAllLines(f); File.Delete(f); if (!old) all.AddRange(lines); });      // forgotten by now: no surprises
        if (all.Count > 0) _hub.SendFiles(all);
    }

    static string SendToLink => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.SendTo), "Phone (PhoneLink).lnk");
    public static bool InSendTo
    {
        get => File.Exists(SendToLink);
        set
        {
            if (!value) { File.Delete(SendToLink); return; }
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell", true)!)!, l = shell.CreateShortcut(SendToLink); l.TargetPath = Environment.ProcessPath!; l.Arguments = "--send"; l.IconLocation = Environment.ProcessPath + ",0"; l.Save();
        }
    }

    void Quit() { _tray?.Dispose(); _hub?.Dispose(); Shutdown(); }
}
