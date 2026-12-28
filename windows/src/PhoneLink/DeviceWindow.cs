using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Microsoft.Win32;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

public sealed record LinkEvent(DateTime At, string Address, string What, string Detail);

/// <summary>When each phone connected and went away, kept on this computer.</summary>
public static class LinkLog
{
    static readonly List<LinkEvent> All = Load(); static string FilePath => Path.Combine(AppHost.DataDir, "links.json");
    static List<LinkEvent> Load() { try { return JsonSerializer.Deserialize<List<LinkEvent>>(File.ReadAllText(FilePath)) ?? []; } catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException) { return []; } }
    public static void Add(string address, string what, string detail) { All.Insert(0, new(DateTime.Now, address, what, Island.Cut(detail, 200))); if (All.Count > 300) All.RemoveRange(300, All.Count - 300); AppHost.Try("saving the link history", () => File.WriteAllText(FilePath, JsonSerializer.Serialize(All))); }
    public static IEnumerable<LinkEvent> Of(string address) => All.Where(e => e.Address == address);
}

/// <summary>One phone in a window of its own: its state, its link and everything that can be done with it. Several can be open.</summary>
public sealed class DeviceWindow : Window
{
    static readonly Dictionary<string, DeviceWindow> Open_ = [];
    public static void Open(Hub hub, string address, string name) { if (!Open_.TryGetValue(address, out var w)) { w = Open_[address] = new(hub, address, name); w.Closed += (_, _) => Open_.Remove(address); w.Show(); } if (w.WindowState == WindowState.Minimized) w.WindowState = WindowState.Normal; w.Activate(); }

    readonly Hub _hub; readonly string _at, _own; readonly DispatcherTimer _tick = new() { Interval = TimeSpan.FromSeconds(2) }, _gone = new() { Interval = TimeSpan.FromSeconds(4) }; readonly List<UIElement> _online = [];
    readonly Grid _full, _root = new(); readonly StackPanel _mini, _pills = Ui.Row(6), _quality = new() { Margin = new Thickness(6, 0, 6, 10) }, _events = new() { Margin = new Thickness(6, 0, 6, 8) }; readonly Ui.PhoneArt _art = new(170, 300, ""); readonly TextBlock _name = Ui.Text("", 24, true).Wrap(), _model = Ui.Dim("", true), _state = Ui.Dim("", true), _mirror = Ui.Dim("", true), _miniName = Ui.Text("", 18, true).Wrap(true), _miniBattery = Ui.Text("—", 40, true).Centre(), _miniState = Ui.Dim("", true).Wrap(true), _toastText = Ui.Text("", 13).Wrap(); readonly Round _toast; readonly Button _stop, _start; readonly TextBlock _battery, _signal, _label, _trip, _up, _key; string _shown = "?"; bool _small; Size _was;

    DeviceWindow(Hub hub, string address, string own)
    {
        _hub = hub; _at = address; _own = own; Width = 940; Height = Math.Min(760, SystemParameters.WorkArea.Height); MinWidth = 280; MinHeight = 320; FontFamily = Ui.Font; this.Fill("bg").Ink("text"); Icon = BitmapFrame.Create(new Uri("pack://application:,,,/app.ico")); WindowStartupLocation = WindowStartupLocation.CenterScreen; Ui.DarkTitle(this);
        T On<T>(T e) where T : UIElement { _online.Add(e); return e; } var link = On(Ui.Field("https://")); void Go() { if (_hub.OpenOnPhone(link.Text.Trim(), _at)) link.Clear(); } link.KeyDown += (_, e) => { if (e.Key == System.Windows.Input.Key.Enter) Go(); };
        void Mirror() => _hub.ShowPhoneScreen(_hub.LinkTo(_at)); void Send() { var d = new OpenFileDialog { Multiselect = true, Title = "Send to the phone" }; if (d.ShowDialog(this) == true) _hub.SendFiles(d.FileNames, _at); } void Ring() => _hub.Tell(new() { ["type"] = "ring" }, "Ringing the phone", _at);
        _start = On(Ui.Button("Mirror screen", "video-display", "primary", Mirror)); _stop = Ui.Button("Stop", "media-playback-stop", "flat", () => _hub.MirrorOf(_hub.LinkTo(_at))?.Close());
        (var a, _battery) = Ui.StatCell("Battery", "—"); (var b, _signal) = Ui.StatCell("Signal", "—"); (var c, _label) = Ui.StatCell("Link quality", "—"); (var d, _trip) = Ui.StatCell("Latency", "—"); (var e, _up) = Ui.StatCell("Connected for", "—"); (var f, _key) = Ui.StatCell("Session", "—");
        var acts = new WrapPanel(); foreach (var x in new[] { On(Ui.Button("Send files", "document-send", "", Send)), On(Ui.Button("Send clipboard", "edit-paste", "", () => _hub.SendClipboard(_at))), On(Ui.Button("Ring phone", "audio-volume-high", "", Ring)), On(Ui.Button("Stop ringing", "audio-volume-muted", "", () => _hub.Tell(new() { ["type"] = "ring_stop" }, "Stopped ringing", _at))), On(Ui.Button("Reconnect", "view-refresh", "", () => _hub.Reconnect(_hub.LinkTo(_at)))) }) { x.Margin = new Thickness(0, 0, 8, 8); acts.Children.Add(x); }
        var media = Ui.Row(4, On(Ui.Button(null, "media-skip-backward", "flat", () => _hub.PhoneMedia("previous", _at), "Previous")), On(Ui.Button(null, "media-playback-start", "flat", () => _hub.PhoneMedia("play_pause", _at), "Play or pause")), On(Ui.Button(null, "media-skip-forward", "flat", () => _hub.PhoneMedia("next", _at), "Next")));
        var foot = Ui.Row(8, On(Ui.Button("Disconnect", "network-offline", "flat", () => { if (_hub.LinkTo(_at) is { } p) _hub.Drop(p); })), Ui.Button("Remove pairing", "user-trash", "danger", Remove));
        var head = Ui.Columns(12, ("*", Ui.Col(5, _name, _model, _pills)), ("auto", Ui.Row(2, Ui.Button(null, "document-edit", "flat", Rename, "Rename the phone"), Ui.Button(null, "view-grid", "flat", () => Small(true), "Small window"))));
        var left = Ui.Col(14, Ui.Card(Ui.Col(12, _art, _state.Wrap(true))), Ui.Panel("Screen mirroring", null, Ui.Col(10, _mirror, Ui.Row(8, _start, _stop)).At(16, 0, 16, 16)));
        var right = Ui.Col(14, Ui.Card(Ui.Col(14, head, Ui.Tiles(150, 3, [a, b, c, d, e, f]))), Ui.Panel("Actions", null, Ui.Col(10, acts, Ui.Columns(10, ("*", Ui.Dim("Phone media")), ("auto", media)), Ui.Columns(8, ("*", link), ("auto", On(Ui.Button("Open link", null, "", Go)))), foot).At(16, 0, 16, 16)), Ui.Panel("Connection quality", null, _quality), Ui.Panel("Link history", null, _events));
        _full = new Grid { Children = { Ui.Scroll(Ui.Columns(16, ("270", left), ("*", right)).At(18, 14, 18, 18)) } };
        _mini = Ui.Col(9, _miniName, _miniBattery, _miniState, Ui.Row(4, On(Ui.Button(null, "video-display", "soft", Mirror, "Mirror screen")), On(Ui.Button(null, "document-send", "soft", Send, "Send files")), On(Ui.Button(null, "audio-volume-high", "soft", Ring, "Ring phone"))).Centre(), Ui.Button("Full window", "view-fullscreen", "flat", () => Small(false)).Centre()).At(16, 12, 16, 12); _mini.VerticalAlignment = VerticalAlignment.Center; _mini.Show(false);
        _toast = new Round { Max = 18, Padding = new Thickness(16, 9, 16, 9), Margin = new Thickness(16), Child = _toastText, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Bottom, IsHitTestVisible = false }.Fill("accent").Ink("accent_text").Show(false); foreach (var x in new UIElement[] { _full, _mini, _toast }) _root.Children.Add(x); Content = _root;
        AllowDrop = true; DragOver += (_, x) => { x.Effects = x.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None; x.Handled = true; }; Drop += (_, x) => { if (x.Data.GetData(DataFormats.FileDrop) is string[] g) _hub.SendFiles(g, _at); };
        void Said(string t) { if (!IsActive || t.Length == 0) return; _toastText.Text = t; _toast.Show(true); _gone.Stop(); _gone.Start(); } _gone.Tick += (_, _) => { _gone.Stop(); _toast.Show(false); }; _tick.Tick += (_, _) => Tick(); _hub.Said += Said; _hub.Changed += Tick; Closed += (_, _) => { _tick.Stop(); _gone.Stop(); _hub.Said -= Said; _hub.Changed -= Tick; }; _tick.Start(); Tick();
    }

    void Small(bool on) { if (on == _small) return; _small = on; _full.Show(!on); _mini.Show(on); Topmost = on; if (on) { _was = new(Width, Height); WindowState = WindowState.Normal; (Width, Height) = (300, 330); } else (Width, Height) = (_was.Width, _was.Height); }
    void Rename()
    {
        var box = Ui.Field("The phone's own name", _hub.NameOf(_at, _own)); var w = new Window { Owner = this, Title = "Rename phone", Width = 400, SizeToContent = SizeToContent.Height, ResizeMode = ResizeMode.NoResize, WindowStartupLocation = WindowStartupLocation.CenterOwner, FontFamily = Ui.Font, ShowInTaskbar = false }.Fill("bg").Ink("text"); Ui.DarkTitle(w);
        void Save() { _hub.Rename(_at, box.Text); w.Close(); } box.KeyDown += (_, e) => { if (e.Key == System.Windows.Input.Key.Enter) Save(); };
        w.Content = Ui.Col(14, Ui.Dim("The name is kept on this computer only. Leave it empty to use the phone's own name.", true), box, Ui.Row(8, Ui.Button("Cancel", null, "", w.Close), Ui.Button("Rename", null, "primary", Save)).Also(r => r.HorizontalAlignment = HorizontalAlignment.Right)).At(20, 18, 20, 18); w.Loaded += (_, _) => { box.Focus(); box.SelectAll(); }; w.ShowDialog();
    }
    void Remove()
    {
        if (_hub.Trust.Phones.FirstOrDefault(t => t.Address == _at) is not { } t) { Close(); return; }
        if (MessageBox.Show(this, "It has to scan a new code to connect again.", $"Remove {_hub.NameOf(_at, _own)}?", MessageBoxButton.OKCancel, MessageBoxImage.Question) == MessageBoxResult.OK) { _hub.Forget(t); Close(); }
    }

    void Tick()
    {
        var p = _hub.LinkTo(_at); bool on = p != null; var s = _hub.StatusOf(p); var q = _hub.QualityOf(p); var m = _hub.MirrorOf(p); var name = _hub.NameOf(_at, _own); var log = LinkLog.Of(_at).Take(8).ToList(); var up = on ? DateTime.Now - p!.Since : TimeSpan.Zero;
        var time = up.TotalHours >= 1 ? $"{(int)up.TotalHours} h {up.Minutes} min" : up.TotalMinutes >= 1 ? $"{(int)up.TotalMinutes} min" : "Under a minute"; string battery = on && s?["battery"] != null ? $"{s.Int("battery")}%" : "—"; var n = m?.Now; var now = $"{on}{name}{battery}{s?.Bool("charging")}{s?.Str("signal")}{q?.Score}{q?.Trip}{q?.Lost}{q?.Samples}{time}{m != null}{n}{log.FirstOrDefault()}{Ui.Dark}"; if (now == _shown) return; _shown = now;
        Title = name; _name.Text = _miniName.Text = name; var words = new List<string>(); if (p != null && p.OwnName != name) words.Add(p.OwnName); words.Add(_at); _model.Text = string.Join(" · ", words); _pills.Children.Clear(); _art.Online = on; _art.Caption = battery == "—" ? on ? "Linked" : "Offline" : battery;
        if (on) { _pills.Add(Ui.Pill("Connected")); _pills.Add(Ui.Pill("Key verified", "accent"), 6); if (s?.Bool("charging") == true) _pills.Add(Ui.Pill("Charging", "accent"), 6); if (m != null) _pills.Add(Ui.Pill("Mirroring", "accent"), 6); } else _pills.Add(Ui.Pill("Offline", "off"));
        var last = log.FirstOrDefault(); _miniState.Text = on ? Hub.Route(p) : last == null ? "Offline" : $"Offline · last seen {Ui.When(last.At)}"; _state.Text = on ? _miniState.Text : $"{_miniState.Text}. A paired phone reconnects on its own when PhoneLink is running on it and Bluetooth is in range."; _miniBattery.Text = battery;
        _battery.Text = battery + (s?.Bool("charging") == true && on ? " · charging" : ""); _signal.Text = on && s?.Str("signal") is { Length: > 0 } g ? $"{g} / 4" : "—"; _label.Text = q == null ? "—" : q.Label; _trip.Text = q?.Trip is { } t ? $"{t} ms" : "—"; _up.Text = on ? time : "—"; _key.Text = on ? "Key verified" : "—"; foreach (var x in _online) x.IsEnabled = on; _start.Show(m == null); _stop.Show(m != null);
        _mirror.Text = m != null ? $"Live for {DateTime.Now - m.Since:m\\:ss}{(n is { W: > 0 } v ? $". {v.W}×{v.H} · {v.Fps:0.#} fps · {v.Kbps / 1000.0:0.0} Mb/s" : "")}" : on ? "Not running. Starting asks for approval on the phone; the picture opens in its own window." : "Available when the phone is online.";
        QualityRows.Fill(_quality, q, _hub.DropsOf(_at)); _events.Children.Clear(); if (log.Count == 0) _events.Children.Add(Ui.Dim("No link events recorded for this phone yet.", true).At(14, 0, 14, 6));
        foreach (var e in log) { var (icon, tone) = e.What switch { "connected" => ("network-wireless", "good"), "disconnected" => ("network-offline", "warn"), _ => ("view-refresh", "accent") }; _events.Children.Add(Ui.ListRow(char.ToUpper(e.What[0]) + e.What[1..], e.Detail, icon, tone, Ui.Dim(Ui.When(e.At)))); }
    }
}

/// <summary>How good a link is, as rows for a panel.</summary>
static class QualityRows
{
    public static void Fill(StackPanel to, PhoneLink.Core.LinkQuality.Verdict? q, int drops)
    {
        to.Children.Clear(); if (q == null) { to.Children.Add(Ui.Dim("Measured while the phone is connected.").At(14, 0, 0, 6)); return; }
        void Line(string k, string v) => to.Children.Add(Ui.Columns(10, ("auto", Ui.Dim(k)), ("*", new TextBlock { Text = v, TextAlignment = TextAlignment.Right })).At(14, 4, 16, 4)); to.Children.Add(Ui.ListRow(q.Label, "Measured every 10 seconds", "network-wireless", q.Tone == "off" ? "accent" : q.Tone, Ui.Pill(q.Score is { } n ? $"{n}/100" : "—", q.Tone)));
        if (q.Score is { } s) to.Children.Add(new Ui.Bar { Value = s / 100.0 }.At(14, 0, 16, 6)); if (q.Trip is { } t) Line("Latency", $"{t} ms{(q.Jitter is { } j ? $", ±{j} ms" : "")} over {q.Samples} pings"); Line("Unanswered pings", $"{q.Lost}"); Line("Last heard", q.Quiet < 2 ? "just now" : $"{q.Quiet} s ago"); Line("Drops in the last hour", $"{drops}");
        foreach (var w in q.Why) to.Children.Add(Ui.Dim(w, true).At(14, 4, 14, 0));
    }
}
