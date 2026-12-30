using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Microsoft.Win32;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

public sealed class DevicesPage : Page
{
    readonly StackPanel _list = new() { Margin = new Thickness(6, 0, 6, 8) }, _pills = Ui.Row(6), _reports = new() { Margin = new Thickness(6, 0, 6, 8) }, _quality = new() { Margin = new Thickness(6, 0, 6, 10) }, _pc = new() { Margin = new Thickness(6, 0, 6, 8) }, _right; readonly Ui.PhoneArt _art = new(112, 182, "PhoneLink"); readonly TextBlock _name = Ui.Text("", 22, true).Wrap(), _state = Ui.Dim("", true, 14), _battery, _signal, _charge, _spot; readonly Button _ring, _hotspot; readonly List<UIElement> _online = []; readonly Grid _all = new(); readonly StackPanel _centre; string _shown = "?";
    public DevicesPage(MainWindow w) : base(w)
    {
        (var a, _battery) = Ui.Stat("Battery", "—"); (var b, _signal) = Ui.Stat("Signal", "—"); (var c, _charge) = Ui.Stat("Charging", "—"); (var d, _spot) = Ui.Stat("Hotspot", "—"); T On<T>(T e) where T : UIElement { _online.Add(e); return e; }
        _ring = On(Ui.Button("Ring phone", "audio-volume-high", "", Hub.Ring)); _hotspot = On(Ui.Button("Turn hotspot on", "network-wireless-hotspot", "", () => Hub.SetHotspot(!Hub.Hotspot)));
        var acts = new WrapPanel(); foreach (var x in new[] { On(Ui.Button("Mirror", "video-display", "primary", Hub.ShowPhoneScreen)), On(Ui.Button("Send files", "document-send", "", Win.PickFiles)), _ring, _hotspot, On(Ui.Button("Reconnect", "view-refresh", "", Hub.Reconnect)), On(Ui.Button("Disconnect", "network-offline", "", () => { if (Hub.Phone is { } p) Hub.Drop(p); })) }) { x.Margin = new Thickness(0, 0, 8, 8); acts.Children.Add(x); }
        var words = Ui.Col(5, _name, _state, _pills); words.VerticalAlignment = VerticalAlignment.Center; var hero = Ui.Card(Ui.Col(16, Ui.Columns(18, ("auto", _art), ("*", words)), Ui.Line(), Ui.Row(34, a, b, c, d), acts));
        var link = On(Ui.Field("https://")); void Open() { if (Hub.OpenOnPhone(link.Text.Trim())) link.Clear(); } link.KeyDown += (_, e) => { if (e.Key == System.Windows.Input.Key.Enter) Open(); };
        var media = Ui.Row(4, On(Ui.Button(null, "media-skip-backward", "flat", () => Hub.PhoneMedia("previous"), "Previous")), On(Ui.Button(null, "media-playback-start", "flat", () => Hub.PhoneMedia("play_pause"), "Play or pause")), On(Ui.Button(null, "media-skip-forward", "flat", () => Hub.PhoneMedia("next"), "Next")));
        var controls = Ui.Panel("Phone controls", null, new StackPanel { Margin = new Thickness(6, 0, 6, 8), Children = { Ui.ListRow("Phone media", "Control the active media session on the phone", "audio-x-generic", suffix: media), Ui.ListRow("Open a link on the phone", "HTTP and HTTPS only", "mail-send", suffix: Ui.Columns(8, ("190", link), ("auto", On(Ui.Button("Open", null, "", Open))))), Ui.ListRow("Send clipboard", "Put this computer's clipboard on the phone", "edit-paste", suffix: On(Ui.Button("Send", null, "flat", Hub.SendClipboard))) } });
        _centre = Ui.Col(14, hero, controls, Ui.Panel("Connection quality", null, _quality), Ui.Panel("Reported by the phone", null, _reports));
        _right = Ui.Col(12, Ui.Panel("Pair a device", null, Ui.Col(10, Ui.Dim("The code carries a 256-bit key, so the phone proves itself each time it reconnects. Pair once in Bluetooth too.", true), Ui.Button("Show pairing QR code", "view-grid", "primary", Win.Pair)).At(14, 0, 14, 16)), Ui.Panel("This computer", null, _pc, Ui.Button("Bluetooth settings", "bluetooth", "flat", () => AppHost.Open("ms-settings:bluetooth")).Left().At(12, 0, 0, 12)));
        var left = Ui.Panel("My devices", null, _list); left.VerticalAlignment = VerticalAlignment.Top; _all.ColumnDefinitions.Add(new() { Width = new GridLength(276) }); _all.ColumnDefinitions.Add(new()); _all.ColumnDefinitions.Add(new() { Width = GridLength.Auto }); SetColumn(_centre, 1); _centre.Margin = new Thickness(16, 0, 0, 0); _all.Children.Add(left); _all.Children.Add(_centre);
        Put(Ui.Col(18, Header("devices", "Pair once, then PhoneLink reconnects to your phones on their own.", Ui.Button("Pair a device", "view-grid", "primary", Win.Pair)), _all));
    }
    string _said = "?";
    void Quality()
    {
        var q = Hub.Quality; var now = q == null ? "" : $"{q.Score}{q.Trip}{q.Jitter}{q.Lost}{q.Samples}{q.Quiet / 5}{Hub.Drops}"; if (now == _said) return; _said = now; QualityRows.Fill(_quality, q, Hub.Drops);
    }
    public override void Compact(bool on)
    {
        (_right.Parent as Panel)?.Children.Remove(_right); if (on) { _right.Width = double.NaN; _right.Margin = new Thickness(0, 14, 0, 0); _centre.Children.Add(_right); } else { _right.Width = 320; _right.Margin = new Thickness(16, 0, 0, 0); SetColumn(_right, 2); _all.Children.Add(_right); }
    }
    public override void Tick()
    {
        Quality(); var p = Hub.Phone; var all = Hub.Trust.Phones; var now = $"{p?.Address}{Hub.Battery}{Hub.Charging}{Hub.Signal}{Hub.Hotspot}{Hub.Ringing}{Hub.BluetoothProblem}{string.Join(",", Hub.Phones.Select(x => x.Address))}|{string.Join(",", all.Select(x => x.Address + Hub.NameOf(x.Address, x.Name)))}"; if (now == _shown) return; _shown = now; bool on = p != null; foreach (var e in _online) e.IsEnabled = on;
        _art.Caption = on ? "Linked" : "Not connected"; _name.Text = p?.Name ?? (all.Count > 0 ? "No phone connected" : "No phone yet"); _state.Text = on ? Hub.Route(p) : Hub.BluetoothProblem.Length > 0 ? Hub.BluetoothProblem : all.Count > 0 ? "Turn on Bluetooth on the phone and open PhoneLink there. It connects by itself." : "Pair a phone to begin"; _pills.Children.Clear(); _pills.Add(on ? Ui.Pill("Connected") : Ui.Pill("Waiting", "warn")); if (on) _pills.Add(Ui.Pill("Key verified", "accent"), 6);
        _battery.Text = Hub.Battery is { } n ? $"{n}%" : "—"; _signal.Text = Hub.Signal.Length > 0 ? $"{Hub.Signal} / 4" : "—"; _charge.Text = on ? Hub.Charging ? "Yes" : "No" : "—"; _spot.Text = on ? Hub.Hotspot ? "On" : "Off" : "—"; _ring.Set(Hub.Ringing ? "Stop ringing" : "Ring phone", Hub.Ringing ? "audio-volume-muted" : "audio-volume-high"); _hotspot.Set(Hub.Hotspot ? "Turn hotspot off" : "Turn hotspot on", Hub.Hotspot ? "network-wireless-offline" : "network-wireless-hotspot");
        _list.Children.Clear(); if (all.Count == 0) _list.Children.Add(Ui.Dim("No phone paired yet.").At(14, 0, 0, 6));
        foreach (var t in all)
        {
            var c = Hub.Phones.FirstOrDefault(x => x.Address == t.Address); var name = Hub.NameOf(t.Address, t.Name); var side = Ui.Row(2, Ui.Dot(c != null ? "good" : "off"), Ui.Button(null, "window-new", "flat", () => DeviceWindow.Open(Hub, t.Address, name), "Open in its own window"), Ui.Button(null, "user-trash", "flat", () => { if (Win.Confirm($"Remove {t.Name}?", "It has to scan a new code to connect again.")) Hub.Forget(t); }, "Remove pairing"));
            var r = Ui.ListRow(name, c != null ? "Connected" : $"Since {t.Added:d MMM yyyy}", Ui.HueIcon("phone", "blue", 36, 17), side); if (c != null) { r.Cursor = System.Windows.Input.Cursors.Hand; r.MouseLeftButtonUp += (_, _) => Hub.Select(c); } _list.Children.Add(r);
        }
        _reports.Children.Clear(); if (p == null) _reports.Children.Add(Ui.Dim("Connect a phone to see what it can do.").At(14, 0, 0, 6)); else { _reports.Children.Add(Ui.ListRow("Bluetooth address", p.Address, "bluetooth")); _reports.Children.Add(Ui.ListRow("Network", p.Ips.Count > 0 ? string.Join(", ", p.Ips) : "Not on Wi-Fi", "network-wireless")); if (p.Can.Count > 0) _reports.Children.Add(Ui.ListRow("Features", string.Join(", ", p.Can.Order()).Replace('_', ' '), "emblem-ok", wrap: true)); }
        _pc.Children.Clear(); _pc.Children.Add(Ui.ListRow("Name", Environment.MachineName, "computer")); _pc.Children.Add(Ui.ListRow("Bluetooth", Hub.BluetoothProblem.Length > 0 ? Hub.BluetoothProblem : "Waiting for paired phones", "bluetooth", Hub.BluetoothProblem.Length > 0 ? "warn" : "accent", wrap: true)); _pc.Children.Add(Ui.ListRow("Network", Transfer.LocalIps() is { Count: > 0 } i ? $"{string.Join(", ", i)} · port {Hub.Files.Port}" : "Not connected", "network-wireless", wrap: true));
    }
}

public sealed class RemotePage : Page
{
    readonly TextBlock _who = Ui.Dim("", true, 14), _power, _session, _watch, _idle; readonly Button _end;
    public RemotePage(MainWindow w) : base(w)
    {
        var s = Set; Border Sw(string t, string d, bool on, Action<bool> set, string? icon = null) => Ui.SwitchRow(t, d, on, v => { set(v); s.Save(); }, icon == null ? null : Ui.IconTile(icon, "accent", 17));
        (var a, _power) = Ui.Stat("Power", "—"); (var b, _session) = Ui.Stat("Remote session", "—"); (var c, _watch) = Ui.Stat("Watching", "0"); (var d, _idle) = Ui.Stat("Last input", "—"); _end = Ui.Button("End remote session", "process-stop", "danger", () => { Hub.Remote.StopWatching(); Hub.Remote.EndTerminal(); Win.Toast("Remote session ended"); }).Left();
        var words = Ui.Col(4, Ui.Text(Environment.MachineName, 22, true), _who); words.VerticalAlignment = VerticalAlignment.Center; var card = Ui.Card(Ui.Col(12, Ui.Columns(16, ("auto", Ui.IconTile("computer", "accent", 30, 64)), ("*", words)), Ui.Line(), Ui.Row(34, a, b, c, d), _end));
        var may = Ui.Panel("What the phone may do", null, Ui.Group("", "", true, Sw("Pointer", "Touchpad, clicks and scrolling", s.Pointer, v => s.Pointer = v, "input-mouse"), Sw("Touchpad gestures", "Two to five fingers and edges: task view, desktops, notifications, volume", s.Gestures, v => { s.Gestures = v; _ = Task.Run(async () => Hub.Send(await Hub.Remote.Status())); }, "selection-mode"), Sw("Keyboard", "Keys and typed text", s.Keyboard, v => s.Keyboard = v, "input-keyboard"), Sw("Screen viewing", "The phone may watch this screen", s.Screen, v => s.Screen = v, "video-display"), Sw("Media, volume and brightness", "Playback and sound", s.Media, v => s.Media = v, "audio-volume-high"), Sw("Power", "Lock, sleep, restart (also in Linux), shut down, sign out", s.Power, v => s.Power = v, "system-shutdown"),
            Sw("Open links", "Web pages the phone continues here open in your browser", s.OpensLinks, v => s.Links = v, "insert-link"), Sw("Your commands", "Commands from the list you can edit here", s.Commands, v => s.Commands = v, "system-run"), Sw("Command prompt", "Everything you can do on this PC, typed from the phone", s.Terminal, v => { s.Terminal = v; if (!v) Hub.Remote.EndTerminal(); }, "utilities-terminal"), Sw("Computer files", "Browse and download this PC's files; changes only inside your own folder", s.Files, v => s.Files = v, "folder")).At(12, 0, 12, 12));
        var safe = Ui.Panel("Privacy and safety", null, Ui.Group("", "", true, Sw("Privacy mode", "Nobody may watch this screen, whatever is allowed here", s.PrivacyMode, v => s.PrivacyMode = v), Sw("Confirm power actions here", "Restart, shut down, sleep and sign out wait for a Yes on this computer (30 s)", s.ConfirmPower, v => s.ConfirmPower = v)).At(12, 0, 12, 12));
        int[] after = [60, 180, 600, 1800]; safe.Child = Ui.Col(0, Take(safe), Ui.Col(6, Ui.Text("End an idle session after", 14), Ui.Choice(["1 minute", "3 minutes", "10 minutes", "30 minutes"], Math.Max(0, Array.IndexOf(after, s.IdleAfter)), i => { s.IdleAfter = after[i]; s.Save(); }), Ui.Dim("The next touch on the phone starts it again. A command prompt closes after 30 minutes.", true)).At(26, 0, 26, 18)); static UIElement Take(Border b) { var c = b.Child; b.Child = null; return c; }
        var own = Ui.Panel("Your commands", null, Ui.Col(10, Ui.Dim("Names and commands the phone can run, in a text file.", true), Ui.Button("Edit the list", "document-edit", "soft", Remote.EditCommands).Left()).At(22, 0, 22, 18));
        var away = Ui.Panel("From the phone", null, _away); Away();
        Put(Ui.Col(18, Header("remote", "Control this computer from the phone: pointer, keyboard, screen, media and power."), Ui.Columns(16, ("*", Ui.Col(14, card, may)), ("340", Ui.Col(14, safe, away, own, Ui.Alert("Windows blocks the touchpad and keyboard in programs that run as administrator.", "info"))))));
    }
    readonly StackPanel _away = new StackPanel().At(12, 0, 12, 12); string _awayNow = "";
    /// <summary>Waking this PC and restarting it in its other system: each asks Windows' question once.</summary>
    void Away()
    {
        var cards = Wake.Cards; bool on = cards?.Any(c => c.On) == true; var linux = OtherSystem.Name; var now = $"{cards?.Count} {on} {linux}"; if (now == _awayNow) return; _awayNow = now; _away.Children.Clear();
        async void Do(Func<string?> what, string done) { var bad = await Task.Run(what); Hub.LookForWake(); _awayNow = ""; Away(); Win.Toast(bad ?? done); }
        _away.Children.Add(Ui.Group("", "", true,
            Ui.ListRow("Wake from the phone", cards == null ? "Looking at the network cards…" : cards.Count == 0 ? "This PC's network cards can't wake it" : on ? "Ready: the phone can wake it from sleep on the same network" : "From sleep, on the same Wi-Fi or cable network", "network-wireless", suffix: cards is { Count: > 0 } ? Ui.Button(on ? "Turn off" : "Turn on", null, "soft", () => Do(() => Wake.Switch(!on), on ? "Turned off" : "The phone can wake this PC now")) : null, wrap: true),
            Ui.ListRow("Restart in Linux", linux != null ? $"The phone can do it: Remote PC › Power ({linux})" : "For a computer with both: the phone can then restart it in Linux", "view-refresh", suffix: Ui.Button(linux != null ? "Turn off" : "Set up", null, "soft", () => Do(() => OtherSystem.Switch(linux == null), linux != null ? "Turned off" : "Ready: it's on the phone under Remote PC › Power")), wrap: true)));
    }
    public override void Tick()
    {
        Away();
        var p = System.Windows.Forms.SystemInformation.PowerStatus; bool battery = (p.BatteryChargeStatus & System.Windows.Forms.BatteryChargeStatus.NoSystemBattery) == 0 && p.BatteryLifePercent <= 1; _power.Text = battery ? $"{p.BatteryLifePercent * 100:0}% · {(p.PowerLineStatus == System.Windows.Forms.PowerLineStatus.Online ? "plugged in" : "on battery")}" : "Mains power";
        int n = Hub.Remote.Watching; var last = Hub.Remote.LastInput; bool open = n > 0 || last is { } l && DateTime.Now - l < TimeSpan.FromSeconds(Set.IdleAfter); _who.Text = (Hub.Phone is { } x ? $"{x.Name} is connected" : "No phone connected") + (open ? " · remote session open" : ""); _session.Text = open ? "Open" : "Closed"; _watch.Text = n.ToString(); _idle.Text = last is { } t ? Ui.When(t) : "—"; _end.IsEnabled = open || Hub.Remote.HasTerminal;
    }
}

public sealed class MediaPage : Page
{
    readonly TextBlock _title = Ui.Text("No active player", 24, true).Wrap(), _by = Ui.Dim("", true), _level = Ui.Section("Volume"); readonly Icon _play = new("media-playback-start", 20); readonly Ui.Bar _bar = new(); bool _busy;
    public MediaPage(MainWindow w) : base(w)
    {
        Button B(UIElement face, string style, string tip, double size, Action run) { var b = Ui.Plain(face, style, run, tip); b.Width = b.Height = size; b.Padding = new Thickness(0); return b; } async void Do(string a) { await Remote.Play(a); await Task.Delay(300); Tick(); }
        var keys = Ui.Row(12, B(new Icon("media-skip-backward", 16), "icon", "Previous", 42, () => Do("previous")), B(_play, "iconPrimary", "Play or pause", 52, () => Do("playpause")), B(new Icon("media-skip-forward", 16), "icon", "Next", 42, () => Do("next"))); var words = Ui.Col(6, _title, _by, keys.At(top: 8)); words.VerticalAlignment = VerticalAlignment.Center;
        void Loud(Action<SpeakerVolume> f) { try { using var v = new SpeakerVolume(); f(v); } catch (Exception e) { AppHost.Log($"volume: {e.Message}"); Win.Toast("The volume can't be changed"); } Tick(); }
        var vol = new WrapPanel(); foreach (var b in new[] { Ui.Button("Louder", "audio-volume-high", "soft", () => Loud(v => { v.Level = Math.Min(1, v.Level + .05f); v.Muted = false; })), Ui.Button("Quieter", "audio-volume-low", "soft", () => Loud(v => v.Level = Math.Max(0, v.Level - .05f))), Ui.Button("Mute", "audio-volume-muted", "soft", () => Loud(v => v.Muted = !v.Muted)) }) { b.Margin = new Thickness(0, 0, 8, 8); vol.Children.Add(b); }
        var loud = Ui.Col(10, _level, _bar, vol); loud.VerticalAlignment = VerticalAlignment.Center;
        var phone = new StackPanel { Margin = new Thickness(6, 0, 6, 8), Children = { Ui.ListRow("Phone media", "Control the active media session on the phone", "phone", suffix: Ui.Row(4, Ui.Button(null, "media-skip-backward", "flat", () => Hub.PhoneMedia("previous"), "Previous"), Ui.Button(null, "media-playback-start", "flat", () => Hub.PhoneMedia("play_pause"), "Play or pause"), Ui.Button(null, "media-skip-forward", "flat", () => Hub.PhoneMedia("next"), "Next"))) } };
        Put(Ui.Col(18, Header("media", "Playback and volume on this computer, from the same controls the phone uses."), Ui.Columns(18, ("*", Ui.Panel("Now playing", null, Ui.Columns(18, ("auto", Ui.HueIcon("audio-x-generic", "purple", 104, 44)), ("*", words)).At(22, 0, 22, 22))), ("*", Ui.Panel("Volume", null, Ui.Columns(18, ("auto", Ui.HueIcon("audio-volume-high", "teal", 64, 28)), ("*", loud)).At(22, 0, 22, 22)))), Ui.Panel("On the phone", null, phone)));
    }
    public override async void Tick()
    {
        if (_busy) return; _busy = true;
        try
        {
            var p = await Remote.Playing(); bool on = p?.Bool("playing") == true; _play.Kind = on ? "media-playback-pause" : "media-playback-start"; _title.Text = p == null ? "No active player" : p.Str("title") is { Length: > 0 } t ? t : p.Str("app"); _by.Text = p == null ? "Start playback in any player to control it here." : string.Join(" · ", new[] { p.Str("artist"), p.Str("app"), on ? "playing" : "paused" }.Where(x => x.Length > 0));
            using var v = new SpeakerVolume(); _bar.Value = v.Level; _level.Text = v.Muted ? "Muted" : $"{v.Level * 100:0}%";
        }
        catch (Exception e) when (e is System.Runtime.InteropServices.COMException or InvalidOperationException or InvalidCastException or ArgumentException or NullReferenceException) { _level.Text = "No speakers"; }
        finally { _busy = false; }
    }
}

public sealed class SettingsPage : Page
{
    readonly StackPanel _trusted = new(), _checks = new(); string _shown = "?";
    public SettingsPage(MainWindow w) : base(w)
    {
        var s = Set; string[] schemes = ["system", "light", "dark"]; var folder = Ui.Dim(s.Folder, true, 13);
        var place = Ui.SettingRow("Received files folder", "", Ui.Row(4, Ui.Button(null, "folder-open", "flat", () => { System.IO.Directory.CreateDirectory(s.Folder); AppHost.Open(s.Folder); }, "Open"), Ui.Button("Change…", null, "flat", () => { var d = new OpenFolderDialog { InitialDirectory = s.Folder }; if (d.ShowDialog(Win) == true) { s.Folder = Hub.Files.Folder = folder.Text = d.FolderName; s.Save(); } }))); ((Panel)((Panel)place.Child).Children[^1]).Children.Add(folder);
        var general = Ui.Group("General", "Appearance and startup on this computer", false, Ui.SettingRow("Colour scheme", "Light by default; System follows Windows", Ui.Choice(["System", "Light", "Dark"], Math.Max(0, Array.IndexOf(schemes, s.Scheme)), i => { s.Scheme = schemes[i]; s.Save(); Ui.Use(s.Scheme); }, 130)),
            Ui.SwitchRow("Start PhoneLink with Windows", "Keeps it available to your phone. Closing the window leaves it running next to the clock; right-click its icon to quit", AppHost.StartsWithWindows, v => AppHost.Try("start with Windows", () => AppHost.StartsWithWindows = v)), place);
        var bottom = Ui.Group("Taskbar", "PhoneLink at the bottom of the screen", false, Taskbar.IconInView is { } seen ? Ui.SwitchRow("Icon next to the clock", "Click it for the quick panel, right-click for its menu. Off: behind the arrow", seen, v => Taskbar.IconInView = v) : Ui.SettingRow("Icon next to the clock", "If it is behind the arrow, drag it down to the clock", new Grid()),
            Ui.SettingRow("Button on the taskbar", "Right-click PhoneLink's button while it is open and choose Pin to taskbar. A right-click then sends files, shows the phone's screen or rings it", new Grid()));
        var locks = Ui.Group("Lock", "", false, Ui.SwitchRow("Lock this computer when the phone disconnects", "A Bluetooth interruption can also trigger it", s.LockOnDisconnect, v => { s.LockOnDisconnect = v; s.Save(); }));
        var awake = Ui.Group("Power", "", false, Ui.SwitchRow("Keep this computer awake while the phone is connected", "The screen still turns off and locks. Uses more battery", s.AwakeWithPhone, v => { s.AwakeWithPhone = v; s.Save(); Hub.KeepAwake(); }), Ui.SwitchRow("Phone battery alerts", "Tell me here when the phone's battery is low or full", s.BatteryAlerts, v => { s.BatteryAlerts = v; s.Save(); }));
        var explorer = Ui.Group("Explorer", "", false, Ui.SwitchRow("\"Send to\" the phone", "Adds Phone (PhoneLink) to the Send to menu when you right-click files", App.InSendTo, v => { if (!AppHost.Try("Send to menu", () => App.InSendTo = v)) Win.Toast("Windows didn't allow that"); }));
        var calls = Ui.Group("Calls", "", false, Ui.SwitchRow("Pause music on this computer during calls", "It goes on when the call ends", s.PauseForCalls, v => { s.PauseForCalls = v; s.Save(); }));
        var check = Ui.Group("Connection", "Checked live when you run diagnostics", false, Ui.SettingRow("Run connection diagnostics", "Bluetooth, network and the parts PhoneLink needs", Ui.Button("Run", null, "flat", Diagnose)),
            Ui.SettingRow("Files from the phone", "Lets the phone reach PhoneLink through Windows Firewall, from the same network only. Windows asks for an administrator", Ui.Button("Allow", null, "flat", async () => Win.Toast(await System.Threading.Tasks.Task.Run(Firewall.Allow) ?? "The phone can send files to this computer"))));
        var data = Ui.Group("Data", "Everything PhoneLink stores stays on this computer", false, Ui.SettingRow("Clear notification history", "Deletes the saved notifications", click: () => { if (Win.Confirm("Clear notification history?", "The saved notifications on this computer are deleted.", "Clear")) { Hub.ClearNotes(); Win.Toast("Notification history cleared"); } }), Ui.SettingRow("Clear clipboard and handoffs", "Deletes both histories", click: () => { if (Win.Confirm("Clear clipboard and handoffs?", "Both histories are deleted from this computer.", "Clear")) { Hub.History.ClearClipboard(true); Hub.History.ClearHandoffs(); Win.Toast("Histories cleared"); } }));
        var about = Ui.Group("About", "", false, Ui.SettingRow("PhoneLink for Windows", $"Version {typeof(App).Assembly.GetName().Version?.ToString(3)}", Ui.Pill("GPL-2.0-or-later", "accent")), Ui.SettingRow("Error log", "Connections, problems and crashes, to read or copy", Ui.Button("Open", null, "flat", Win.ShowErrorLog)), Ui.SettingRow("Made with", "FFmpeg 9.1 decodes the phone's screen (GPL v3, ffmpeg.org). Icons by the GNOME Project (CC BY-SA 3.0, gnome.org), converted for Windows."));
        Put(Ui.Col(18, Header("settings", "How PhoneLink runs on this computer."), general, bottom, locks, awake, Internet(), calls, explorer, _trusted, Ui.Col(8, check, _checks), Guide.Build(w, Diagnose), data, about), widest: 820);
    }
    readonly TextBlock _net = Ui.Dim("", true, 13);
    FrameworkElement Internet()
    {
        var s = Set; CheckBox on = null!; TextBox url = null!, token = null!; Button set = null!; var own = new StackPanel(); own.Show(false);
        void Use(bool v) { if (v && !(Relay.Usable(s.RelayUrl) && s.RelayToken.Length > 0)) { on.IsChecked = false; Win.Toast("Set it up first"); return; } s.Internet = v; s.Save(); Hub.ApplyInternet(); }
        on = Ui.Switch(s.Internet, Use, "Reach this computer over the internet");
        set = Ui.Button("Set up", null, "soft", async () =>
        {
            if (!Win.Confirm("Set up internet access?", "This puts a small relay into your own Cloudflare account (free, no domain needed), with Cloudflare's own tool. Your browser opens so you can log in.", "Set up", false)) return;
            set.IsEnabled = false; string bad; try { bad = await RelaySetup.Run(s, Win.Toast); } catch (Exception e) { AppHost.Log($"relay setup: {e}"); bad = e.Message; } set.IsEnabled = true; if (bad.Length > 0) { Win.Toast(bad); return; }
            url.Text = s.RelayUrl; token.Text = s.RelayToken; on.IsChecked = true; Use(true); Win.Toast("Ready. The phone gets its key over Bluetooth the next time it's nearby");
        });
        var a = Ui.EntryRow("Relay address", s.RelayUrl, v => { v = v.Trim(); if (v.Length > 0 && !Relay.Usable(v)) { Win.Toast("The address must start with https://"); return; } s.RelayUrl = v; s.Save(); Hub.ApplyInternet(); }, "https://…"); var b = Ui.EntryRow("Relay token", s.RelayToken, v => { s.RelayToken = v.Trim(); s.Save(); Hub.ApplyInternet(); });
        url = (TextBox)((StackPanel)a.Child).Children[1]; token = (TextBox)((StackPanel)b.Child).Children[1]; own.Children.Add(Ui.Dim("Give each computer its own relay: two computers on one push each other off.", true, 13).At(14, 4, 14, 2)); own.Children.Add(a); own.Children.Add(b);
        return Ui.Group("Internet access", "Stay connected from anywhere while the phone is out of Bluetooth range (phone notifications only come over Bluetooth)", false,
            Ui.SettingRow("Reach this computer over the internet", "Through your Cloudflare account, encrypted between the phone and this computer. The phone gets its key over Bluetooth the next time it's nearby", on),
            Ui.SwitchRow("Don't sleep while internet access is on", "Only while plugged in. A sleeping computer can't be reached", s.InternetAwake, v => { s.InternetAwake = v; s.Save(); Hub.KeepAwake(); }),
            new StackPanel { Children = { new Border { Padding = new Thickness(14, 9, 14, 9), Child = Ui.Columns(8, ("*", Ui.Col(1, Ui.Text("Relay", 14, true), _net)), ("auto", Ui.Button("Use my own", null, "flat", () => own.Show(own.Visibility != Visibility.Visible))), ("auto", set)) }, own } });
    }
    async void Diagnose()
    {
        var bt = Hub.BluetoothProblem; var ips = Transfer.LocalIps(); var ff = await Task.Run(() => { try { return System.IO.File.Exists(BundledFfmpeg.Path()); } catch (Exception) { return false; } }); var open = await Task.Run(() => Firewall.Allowed); var reach = Hub.Phone == null ? null : await Hub.Ask("GET", "status");
        (string, bool, string)[] all = [("Bluetooth", bt.Length == 0, bt.Length == 0 ? "Waiting for paired phones" : bt), ("Phone", Hub.Phone != null, Hub.Phone?.Name ?? "Not connected"), ("Network", ips.Count > 0, ips.Count > 0 ? string.Join(", ", ips) : "Not connected"), ("Files and screens", reach?.Got != null, reach == null ? "Connect the phone to check this" : reach.Got != null ? $"The phone answers over the network, port {Hub.Files.Port} here" : reach.Problem), ("Files from the phone", open, open ? "Windows Firewall lets the phone in" : "Windows Firewall may turn the phone away: click Allow above"), ("H.264 decoder", ff, ff ? "Available" : "FFmpeg couldn't be unpacked")];
        _checks.Children.Clear(); foreach (var (t, ok, d) in all) _checks.Children.Add(Ui.ListRow(t, d, ok ? "emblem-ok" : "dialog-warning", ok ? "good" : "warn", Ui.Pill(ok ? "OK" : "Check", ok ? "good" : "warn"), true)); Win.Toast($"{all.Count(x => x.Item2)} of {all.Length} checks passed");
    }
    public override void Tick()
    {
        var y = Hub.Relay; _net.Text = Set.RelayUrl.Length == 0 ? "Not set up yet" : !Set.Internet ? "Set up, turned off" : y.InUse ? "In use now" : y.Online ? "Ready" : y.Problem.Length > 0 ? y.Problem : "Connecting…";
        var all = Hub.Trust.Phones; var now = string.Join("|", all.Select(t => t.Address + t.Name)); if (now == _shown) return; _shown = now; _trusted.Children.Clear();
        UIElement[] rows = all.Count == 0 ? [Ui.SettingRow("No trusted phone yet", "Pair once with the QR code", Ui.Button("Pair a phone", null, "flat", Win.Pair))] : [.. all.Select(t => Ui.SettingRow(t.Name, $"{t.Address} · added {t.Added:d MMM yyyy}", Ui.Row(8, Ui.Pill("Key"), Ui.Button("Remove", null, "danger", () => { if (Win.Confirm("Forget this phone?", "It must pair again before it can connect here.")) Hub.Forget(t); })), new Icon("phone", 16)))];
        _trusted.Children.Add(Ui.Group("Trusted devices", "Phones allowed to connect. Remove one to require pairing again.", false, rows));
    }
}
