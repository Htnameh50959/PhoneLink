using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Microsoft.Win32;
using PhoneLink.Core;
using QRCoder;
using WinCommon;

namespace PhoneLinkApp;

public sealed class MainWindow : Window
{
    readonly Hub _hub;
    readonly TextBlock _name = new() { FontSize = 22, FontWeight = FontWeights.Bold }, _detail = Dim(""), _said = Dim("");
    readonly Border _dot = new() { Width = 14, Height = 14, CornerRadius = new CornerRadius(7), Margin = new Thickness(0, 0, 16, 0), VerticalAlignment = VerticalAlignment.Center };
    readonly TabControl _tabs = new() { Margin = new Thickness(16, 0, 16, 16) };
    readonly StackPanel _controls = new(), _move = new() { Margin = new Thickness(0, 14, 0, 0), Visibility = Visibility.Collapsed }, _phones = new();
    readonly ProgressBar _bar = new() { Height = 6, Maximum = 1, Margin = new Thickness(0, 6, 0, 6) }; readonly TextBlock _moveText = new();
    readonly Button _stop, _ring, _hotspot, _pause;
    readonly Image _qr = new() { Width = 240, Height = 240, Margin = new Thickness(12) }; readonly TextBox _code = new() { IsReadOnly = true, TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Consolas"), FontSize = 11, MaxWidth = 420 };
    readonly TextBlock _codeNote = Dim(""); readonly StackPanel _codePanel = new() { Visibility = Visibility.Collapsed }; DateTime _codeEnds;
    readonly DispatcherTimer _tick = new() { Interval = TimeSpan.FromSeconds(1) }; readonly TabItem _pairTab; DateTime _saidAt;

    static TextBlock Dim(string t) => new() { Text = t, Opacity = .7, TextWrapping = TextWrapping.Wrap };
    static TextBlock Head(string t) => new() { Text = t, FontSize = 16, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 20, 0, 8) };
    static Button Btn(string t, Action a, bool main = false) { var b = new Button { Content = t, Margin = new Thickness(0, 0, 8, 8), Padding = new Thickness(14, 7, 14, 7) }; if (main) b.SetResourceReference(StyleProperty, "AccentButtonStyle"); b.Click += (_, _) => a(); return b; }
    static WrapPanel Wrap(params UIElement[] all) { var p = new WrapPanel(); foreach (var e in all) p.Children.Add(e); return p; }
    static ScrollViewer Page(StackPanel p) { p.Margin = new Thickness(4, 4, 12, 16); return new() { Content = p, VerticalScrollBarVisibility = ScrollBarVisibility.Auto }; }
    TabItem Tab(string t, UIElement c) { var i = new TabItem { Header = t, Content = c }; _tabs.Items.Add(i); return i; }

    public MainWindow(Hub hub)
    {
        _hub = hub; Title = "PhoneLink"; Width = 760; Height = 720; MinWidth = 520; MinHeight = 420; WindowStartupLocation = WindowStartupLocation.CenterScreen; Icon = BitmapFrame.Create(new Uri("pack://application:,,,/app.ico")); AllowDrop = true;
        var head = new DockPanel { Margin = new Thickness(24, 18, 24, 12) }; DockPanel.SetDock(_dot, Dock.Left); head.Children.Add(_dot); head.Children.Add(new StackPanel { Children = { _name, _detail } });
        _said.Margin = new Thickness(24, 0, 24, 10); DockPanel.SetDock(head, Dock.Top); DockPanel.SetDock(_said, Dock.Top); Content = new DockPanel { Children = { head, _said, _tabs } };

        // phone
        _ring = Btn("Ring", hub.Ring); _hotspot = Btn("Turn on hotspot", () => hub.SetHotspot(!hub.Hotspot));
        _stop = Btn("Stop", hub.StopTransfer); _pause = Btn("Pause", () => { hub.Files.Paused = !hub.Files.Paused; hub.Send(new() { ["type"] = "transfer_pause", ["paused"] = hub.Files.Paused }); Refresh(); });
        _controls.Children.Add(Wrap(Btn("Send files…", PickFiles, true), Btn("Phone screen", hub.ShowPhoneScreen), Btn("Send clipboard", hub.SendClipboard), _ring, _hotspot));
        _controls.Children.Add(Dim("You can also drop files anywhere on this window."));
        _controls.Children.Add(_move); _move.Children.Add(_moveText); _move.Children.Add(_bar); _move.Children.Add(Wrap(_pause, _stop));
        _controls.Children.Add(Head("Music on the phone")); _controls.Children.Add(Wrap(Btn("Previous", () => hub.PhoneMedia("previous")), Btn("Play / pause", () => hub.PhoneMedia("play_pause")), Btn("Next", () => hub.PhoneMedia("next"))));
        _controls.Children.Add(Head("Open a web page on the phone")); var url = new TextBox { Width = 340, Margin = new Thickness(0, 0, 8, 8) }; _controls.Children.Add(Wrap(url, Btn("Open", () => hub.OpenOnPhone(url.Text.Trim()))));
        url.KeyDown += (_, e) => { if (e.Key == Key.Enter) hub.OpenOnPhone(url.Text.Trim()); };
        _controls.Children.Add(Head("Received files")); _controls.Children.Add(Wrap(Btn("Open folder", () => { Directory.CreateDirectory(hub.Settings.Folder); AppHost.Open(hub.Settings.Folder); })));
        Tab("Phone", Page(_controls));

        // notifications
        var notes = new ListView { ItemsSource = hub.Notes, ItemTemplate = Row("Title", "Text", "App", "When"), HorizontalContentAlignment = HorizontalAlignment.Stretch }; ScrollViewer.SetHorizontalScrollBarVisibility(notes, ScrollBarVisibility.Disabled);
        var clear = Btn("Clear history", hub.ClearNotes); DockPanel.SetDock(clear, Dock.Bottom); clear.HorizontalAlignment = HorizontalAlignment.Left; clear.Margin = new Thickness(4, 10, 0, 0); Tab("Notifications", new DockPanel { Children = { clear, notes } });
        void NotesNow() => CollectionViewSource.GetDefaultView(hub.Notes).Refresh();

        // calls
        var number = new TextBox { Width = 240, Margin = new Thickness(0, 0, 8, 8) }; number.KeyDown += (_, e) => { if (e.Key == Key.Enter) hub.Dial(number.Text); };
        var calls = new ListView { ItemTemplate = Row("Who", "Detail"), HorizontalContentAlignment = HorizontalAlignment.Stretch }; calls.MouseDoubleClick += (_, _) => { if (calls.SelectedItem is PastCall { Number.Length: > 0 } c) number.Text = c.Number; };
        var callsNote = Dim("Double-click a call to use its number. The sound of the call stays on the phone."); var cTop = new StackPanel { Margin = new Thickness(4, 4, 4, 8), Children = { Wrap(number, Btn("Call", () => hub.Dial(number.Text), true), Btn("Refresh", hub.AskCalls)), callsNote } }; DockPanel.SetDock(cTop, Dock.Top); Tab("Calls", new DockPanel { Children = { cTop, calls } });
        void CallsNow() { calls.ItemsSource = hub.Calls; if (hub.CallsProblem.Length > 0) callsNote.Text = hub.CallsProblem; }

        Tab("Phone files", PhoneFiles()); Tab("Remote control", Page(RemotePage())); _pairTab = Tab("Pairing", Page(PairPage())); Tab("Settings", Page(SettingsPage()));

        void Say(string t) { if (t.Length == 0) return; _said.Text = t; _saidAt = DateTime.UtcNow; }
        hub.Changed += Refresh; hub.NotesChanged += NotesNow; hub.CallsChanged += CallsNow; hub.Said += Say; _tick.Tick += (_, _) => Tick(); _tick.Start();
        Closed += (_, _) => { hub.Changed -= Refresh; hub.NotesChanged -= NotesNow; hub.CallsChanged -= CallsNow; hub.Said -= Say; _tick.Stop(); hub.Trust.CancelCode(); };
        DragOver += (_, e) => { e.Effects = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None; e.Handled = true; }; Drop += (_, e) => { if (e.Data.GetData(DataFormats.FileDrop) is string[] f) hub.SendFiles(f); };
        CallsNow(); Refresh(); if (hub.Trust.Phones.Count == 0) _pairTab.IsSelected = true;
    }

    /// <summary>First line bold, the others dim under it.</summary>
    static DataTemplate Row(string title, string text, string? left = null, string? right = null)
    {
        FrameworkElementFactory T(string path, double size, bool bold, double opacity) { var t = new FrameworkElementFactory(typeof(TextBlock)); t.SetBinding(TextBlock.TextProperty, new Binding(path)); t.SetValue(TextBlock.FontSizeProperty, size); t.SetValue(TextBlock.TextWrappingProperty, TextWrapping.Wrap); t.SetValue(OpacityProperty, opacity); if (bold) t.SetValue(TextBlock.FontWeightProperty, FontWeights.SemiBold); return t; }
        var p = new FrameworkElementFactory(typeof(StackPanel)); p.SetValue(MarginProperty, new Thickness(2, 5, 2, 5));
        if (left != null) { var d = new FrameworkElementFactory(typeof(DockPanel)); var r = T(right!, 11.5, false, .6); r.SetValue(DockPanel.DockProperty, Dock.Right); d.AppendChild(r); d.AppendChild(T(left, 11.5, false, .6)); p.AppendChild(d); }
        p.AppendChild(T(title, 14, true, 1)); p.AppendChild(T(text, 13, false, .75)); return new DataTemplate { VisualTree = p };
    }

    void Refresh()
    {
        var p = _hub.Phone; bool on = p != null; _dot.Background = on ? new SolidColorBrush(Color.FromRgb(48, 209, 88)) : Brushes.Gray; _name.Text = p?.Name ?? "No phone connected"; _controls.IsEnabled = true;
        var bits = new List<string>(); if (_hub.Battery is { } b) bits.Add($"Battery {b}%{(_hub.Charging ? ", charging" : "")}"); if (_hub.Signal.Length > 0) bits.Add($"Signal {_hub.Signal}"); if (_hub.Hotspot) bits.Add("Hotspot on");
        _detail.Text = on ? bits.Count > 0 ? string.Join("  ·  ", bits) : "Connected" : _hub.BluetoothProblem.Length > 0 ? _hub.BluetoothProblem : _hub.Trust.Phones.Count == 0 ? "Pair your phone to begin." : "Turn on Bluetooth on the phone and open PhoneLink there. It connects by itself.";
        _ring.Content = _hub.Ringing ? "Stop ringing" : "Ring"; _hotspot.Content = _hub.Hotspot ? "Turn off hotspot" : "Turn on hotspot";
        if (_hub.Batch is { } m)
        {
            _move.Visibility = Visibility.Visible; _bar.Value = m.Total > 0 ? (double)m.Done / m.Total : m.Finished ? 1 : 0; double secs = Math.Max(.2, (DateTime.UtcNow - m.Started).TotalSeconds);
            _moveText.Text = m.Finished ? m.Failed ? $"{(m.Sending ? "Not sent" : "Not received")}: {m.Error}" : $"{(m.Sending ? "Sent" : "Received")} {(m.Files == 1 ? "1 file" : $"{m.Files} files")}" : $"{(m.Sending ? "Sending to" : "Receiving from")} {m.Peer}: {m.Current}  ({_bar.Value:P0}, {m.Done / secs / 1048576:0.0} MB/s)";
            _stop.Visibility = m.Finished ? Visibility.Collapsed : Visibility.Visible; _pause.Visibility = m.Finished || !m.Sending ? Visibility.Collapsed : Visibility.Visible; _pause.Content = _hub.Files.Paused ? "Resume" : "Pause";
        }
        ShowPhones(); if (on && _codePanel.Visibility == Visibility.Visible) { _codePanel.Visibility = Visibility.Collapsed; _hub.Trust.CancelCode(); _said.Text = $"{p!.Name} is paired."; _saidAt = DateTime.UtcNow; }
    }

    void Tick()
    {
        if (_said.Text.Length > 0 && DateTime.UtcNow - _saidAt > TimeSpan.FromSeconds(10)) _said.Text = "";
        if (_codePanel.Visibility != Visibility.Visible) return;
        var left = _codeEnds - DateTime.UtcNow; if (left <= TimeSpan.Zero) { _codePanel.Visibility = Visibility.Collapsed; return; }
        _codeNote.Text = $"Works for one phone, for another {left:m\\:ss}. Don't share a picture of it.";
    }

    public void PickFiles() { var d = new OpenFileDialog { Multiselect = true, Title = "Send to the phone" }; if (d.ShowDialog(this) == true) _hub.SendFiles(d.FileNames); }

    // ------------------------------------------------------------ pairing --
    StackPanel PairPage()
    {
        var p = new StackPanel(); p.Children.Add(Head("Add a phone"));
        p.Children.Add(Dim("1.  Turn on Bluetooth on this PC and on the phone.\n2.  In PhoneLink on the phone, choose Scan a computer QR code.\n3.  Scan the code below and accept the Bluetooth pairing on both.\n4.  If Windows asks about the firewall, allow PhoneLink on private networks, or files and screens can't get through."));
        p.Children.Add(new Border { Height = 12 }); p.Children.Add(Wrap(Btn("Show pairing code", ShowCode, true), Btn("Bluetooth settings", () => AppHost.Open("ms-settings:bluetooth"))));
        _codePanel.Children.Add(new Border { Background = Brushes.White, CornerRadius = new CornerRadius(12), Child = _qr, HorizontalAlignment = HorizontalAlignment.Left, Margin = new Thickness(0, 8, 0, 8) }); _codePanel.Children.Add(_codeNote);
        var typed = new Expander { Header = "Type it instead", Margin = new Thickness(0, 8, 0, 0), Content = _code }; _codePanel.Children.Add(typed); p.Children.Add(_codePanel); p.Children.Add(Head("Paired phones")); p.Children.Add(_phones); return p;
    }
    void ShowCode()
    {
        try
        {
            var text = _hub.Trust.NewCode(Environment.MachineName, TimeSpan.FromMinutes(15)); _codeEnds = DateTime.UtcNow.AddMinutes(15); _code.Text = text;
            using var g = new QRCodeGenerator(); using var d = g.CreateQrCode(text, QRCodeGenerator.ECCLevel.M); var png = new PngByteQRCode(d).GetGraphic(8);
            var b = new BitmapImage(); b.BeginInit(); b.CacheOption = BitmapCacheOption.OnLoad; b.StreamSource = new MemoryStream(png); b.EndInit(); _qr.Source = b; RenderOptions.SetBitmapScalingMode(_qr, BitmapScalingMode.NearestNeighbor); _codePanel.Visibility = Visibility.Visible; Tick();
        }
        catch (InvalidOperationException e) { _said.Text = e.Message; _saidAt = DateTime.UtcNow; }
    }
    string _phonesShown = "?";
    void ShowPhones()
    {
        var all = _hub.Trust.Phones; var now = string.Join("|", all.Select(t => t.Address + t.Name + (_hub.Phone?.Address == t.Address))); if (now == _phonesShown) return;
        _phonesShown = now; _phones.Children.Clear(); if (all.Count == 0) _phones.Children.Add(Dim("None yet."));
        foreach (var t in all) { var d = new DockPanel { Margin = new Thickness(0, 0, 0, 6) }; var b = Btn("Remove", () => { if (MessageBox.Show(this, $"Remove {t.Name}? It has to scan a new code to connect again.", "PhoneLink", MessageBoxButton.OKCancel) == MessageBoxResult.OK) _hub.Forget(t); }); DockPanel.SetDock(b, Dock.Right); d.Children.Add(b); d.Children.Add(new StackPanel { VerticalAlignment = VerticalAlignment.Center, Children = { new TextBlock { Text = t.Name, FontWeight = FontWeights.SemiBold }, Dim($"{(_hub.Phone?.Address == t.Address ? "Connected" : "Not connected")}  ·  since {t.Added:d}") } }); _phones.Children.Add(d); }
    }

    // ------------------------------------------------------------ the phone's files --
    sealed record Entry(string Name, bool Dir, long Size, DateTime At) { public string Title => (Dir ? "📁  " : "📄  ") + Name; public string Detail => Dir ? "Folder" : $"{(Size < 1 << 20 ? $"{Math.Max(1, Size >> 10)} KB" : $"{Size / 1048576.0:0.0} MB")}  ·  {At:g}"; }
    DockPanel PhoneFiles()
    {
        string at = ""; var where = new TextBlock { VerticalAlignment = VerticalAlignment.Center, Text = "Phone storage", TextTrimming = TextTrimming.CharacterEllipsis }; var list = new ListView { ItemTemplate = Row("Title", "Detail"), SelectionMode = SelectionMode.Extended, HorizontalContentAlignment = HorizontalAlignment.Stretch };
        async void Go(string path)
        {
            if (await _hub.PhoneFolder(path) is not { } r) return; at = r.Str("path").Trim('/'); where.Text = at.Length == 0 ? "Phone storage" : at.Replace("/", "  ›  ");
            list.ItemsSource = (r["entries"] as JsonArray ?? []).OfType<JsonObject>().Select(e => new Entry(e.Str("name"), e.Bool("dir"), (long)e.Num("size"), DateTimeOffset.FromUnixTimeSeconds((long)e.Num("mtime")).LocalDateTime)).ToList();
        }
        string Of(Entry e) => at.Length == 0 ? e.Name : at + "/" + e.Name;
        list.MouseDoubleClick += (_, _) => { if (list.SelectedItem is Entry e) { if (e.Dir) Go(Of(e)); else _hub.Fetch(Of(e), e.Size); } };
        var bar = new StackPanel { Margin = new Thickness(4, 4, 4, 8), Children = { Wrap(Btn("Browse", () => Go(at), true), Btn("Up", () => Go(at.Contains('/') ? at[..at.LastIndexOf('/')] : "")), Btn("Download", () => { foreach (var e in list.SelectedItems.OfType<Entry>().Where(e => !e.Dir)) _hub.Fetch(Of(e), e.Size); }), Btn("Camera", () => Go("DCIM/Camera")), Btn("Downloads", () => Go("Download"))), where } };
        DockPanel.SetDock(bar, Dock.Top); return new DockPanel { Children = { bar, list } };
    }

    // ------------------------------------------------------------ settings --
    void Check(StackPanel p, string t, bool on, Action<bool> set) { var c = new CheckBox { Content = t, IsChecked = on, Margin = new Thickness(0, 2, 0, 2) }; c.Click += (_, _) => { set(c.IsChecked == true); _hub.Settings.Save(); }; p.Children.Add(c); }
    void Field(StackPanel p, string t, string value, Action<string> set, double width = 420) { p.Children.Add(new TextBlock { Text = t, Margin = new Thickness(0, 10, 0, 4) }); var b = new TextBox { Text = value, Width = width, HorizontalAlignment = HorizontalAlignment.Left }; b.LostFocus += (_, _) => { set(b.Text); _hub.Settings.Save(); }; p.Children.Add(b); }
    static List<string> Split(string t) => [.. t.Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries)];

    StackPanel RemotePage()
    {
        var s = _hub.Settings; var p = new StackPanel(); p.Children.Add(Dim("What the paired phone may do on this PC, from Remote PC in the phone app.")); p.Children.Add(Head("Allowed"));
        Check(p, "Touchpad", s.Pointer, v => s.Pointer = v); Check(p, "Keyboard", s.Keyboard, v => s.Keyboard = v); Check(p, "See this screen", s.Screen, v => s.Screen = v); Check(p, "Media, volume and brightness", s.Media, v => s.Media = v); Check(p, "Lock, sleep, restart and shut down", s.Power, v => s.Power = v); Check(p, "Run commands from the list below", s.Commands, v => s.Commands = v);
        Check(p, "Command prompt (everything you can do on this PC)", s.Terminal, v => { s.Terminal = v; if (!v) _hub.Remote.EndTerminal(); }); Check(p, "Browse this PC's files (changes only in your own folder)", s.Files, v => s.Files = v); p.Children.Add(Head("Safety"));
        Check(p, "Privacy mode: never show this screen on the phone", s.PrivacyMode, v => s.PrivacyMode = v); Check(p, "Ask here before sleep, restart, shut down or sign out", s.ConfirmPower, v => s.ConfirmPower = v); Check(p, "Lock this PC when the phone goes away", s.LockOnDisconnect, v => s.LockOnDisconnect = v);
        p.Children.Add(Dim("Windows blocks the touchpad and keyboard in programs that run as administrator.")); p.Children.Add(Head("Commands")); p.Children.Add(Wrap(Btn("Edit the list", Remote.EditCommands))); return p;
    }

    StackPanel SettingsPage()
    {
        var s = _hub.Settings; var p = new StackPanel(); Check(p, "Start with Windows", AppHost.StartsWithWindows, v => AppHost.Try("start with Windows", () => AppHost.StartsWithWindows = v)); p.Children.Add(Dim("Closing this window keeps PhoneLink running next to the clock. Right-click its icon to quit."));
        p.Children.Add(Head("Notifications")); var look = new ComboBox { Width = 260, HorizontalAlignment = HorizontalAlignment.Left, ItemsSource = new[] { "Show everything", "Hide the message", "Only the app's name" }, SelectedIndex = s.Privacy switch { "hide_text" => 1, "app_only" => 2, _ => 0 } }; look.SelectionChanged += (_, _) => { s.Privacy = look.SelectedIndex switch { 1 => "hide_text", 2 => "app_only", _ => "full" }; s.Save(); }; p.Children.Add(look);
        Field(p, "Hide notifications with these words (separated by commas)", string.Join(", ", s.Rules.Keywords), v => s.Rules.Keywords = Split(v)); Field(p, "Hide these apps (package names, such as com.example.app)", string.Join(", ", s.Rules.Blocked), v => s.Rules.Blocked = Split(v));
        Field(p, "Quiet from (such as 22:00, empty for never)", s.Rules.QuietFrom, v => s.Rules.QuietFrom = v.Trim(), 120); Field(p, "Quiet until", s.Rules.QuietTo, v => s.Rules.QuietTo = v.Trim(), 120); Field(p, "Ready-made replies", string.Join(", ", s.Replies), v => s.Replies = Split(v));
        p.Children.Add(Head("Clipboard")); Check(p, "Paste here what I copy on the phone", s.ClipboardFromPhone, v => s.ClipboardFromPhone = v); Check(p, "Send everything I copy here to the phone", s.ClipboardToPhone, v => s.ClipboardToPhone = v); Check(p, "But not passwords, card numbers and keys", s.ClipboardFilter, v => s.ClipboardFilter = v);
        p.Children.Add(Head("Calls")); Check(p, "Pause music on this PC during calls", s.PauseForCalls, v => s.PauseForCalls = v);
        p.Children.Add(Head("Files")); var folder = Dim(s.Folder); p.Children.Add(folder); p.Children.Add(new Border { Height = 8 }); p.Children.Add(Wrap(Btn("Save files somewhere else…", () => { var d = new OpenFolderDialog { InitialDirectory = s.Folder }; if (d.ShowDialog(this) == true) { s.Folder = _hub.Files.Folder = folder.Text = d.FolderName; s.Save(); } })));
        p.Children.Add(Head("Help")); p.Children.Add(Wrap(Btn("Open log folder", () => AppHost.Open(AppHost.DataDir)))); p.Children.Add(Dim("The phone's screen is decoded by FFmpeg 9.1 (GPL v3, ffmpeg.org), included in this app.")); return p;
    }
}
