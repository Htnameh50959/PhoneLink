using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>The mouse as a finger on the phone: what was drawn while the button was down, with its timing.</summary>
sealed class Finger
{
    List<double[]>? _at; Stopwatch _since = new();
    public bool Down => _at != null;
    public void Press(Point p) { _at = [[p.X, p.Y, 0]]; _since = Stopwatch.StartNew(); }
    public void Move(Point p) { if (_at == null) return; double ms = _since.ElapsedMilliseconds; var l = _at[^1]; if (ms - l[2] >= 16 && (Math.Abs(p.X - l[0]) > .002 || Math.Abs(p.Y - l[1]) > .002)) _at.Add([p.X, p.Y, ms]); }
    public void Cancel() => _at = null;
    public JsonObject? Lift(Point? where)
    {
        if (_at is not { } s) return null; _at = null; double ms = _since.ElapsedMilliseconds; var p = where ?? new Point(s[^1][0], s[^1][1]);
        if (s.Count > 1 || ms >= 400) s.Add([p.X, p.Y, Math.Max(ms, s[^1][2] + 1)]); else s.Add([s[0][0], s[0][1], 60]);
        if (s.Count > 60) s = [.. Enumerable.Range(0, 60).Select(i => s[(int)(i * s.Count / 60.0)]), s[^1]];
        return new() { ["type"] = "phone_input", ["e"] = "stroke", ["pts"] = new JsonArray([.. s.Select(x => (JsonNode)new JsonArray(Math.Round(x[0], 4), Math.Round(x[1], 4), (int)x[2]))]) };
    }
    public static JsonObject Wheel(Point p, int delta) => new() { ["type"] = "phone_input", ["e"] = "scroll", ["x"] = Math.Round(p.X, 4), ["y"] = Math.Round(p.Y, 4), ["dx"] = 0, ["dy"] = Math.Round(-delta / 120.0, 2) };

    /// <summary>Sends a window's typing to the phone: text, the editing keys, Escape as Back, Ctrl+V as this computer's clipboard.</summary>
    public static void Typing(Window w, Func<JsonObject, bool> send)
    {
        void Say(string e, string? k = null, string v = "") { var j = new JsonObject { ["type"] = "phone_input", ["e"] = e }; if (k != null) j[k] = v; send(j); }
        w.PreviewTextInput += (_, e) => { if (e.Text.Length > 0 && !char.IsControl(e.Text[0])) { Say("text", "text", e.Text); e.Handled = true; } };
        w.PreviewKeyDown += (_, e) =>
        {
            if (e.Handled) return;
            if (e.Key == Key.V && Keyboard.Modifiers == ModifierKeys.Control) { try { if (Clipboard.ContainsText()) Say("text", "text", Island.Cut(Clipboard.GetText(), 5000)); } catch (ExternalException) { } e.Handled = true; return; }
            if (e.Key == Key.Escape) { Say("back"); e.Handled = true; return; }
            var k = e.Key switch { Key.Back => "BackSpace", Key.Delete => "Delete", Key.Return => "Return", Key.Left => "Left", Key.Right => "Right", Key.Home => "Home", Key.End => "End", _ => "" };
            if (k.Length > 0) { Say("key", "key", k); e.Handled = true; }
        };
    }
}

/// <summary>This computer's mouse and keyboard on the phone: a see-through window over the whole screen takes both,
/// and the screen maps onto the phone's.</summary>
sealed class CollabWindow : Window
{
    readonly Hub _hub; readonly string _phone; readonly bool _right; readonly Finger _finger = new(); readonly DispatcherTimer _tick = new() { Interval = TimeSpan.FromMilliseconds(33) }; Point _at = new(.5, .5); bool _moved, _mine = true, _ended; DateTime? _edge;

    /// <param name="right">The phone stands to the right of this screen; pushing past the left edge comes back.</param>
    public CollabWindow(Hub hub, string phone, string name, bool right)
    {
        _hub = hub; _phone = phone; _right = right; Title = $"Controlling {name}"; WindowStyle = WindowStyle.None; AllowsTransparency = true; ResizeMode = ResizeMode.NoResize; Topmost = true; ShowInTaskbar = false; FontFamily = Ui.Font; AllowDrop = true; Focusable = true;
        Background = new SolidColorBrush(Color.FromArgb(46, 16, 20, 30)); var s = System.Windows.Forms.Screen.FromPoint(System.Windows.Forms.Cursor.Position).Bounds;
        Content = new Round { Max = 999, Background = new SolidColorBrush(Color.FromArgb(224, 28, 28, 30)), Padding = new Thickness(20, 10, 20, 10), Margin = new Thickness(16), HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Top, IsHitTestVisible = false,
            Child = new TextBlock { Text = $"Controlling {name} · push the pointer past the {(right ? "left" : "right")} edge or press Ctrl+Alt+Esc to come back · drop files to send them", Foreground = Brushes.White, FontWeight = FontWeights.SemiBold, FontSize = 14, TextWrapping = TextWrapping.Wrap } };
        SourceInitialized += (_, _) => SetWindowPos(new WindowInteropHelper(this).Handle, -1, s.X, s.Y, s.Width, s.Height, 0x40);        // in real pixels, whatever the scaling
        Loaded += (_, _) =>
        {
            Activate(); Focus(); var h = new WindowInteropHelper(this).Handle; var r = new RECT { L = s.Left, T = s.Top, R = s.Right, B = s.Bottom }; ClipCursor(ref r); _tick.Start();
            if (GetForegroundWindow() == h) _mine = false; else { Remote.ClickHere(); Task.Delay(250).ContinueWith(_ => Dispatcher.BeginInvoke(() => { _mine = false; Focus(); })); }      // Windows only lets a clicked window come forward
        };
        MouseMove += (_, e) => { _at = At(e); _moved = true; _finger.Move(_at); };
        MouseLeftButtonDown += (_, e) => { if (_mine) return; _finger.Press(At(e)); CaptureMouse(); }; MouseLeftButtonUp += (_, e) => { ReleaseMouseCapture(); if (_finger.Lift(At(e)) is { } j) Send(j); };
        MouseRightButtonUp += (_, _) => Say("back"); MouseDown += (_, e) => { if (e.ChangedButton == MouseButton.Middle) Say("home"); }; MouseWheel += (_, e) => Send(Finger.Wheel(At(e), e.Delta));
        PreviewKeyDown += (_, e) => { var k = e.Key == Key.System ? e.SystemKey : e.Key; if (k == Key.Escape && (Keyboard.Modifiers & (ModifierKeys.Control | ModifierKeys.Alt)) == (ModifierKeys.Control | ModifierKeys.Alt)) { e.Handled = true; Leave(); } };
        Finger.Typing(this, Send); DragOver += (_, e) => { e.Effects = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None; e.Handled = true; }; Drop += (_, e) => { if (e.Data.GetData(DataFormats.FileDrop) is string[] f) _hub.SendFiles(f, _phone); };
        Deactivated += (_, _) => { if (!_mine) Leave(); };        // Alt+Tab, a question from Windows: the mouse is needed here
        _tick.Tick += (_, _) => Tick(); Closed += (_, _) => { _ended = true; _tick.Stop(); ClipCursor(0); };
    }
    /// <summary>To the phone this began with, also when another one is selected or connects meanwhile.</summary>
    bool Send(JsonObject m) => _hub.LinkTo(_phone)?.Send(m) == true;
    void Say(string e) => Send(new() { ["type"] = "phone_input", ["e"] = e });
    Point At(MouseEventArgs e) { var p = e.GetPosition(this); return new(Math.Clamp(p.X / Math.Max(1, ActualWidth), 0, 1), Math.Clamp(p.Y / Math.Max(1, ActualHeight), 0, 1)); }
    void Tick()
    {
        if (_moved) { _moved = false; Send(new() { ["type"] = "phone_input", ["e"] = "cursor", ["x"] = Math.Round(_at.X, 4), ["y"] = Math.Round(_at.Y, 4) }); }
        double x = _at.X * ActualWidth; bool there = !_finger.Down && (_right ? x <= 2 : x >= ActualWidth - 3); if (!there) _edge = null; else if (_edge == null) _edge = DateTime.UtcNow; else if (DateTime.UtcNow - _edge > TimeSpan.FromSeconds(.3)) Leave();
    }
    public bool Here => _hub.LinkTo(_phone) != null;
    public void Leave() { if (_ended) return; _ended = true; _finger.Cancel(); Close(); }

    struct RECT { public int L, T, R, B; }
    [DllImport("user32")] static extern bool ClipCursor(ref RECT r);
    [DllImport("user32")] static extern bool ClipCursor(nint none);
    [DllImport("user32")] static extern nint GetForegroundWindow();
    [DllImport("user32")] static extern bool SetWindowPos(nint h, nint after, int x, int y, int w, int ht, uint flags);
}

/// <summary>Switches the mouse and keyboard to the phone and back: from the page, with Win+Alt+P, or by pushing against the screen's edge.</summary>
public sealed class Collab
{
    readonly Hub _hub; readonly DispatcherTimer _watch = new() { Interval = TimeSpan.FromMilliseconds(50) }; readonly HwndSource _keys; CollabWindow? _on; DateTime? _since; bool _rest = true;
    /// <summary>False when another program already uses Win+Alt+P.</summary>
    public bool Shortcut { get; }
    /// <summary>Win+Alt+C: continue what was copied on the phone.</summary>
    public bool ContinueKey { get; }
    public bool Running => _on != null;
    readonly HwndSourceHook _hook;      // kept here: WPF may hold it only weakly
    public Collab(Hub hub)
    {
        _hub = hub; _keys = new HwndSource(new HwndSourceParameters("PhoneLink keys") { ParentWindow = -3, WindowStyle = 0 }); _hook = (nint _, int msg, nint id, nint _, ref bool done) => { if (msg == 0x0312 && id == 1) { done = true; Switch(); } else if (msg == 0x0312 && id == 2) { done = true; _hub.ContinueCopied(); } return 0; }; _keys.AddHook(_hook);
        Shortcut = RegisterHotKey(_keys.Handle, 1, 0x4000 | 8 | 1, 0x50); if (!Shortcut) AppHost.Log("Win+Alt+P is taken by another program"); ContinueKey = RegisterHotKey(_keys.Handle, 2, 0x4000 | 8 | 1, 0x43); if (!ContinueKey) AppHost.Log("Win+Alt+C is taken by another program"); _watch.Tick += (_, _) => Edge(); Follow();
    }
    /// <summary>Watches the edge only while that is wanted and a phone is here.</summary>
    public void Follow() { bool want = _hub.Settings.CollabEdge && _hub.Phone is { } p && p.Can.Contains("collab") && _on == null; if (want != _watch.IsEnabled) { _since = null; _rest = true; if (want) _watch.Start(); else _watch.Stop(); } if (_on is { Here: false }) _on.Leave(); }
    void Edge()
    {
        var p = System.Windows.Forms.Cursor.Position; var all = System.Windows.Forms.SystemInformation.VirtualScreen; bool right = _hub.Settings.CollabRight, there = right ? p.X >= all.Right - 1 : p.X <= all.Left;
        if (!there) { _since = null; _rest = false; return; }
        if (_rest || System.Windows.Forms.Control.MouseButtons != System.Windows.Forms.MouseButtons.None || SHQueryUserNotificationState(out int state) == 0 && state is 2 or 3 or 4) { _since = null; return; }        // coming back, dragging, or a full-screen game or slide show
        if (_since == null) _since = DateTime.UtcNow; else if (DateTime.UtcNow - _since > TimeSpan.FromSeconds(.3)) Switch();
    }
    public void Switch()
    {
        if (_on != null) { _on.Leave(); return; }
        if (_hub.Phone is not { } p) { _hub.Say("Connect a phone first"); return; } if (!p.Can.Contains("collab")) { _hub.Say("Update PhoneLink on the phone to share the mouse and keyboard with it"); return; }
        _on = new CollabWindow(_hub, p.Address, p.Name, _hub.Settings.CollabRight); p.Send(new() { ["type"] = "collab_start" }); AppHost.Log($"mouse and keyboard now control {p.Name}");
        _on.Closed += (_, _) => { _on = null; var l = _hub.LinkTo(p.Address); l?.Send(new() { ["type"] = "phone_input", ["e"] = "cursor_hide" }); l?.Send(new() { ["type"] = "collab_stop" }); AppHost.Log("mouse and keyboard are back"); Follow(); _hub.Touch(); };
        _on.Show(); Follow(); _hub.Touch();
    }
    public void Stop() { _on?.Leave(); UnregisterHotKey(_keys.Handle, 1); UnregisterHotKey(_keys.Handle, 2); _keys.Dispose(); }
    [DllImport("user32")] static extern bool RegisterHotKey(nint h, int id, uint mods, uint vk);
    [DllImport("user32")] static extern bool UnregisterHotKey(nint h, int id);
    [DllImport("shell32")] static extern int SHQueryUserNotificationState(out int state);
}
