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
    protected readonly StackPanel Body = new();
    protected readonly WrapPanel Buttons = new() { Margin = new Thickness(0, 10, 0, 0), Visibility = Visibility.Collapsed };
    readonly DispatcherTimer _life = new();
    /// <summary>Waits for the person: neither time nor newer cards take it away.</summary>
    protected bool Stay;
    /// <summary>A question: in the corner, below everything else, so newer cards can't push it off the screen.</summary>
    protected bool Asks;

    protected Card()
    {
        WindowStyle = WindowStyle.None; AllowsTransparency = true; Background = Brushes.Transparent; ShowInTaskbar = false; Topmost = true; ShowActivated = false; ResizeMode = ResizeMode.NoResize;
        Width = 392; SizeToContent = SizeToContent.Height; FontFamily = Ui.Font; this.Ink("text"); Title = "PhoneLink";
        var face = new Round { Max = 20, Padding = new Thickness(18, 16, 18, 16), BorderThickness = new Thickness(1), Child = new StackPanel { Children = { Body, Buttons } } }.Fill("popover"); face.SetResourceReference(Border.BorderBrushProperty, "border");
        // the shadow has its own shape behind: on the card itself it would blur the text
        Content = new Grid { Margin = new Thickness(14, 6, 14, 10), Children = { new Border { CornerRadius = new CornerRadius(20), Effect = new System.Windows.Media.Effects.DropShadowEffect { BlurRadius = 14, ShadowDepth = 2, Direction = 270, Opacity = .25 } }.Fill("popover"), face } };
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
    static void Arrange() { var a = SystemParameters.WorkArea; double y = a.Bottom - 6; foreach (var c in Open.AsEnumerable().Reverse().OrderByDescending(c => c.Asks)) { y -= c.ActualHeight; c.Left = a.Right - c.Width - 4; c.Top = y; } }
    /// <summary>Lets the person type into it.</summary>
    protected void TakeKeyboard() { Stay = true; var h = new WindowInteropHelper(this).Handle; SetWindowLongPtr(h, -20, GetWindowLongPtr(h, -20) & ~(nint)0x08000000); Activate(); }

    protected static TextBlock Text(string t, double size, bool bold = false, string ink = "text") => new TextBlock { Text = t, FontSize = size, FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal, TextWrapping = TextWrapping.Wrap }.Ink(ink);
    /// <param name="style">primary, danger, or empty for a grey one.</param>
    public Button Add(string label, Action run, string style = "", bool close = true)
    {
        var b = Ui.Button(label, null, style, () => { if (close) Close(); run(); }); b.Margin = new Thickness(0, 6, 8, 0); b.Focusable = false;
        Buttons.Children.Add(b); Buttons.Visibility = Visibility.Visible; return b;
    }

    protected void ReplyBox(IEnumerable<string> ready, Action<string> send)
    {
        var box = Ui.Field("Write a reply"); box.MaxHeight = 90; box.TextWrapping = TextWrapping.Wrap; box.Margin = new Thickness(0, 10, 0, 0); box.MaxLength = 2000;
        void Go(string t) { if (t.Trim().Length == 0) return; if (this is not CallCard) Close(); send(t.Trim()); box.Clear(); }
        box.PreviewKeyDown += (_, e) => { if (e.Key == Key.Enter && (Keyboard.Modifiers & ModifierKeys.Shift) == 0) { e.Handled = true; Go(box.Text); } else if (e.Key == Key.Escape) Close(); };
        Body.Children.Add(box); Buttons.Children.Clear(); foreach (var r in ready.Take(4)) Add(r, () => Go(r), "", false);
        Add("Send", () => Go(box.Text), "primary", false); TakeKeyboard(); box.Focus();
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
        var x = Ui.Button(null, "window-close", "flat", Close, "Close"); x.MinWidth = x.MinHeight = 26; x.Padding = new Thickness(5); x.Margin = new Thickness(8, -4, -6, -4); x.Ink("text_dim"); x.Focusable = false; DockPanel.SetDock(x, Dock.Right); top.Children.Add(x);
        top.Children.Add(Text(app, 12, false, "text_dim")); Body.Children.Add(top);
        Body.Children.Add(Text(title, 14.5, true));
        if (text.Length > 0) { var t = Text(text, 13, false, "text_dim"); t.MaxHeight = 130; t.TextTrimming = TextTrimming.CharacterEllipsis; Body.Children.Add(t); }
        if (note.Length > 0) { var n = Text(note, 12, true, "success"); n.Margin = new Thickness(0, 6, 0, 0); Body.Children.Add(n); }
    }
    public void AddReply(IEnumerable<string> ready, Action<string> send) => Add("Reply", () => ReplyBox(ready, send), "primary", false);
    public void Reply(IEnumerable<string> ready, Action<string> send) => ReplyBox(ready, send);
}

/// <summary>Who is calling, and the buttons: the same in the pop-up and on the Calls page.</summary>
public sealed class CallView : StackPanel
{
    readonly Hub _hub; readonly TextBlock _letters = new() { FontSize = 42, FontWeight = FontWeights.SemiBold, Foreground = Brushes.White, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
    readonly TextBlock _name = Ui.Text("", 28).Wrap(true).Centre(), _detail = Ui.Dim("", true).Wrap(true).Centre(), _state = Ui.Dim("", size: 15).Centre(); readonly StackPanel _ring, _on; readonly Button _answer, _silence; readonly StackPanel _decline; readonly FrameworkElement _reply; Call? _call;
    public CallView(Hub hub, FrameworkElement reply)
    {
        _hub = hub; _reply = reply; var face = new Border { Width = 104, Height = 104, CornerRadius = new CornerRadius(52), Background = new LinearGradientBrush(Color.FromRgb(0xA5, 0xAB, 0xB8), Color.FromRgb(0x85, 0x89, 0x94), 90), Child = _letters }; _name.FontWeight = FontWeights.SemiBold;
        var (decline, _) = Ui.RoundAction("call-stop", "Decline", "decline", () => Act("decline")); _decline = decline; (var answer, _answer) = Ui.RoundAction("call-start", "Answer", "answer", () => Act("answer"));
        _silence = Ui.Button("Silence", "audio-volume-muted", "soft", () => Act("silence")).Centre(); _ring = Ui.Col(14, Ui.Row(72, decline, answer).Centre(), _silence, reply);
        _on = Ui.Col(8, Ui.RoundAction("call-stop", "Hang up", "decline", () => Act("hangup")).Box, Ui.Dim("Talk on the phone: its audio stays on the phone.", true, 12).Wrap(true));
        this.Add(face); this.Add(_name, 8); this.Add(_detail, 4); this.Add(_state, 4); this.Add(_ring, 18); this.Add(_on, 18);
    }
    void Act(string a) { if (_call is { } c) _hub.CallAct(c, a); }
    public void Update(Call c)
    {
        _call = c; _letters.Text = string.Concat(c.Name.Split(' ', StringSplitOptions.RemoveEmptyEntries).Where(w => char.IsLetter(w[0])).Take(2).Select(w => char.ToUpper(w[0]))) is { Length: > 0 } l ? l : "?"; _name.Text = c.Name; _detail.Text = c.Detail; _detail.Show(c.Detail.Length > 0);
        _state.Text = c.Ringing ? c.Silenced ? "Incoming call · silenced" : "Incoming call" : $"On a call · {(int)(DateTime.Now - c.Since).TotalMinutes:00}:{(DateTime.Now - c.Since).Seconds:00}";
        _ring.Show(c.Ringing); _on.Show(!c.Ringing); _answer.IsEnabled = c.CanAnswer; _decline.IsEnabled = c.CanDecline; _silence.Show(c.CanSilence && !c.Silenced); _reply.Show(c.CanReply);
    }
}

public sealed class CallCard : Card
{
    readonly Hub _hub; readonly Call _call; readonly CallView _view; readonly DispatcherTimer _second = new() { Interval = TimeSpan.FromSeconds(1) };
    /// <summary>Closed by the person while the call goes on.</summary>
    public bool Hidden { get; private set; }
    public CallCard(Hub hub, Call call)
    {
        _hub = hub; _call = call; var reply = Ui.Button("Reply with message", "mail-send", "soft", Reply).Centre(); _view = new CallView(hub, reply);
        var x = Ui.Button(null, "window-close", "flat", () => { Hidden = true; Close(); }, "Hide").Ink("text_dim"); x.HorizontalAlignment = HorizontalAlignment.Right; x.Margin = new Thickness(0, -6, -8, -28); x.Focusable = false; Body.Children.Add(x); Body.Children.Add(_view);
        _second.Tick += (_, _) => _view.Update(_call); _second.Start(); Closed += (_, _) => { _second.Stop(); Hidden = true; };
    }
    public void Now() => _view.Update(_call);
    void Reply() { if (Buttons.Children.Count == 0) ReplyBox(_hub.Settings.Replies, t => _hub.CallAct(_call, "reply", t)); }
}

sealed class PlainCard : Card
{
    public PlainCard(string title, string text, bool stay = false) { Stay = Asks = stay; Body.Children.Add(Text(title, 14.5, true)); if (text.Length > 0) { var t = Text(text, 13, false, "text_dim"); t.Margin = new Thickness(0, 4, 0, 0); t.MaxHeight = 130; Body.Children.Add(t); } }
}

public static class Cards
{
    public static void Tell(string title, string text, params (string, Action)[] buttons) { var c = new PlainCard(title, text); foreach (var (l, a) in buttons) c.Add(l, a); if (buttons.Length == 0) c.Add("OK", () => { }); c.Pop(8); }
    /// <summary>Stays its whole time, or until it's closed from here.</summary>
    public static Card Show(string title, string text, int seconds, (string, Action) button) { var c = new PlainCard(title, text); c.Add(button.Item1, button.Item2, "primary"); c.Pop(seconds); return c; }
    /// <summary>A question; no answer in time means no. Call from any thread.</summary>
    public static Task<bool> Ask(string title, string text, string yes, string no, int seconds)
    {
        var t = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        Application.Current.Dispatcher.BeginInvoke(() =>
        {
            var c = new PlainCard(title, text, true); c.Add(yes, () => t.TrySetResult(true), "primary", false); c.Add(no, () => t.TrySetResult(false), "", false);
            t.Task.ContinueWith(_ => c.Dispatcher.BeginInvoke(c.Close)); c.Closed += (_, _) => t.TrySetResult(false);
            c.Pop(0); Task.Delay(seconds * 1000).ContinueWith(_ => t.TrySetResult(false)); System.Media.SystemSounds.Asterisk.Play();
        });
        return t.Task;
    }
}
