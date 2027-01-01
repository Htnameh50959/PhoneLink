using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Imaging;
using System.Windows.Shell;
using System.Windows.Threading;
using Microsoft.Win32;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>One page of the window. Built on its first visit and kept.</summary>
public abstract class Page : Grid
{
    protected readonly MainWindow Win; protected Hub Hub => Win.Hub; protected Settings Set => Win.Hub.Settings;
    protected Page(MainWindow w) => Win = w;
    /// <param name="fill">The page fills the window and scrolls inside, instead of scrolling as a whole.</param>
    protected void Put(FrameworkElement content, bool fill = false, double widest = double.PositiveInfinity)
    {
        content.Margin = new Thickness(14, 6, 30, 28); if (!double.IsInfinity(widest)) { content.MaxWidth = widest + 44; content.HorizontalAlignment = HorizontalAlignment.Stretch; }
        Children.Clear(); Children.Add(fill ? content : Ui.Scroll(content));
    }
    protected FrameworkElement Header(string id, string text, UIElement? suffix = null) { var f = Features.All[id]; return Ui.PageHeader(f.Title, text, f.Icon, f.Hue, suffix); }
    /// <summary>The page came into view.</summary>
    public virtual void Shown() { }
    /// <summary>Something about the phone changed, or a second passed, while the page is in view.</summary>
    public virtual void Tick() { }
    /// <summary>The window became narrow or wide.</summary>
    public virtual void Compact(bool on) { }
}

public sealed record Feature(string Id, string Title, string Icon, string Hue, string Text);

public static class Features
{
    public static readonly (string Group, Feature[] Items)[] Groups =
    [
        ("Connect",
        [
            new("mirror", "Screen Mirroring", "phone", "blue", "Your phone screen, live"), new("files", "File EasyShare", "folder", "orange", "Browse and send files"), new("clipboard", "Super Clipboard", "edit-paste", "teal", "Copy here, paste there"),
            new("extension", "Screen Extension", "video-display", "cyan", "A second screen"), new("handoff", "Task Handoff", "mail-send", "purple", "Continue on the other device"), new("infinite", "Infinite Collaboration", "network-workgroup", "blue", "Arrange your devices"),
        ]),
        ("Create", [new("gallery", "Gallery", "emblem-photos", "green", "Photos from your phone"), new("camera", "Camera & Mic", "camera-photo", "red", "For Zoom, Meet and more"), new("calendar", "Calendar", "x-office-calendar", "orange", "Your schedule")]),
        ("Control",
        [
            new("calls", "Calls", "call-start", "green", "Answer, reply or dial"), new("messages", "Messages", "mail-unread", "blue", "Read and answer SMS"), new("notifications", "Notifications", "preferences-system-notifications", "pink", "Alerts and calls"), new("remote", "Remote PC", "input-mouse", "teal", "Drive this computer"),
            new("media", "Media", "audio-x-generic", "purple", "Playback and volume"), new("settings", "Settings", "emblem-system", "cyan", "Preferences and privacy"),
        ]),
    ];
    public static readonly Dictionary<string, Feature> All = Groups.SelectMany(g => g.Items).Append(new("devices", "Devices", "bluetooth-active", "indigo", "Devices and pairing")).ToDictionary(f => f.Id);
    public static readonly string[] Home = ["mirror", "files", "clipboard", "notifications", "calls", "camera", "remote", "gallery"];
    public static readonly (string Id, string Label, string Icon)[] Rail = [("home", "Home", "go-home"), ("mirror", "Mirror", "phone"), ("files", "Files", "folder"), ("clipboard", "Clipboard", "edit-paste"), ("notifications", "Alerts", "preferences-system-notifications"), ("gallery", "Gallery", "emblem-photos"), ("apps", "All", "view-app-grid")];
}

/// <summary>The window: a header, the slim rail, and a page for each feature, as in the Linux app.</summary>
public sealed class MainWindow : Window
{
    const double CompactBelow = 1360;
    public Hub Hub { get; }
    readonly Grid _pages = new(), _root; readonly Dictionary<string, Page> _made = []; readonly Dictionary<string, RadioButton> _rail = []; readonly List<string> _past = []; string _at = "";
    readonly Button _back, _bell, _max; readonly Round _state = Ui.Pill("Waiting for phone", "warn"), _dot = Ui.Dot("warn"), _railBox; readonly ComboBox _phones = new() { MinWidth = 180, Background = Brushes.Transparent }; string _phonesShown = ""; bool _filling;
    readonly StackPanel _toasts = new() { VerticalAlignment = VerticalAlignment.Bottom, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 0, 0, 24) };
    readonly DispatcherTimer _second = new() { Interval = TimeSpan.FromSeconds(1) };
    public bool IsCompact { get; private set; }

    public MainWindow(Hub hub)
    {
        Hub = hub; Title = "PhoneLink"; Icon = BitmapFrame.Create(new Uri("pack://application:,,,/app.ico")); FontFamily = Ui.Font; FontSize = 14; AllowDrop = true; UseLayoutRounding = true; this.Fill("bg").Ink("text");
        if (hub.Settings is { Width: 1440, Height: 900 }) (hub.Settings.Width, hub.Settings.Height) = (1100, 700);       // the first size up to 1.7.0, which filled most of a laptop's screen
        var area = SystemParameters.WorkArea; MinWidth = Math.Min(980, area.Width); MinHeight = Math.Min(600, area.Height); Width = Math.Clamp(hub.Settings.Width, MinWidth, area.Width); Height = Math.Clamp(hub.Settings.Height, MinHeight, area.Height); WindowStartupLocation = WindowStartupLocation.CenterScreen;
        WindowChrome.SetWindowChrome(this, new WindowChrome { CaptionHeight = 56, ResizeBorderThickness = new Thickness(6), GlassFrameThickness = new Thickness(0, 0, 0, 1), CornerRadius = new CornerRadius(0), UseAeroCaptionButtons = false });

        // header
        Button Head(string icon, string tip, Action run) => Hit(Ui.Button(null, icon, "head", run, tip));
        _back = Head("go-previous", "Back (Alt+Left)", Back).Show(false); _bell = Head("preferences-system-notifications", "Notifications", () => Go("notifications"));
        var brand = Ui.Row(10, new Image { Source = Icon, Width = 28, Height = 28 }, Ui.Text("PhoneLink", 16, true)).At(left: 10); brand.VerticalAlignment = VerticalAlignment.Center;
        _phones.SelectionChanged += (_, _) => { if (!_filling && _phones.SelectedIndex >= 0 && _phones.SelectedIndex < Hub.Phones.Count) Hub.Select(Hub.Phones[_phones.SelectedIndex]); };
        var chip = Hit(new Round { Max = 999, Padding = new Thickness(6, 3, 6, 3), VerticalAlignment = VerticalAlignment.Center, Child = Ui.Row(6, _state, _phones.Tip("Active phone")) }.Fill("surface_glass"));
        Button Caption(string shape, string tip, Action run, string style = "caption") { var p = new System.Windows.Shapes.Path { Data = Geometry.Parse(shape), StrokeThickness = 1.2, Width = 10, Height = 10 }; var b = Hit(Ui.Plain(p, style, run, tip)); p.SetBinding(System.Windows.Shapes.Shape.StrokeProperty, new System.Windows.Data.Binding(nameof(Foreground)) { Source = b }); return b; }
        _max = Caption("M .5 .5 H 9.5 V 9.5 H .5 Z", "Maximize", () => WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized);
        var head = new DockPanel { Height = 56, Margin = new Thickness(12, 0, 8, 0), LastChildFill = false }; void Dock_(UIElement e, Dock d) { DockPanel.SetDock(e, d); head.Children.Add(e); }
        Dock_(_back, Dock.Left); Dock_(brand, Dock.Left);
        Dock_(Ui.Row(0, Caption("M 0 5 H 10", "Minimize", () => WindowState = WindowState.Minimized), _max, Caption("M .5 .5 L 9.5 9.5 M 9.5 .5 L .5 9.5", "Close", Close, "captionClose")).At(left: 8), Dock.Right); Dock_(_bell, Dock.Right); Dock_(chip.At(right: 8), Dock.Right);

        // rail
        var nav = new StackPanel(); foreach (var (id, label, icon) in Features.Rail) nav.Children.Add(RailButton(id, label, icon));
        var foot = Ui.Col(8, RailButton("settings", "Settings", "emblem-system"), _dot.Centre().At(top: 4, bottom: 4)); DockPanel.SetDock(foot, Dock.Bottom);
        var scroll = Ui.Scroll(nav); scroll.VerticalScrollBarVisibility = ScrollBarVisibility.Hidden;
        _railBox = new Round { Max = 28, Margin = new Thickness(12, 2, 0, 16), Padding = new Thickness(6, 10, 6, 12), Child = new DockPanel { Children = { foot, scroll } } }.Fill("surface_glass"); RailNames();

        var body = new DockPanel(); DockPanel.SetDock(_railBox, Dock.Left); body.Children.Add(_railBox); body.Children.Add(_pages);
        _root = new Grid { Children = { Ui.Top(0, head, body), _toasts } }; Content = _root;
        StateChanged += (_, _) => { bool big = WindowState == WindowState.Maximized; _root.Margin = new Thickness(big ? 7 : 0); _max.Tip(big ? "Restore" : "Maximize"); };      // a maximized window hangs over the screen's edge
        SizeChanged += (_, e) => { bool c = e.NewSize.Width < CompactBelow; if (c == IsCompact) return; IsCompact = c; foreach (var p in _made.Values) p.Compact(c); };

        void Keys_(Key k, ModifierKeys m, Action run) { var c = new RoutedCommand(); CommandBindings.Add(new CommandBinding(c, (_, _) => run())); InputBindings.Add(new KeyBinding(c, k, m)); }
        Keys_(Key.Left, ModifierKeys.Alt, Back); Keys_(Key.D1, ModifierKeys.Control, () => Go("home")); Keys_(Key.D2, ModifierKeys.Control, () => Go("files")); Keys_(Key.D3, ModifierKeys.Control, () => Go("notifications")); Keys_(Key.OemComma, ModifierKeys.Control, () => Go("settings"));
        Keys_(Key.P, ModifierKeys.Control, Pair); Keys_(Key.M, ModifierKeys.Control, Hub.ShowPhoneScreen); Keys_(Key.Q, ModifierKeys.Control, Close); Keys_(Key.F9, ModifierKeys.None, () => { Hub.Settings.RailNames = !Hub.Settings.RailNames; Hub.Settings.Save(); RailNames(); });
        PreviewMouseDown += (_, e) => { if (e.ChangedButton == MouseButton.XButton1) { Back(); e.Handled = true; } };
        DragOver += (_, e) => { e.Effects = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None; e.Handled = true; }; Drop += (_, e) => { if (!e.Handled && e.Data.GetData(DataFormats.FileDrop) is string[] f) Hub.SendFiles(f); };

        hub.Changed += Refresh; hub.NotesChanged += Refresh; hub.CallsChanged += Refresh; hub.History.Changed += Refresh; hub.Said += Toast; _second.Tick += (_, _) => Refresh(); _second.Start();
        Closed += (_, _) =>
        {
            hub.Changed -= Refresh; hub.NotesChanged -= Refresh; hub.CallsChanged -= Refresh; hub.History.Changed -= Refresh; hub.Said -= Toast; _second.Stop();
            var r = WindowState == WindowState.Normal ? new Rect(0, 0, Width, Height) : RestoreBounds; if (r.Width > 0) { (hub.Settings.Width, hub.Settings.Height) = (r.Width, r.Height); hub.Settings.Save(); }
        };
        IsCompact = Width < CompactBelow; Go("home");
    }
    static T Hit<T>(T e) where T : UIElement { WindowChrome.SetIsHitTestVisibleInChrome(e, true); return e; }

    // ------------------------------------------------------------ getting around --
    RadioButton RailButton(string id, string label, string icon)
    {
        var b = new RadioButton { Content = new TextBlock { Text = label }, Tag = icon, GroupName = "rail" }; b.SetResourceReference(StyleProperty, "rail"); b.Tip(Features.All.TryGetValue(id, out var f) ? f.Title : id == "apps" ? "All features" : label);
        b.Click += (_, _) => Go(id); return _rail[id] = b;
    }
    void RailNames() { bool on = Hub.Settings.RailNames; _railBox.Width = on ? 88 : 66; foreach (var b in _rail.Values) ((TextBlock)b.Content).Show(on); }

    public void Go(string id) => Go(id, false);
    void Go(string id, bool back)
    {
        if (id != "home" && id != "apps" && !Features.All.ContainsKey(id)) id = "home";
        if (id == _at) return;
        if (!back && _at.Length > 0) { _past.Add(_at); if (_past.Count > 30) _past.RemoveAt(0); }
        if (!_made.TryGetValue(id, out var page)) { _made[id] = page = Make(id); page.Compact(IsCompact); _pages.Children.Add(page); }
        foreach (var p in _made.Values) p.Show(p == page);
        page.BeginAnimation(OpacityProperty, new DoubleAnimation(0, 1, TimeSpan.FromMilliseconds(170)));
        _at = id; _back.Show(_past.Count > 0); (_rail.GetValueOrDefault(id) ?? _rail["apps"]).IsChecked = true; Title = id == "home" ? "PhoneLink" : $"PhoneLink · {(id == "apps" ? "All features" : Features.All[id].Title)}";
        if (id == "notifications") { Hub.Settings.NotesSeen = DateTime.Now; Hub.Settings.Save(); }
        page.Shown(); Refresh();
    }
    void Back() { if (_past.Count == 0) return; var id = _past[^1]; _past.RemoveAt(_past.Count - 1); Go(id, true); }
    Page Make(string id) => id switch
    {
        "home" => new HomePage(this), "apps" => new AppsPage(this), "mirror" => new MirrorPage(this), "files" => new FilesPage(this), "clipboard" => new ClipboardPage(this), "notifications" => new NotificationsPage(this), "calls" => new CallsPage(this), "messages" => new MessagesPage(this), "gallery" => new GalleryPage(this),
        "devices" => new DevicesPage(this), "remote" => new RemotePage(this), "media" => new MediaPage(this), "handoff" => new HandoffPage(this), "calendar" => new CalendarPage(this), "settings" => new SettingsPage(this), "camera" => new CameraPage(this), "extension" => new ExtensionPage(this), "infinite" => new InfinitePage(this), _ => throw new ArgumentException(id),
    };

    void Refresh()
    {
        if (!IsLoaded && _at.Length == 0) return;
        bool on = Hub.Phone != null; _state.SetPill(on ? Hub.Phone!.Lan ? "Wi-Fi" : Hub.Phone.Internet ? "Internet" : "Bluetooth" : Hub.BluetoothProblem.Length > 0 ? "Bluetooth off" : "Waiting for phone", on ? "good" : Hub.BluetoothProblem.Length > 0 ? "off" : "warn"); _dot.SetDot(on ? "good" : "warn"); _dot.ToolTip = Hub.Phone?.Name ?? (Hub.BluetoothProblem.Length > 0 ? Hub.BluetoothProblem : "Running · no phone");
        var now = string.Join("|", Hub.Phones.Select(p => p.Address + p.Name)) + "/" + Hub.Phone?.Address;
        if (now != _phonesShown) { _phonesShown = now; _filling = true; _phones.ItemsSource = on ? Hub.Phones.Select(p => p.Name).ToList() : ["No phone"]; _phones.SelectedIndex = on ? Math.Max(0, Hub.Phones.ToList().IndexOf(Hub.Phone!)) : 0; _phones.IsEnabled = on; _filling = false; }
        int unread = Hub.Notes.Count(n => n.At > Hub.Settings.NotesSeen); _bell.Ink(unread > 0 ? "accent_ink" : "text"); _bell.ToolTip = unread > 0 ? $"{unread} new notification{(unread == 1 ? "" : "s")}" : "Notifications";
        if (_made.TryGetValue(_at, out var p)) p.Tick();
    }

    // ------------------------------------------------------------ messages and questions --
    public void Toast(string text)
    {
        if (text.Length == 0) return; if (_toasts.Children.Count > 0 && (_toasts.Children[^1] as Round)?.Tag as string == text) return;
        var r = new Round { Max = 24, Tag = text, Background = new SolidColorBrush(Color.FromRgb(0x3A, 0x3A, 0x3C)), Padding = new Thickness(20, 11, 20, 11), Margin = new Thickness(0, 6, 0, 0), HorizontalAlignment = HorizontalAlignment.Center, MaxWidth = 640, Child = new TextBlock { Text = text, Foreground = Brushes.White, TextWrapping = TextWrapping.Wrap } };
        while (_toasts.Children.Count > 1) _toasts.Children.RemoveAt(0); _toasts.Children.Add(r); r.BeginAnimation(OpacityProperty, new DoubleAnimation(0, 1, TimeSpan.FromMilliseconds(160)));
        var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(4) }; t.Tick += (_, _) => { t.Stop(); _toasts.Children.Remove(r); }; t.Start();
    }
    public bool Confirm(string title, string text, string yes = "Remove", bool danger = true) => new Dialog(this, title, text, yes, danger ? "danger" : "primary", null).ShowDialog() == true;
    public string? Prompt(string title, string text, string yes, string value = "", string hint = "") { var f = Ui.Field(hint, value); return new Dialog(this, title, text, yes, "primary", f).ShowDialog() == true && f.Text.Trim() is { Length: > 0 } t ? t : null; }
    public void PickFiles() { var d = new OpenFileDialog { Multiselect = true, Title = "Send to the phone" }; if (d.ShowDialog(this) == true) Hub.SendFiles(d.FileNames); }
    public void Pair() => new PairingDialog(this).ShowDialog();
    public void ShowErrorLog() => new ErrorLogDialog(this).ShowDialog();
    /// <summary>With no phone paired yet, start with the pairing code.</summary>
    public void FirstRun() { if (Hub.Trust.Phones.Count == 0) Dispatcher.BeginInvoke(Pair, DispatcherPriority.ApplicationIdle); }
}

/// <summary>A small question in the middle of the window.</summary>
public class Dialog : Window
{
    protected readonly StackPanel Body = new() { Margin = new Thickness(26, 24, 26, 22) };
    protected Dialog(Window owner, double width)
    {
        Owner = owner; Title = "PhoneLink"; Width = width; SizeToContent = SizeToContent.Height; MaxHeight = SystemParameters.WorkArea.Height; WindowStartupLocation = WindowStartupLocation.CenterOwner; WindowStyle = WindowStyle.None; AllowsTransparency = true; Background = Brushes.Transparent; ShowInTaskbar = false; ResizeMode = ResizeMode.NoResize; FontFamily = Ui.Font; FontSize = 14; this.Ink("text"); UseLayoutRounding = true;
        var face = new Round { Max = 22, BorderThickness = new Thickness(1), Child = Ui.Scroll(Body) }.Fill("popover"); face.SetResourceReference(Border.BorderBrushProperty, "border"); Content = face;
        MouseLeftButtonDown += (_, e) => { if (e.ButtonState == MouseButtonState.Pressed) DragMove(); }; KeyDown += (_, e) => { if (e.Key == Key.Escape) Close(); };
    }
    public Dialog(Window owner, string title, string text, string yes, string style, TextBox? field) : this(owner, 420)
    {
        Body.Add(Ui.Text(title, 19, true).Wrap(true)); if (text.Length > 0) Body.Add(Ui.Dim(text, true).Wrap(true), 8); if (field != null) { Body.Add(field, 14); Loaded += (_, _) => { field.Focus(); field.SelectAll(); }; }
        var ok = Ui.Button(yes, null, style, () => DialogResult = true); ok.IsDefault = field != null; var no = Ui.Button("Cancel", null, "", Close); no.IsCancel = true; Body.Add(Ui.Columns(10, ("*", no), ("*", ok)), 20); if (field == null) Loaded += (_, _) => no.Focus();
    }
}

/// <summary>The log, to read, copy or clear.</summary>
public sealed class ErrorLogDialog : Dialog
{
    readonly TextBox _text = new() { IsReadOnly = true, TextWrapping = TextWrapping.Wrap, BorderThickness = new Thickness(0), Background = Brushes.Transparent, FontFamily = Ui.Mono, FontSize = 12, Height = 340, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
    public ErrorLogDialog(MainWindow win) : base(win, 760)
    {
        _text.Ink("text"); _text.SetResourceReference(FrameworkElement.StyleProperty, "plainText");
        var note = Ui.Dim("", true);
        Body.Add(Ui.Text("Error log", 19, true)); Body.Add(Ui.Dim("Connections, problems and crashes. Your notifications' text is never in it, but device and file names can be.", true), 6); Body.Add(_text, 14); Body.Add(note, 6);
        var close = Ui.Button("Close", null, "", Close); close.IsCancel = true;
        Body.Add(Ui.Columns(10, ("*", close), ("*", Ui.Button("Clear", null, "danger", () => { AppHost.ClearLog(); Fill(win); note.Text = "Cleared"; })), ("*", Ui.Button("Open folder", null, "", () => AppHost.Open(AppHost.DataDir))),
            ("*", Ui.Button("Copy", null, "primary", () => { try { Clipboard.SetDataObject(_text.Text, true); note.Text = "Copied"; } catch (System.Runtime.InteropServices.ExternalException e) { note.Text = "Couldn't copy: " + e.Message; } }))), 14);
        Fill(win); Loaded += (_, _) => _text.ScrollToEnd();
    }
    void Fill(MainWindow win)
    {
        var bt = win.Hub.BluetoothProblem; var log = AppHost.LogTail();
        _text.Text = $"PhoneLink {typeof(App).Assembly.GetName().Version?.ToString(3)} on Windows {Environment.OSVersion.Version}\nBluetooth: {(bt.Length == 0 ? "waiting for phones" : bt)} · phone: {win.Hub.Phone?.Name ?? "not connected"}\n\n{(log.Length == 0 ? "Nothing recorded." : log)}";
    }
}
