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
        if (!AppHost.Start("PhoneLink", Open)) { Shutdown(); return; }
        _hub = new Hub(Dispatcher);
        _tray = AppHost.AddTray("PhoneLink", Open, ("Open PhoneLink", Open), ("Send files…", () => { Open(); _window!.PickFiles(); }), ("Ring my phone", () => _hub.Ring()), ("-", () => { }), ("Quit", Quit));
        _hub.Changed += () => _tray.Tip = _hub.Phone is { } p ? $"PhoneLink: {p.Name}" : "PhoneLink: no phone connected";
        _hub.Start();
        if (!e.Args.Contains("--tray")) Open();
    }

    void Open()
    {
        if (_window == null) { _window = new MainWindow(_hub!); _window.Closed += (_, _) => _window = null; _window.Show(); }
        if (_window.WindowState == WindowState.Minimized) _window.WindowState = WindowState.Normal;
        _window.Activate();
    }

    void Quit() { _tray?.Dispose(); _hub?.Dispose(); Shutdown(); }
}
