using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Threading;
using Microsoft.Win32;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>A border whose corners are never rounder than half its height, so a big Max makes a capsule.</summary>
public class Round : Border
{
    public static readonly DependencyProperty MaxProperty = DependencyProperty.Register(nameof(Max), typeof(double), typeof(Round), new FrameworkPropertyMetadata(0.0, FrameworkPropertyMetadataOptions.AffectsArrange));
    public double Max { get => (double)GetValue(MaxProperty); set => SetValue(MaxProperty, value); }
    protected override Size ArrangeOverride(Size s)
    {
        double r = Math.Min(Max, Math.Min(s.Width, s.Height) / 2); if (CornerRadius.TopLeft != r) CornerRadius = new CornerRadius(r);
        return base.ArrangeOverride(s);
    }
}

/// <summary>One of the Linux app's icons, in the colour of the text around it.</summary>
public sealed class Icon : FrameworkElement
{
    static readonly Dictionary<string, List<(Geometry Shape, double Opacity)>> All = Load();
    public static readonly DependencyProperty KindProperty = DependencyProperty.Register(nameof(Kind), typeof(string), typeof(Icon), new FrameworkPropertyMetadata("", FrameworkPropertyMetadataOptions.AffectsRender));
    public static readonly DependencyProperty SizeProperty = DependencyProperty.Register(nameof(Size), typeof(double), typeof(Icon), new FrameworkPropertyMetadata(16.0, FrameworkPropertyMetadataOptions.AffectsMeasure | FrameworkPropertyMetadataOptions.AffectsRender));
    public static readonly DependencyProperty ForegroundProperty = TextElement.ForegroundProperty.AddOwner(typeof(Icon), new FrameworkPropertyMetadata(Brushes.Black, FrameworkPropertyMetadataOptions.Inherits | FrameworkPropertyMetadataOptions.AffectsRender));
    public string Kind { get => (string)GetValue(KindProperty); set => SetValue(KindProperty, value); }
    public double Size { get => (double)GetValue(SizeProperty); set => SetValue(SizeProperty, value); }
    public Brush Foreground { get => (Brush)GetValue(ForegroundProperty); set => SetValue(ForegroundProperty, value); }
    public Icon() { HorizontalAlignment = HorizontalAlignment.Center; VerticalAlignment = VerticalAlignment.Center; IsHitTestVisible = false; }
    public Icon(string kind, double size) : this() { Kind = kind; Size = size; }

    static Dictionary<string, List<(Geometry, double)>> Load()
    {
        var all = new Dictionary<string, List<(Geometry, double)>>();
        using var r = new StreamReader(typeof(Icon).Assembly.GetManifestResourceStream("icons.txt")!);
        while (r.ReadLine() is { } l)
        {
            if (l.Split('\t') is not [var name, var opacity, var path]) continue;
            // F1: SVG fills overlapping shapes, WPF would cut them out
            try { var g = Geometry.Parse("F1 " + path); g.Freeze(); if (!all.TryGetValue(name, out var parts)) all[name] = parts = []; parts.Add((g, double.Parse(opacity, System.Globalization.CultureInfo.InvariantCulture))); }
            catch (FormatException e) { AppHost.Log($"icon {name}: {e.Message}"); }
        }
        return all;
    }
    protected override Size MeasureOverride(Size _) => new(Size, Size);
    protected override void OnRender(DrawingContext d)
    {
        if (Size <= 0) return;
        if (!All.TryGetValue(Kind ?? "", out var parts)) { if (!string.IsNullOrEmpty(Kind)) AppHost.Log($"no icon called {Kind}"); return; }
        d.PushTransform(new ScaleTransform(Size / 16, Size / 16));
        foreach (var (shape, opacity) in parts) { if (opacity < 1) d.PushOpacity(opacity); d.DrawGeometry(Foreground, null, shape); if (opacity < 1) d.Pop(); }
        d.Pop();
    }
}

/// <summary>Builds its content from the item it's given. For long lists: only what's in view gets built.</summary>
public sealed class Built : ContentControl
{
    public static readonly DependencyProperty MakeProperty = DependencyProperty.Register(nameof(Make), typeof(Func<object, UIElement>), typeof(Built));
    public Func<object, UIElement>? Make { get => (Func<object, UIElement>?)GetValue(MakeProperty); set => SetValue(MakeProperty, value); }
    public Built() { Focusable = false; DataContextChanged += (_, _) => Now(); Loaded += (_, _) => { if (Content == null) Now(); }; }
    void Now() => Content = DataContext is { } x && Make is { } m ? m(x) : null;
}

/// <summary>The Linux app's design system (desktop/theme.py) for Windows: the same colours, sizes and building blocks.</summary>
public static class Ui
{
    // ------------------------------------------------------------ colours --
    static readonly Dictionary<string, (string Light, string Dark)> Palette = new()
    {
        ["bg"] = ("#F2F2F7", "#000000"), ["surface"] = ("#FFFFFF", "#1C1C1E"), ["surface_alt"] = ("#F2F2F7", "#2C2C2E"), ["surface_sunken"] = ("#E9E9EE", "#2C2C2E"), ["surface_glass"] = ("#D1FFFFFF", "#D11C1C1E"),
        ["text"] = ("#000000", "#FFFFFF"), ["text_dim"] = ("#8A8A8E", "#98989F"), ["border"] = ("#C6C6C8", "#38383A"),
        ["accent"] = ("#007AFF", "#0A84FF"), ["accent_hover"] = ("#0066D6", "#409CFF"), ["accent_ink"] = ("#007AFF", "#0A84FF"), ["accent_soft"] = ("#1F007AFF", "#330A84FF"), ["accent_soft_hover"] = ("#33007AFF", "#4D0A84FF"), ["accent_text"] = ("#FFFFFF", "#FFFFFF"),
        ["success"] = ("#34C759", "#30D158"), ["success_soft"] = ("#2634C759", "#2E30D158"), ["warning"] = ("#FF9500", "#FF9F0A"), ["warning_soft"] = ("#24FF9500", "#2EFF9F0A"), ["error"] = ("#FF3B30", "#FF453A"), ["error_soft"] = ("#1FFF3B30", "#2EFF453A"),
        ["phone_shell"] = ("#1C1C1E", "#3A3A3C"), ["key"] = ("#E5E5EA", "#333333"), ["key_hover"] = ("#D8D8DE", "#3D3D3D"), ["key_press"] = ("#C7C7CC", "#4A4A4A"),
        ["tile_hover"] = ("#F5F5F5", "#252527"), ["tile_press"] = ("#E8E8E8", "#303032"), ["segment"] = ("#FFFFFF", "#48484A"), ["switch_off"] = ("#D1D1D6", "#48484A"), ["popover"] = ("#FFFFFF", "#2C2C2E"), ["focus"] = ("#99007AFF", "#990A84FF"),
    };
    static readonly Dictionary<string, string> Hues = new() { ["blue"] = "#007AFF", ["indigo"] = "#5856D6", ["purple"] = "#AF52DE", ["pink"] = "#FF2D55", ["red"] = "#FF3B30", ["orange"] = "#FF9500", ["amber"] = "#FFCC00", ["green"] = "#34C759", ["teal"] = "#30B0C7", ["cyan"] = "#32ADE6" };
    public static readonly FontFamily Font = new("Segoe UI Variable Text, Segoe UI Variable, Segoe UI"), Mono = new("Cascadia Mono, Consolas, Courier New");

    public static bool Dark { get; private set; }
    static string _scheme = "light";
    public static event Action? SchemeChanged;

    /// <param name="scheme">light, dark, or system for what Windows uses.</param>
    public static void Use(string scheme)
    {
        _scheme = scheme;
        Dark = scheme == "dark" || scheme == "system" && Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1) is 0;
        foreach (var (k, (light, dark)) in Palette) Application.Current.Resources[k] = Brush(Dark ? dark : light);
        SchemeChanged?.Invoke();
    }
    /// <summary>Once, before the first window.</summary>
    public static void Install(string scheme)
    {
        Application.Current.Resources.MergedDictionaries.Add(new ResourceDictionary { Source = new Uri("pack://application:,,,/Theme.xaml") }); Use(scheme);
        SystemEvents.UserPreferenceChanged += (_, e) => { if (_scheme == "system" && e.Category == UserPreferenceCategory.General) Application.Current?.Dispatcher.BeginInvoke(() => Use("system")); };
    }
    static SolidColorBrush Brush(string c) { var b = new SolidColorBrush((Color)ColorConverter.ConvertFromString(c)); b.Freeze(); return b; }
    static readonly Dictionary<string, Brush> HueBrushes = Hues.ToDictionary(h => h.Key, h => (Brush)Brush(h.Value));

    /// <summary>Windows' own title bar in the same scheme as the window under it.</summary>
    public static void DarkTitle(Window w)
    {
        void Now() { int on = Dark ? 1 : 0; if (new System.Windows.Interop.WindowInteropHelper(w).Handle is not 0 and var h) DwmSetWindowAttribute(h, 20, ref on, 4); }
        w.SourceInitialized += (_, _) => Now(); SchemeChanged += Now; w.Closed += (_, _) => SchemeChanged -= Now;
    }
    [System.Runtime.InteropServices.DllImport("dwmapi")] static extern int DwmSetWindowAttribute(nint h, int what, ref int value, int size);

    // ------------------------------------------------------------ properties used by Theme.xaml --
    public static readonly DependencyProperty RadiusProperty = DependencyProperty.RegisterAttached("Radius", typeof(double), typeof(Ui), new FrameworkPropertyMetadata(999.0));
    public static double GetRadius(DependencyObject o) => (double)o.GetValue(RadiusProperty); public static void SetRadius(DependencyObject o, double v) => o.SetValue(RadiusProperty, v);
    public static readonly DependencyProperty HintProperty = DependencyProperty.RegisterAttached("Hint", typeof(string), typeof(Ui), new FrameworkPropertyMetadata(""));
    public static string GetHint(DependencyObject o) => (string)o.GetValue(HintProperty); public static void SetHint(DependencyObject o, string v) => o.SetValue(HintProperty, v);

    // ------------------------------------------------------------ small helpers --
    public static T Fill<T>(this T e, string key) where T : FrameworkElement { e.SetResourceReference(e is Border ? Border.BackgroundProperty : e is System.Windows.Controls.Panel ? System.Windows.Controls.Panel.BackgroundProperty : Control.BackgroundProperty, key); return e; }
    public static T Ink<T>(this T e, string key) where T : FrameworkElement { e.SetResourceReference(TextElement.ForegroundProperty, key); return e; }
    public static T At<T>(this T e, double left = 0, double top = 0, double right = 0, double bottom = 0) where T : FrameworkElement { e.Margin = new Thickness(left, top, right, bottom); return e; }
    public static T Tip<T>(this T e, string text) where T : FrameworkElement { e.ToolTip = text; System.Windows.Automation.AutomationProperties.SetName(e, text); return e; }
    public static T Also<T>(this T e, Action<T> f) { f(e); return e; }
    public static T Left<T>(this T e) where T : FrameworkElement { e.HorizontalAlignment = HorizontalAlignment.Left; return e; }
    public static T Centre<T>(this T e) where T : FrameworkElement { e.HorizontalAlignment = HorizontalAlignment.Center; return e; }
    public static T Show<T>(this T e, bool on) where T : UIElement { e.Visibility = on ? Visibility.Visible : Visibility.Collapsed; return e; }
    /// <summary>One under the other, with the same gap between them. Hidden ones take no gap.</summary>
    public static StackPanel Col(double gap, params UIElement?[] all) => Stack(Orientation.Vertical, gap, all);
    public static StackPanel Row(double gap, params UIElement?[] all) => Stack(Orientation.Horizontal, gap, all);
    static StackPanel Stack(Orientation o, double gap, UIElement?[] all) { var p = new StackPanel { Orientation = o }; foreach (var e in all) if (e != null) p.Add(e, gap); return p; }
    public static StackPanel Add(this StackPanel p, UIElement e, double gap = 0)
    {
        if (p.Children.Count > 0 && gap > 0 && e is FrameworkElement f) { var m = f.Margin; f.Margin = p.Orientation == Orientation.Vertical ? new(m.Left, m.Top + gap, m.Right, m.Bottom) : new(m.Left + gap, m.Top, m.Right, m.Bottom); }
        p.Children.Add(e); return p;
    }
    /// <summary>Side by side; widths like "*", "auto" or "300".</summary>
    public static Grid Columns(double gap, params (string Width, UIElement What)[] all)
    {
        var g = new Grid();
        foreach (var (w, e) in all)
        {
            if (g.ColumnDefinitions.Count > 0 && gap > 0) g.ColumnDefinitions.Add(new() { Width = new GridLength(gap) });
            Grid.SetColumn(e, g.ColumnDefinitions.Count); g.ColumnDefinitions.Add(new() { Width = w == "auto" ? GridLength.Auto : w.EndsWith('*') ? new GridLength(w == "*" ? 1 : double.Parse(w[..^1]), GridUnitType.Star) : new GridLength(double.Parse(w)) }); g.Children.Add(e);
        }
        return g;
    }
    /// <summary>The last one takes the height that's left.</summary>
    public static DockPanel Top(double gap, params FrameworkElement[] all)
    {
        var p = new DockPanel();
        for (int i = 0; i < all.Length; i++) { if (i > 0) { var m = all[i].Margin; all[i].Margin = new(m.Left, m.Top + gap, m.Right, m.Bottom); } DockPanel.SetDock(all[i], Dock.Top); p.Children.Add(all[i]); }
        return p;
    }
    public static ScrollViewer Scroll(UIElement e) => new() { Content = e, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, Focusable = false };

    // ------------------------------------------------------------ text --
    static TextBlock T(string t, double size, FontWeight w, string? ink) { var b = new TextBlock { Text = t, FontSize = size, FontWeight = w, VerticalAlignment = VerticalAlignment.Center, TextTrimming = TextTrimming.CharacterEllipsis }; if (ink != null) b.Ink(ink); return b; }
    public static TextBlock Text(string t, double size = 14, bool bold = false) => T(t, size, bold ? FontWeights.Bold : FontWeights.Normal, null);
    public static TextBlock Dim(string t, bool wrap = false, double size = 13.5) { var b = T(t, size, FontWeights.Normal, "text_dim"); if (wrap) b.TextWrapping = TextWrapping.Wrap; return b; }
    public static TextBlock Title(string t) => T(t, 32, FontWeights.Bold, "text");
    public static TextBlock Section(string t) => T(t, 19, FontWeights.Bold, "text");
    public static TextBlock Overline(string t) => T(t, 11, FontWeights.Bold, "text_dim");
    public static TextBlock Wrap(this TextBlock t, bool centre = false) { t.TextWrapping = TextWrapping.Wrap; if (centre) t.TextAlignment = TextAlignment.Center; return t; }

    // ------------------------------------------------------------ buttons --
    /// <param name="style">primary, soft, flat, danger, or empty for the grey one.</param>
    public static Button Button(string? text, string? icon, string style, Action run, string tip = "")
    {
        var b = new Button { Content = text == null ? new Icon(icon!, 16) : icon == null ? T(text, 14, FontWeights.SemiBold, null) : Face(text, icon) };
        if (text != null) System.Windows.Automation.AutomationProperties.SetName(b, text);
        var key = text == null ? style switch { "primary" => "iconPrimary", "flat" => "icon", _ => style } : style;
        if (key.Length > 0) b.SetResourceReference(FrameworkElement.StyleProperty, key); if (tip.Length > 0) b.Tip(tip);
        b.Click += (_, _) => run(); return b;
    }
    static StackPanel Face(string text, string icon) => Row(8, new Icon(icon, 16), new TextBlock { Text = text, VerticalAlignment = VerticalAlignment.Center });
    public static void Set(this Button b, string text, string icon) { b.Content = Face(text, icon); System.Windows.Automation.AutomationProperties.SetName(b, text); }
    public static Button Plain(UIElement content, string style, Action run, string tip = "") { var b = new Button { Content = content }; b.SetResourceReference(FrameworkElement.StyleProperty, style); if (tip.Length > 0) b.Tip(tip); b.Click += (_, _) => run(); return b; }
    /// <summary>A round button with its name under it, as on the phone's call screen.</summary>
    public static (StackPanel Box, Button Button) RoundAction(string icon, string text, string style, Action run) { var b = Plain(new Icon(icon, 28), style, run, text).Centre(); return (Col(6, b, T(text, 12, FontWeights.Normal, null).Centre()), b); }
    public static CheckBox Switch(bool on, Action<bool> set, string name = "") { var c = new CheckBox { IsChecked = on }; c.SetResourceReference(FrameworkElement.StyleProperty, "switch"); if (name.Length > 0) System.Windows.Automation.AutomationProperties.SetName(c, name); c.Click += (_, _) => set(c.IsChecked == true); return c; }
    public static ComboBox Choice(IEnumerable<string> all, int at, Action<int> set, double width = double.NaN) { var c = new ComboBox { ItemsSource = all.ToList(), SelectedIndex = at, Width = width }; c.SelectionChanged += (_, _) => { if (c.SelectedIndex >= 0) set(c.SelectedIndex); }; return c; }
    public static TextBox Field(string hint, string value = "", Action? enter = null) { var t = new TextBox { Text = value }; SetHint(t, hint); System.Windows.Automation.AutomationProperties.SetName(t, hint); if (enter != null) t.KeyDown += (_, e) => { if (e.Key == Key.Enter) { enter(); e.Handled = true; } }; return t; }
    /// <summary>Choices in one capsule, one of them on.</summary>
    public static Round Segments(IReadOnlyList<(string Text, string? Icon)> all, int at, Action<int> set)
    {
        var g = new UniformGrid { Rows = 1 }; var group = Guid.NewGuid().ToString();
        for (int i = 0; i < all.Count; i++) { int me = i; var (t, icon) = all[i]; var b = new RadioButton { Content = icon == null ? new TextBlock { Text = t } : Face(t, icon), GroupName = group, IsChecked = i == at }; b.SetResourceReference(FrameworkElement.StyleProperty, "segmentButton"); b.Checked += (_, _) => set(me); g.Children.Add(b); }
        return new Round { Max = 999, Padding = new Thickness(3), Child = g }.Fill("surface_sunken").Left();
    }

    // ------------------------------------------------------------ icons --
    static double Corner(double size) => new[] { 7.0, 8, 10, 12, 14, 16, 20, 24 }.MinBy(r => Math.Abs(r - size * .225));
    /// <summary>A white icon on a rounded square in one of the feature colours.</summary>
    public static Round HueIcon(string icon, string hue = "blue", double size = 46, double pixel = 22) { var r = new Round { Max = Corner(size), Width = size, Height = size, Background = HueBrushes.GetValueOrDefault(hue, HueBrushes["blue"]), Child = new Icon(icon, pixel), HorizontalAlignment = HorizontalAlignment.Left, VerticalAlignment = VerticalAlignment.Center }; TextElement.SetForeground(r, Brushes.White); return r; }
    static readonly (string Key, string Hue)[] IconHues =
    [
        ("record", "red"), ("camera", "red"), ("error", "red"), ("pause", "orange"), ("folder", "orange"), ("warning", "orange"), ("calendar", "orange"), ("monitor", "green"), ("stat", "green"), ("performance", "green"), ("photo", "green"), ("image", "green"),
        ("ok", "green"), ("security", "green"), ("lock", "green"), ("battery", "green"), ("fullscreen", "cyan"), ("display", "cyan"), ("network", "cyan"), ("wireless", "cyan"), ("mouse", "teal"), ("input", "teal"), ("paste", "teal"), ("clipboard", "teal"),
        ("audio", "purple"), ("music", "purple"), ("send", "purple"), ("mail", "purple"), ("notification", "pink"), ("bell", "pink"), ("text", "amber"), ("bluetooth", "blue"), ("phone", "blue"), ("computer", "indigo"), ("system", "indigo"),
    ];
    static readonly string[] Others = ["blue", "indigo", "purple", "teal", "cyan", "orange", "pink", "green"];
    static string HueOf(string icon, string tone) => tone switch { "good" => "green", "warn" => "orange", "error" => "red", _ => IconHues.FirstOrDefault(h => icon.Contains(h.Key)).Hue ?? Others[(icon + "-symbolic").Sum(c => c) % Others.Length] };
    /// <summary>A list icon: what it shows decides its colour.</summary>
    public static Round IconTile(string icon, string tone = "accent", double pixel = 18, double size = 34) => HueIcon(icon, HueOf(icon, tone), size, pixel);

    // ------------------------------------------------------------ building blocks --
    public static Round Card(UIElement child, double pad = 22) => new Round { Max = 18, Padding = new Thickness(pad), Child = child }.Fill("surface");
    /// <summary>A white panel with a title; the last of the children fills what's left when the panel is stretched.</summary>
    public static Round Panel(string title, UIElement? suffix, params FrameworkElement[] children)
    {
        var head = new DockPanel { Margin = new Thickness(22, 16, 16, 8), MinHeight = 34 }; if (suffix != null) { DockPanel.SetDock(suffix, Dock.Right); head.Children.Add(suffix); } head.Children.Add(Section(title));
        return new Round { Max = 18, Child = Top(0, [head, .. children]) }.Fill("surface");
    }
    public static Button FeatureTile(string title, string text, string icon, string hue, Action run) => Plain(Col(4, HueIcon(icon, hue, 50, 24), T(title, 15, FontWeights.Bold, "text").At(top: 12), Dim(text, size: 12)), "tile", run, title);
    /// <summary>Equal tiles, as many beside each other as fit.</summary>
    public static Tiles Tiles(double min, int most, IEnumerable<UIElement> all) { var g = new Tiles { Min = min, Most = most }; foreach (var e in all) g.Children.Add(e); return g; }

    public static Round Pill(string text, string tone = "good") { var r = new Round { Max = 999, Padding = new Thickness(11, 4, 11, 4), VerticalAlignment = VerticalAlignment.Center, Child = new TextBlock { FontSize = 11.5, FontWeight = FontWeights.Bold } }; r.SetPill(text, tone); return r; }
    public static void SetPill(this Round r, string text, string tone)
    {
        ((TextBlock)r.Child).Text = text;
        var (back, ink) = tone switch { "good" => ("success_soft", "success"), "warn" => ("warning_soft", "warning"), "error" => ("error_soft", "error"), "accent" => ("accent_soft", "accent_ink"), _ => ("surface_sunken", "text_dim") }; r.Fill(back).Ink(ink);
    }
    public static Round Dot(string tone = "good") { var r = new Round { Max = 999, Width = 8, Height = 8, VerticalAlignment = VerticalAlignment.Center }; r.SetDot(tone); return r; }
    public static void SetDot(this Round r, string tone) => r.Fill(tone switch { "good" => "success", "warn" => "warning", _ => "text_dim" });
    public static (Round Box, TextBlock Value) StatCell(string label, string value) { var v = T(value, 16, FontWeights.Bold, "text"); return (new Round { Max = 18, Padding = new Thickness(13, 11, 13, 11), Child = Col(2, Overline(label), v) }.Fill("surface_alt"), v); }
    public static (StackPanel Box, TextBlock Value) Stat(string label, string value) { var v = T(value, 16, FontWeights.Bold, "text"); return (Col(2, Overline(label.ToUpperInvariant()), v), v); }

    public sealed class Bar : Grid
    {
        readonly ColumnDefinition _a = new(), _b = new();
        public Bar() { Height = 6; ColumnDefinitions.Add(_a); ColumnDefinitions.Add(_b); var back = new Round { Max = 999 }.Fill("surface_sunken"); SetColumnSpan(back, 2); Children.Add(back); Children.Add(new Round { Max = 999 }.Fill("accent")); Value = 0; }
        public double Value { set { double v = Math.Clamp(value, 0, 1); _a.Width = new(v, GridUnitType.Star); _b.Width = new(1 - v, GridUnitType.Star); } }
    }

    public static FrameworkElement PageHeader(string title, string text, string icon, string hue, UIElement? suffix = null)
    {
        var d = new DockPanel { Margin = new Thickness(0, 0, 0, 4) }; var i = HueIcon(icon, hue, 54, 26).At(right: 16); DockPanel.SetDock(i, Dock.Left); d.Children.Add(i);
        if (suffix is FrameworkElement s) { s.VerticalAlignment = VerticalAlignment.Center; s.Margin = new Thickness(16, 0, 0, 0); DockPanel.SetDock(s, Dock.Right); d.Children.Add(s); }
        var words = Col(0, Title(title), Dim(text, true, 14)); words.VerticalAlignment = VerticalAlignment.Center; d.Children.Add(words); return d;
    }
    public static Round Alert(string text, string tone = "warn")
    {
        var d = new DockPanel(); var i = new Icon(tone switch { "error" => "dialog-error", "info" => "dialog-information", _ => "dialog-warning" }, 17) { VerticalAlignment = VerticalAlignment.Top, Margin = new Thickness(0, 1, 10, 0) }; DockPanel.SetDock(i, Dock.Left); d.Children.Add(i); d.Children.Add(new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap });
        return new Round { Max = 18, Padding = new Thickness(16, 13, 16, 13), Child = d }.Fill(tone switch { "error" => "error_soft", "info" => "accent_soft", _ => "warning_soft" }).Ink(tone switch { "error" => "error", "info" => "accent_ink", _ => "warning" });
    }
    public static StackPanel Empty(string icon, string title, string text, UIElement? action = null)
    {
        var hint = Dim(text, true); hint.TextAlignment = TextAlignment.Center; hint.MaxWidth = 380; if (action is FrameworkElement a) a.At(top: 6).Centre();
        var p = Col(8, new Icon(icon, 52).Ink("text_dim").At(top: 16, bottom: 16), T(title, 20, FontWeights.Bold, "text").Wrap(true), hint, action); p.Margin = new Thickness(20, 34, 20, 34); p.VerticalAlignment = VerticalAlignment.Center; return p.Centre();
    }
    public static Border Line() => new Border { Height = 1, SnapsToDevicePixels = true }.Fill("border");

    /// <summary>Icon, name, one dim line, and something on the right.</summary>
    public static Round ListRow(string title, string text, string? icon, string tone = "accent", UIElement? suffix = null, bool wrap = false) => ListRow(title, text, icon == null ? null : IconTile(icon, tone), suffix, wrap);
    public static Round ListRow(string title, string text, FrameworkElement? icon, UIElement? suffix, bool wrap = false)
    {
        var d = new DockPanel(); if (icon != null) { icon.Margin = new Thickness(0, 0, 12, 0); DockPanel.SetDock(icon, Dock.Left); d.Children.Add(icon); }
        if (suffix is FrameworkElement s) { s.VerticalAlignment = VerticalAlignment.Center; if (s.Margin.Left == 0) s.Margin = new Thickness(12, 0, 0, 0); DockPanel.SetDock(s, Dock.Right); d.Children.Add(s); }
        var words = Col(1, Text(title)); if (text.Length > 0) words.Add(Dim(text, wrap), 1); words.VerticalAlignment = VerticalAlignment.Center; d.Children.Add(words);
        var r = new Round { Max = 16, Padding = new Thickness(14, 10, 14, 10), Child = d, Background = Brushes.Transparent }; r.MouseEnter += (_, _) => r.Fill("surface_alt"); r.MouseLeave += (_, _) => r.Background = Brushes.Transparent; return r;
    }

    // ------------------------------------------------------------ settings lists --
    /// <summary>A settings group: a small grey heading over a card of rows with hairlines between them.</summary>
    /// <param name="inside">Already on a panel: grey on white instead of white on grey.</param>
    public static StackPanel Group(string title, string text, bool inside, params UIElement[] rows)
    {
        var list = new StackPanel(); foreach (var r in rows) { if (list.Children.Count > 0) list.Children.Add(Line().At(left: 14)); list.Children.Add(r); }
        var p = new StackPanel(); if (title.Length > 0) p.Children.Add(T(title.ToUpperInvariant(), 13, FontWeights.Medium, "text_dim").At(left: 14, bottom: 2)); if (text.Length > 0) p.Children.Add(Dim(text, true).At(left: 14, bottom: 6));
        p.Children.Add(new Round { Max = inside ? 18 : 14, Child = list }.Fill(inside ? "surface_alt" : "surface")); return p;
    }
    public static Border SettingRow(string title, string text, UIElement? suffix = null, FrameworkElement? prefix = null, Action? click = null)
    {
        var d = new DockPanel(); if (prefix != null) { prefix.Margin = new Thickness(0, 0, 12, 0); DockPanel.SetDock(prefix, Dock.Left); d.Children.Add(prefix); }
        if (suffix is FrameworkElement s) { s.VerticalAlignment = VerticalAlignment.Center; s.Margin = new Thickness(14, 0, 0, 0); DockPanel.SetDock(s, Dock.Right); d.Children.Add(s); }
        var words = Col(1, T(title, 14, FontWeights.SemiBold, "text").Wrap()); if (text.Length > 0) words.Add(Dim(text, true, 13), 1); words.VerticalAlignment = VerticalAlignment.Center; d.Children.Add(words);
        var r = new Border { Padding = new Thickness(14, 9, 14, 9), MinHeight = 58, Child = d, Background = Brushes.Transparent }; if (click != null) { r.Cursor = Cursors.Hand; r.MouseLeftButtonUp += (_, _) => click(); } return r;
    }
    public static Border SwitchRow(string title, string text, bool on, Action<bool> set, FrameworkElement? prefix = null) => SettingRow(title, text, Switch(on, set, title), prefix);
    /// <summary>A named field; saved when it's left.</summary>
    public static Border EntryRow(string title, string value, Action<string> set, string hint = "")
    {
        var t = Field(hint, value); System.Windows.Automation.AutomationProperties.SetName(t, title); t.LostKeyboardFocus += (_, _) => { if (t.Text != value) set(value = t.Text); }; t.KeyDown += (_, e) => { if (e.Key == Key.Enter) set(value = t.Text); };
        return new Border { Padding = new Thickness(14, 9, 14, 11), Child = Col(5, Dim(title, size: 12.5), t) };
    }

    /// <summary>A list of any length.</summary>
    public static ItemsControl List<X>(Func<X, UIElement> make) where X : class
    {
        var f = new FrameworkElementFactory(typeof(Built)); f.SetValue(Built.MakeProperty, (Func<object, UIElement>)(o => make((X)o))); f.SetBinding(FrameworkElement.DataContextProperty, new System.Windows.Data.Binding());
        var l = new ItemsControl { ItemTemplate = new DataTemplate { VisualTree = f } }; l.SetResourceReference(FrameworkElement.StyleProperty, "list"); return l;
    }

    // ------------------------------------------------------------ the drawn phone --
    public sealed class PhoneArt : Grid
    {
        readonly Border _wall; readonly TextBlock _caption; readonly DispatcherTimer _tick = new() { Interval = TimeSpan.FromSeconds(20) };
        static readonly Brush On = Wall("#64D2FF", "#0A84FF", "#5E5CE6"), Off = Wall("#6B7280", "#5A6170", "#4B5262");
        static Brush Wall(string a, string b, string c) { Color C(string x) => (Color)ColorConverter.ConvertFromString(x); var g = new LinearGradientBrush { StartPoint = new(.35, 0), EndPoint = new(.65, 1), GradientStops = { new(C(a), 0), new(C(b), .58), new(C(c), 1) } }; g.Freeze(); return g; }
        public PhoneArt(double w, double h, string caption)
        {
            Width = w; Height = h; HorizontalAlignment = HorizontalAlignment.Center; VerticalAlignment = VerticalAlignment.Center;
            Children.Add(new Border { CornerRadius = new(36), Margin = new(2), Effect = new DropShadowEffect { BlurRadius = 36, ShadowDepth = 14, Direction = 270, Opacity = .18 } }.Fill("phone_shell"));
            var d = new DockPanel(); void Put(UIElement e, Dock at) { DockPanel.SetDock(e, at); d.Children.Add(e); }
            Put(new Border { Width = 9, Height = 9, CornerRadius = new(4.5), Background = Brush("#0B0C10"), Margin = new(0, Math.Max(7, h / 32), 0, 0) }, Dock.Top);
            if (h >= 170)
            {
                bool small = w < 150; var clock = T("", small ? 24 : 40, FontWeights.Light, null).At(top: Math.Max(10, h / 11)).Centre(); var date = T("", 11, FontWeights.SemiBold, null).Centre(); Put(clock, Dock.Top); Put(date, Dock.Top);
                void Now() { clock.Text = DateTime.Now.ToString("HH:mm"); date.Text = DateTime.Now.ToString("ddd, dd MMM"); } Now(); _tick.Tick += (_, _) => Now(); Loaded += (_, _) => { Now(); _tick.Start(); }; Unloaded += (_, _) => _tick.Stop();
            }
            if (h >= 240) { var dock = Row(9, [.. Enumerable.Range(0, 4).Select(_ => new Border { Width = 26, Height = 26, CornerRadius = new(8), Background = Brush("#4DFFFFFF") })]).Centre(); dock.Margin = new(0, 12, 0, Math.Max(12, h / 20)); Put(dock, Dock.Bottom); }
            _caption = T(caption, 11, FontWeights.SemiBold, null).Wrap(true).At(8, 0, 8, h >= 240 ? 0 : Math.Max(8, h / 14)); _caption.VerticalAlignment = VerticalAlignment.Bottom; Put(_caption, Dock.Bottom); d.LastChildFill = false;
            _wall = new Border { CornerRadius = new(30), Margin = new(6), Background = Off, Child = d }; TextElement.SetForeground(_wall, Brushes.White); Children.Add(_wall);
        }
        public string Caption { set => _caption.Text = value; }
        public bool Online { set => _wall.Background = value ? On : Off; }
    }

    // ------------------------------------------------------------ words --
    public static string When(DateTime t)
    {
        var ago = DateTime.Now - t; int days = (DateTime.Today - t.Date).Days;
        return ago.TotalSeconds < 0 ? t.ToString("HH:mm") : ago.TotalSeconds < 60 ? "now" : ago.TotalMinutes < 60 ? $"{(int)ago.TotalMinutes} min ago" : days == 0 ? t.ToString("HH:mm") : days == 1 ? "Yesterday" : t.ToString("dd MMM");
    }
    public static string Size(double n) { foreach (var u in new[] { "B", "KB", "MB", "GB" }) { if (n < 1024) return u == "B" ? $"{n:0} B" : $"{n:0.0} {u}"; n /= 1024; } return $"{n:0.0} TB"; }
    public static string KindOf(string name) => Path.GetExtension(name).ToLowerInvariant() switch
    {
        ".jpg" or ".jpeg" or ".png" or ".webp" or ".gif" or ".heic" or ".bmp" => "photo", ".mp4" or ".mov" or ".mkv" or ".webm" or ".3gp" or ".avi" => "video", ".mp3" or ".m4a" or ".ogg" or ".opus" or ".flac" or ".wav" or ".aac" => "audio", _ => "document",
    };
}

/// <summary>Tiles of equal width that fill the row.</summary>
public sealed class Tiles : Panel
{
    public double Min = 150, Gap = 16; public int Most = 4, Least = 2;
    int Across(double w) => double.IsInfinity(w) ? Most : Math.Clamp((int)((w + Gap) / (Min + Gap)), Least, Most);
    double _row;
    protected override Size MeasureOverride(Size s)
    {
        int n = Across(s.Width); double w = double.IsInfinity(s.Width) ? Min : Math.Max(0, (s.Width - Gap * (n - 1)) / n); _row = 0;
        foreach (UIElement e in InternalChildren) { e.Measure(new(w, double.PositiveInfinity)); _row = Math.Max(_row, e.DesiredSize.Height); }
        int rows = (InternalChildren.Count + n - 1) / n; return new(w * n + Gap * (n - 1), Math.Max(0, rows * (_row + Gap) - Gap));
    }
    protected override Size ArrangeOverride(Size s)
    {
        int n = Across(s.Width); double w = Math.Max(0, (s.Width - Gap * (n - 1)) / n);
        for (int i = 0; i < InternalChildren.Count; i++) InternalChildren[i].Arrange(new(i % n * (w + Gap), i / n * (_row + Gap), w, _row));
        return s;
    }
}
