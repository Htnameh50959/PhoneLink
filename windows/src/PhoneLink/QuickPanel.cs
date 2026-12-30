using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>What a click on the icon next to the clock opens: the panel of the GNOME extension (desktop/gnome-extension), above the taskbar.</summary>
public sealed class QuickPanel : Window
{
    static QuickPanel? _open; static long _closedAt;
    /// <summary>Opens it, or closes the open one. A click on the icon has by then taken the focus away and closed it.</summary>
    public static void Toggle(Hub hub, Action<string> page, Action pickFiles)
    {
        if (_open != null) { _open.Leave(); return; } if (Environment.TickCount64 - _closedAt < 400) return;
        _open = new QuickPanel(hub, page, pickFiles); _open.Show(); _open.Activate();
    }

    readonly Hub _hub; readonly Action<string> _page; readonly DispatcherTimer _second = new() { Interval = TimeSpan.FromSeconds(1) }; bool _leaving;
    readonly TextBlock _name = Word("", 15, true), _detail = Word("", 12, false, "#98989F"), _said = Word("", 12, false, "#98989F"), _caller = Word("", 15, true), _callText = Word("", 12, false, "#98989F");
    readonly Border _badge, _call, _media; readonly Button _openIt, _silence, _answer, _decline, _hangup; readonly TextBox _link = new(); readonly Border _linkBox;
    readonly Dictionary<string, (Button Button, Border Circle, TextBlock Text)> _tiles = []; bool? _hotspotWanted; long _hotspotUntil;

    static SolidColorBrush Paint(string c) { var b = new SolidColorBrush((Color)ColorConverter.ConvertFromString(c)); b.Freeze(); return b; }
    static readonly Brush Module = Paint("#2F2F31"), Quiet = Paint("#4A4A4C"), Hover = Paint("#636366"), Blue = Paint("#0A84FF"), Green = Paint("#30D158"), Red = Paint("#FF453A"), Orange = Paint("#FF9F0A"), Indigo = Paint("#5E5CE6");
    static TextBlock Word(string t, double size, bool bold = false, string ink = "#FFFFFF") => new() { Text = t, FontSize = size, FontWeight = bold ? FontWeights.Bold : FontWeights.Normal, Foreground = Paint(ink), TextTrimming = TextTrimming.CharacterEllipsis };
    static Border Box(UIElement what) => new() { Background = Module, CornerRadius = new CornerRadius(22), Padding = new Thickness(14, 12, 14, 12), Margin = new Thickness(0, 0, 0, 10), Child = what };
    static Border Disc(string icon, double size, double pixel, Brush fill) { var i = new Icon(icon, pixel); TextBlock.SetForeground(i, Brushes.White); return new Border { Width = size, Height = size, CornerRadius = new CornerRadius(size / 2), Background = fill, Child = i, HorizontalAlignment = HorizontalAlignment.Center }; }

    /// <summary>A button that is only what is in it.</summary>
    static Button Bare(UIElement what, string name, Action run, Border? lights = null)
    {
        var face = new FrameworkElementFactory(typeof(Border)); face.SetValue(Border.BackgroundProperty, Brushes.Transparent); face.AppendChild(new FrameworkElementFactory(typeof(ContentPresenter)));
        var b = new Button { Content = what, Template = new ControlTemplate(typeof(Button)) { VisualTree = face }, Cursor = Cursors.Hand, Foreground = Brushes.White, FocusVisualStyle = null, VerticalAlignment = VerticalAlignment.Center };
        System.Windows.Automation.AutomationProperties.SetName(b, name); b.Click += (_, _) => run(); b.IsEnabledChanged += (_, _) => b.Opacity = b.IsEnabled ? 1 : .42;
        if (lights != null) { void Light() => lights.Opacity = b.IsMouseOver || b.IsKeyboardFocused ? .78 : 1; b.MouseEnter += (_, _) => Light(); b.MouseLeave += (_, _) => Light(); b.GotKeyboardFocus += (_, _) => Light(); b.LostKeyboardFocus += (_, _) => Light(); }
        return b;
    }
    static Button Round(string icon, string name, Brush fill, double size, Action run) { var d = Disc(icon, size, 17, fill); return Bare(d, name, run, d).At(8); }

    QuickPanel(Hub hub, Action<string> page, Action pickFiles)
    {
        _hub = hub; _page = page; Title = "PhoneLink panel"; WindowStyle = WindowStyle.None; AllowsTransparency = true; Background = Brushes.Transparent; ShowInTaskbar = false; Topmost = true; ResizeMode = ResizeMode.NoResize; Width = 372; SizeToContent = SizeToContent.Height; FontFamily = Ui.Font;
        _badge = Disc("phone", 44, 20, Blue); var pill = new Border { Background = Quiet, CornerRadius = new CornerRadius(15), Padding = new Thickness(16, 5, 16, 6), Child = Word("Open", 14, true, "#4DA3FF") };
        _openIt = Bare(pill, "Open", () => Go(_hub.Phone != null ? "home" : "devices"), pill); _name.TextWrapping = TextWrapping.NoWrap;
        var all = new StackPanel(); all.Children.Add(Box(Ui.Columns(12, ("auto", _badge), ("*", Ui.Col(1, _name, _detail).Also(c => c.VerticalAlignment = VerticalAlignment.Center)), ("auto", _openIt))));

        _silence = Round("audio-volume-muted", "Silence", Quiet, 44, () => Act("silence")); _decline = Round("call-stop", "Decline", Red, 44, () => Act("decline")); _answer = Round("call-start", "Answer", Green, 44, () => Act("answer")); _hangup = Round("call-stop", "Hang up", Red, 44, () => Act("hangup"));
        all.Children.Add(_call = Box(Ui.Columns(4, ("*", Ui.Col(1, _caller, _callText).Also(c => c.VerticalAlignment = VerticalAlignment.Center)), ("auto", Ui.Row(0, _silence, _decline, _answer, _hangup)))));

        // The same ones, in the same order, as the extension's.
        var grid = new UniformGrid { Columns = 4 };
        void Tile(string id, string label, string icon, Action run)
        {
            var disc = Disc(icon, 48, 18, Quiet); var text = Word(label, 11); text.TextAlignment = TextAlignment.Center; text.Margin = new Thickness(0, 6, 0, 8); text.Opacity = .88;
            var b = Bare(Ui.Col(0, disc, text), label, run, disc); _tiles[id] = (b, disc, text); grid.Children.Add(b);
        }
        void Then(Action run) { Leave(); run(); }
        Tile("ring", "Find phone", "find-location", _hub.Ring); Tile("hotspot", "Turn on hotspot", "network-wireless-hotspot", () => { _hotspotWanted = !_hub.Hotspot; _hotspotUntil = Environment.TickCount64 + 25_000; _hub.SetHotspot(!_hub.Hotspot); Now(); });
        Tile("mirror", "Mirror", "phone", () => Then(_hub.ShowPhoneScreen)); Tile("files", "Send files", "document-send", () => Then(pickFiles));
        Tile("calls", "Calls", "call-start", () => Go("calls")); Tile("mouse", "Share mouse", "input-mouse", () => Then(_hub.Collab.Switch)); Tile("camera", "Camera & Mic", "camera-photo", () => Go("camera")); Tile("browse", "Phone files", "folder", () => Go("files"));
        Tile("link", "Open link", "insert-link", () => { _linkBox!.Show(true); _link.Focus(); }); Tile("clipboard", "Clipboard", "edit-paste", () => _hub.SendClipboard()); Tile("continue", "Continue", "mail-send", _hub.ContinueCopied);
        Tile("mute", "Mute alerts", "notifications-disabled", () => { var r = _hub.Settings.Rules; r.MuteUntil = DateTime.Now < r.MuteUntil ? default : DateTime.Now.AddHours(1); _hub.Settings.Save(); _hub.Touch(); }); Tile("received", "Received", "folder-download", () => Then(() => { Directory.CreateDirectory(_hub.Settings.Folder); AppHost.Open(_hub.Settings.Folder); }));
        var tiles = Box(grid); tiles.Padding = new Thickness(6, 14, 6, 4); all.Children.Add(tiles);

        _link.Background = Brushes.Transparent; _link.BorderThickness = new Thickness(0); _link.Foreground = _link.CaretBrush = Brushes.White; _link.FontSize = 14; Ui.SetHint(_link, "Web address to open on the phone"); System.Windows.Automation.AutomationProperties.SetName(_link, "Web address to open on the phone");
        _link.KeyDown += (_, e) => { if (e.Key == Key.Enter && _hub.OpenOnPhone(_link.Text.Trim())) Leave(); }; all.Children.Add(_linkBox = Box(_link).Show(false));

        var play = Ui.Row(0, Round("media-skip-backward", "Previous", Brushes.Transparent, 38, () => _hub.PhoneMedia("previous")), Round("media-playback-start", "Play or pause", Brushes.Transparent, 38, () => _hub.PhoneMedia("play_pause")), Round("media-skip-forward", "Next", Brushes.Transparent, 38, () => _hub.PhoneMedia("next")));
        all.Children.Add(_media = Box(Ui.Columns(0, ("*", Word("Phone media", 14, true).Also(t => t.VerticalAlignment = VerticalAlignment.Center)), ("auto", play)))); _media.Padding = new Thickness(16, 7, 10, 7);
        var gear = new Icon("emblem-system", 16); TextBlock.SetForeground(gear, Brushes.White); all.Children.Add(Bare(Ui.Row(10, gear, Word("PhoneLink settings", 13.5)).At(12, 4, 12, 4), "PhoneLink settings", () => Go("settings")).Left());
        _said.Margin = new Thickness(12, 6, 12, 0); _said.TextWrapping = TextWrapping.Wrap; all.Children.Add(_said.Show(false));
        Content = new Border { Background = Paint("#1C1C1E"), BorderBrush = Paint("#3A3A3C"), BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(26), Padding = new Thickness(12, 13, 12, 10), Child = all };

        Closing += (_, _) => _leaving = true; PreviewKeyDown += (_, e) => { if (e.Key == Key.Escape) Leave(); }; Deactivated += (_, _) => Leave(); SizeChanged += (_, _) => Place(); Closed += (_, _) => { _second.Stop(); _hub.Changed -= Now; _hub.CallsChanged -= Now; _hub.Said -= Heard; _open = null; _closedAt = Environment.TickCount64; };
        _hub.Changed += Now; _hub.CallsChanged += Now; _hub.Said += Heard; _second.Tick += (_, _) => Now(); _second.Start(); Now(); Place();
    }

    void Place() { var a = SystemParameters.WorkArea; Left = a.Right - Width - 10; Top = Math.Max(a.Top, a.Bottom - ActualHeight - 10); }
    void Leave() { if (_leaving) return; _leaving = true; Close(); }
    void Go(string page) { Leave(); _page(page); }
    void Act(string what) { if (_hub.Call is { } c) _hub.CallAct(c, what); }
    void Heard(string text) { if (text.Length == 0) return; _said.Text = text; _said.Show(true); }

    void Now()
    {
        if (_leaving) return; var p = _hub.Phone; bool on = p != null; _badge.Background = on ? Blue : Quiet; _name.Text = p?.Name ?? "No phone connected";
        var parts = new List<string>(); if (p != null) { parts.Add(p.Lan ? "Wi-Fi" : p.Internet ? "Internet" : "Bluetooth"); if (_hub.Battery is { } n) parts.Add($"{n}%{(_hub.Charging ? " · charging" : "")}"); if (_hub.Quality is { Score: not null } q) parts.Add($"{q.Label.ToLowerInvariant()} link"); }
        _detail.Text = on ? string.Join(" · ", parts) : "Open PhoneLink on your phone, or pair one"; ((TextBlock)((Border)_openIt.Content).Child).Text = on ? "Open" : "Connect";
        var c = _hub.Call; _call.Show(c != null);
        if (c != null) { _caller.Text = c.Ringing ? $"{c.Name} is calling" : $"On a call with {c.Name}"; _callText.Text = c.Detail; _silence.Show(c.Ringing && c.CanSilence && !c.Silenced); _decline.Show(c.Ringing && c.CanDecline); _answer.Show(c.Ringing && c.CanAnswer); _hangup.Show(!c.Ringing); }
        if (_hotspotWanted == _hub.Hotspot || Environment.TickCount64 > _hotspotUntil) _hotspotWanted = null;
        foreach (var (id, t) in _tiles) t.Button.IsEnabled = (on || id is "received" or "mute" or "calls") && !(id == "hotspot" && _hotspotWanted != null);
        Lit("ring", _hub.Ringing, Orange, "Stop ringing", "Find phone"); Lit("mute", DateTime.Now < _hub.Settings.Rules.MuteUntil, Indigo, "Muted", "Mute alerts"); Lit("hotspot", _hub.Hotspot, Green, "Turn off hotspot", "Turn on hotspot");
        if (_hotspotWanted != null) _tiles["hotspot"].Text.Text = "Switching…"; _media.Show(on);
    }
    void Lit(string id, bool on, Brush colour, string yes, string no) { var t = _tiles[id]; t.Circle.Background = on ? colour : Quiet; t.Text.Text = on ? yes : no; System.Windows.Automation.AutomationProperties.SetName(t.Button, t.Text.Text); }
}
