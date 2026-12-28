using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace PhoneLinkApp;

/// <summary>A pop-up in the corner of the screen that never takes the keyboard by itself.</summary>
public class Card : Window
{
    static readonly List<Card> Open = [];
    static readonly Brush Back = Hex("#F2202024"), Edge = Hex("#38FFFFFF"), Plain = Hex("#2EFFFFFF");
    public static readonly Brush Blue = Hex("#0A84FF"), Green = Hex("#28A745"), Red = Hex("#E5383B"), Dim = Hex("#B4B4BC");
    static Brush Hex(string c) { var b = (Brush)new BrushConverter().ConvertFromString(c)!; b.Freeze(); return b; }
    protected readonly StackPanel Body = new();
    protected readonly WrapPanel Buttons = new() { Margin = new Thickness(0, 10, 0, 0), Visibility = Visibility.Collapsed };
    readonly DispatcherTimer _life = new();
    protected bool Stay;

    protected Card()
    {
        WindowStyle = WindowStyle.None; AllowsTransparency = true; Background = Brushes.Transparent; ShowInTaskbar = false; Topmost = true; ShowActivated = false; ResizeMode = ResizeMode.NoResize;
        Width = 392; SizeToContent = SizeToContent.Height; Foreground = Brushes.White; FontFamily = new FontFamily("Segoe UI Variable, Segoe UI"); Title = "PhoneLink";
        Content = new Border { Margin = new Thickness(10, 5, 10, 5), Padding = new Thickness(16, 14, 16, 14), CornerRadius = new CornerRadius(14), Background = Back, BorderBrush = Edge, BorderThickness = new Thickness(1), Child = new StackPanel { Children = { Body, Buttons } } };
        SourceInitialized += (_, _) => { var h = new WindowInteropHelper(this).Handle; SetWindowLongPtr(h, -20, GetWindowLongPtr(h, -20) | 0x80 | 0x08000000); };
        _life.Tick += (_, _) => { if (!IsMouseOver && !Stay) Close(); };
        SizeChanged += (_, _) => Arrange(); Closed += (_, _) => { _life.Stop(); Open.Remove(this); Arrange(); };
    }

    /// <param name="seconds">0: until it's closed.</param>
    public void Pop(int seconds)
    {
        while (Open.Count(c => c is not CallCard && !c.Stay) >= 4) Open.First(c => c is not CallCard && !c.Stay).Close();
        Open.Add(this); Opacity = 0; Show(); Arrange(); BeginAnimation(OpacityProperty, new DoubleAnimation(1, TimeSpan.FromMilliseconds(180)));
        if (seconds > 0) { _life.Interval = TimeSpan.FromSeconds(seconds); _life.Start(); }
    }
    static void Arrange() { var a = SystemParameters.WorkArea; double y = a.Bottom - 6; foreach (var c in Open.AsEnumerable().Reverse()) { y -= c.ActualHeight; c.Left = a.Right - c.Width - 4; c.Top = y; } }
    /// <summary>Lets the person type into it.</summary>
    protected void TakeKeyboard() { Stay = true; var h = new WindowInteropHelper(this).Handle; SetWindowLongPtr(h, -20, GetWindowLongPtr(h, -20) & ~(nint)0x08000000); Activate(); }

    protected static TextBlock Text(string t, double size, bool bold = false, Brush? b = null) => new() { Text = t, FontSize = size, FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal, Foreground = b ?? Brushes.White, TextWrapping = TextWrapping.Wrap };
    public Button Add(string label, Action run, Brush? color = null, bool close = true)
    {
        var f = new FrameworkElementFactory(typeof(Border)); f.SetValue(Border.BackgroundProperty, color ?? Plain); f.SetValue(Border.CornerRadiusProperty, new CornerRadius(8)); f.SetValue(Border.PaddingProperty, new Thickness(14, 6, 14, 6)); f.AppendChild(new FrameworkElementFactory(typeof(ContentPresenter)));
        var b = new Button { Template = new ControlTemplate(typeof(Button)) { VisualTree = f }, Content = Text(label, 13, true), Margin = new Thickness(0, 4, 8, 0), Cursor = Cursors.Hand, Focusable = false };
        b.MouseEnter += (_, _) => b.Opacity = .8; b.MouseLeave += (_, _) => b.Opacity = 1;
        b.Click += (_, _) => { if (close) Close(); run(); }; Buttons.Children.Add(b); Buttons.Visibility = Visibility.Visible; return b;
    }

    protected void ReplyBox(IEnumerable<string> ready, Action<string> send)
    {
        var box = new TextBox { FontSize = 13, MinHeight = 32, MaxHeight = 90, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 10, 0, 0), MaxLength = 2000 };
        void Go(string t) { if (t.Trim().Length == 0) return; if (this is not CallCard) Close(); send(t.Trim()); box.Clear(); }
        box.PreviewKeyDown += (_, e) => { if (e.Key == Key.Enter && (Keyboard.Modifiers & ModifierKeys.Shift) == 0) { e.Handled = true; Go(box.Text); } else if (e.Key == Key.Escape) Close(); };
        Body.Children.Add(box); Buttons.Children.Clear(); foreach (var r in ready.Take(4)) Add(r, () => Go(r), null, false);
        Add("Send", () => Go(box.Text), Blue, false); TakeKeyboard(); box.Focus();
    }

    [DllImport("user32", EntryPoint = "GetWindowLongPtrW")] static extern nint GetWindowLongPtr(nint h, int i);
    [DllImport("user32", EntryPoint = "SetWindowLongPtrW")] static extern nint SetWindowLongPtr(nint h, int i, nint v);
}

public sealed class NoteCard : Card
{
    public NoteCard(string app, string title, string text, byte[]? icon, string note)
    {
        var top = new DockPanel { Margin = new Thickness(0, 0, 0, 6) };
        if (icon is { Length: > 0 }) try
            {
                var b = new BitmapImage(); b.BeginInit(); b.CacheOption = BitmapCacheOption.OnLoad; b.StreamSource = new MemoryStream(icon); b.EndInit();
                var i = new Image { Source = b, Width = 18, Height = 18, Margin = new Thickness(0, 0, 8, 0) }; DockPanel.SetDock(i, Dock.Left); top.Children.Add(i);
            }
            catch (Exception e) when (e is NotSupportedException or IOException or COMException or ArgumentException) { }
        var x = new TextBlock { Text = "✕", Foreground = Dim, Cursor = Cursors.Hand, Padding = new Thickness(8, 0, 0, 0), Background = Brushes.Transparent }; x.MouseLeftButtonUp += (_, _) => Close(); DockPanel.SetDock(x, Dock.Right); top.Children.Add(x);
        top.Children.Add(Text(app, 12, false, Dim)); Body.Children.Add(top);
        Body.Children.Add(Text(title, 14.5, true));
        if (text.Length > 0) { var t = Text(text, 13, false, Dim); t.MaxHeight = 130; t.TextTrimming = TextTrimming.CharacterEllipsis; Body.Children.Add(t); }
        if (note.Length > 0) { var n = Text(note, 12, true, Green); n.Margin = new Thickness(0, 6, 0, 0); Body.Children.Add(n); }
    }
    public void AddReply(IEnumerable<string> ready, Action<string> send) => Add("Reply", () => ReplyBox(ready, send), Blue, false);
}

public sealed class CallCard : Card
{
    readonly Action<string, string> _act; readonly List<string> _ready; readonly TextBlock _title = Text("", 17, true), _detail = Text("", 13, false, Dim); bool _silenced; string _state = "";
    public CallCard(Action<string, string> act, List<string> ready) { _act = act; _ready = ready; Body.Children.Add(_title); Body.Children.Add(_detail); }
    public void Update(string name, string detail, bool ringing, bool answer, bool decline, bool silence, bool reply)
    {
        _title.Text = ringing ? $"{name} is calling{(_silenced ? " (silenced)" : "")}" : $"On a call with {name}"; _detail.Text = detail;
        var state = $"{ringing}{answer}{decline}{silence}{reply}{_silenced}"; if (state == _state || Stay && ringing) return;
        _state = state; Buttons.Children.Clear(); while (Body.Children.Count > 2) Body.Children.RemoveAt(2); Stay = false;
        if (!ringing) { Add("Hang up", () => _act("hangup", ""), Red, false); Add("Hide", () => { }); return; }
        if (answer) Add("Answer", () => _act("answer", ""), Green, false);
        if (decline) Add("Decline", () => _act("decline", ""), Red, false);
        if (silence && !_silenced) Add("Silence", () => { _silenced = true; _act("silence", ""); Update(name, detail, ringing, answer, decline, silence, reply); }, null, false);
        if (reply) Add("Reply", () => ReplyBox(_ready, t => _act("reply", t)), null, false);
    }
}

sealed class PlainCard : Card
{
    public PlainCard(string title, string text) { Body.Children.Add(Text(title, 14.5, true)); if (text.Length > 0) { var t = Text(text, 13, false, Dim); t.Margin = new Thickness(0, 4, 0, 0); t.MaxHeight = 130; Body.Children.Add(t); } }
}

public static class Cards
{
    public static void Tell(string title, string text, params (string, Action)[] buttons) { var c = new PlainCard(title, text); foreach (var (l, a) in buttons) c.Add(l, a); if (buttons.Length == 0) c.Add("OK", () => { }); c.Pop(8); }
    /// <summary>A question; no answer in time means no. Call from any thread.</summary>
    public static Task<bool> Ask(string title, string text, string yes, string no, int seconds)
    {
        var t = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        Application.Current.Dispatcher.BeginInvoke(() =>
        {
            var c = new PlainCard(title, text); c.Add(yes, () => t.TrySetResult(true), Card.Blue, false); c.Add(no, () => t.TrySetResult(false), null, false);
            t.Task.ContinueWith(_ => c.Dispatcher.BeginInvoke(c.Close)); c.Closed += (_, _) => t.TrySetResult(false);
            c.Pop(0); Task.Delay(seconds * 1000).ContinueWith(_ => t.TrySetResult(false)); System.Media.SystemSounds.Asterisk.Play();
        });
        return t.Task;
    }
}
