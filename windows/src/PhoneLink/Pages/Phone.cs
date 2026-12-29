using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

public sealed class MirrorPage : Page
{
    static readonly (string Key, string Name, string Text)[] Presets = [("smooth", "Smooth", "720p · 60 fps · 4 Mb/s"), ("balanced", "Balanced", "1080p · 60 fps · 8 Mb/s"), ("sharp", "Sharp", "Native · 60 fps · 16 Mb/s"), ("custom", "Custom", "Your own resolution, frame rate and bitrate")];
    static readonly int[] Shorts = MirrorWindow.Shorts, Rates = MirrorWindow.Rates, Mbits = MirrorWindow.Mbits;
    readonly StackPanel _sessions = new() { Margin = new Thickness(8, 0, 8, 10) }, _idle; readonly TextBlock _none = Ui.Text("", 20, true).Centre(); readonly Button _start; string _shown = "?";
    public MirrorPage(MainWindow w) : base(w)
    {
        _start = Ui.Button("Mirror the selected phone", "video-display", "primary", Hub.ShowPhoneScreen).Centre(); var about = Ui.Dim("Starting asks for approval on the phone. The picture opens in its own window you can move and resize.", true).Wrap(true); about.MaxWidth = 420;
        _idle = Ui.Col(12, new Ui.PhoneArt(150, 270, "PhoneLink"), _none, about, _start).At(bottom: 28);
        var tools = new StackPanel { Margin = new Thickness(6, 0, 6, 8) }; foreach (var (icon, title, text) in new[] { ("input-mouse", "Touch and keys", "Click, drag, scroll and type"), ("go-previous", "Back", "Right-click or Escape"), ("edit-paste", "Paste", "Ctrl+V types this computer's clipboard"), ("object-rotate-right", "Rotate", "Turn the phone's screen") }) tools.Children.Add(Ui.ListRow(title, text, icon, wrap: true));
        var side = Ui.Col(14, Ui.Panel("In the mirror window", null, tools), Quality());
        Put(Ui.Col(18, Header("mirror", "A live H.264 stream from the phone, in its own window with touch and keys."), Ui.Columns(16, ("*", Ui.Panel("Sessions", null, _sessions, _idle)), ("340", side))));
    }
    Round Quality()
    {
        var q = Set.Mirror; var hint = Ui.Dim("", true); int at = Math.Max(0, Array.FindIndex(Presets, p => p.Key == q.Preset)); StackPanel own = null!;
        Grid Line(string t, UIElement e) => Ui.Columns(10, ("110", Ui.Dim(t)), ("*", e));
        own = Ui.Col(8, Line("Resolution", Ui.Choice(Shorts.Select(x => x == 0 ? "Native" : $"{x}p"), Math.Max(0, Array.IndexOf(Shorts, q.Short)), i => q.Short = Shorts[i])), Line("Frame rate", Ui.Choice(Rates.Select(x => $"{x} fps"), Math.Max(0, Array.IndexOf(Rates, q.Fps)), i => q.Fps = Rates[i])), Line("Bitrate", Ui.Choice(Mbits.Select(x => $"{x} Mb/s"), Math.Max(0, Array.IndexOf(Mbits, q.Mbit)), i => q.Mbit = Mbits[i])));
        void Pick(int i) { q.Preset = Presets[i].Key; hint.Text = Presets[i].Text; own.Show(q.Preset == "custom"); } Pick(at);
        var seg = Ui.Segments([.. Presets.Select(p => (p.Name, (string?)null))], at, Pick); seg.HorizontalAlignment = HorizontalAlignment.Stretch; foreach (RadioButton b in ((Panel)seg.Child).Children) b.Padding = new Thickness(4, 7, 4, 7);
        return Ui.Panel("Streaming quality", null, Ui.Col(10, seg, hint, own, Ui.Columns(8, ("*", Ui.Text("Adaptive bitrate")), ("auto", Ui.Switch(q.Adaptive, v => q.Adaptive = v, "Adaptive bitrate"))), Ui.Dim("Lowers the bitrate live when the link can't keep up, and raises it again when it can.", true), Ui.Button("Apply", "emblem-ok", "primary", Hub.ApplyQuality)).At(14, 0, 14, 16));
    }
    public override void Tick()
    {
        var all = Hub.Phones; bool on = all.Count > 0, live = all.Any(p => Hub.MirrorOf(p) != null); _start.IsEnabled = on; _none.Text = on ? "No session running" : "No phone connected"; _idle.Show(!live);
        var now = string.Join("|", all.Select(p => $"{p.Address}{Hub.MirrorOf(p) is { } m}{(Hub.MirrorOf(p) != null ? DateTime.Now.Ticks / TimeSpan.TicksPerSecond : 0)}")); if (now == _shown) return; _shown = now; _sessions.Children.Clear();
        if (!on) { _sessions.Children.Add(Ui.Dim("Connect a phone to mirror its screen.").At(14, 0, 0, 6)); return; }
        foreach (var p in all)
        {
            var w = Hub.MirrorOf(p); if (w == null) { _sessions.Children.Add(Ui.ListRow(p.Name, "Not mirroring", "video-display", "accent", Ui.Button("Mirror", "video-display", "flat", () => Hub.ShowPhoneScreen(p)))); continue; }
            var n = w.Now; _sessions.Children.Add(Ui.ListRow(p.Name, $"Live for {DateTime.Now - w.Since:m\\:ss}{(n.W > 0 ? $" · {n.W}×{n.H} · {n.Fps:0.#} fps · {n.Kbps / 1000.0:0.0} Mb/s{(n.Ms is { } ms ? $" · ~{ms} ms" : "")}" : "")}", "video-display", "good", Ui.Button("Stop", "media-playback-stop", "flat", w.Close)));
        }
    }
}

public sealed class CallsPage : Page
{
    static readonly (string Digit, string Letters)[] Pad = [("1", ""), ("2", "ABC"), ("3", "DEF"), ("4", "GHI"), ("5", "JKL"), ("6", "MNO"), ("7", "PQRS"), ("8", "TUV"), ("9", "WXYZ"), ("*", ""), ("0", "+"), ("#", "")];
    readonly TextBox _number; readonly Round _current; readonly CallView _call; readonly TextBlock _status = Ui.Dim("Asking your phone…").At(22, 0, 16, 8); readonly ItemsControl _log; IReadOnlyList<PastCall>? _shown; string _day = "";
    public CallsPage(MainWindow w) : base(w)
    {
        _number = Ui.Field("Number", "", () => Hub.Dial(_number!.Text)); _number.FontSize = 30; _number.MinHeight = 56; _number.HorizontalContentAlignment = HorizontalAlignment.Center; _number.Background = System.Windows.Media.Brushes.Transparent;
        var keys = new Grid { HorizontalAlignment = HorizontalAlignment.Center }; for (int i = 0; i < 3; i++) keys.ColumnDefinitions.Add(new() { Width = GridLength.Auto }); for (int i = 0; i < 4; i++) keys.RowDefinitions.Add(new() { Height = GridLength.Auto });
        for (int i = 0; i < 12; i++) { var (d, l) = Pad[i]; var letters = new TextBlock { Text = l, FontSize = 9, FontWeight = FontWeights.Bold, Opacity = .6, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, -3, 0, 0) }; var b = Ui.Plain(new StackPanel { Children = { new TextBlock { Text = d, FontSize = 26, HorizontalAlignment = HorizontalAlignment.Center }, letters } }, "keyButton", () => Type(d), d); b.Margin = new Thickness(11, 5, 11, 5); Grid.SetColumn(b, i % 3); Grid.SetRow(b, i / 3); keys.Children.Add(b); }
        var erase = Ui.Button(null, "edit-clear", "flat", Erase, "Delete"); erase.Width = erase.Height = 48; erase.VerticalAlignment = VerticalAlignment.Top; erase.Margin = new Thickness(0, 10, 0, 0);
        var dial = new Round { Max = 18, Width = 380, VerticalAlignment = VerticalAlignment.Top, Padding = new Thickness(22, 18, 22, 18), Child = Ui.Col(14, _number, keys, Ui.Row(40, new Border { Width = 48 }, Ui.RoundAction("call-start", "Call", "answer", () => Hub.Dial(_number.Text)).Box, erase).Centre()) }.Fill("surface");
        var replies = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Center }; foreach (var r in Set.Replies.Take(4)) { var b = Ui.Button(r, null, "soft", () => { if (Hub.Call is { } c) Hub.CallAct(c, "reply", r); }); b.Margin = new Thickness(4); replies.Children.Add(b); }
        _call = new CallView(Hub, Ui.Col(6, Ui.Dim("Decline and text:", size: 12).Centre(), replies)) { Margin = new Thickness(22, 0, 22, 18) }; _current = Ui.Panel("Current call", null, _call).Show(false);
        _log = Ui.List<PastCall>(Row); _log.Margin = new Thickness(10, 0, 4, 10); var recent = Ui.Panel("Recent calls", Ui.Button(null, "view-refresh", "flat", Hub.AskCalls, "Fetch from the phone"), _status, _log);
        Put(Ui.Top(18, (FrameworkElement)Header("calls", "Call a number from here; your phone places the call."), Ui.Columns(18, ("auto", dial), ("*", Ui.Top(0, _current, recent)))), fill: true);
        Focusable = true; FocusVisualStyle = null; PreviewKeyDown += Keys_; TextInput += (_, e) => { if (e.Text.Length == 1 && "0123456789*#+".Contains(e.Text[0])) Type(e.Text); };
    }
    void Type(string d) { _number.Text += d; _number.CaretIndex = _number.Text.Length; }
    void Erase() { if (_number.Text.Length > 0) _number.Text = _number.Text[..^1]; _number.CaretIndex = _number.Text.Length; }
    void Keys_(object _, KeyEventArgs e) { if (_number.IsKeyboardFocused) return; if (e.Key == Key.Back) { Erase(); e.Handled = true; } }
    static string When(DateTime t) => t.Date == DateTime.Today ? t.ToString("HH:mm") : t.Date == DateTime.Today.AddDays(-1) ? $"Yesterday {t:HH:mm}" : t.ToString("d MMM HH:mm");
    static string Long(int s) => s <= 0 ? "" : s < 60 ? $"{s} s" : s < 3600 ? $"{s / 60} min {s % 60:00} s" : $"{s / 3600} h {s % 3600 / 60} min";
    UIElement Row(PastCall c)
    {
        var (label, icon, tone) = c.Kind switch { "incoming" => ("Incoming", "call-incoming", "good"), "outgoing" => ("Outgoing", "call-outgoing", "accent"), "missed" => ("Missed", "call-missed", "error"), "declined" => ("Declined", "call-stop", "warn"), "blocked" => ("Blocked", "call-stop", "warn"), "voicemail" => ("Voicemail", "call-incoming", "accent"), _ => ("Call", "call-start", "accent") };
        var text = string.Join(" · ", new[] { c.Name.Length > 0 ? c.Number : "", label, When(c.At), c.Kind is "incoming" or "outgoing" ? Long(c.Seconds) : "" }.Where(t => t.Length > 0));
        var r = Ui.ListRow(c.Who, text, icon, tone, c.Number.Length > 0 ? Ui.Button(null, "call-start", "flat", () => Hub.Dial(c.Number), $"Call {c.Who}") : null); if (c.Kind == "missed") ((TextBlock)((Panel)((Panel)r.Child).Children[^1]).Children[0]).Ink("error"); return r;
    }
    public override void Shown() { if (Hub.Phone != null) Hub.AskCalls(); _number.Focus(); }
    public override void Tick()
    {
        var c = Hub.Call; _current.Show(c != null); _current.Margin = new Thickness(0, 0, 0, 18); if (c != null) _call.Update(c);
        _status.Text = Hub.CallsProblem.Length > 0 ? Hub.CallsProblem : Hub.CallsAt is not { } at ? Hub.Phone == null ? "Connect a phone to see its calls" : "Asking your phone…" : Hub.Calls.Count == 0 ? "No calls on the phone yet" : $"{Hub.Calls.Count} calls · from your phone at {at:HH:mm}";
        var day = DateTime.Today.ToString("d"); if (ReferenceEquals(_shown, Hub.Calls) && day == _day) return; _shown = Hub.Calls; _day = day; _log.ItemsSource = Hub.Calls;
    }
}

public sealed class NotificationsPage : Page
{
    readonly TextBlock _title = Ui.Text("", 17, true), _sub = Ui.Dim("", true); readonly ComboBox _app; readonly TextBox _find = Ui.Field("Search notifications"); readonly StackPanel _list = new() { Margin = new Thickness(6, 0, 6, 8) }; string _shown = "?", _apps = "?", _only = ""; bool _filling;
    public NotificationsPage(MainWindow w) : base(w)
    {
        var s = Set; void Save(Action a) { a(); s.Save(); } static List<string> Split(string t) => [.. t.Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries)];
        var on = Ui.Switch(DateTime.Now >= s.Rules.MuteUntil, v => { Save(() => s.Rules.MuteUntil = v ? default : DateTime.MaxValue); Tick(); }, "Show phone notifications");
        var state = Ui.Card(Ui.Columns(12, ("auto", Ui.IconTile("preferences-system-notifications", "accent", 22, 44)), ("*", Ui.Col(2, _title, _sub)), ("auto", on)));
        var rules = Ui.Panel("Rules", null, Ui.Group("", "", true,
            Ui.EntryRow("Blocked app packages, comma separated", string.Join(", ", s.Rules.Blocked), v => Save(() => s.Rules.Blocked = Split(v)), "com.example.app"), Ui.EntryRow("Blocked keywords, comma separated", string.Join(", ", s.Rules.Keywords), v => Save(() => s.Rules.Keywords = Split(v))),
            Ui.Columns(0, ("*", Ui.EntryRow("Quiet hours start (HH:MM)", s.Rules.QuietFrom, v => Save(() => s.Rules.QuietFrom = v.Trim()), "22:00")), ("*", Ui.EntryRow("Quiet hours end (HH:MM)", s.Rules.QuietTo, v => Save(() => s.Rules.QuietTo = v.Trim()), "07:00"))),
            Ui.EntryRow("Ready-made replies, comma separated", string.Join(", ", s.Replies), v => Save(() => s.Replies = Split(v))),
            Ui.SettingRow("Notification privacy on this screen", "What pop-ups show; the history keeps the full text", Ui.Choice(["Show everything", "Hide message text", "App name only"], s.Privacy switch { "hide_text" => 1, "app_only" => 2, _ => 0 }, i => Save(() => s.Privacy = i switch { 1 => "hide_text", 2 => "app_only", _ => "full" }), 180))).At(10, 0, 10, 12));
        _app = Ui.Choice(["All apps"], 0, _ => { if (!_filling) { _only = _app!.SelectedIndex > 0 ? (string)_app.SelectedItem : ""; _shown = "?"; Tick(); } }, 180); _find.TextChanged += (_, _) => { _shown = "?"; Tick(); };
        var clear = Ui.Button(null, "user-trash", "flat", () => { if (Win.Confirm("Clear notification history?", "The saved notifications on this computer are deleted.", "Clear")) Hub.ClearNotes(); }, "Clear history");
        Put(Ui.Col(14, Header("notifications", "What your phone sends, and the rules that decide what reaches this screen."), state, rules, Ui.Panel("History", Ui.Row(8, _app.Tip("Filter by app"), clear), _find.At(12, 0, 12, 8), _list)));
    }
    public override void Tick()
    {
        bool muted = DateTime.Now < Set.Rules.MuteUntil; _title.Text = muted ? "Notifications off" : "Notifications on"; _sub.Text = muted ? "Nothing from the phone is shown or kept. Calls still come through." : "Notifications from the phone appear here and in the corner of the screen.";
        var apps = Hub.Notes.Select(n => n.App).Distinct().Order(StringComparer.CurrentCultureIgnoreCase).ToList(); var sig = string.Join("|", apps);
        if (sig != _apps) { _apps = sig; _filling = true; if (!apps.Contains(_only)) _only = ""; _app.ItemsSource = apps.Prepend("All apps").ToList(); _app.SelectedIndex = _only.Length > 0 ? apps.IndexOf(_only) + 1 : 0; _filling = false; }
        var now = $"{Hub.Notes.Count}/{(Hub.Notes.Count > 0 ? Hub.Notes[0].At.Ticks : 0)}/{DateTime.Now:HHmm}/{Hub.Phone != null}"; if (now == _shown) return; _shown = now; _list.Children.Clear();
        var find = _find.Text.Trim(); var items = Hub.Notes.Where(n => (_only.Length == 0 || n.App == _only) && (find.Length == 0 || $"{n.App} {n.Title} {n.Text}".Contains(find, StringComparison.CurrentCultureIgnoreCase))).Take(150).ToList();
        if (items.Count == 0) { _list.Children.Add(Ui.Empty("mail-unread", Hub.Notes.Count == 0 ? "Nothing received yet" : "Nothing found", Hub.Notes.Count == 0 ? "Tap “Send test” in the PhoneLink phone app to check the connection." : "Try other words, or another app.")); return; }
        foreach (var n in items)
        {
            var side = Ui.Row(2, Ui.Dim(Ui.When(n.At)).At(right: 6)); bool on = Hub.Phone != null && n.Key.Length > 0;
            if (on && n.CanOpen) side.Add(Ui.Button("Open", null, "flat", () => Hub.NoteAct(n.Key, "open"), "Open on the phone"), 2);
            if (on && n.CanReply) side.Add(Ui.Button("Reply", null, "flat", () => { if (Win.Prompt("Reply from this computer", n.Title, "Send", hint: "Write a reply") is { } t) Hub.NoteAct(n.Key, "reply", t); }), 2);
            if (on && n.CanDismiss) side.Add(Ui.Button(null, "window-close", "flat", () => Hub.NoteAct(n.Key, "dismiss"), "Dismiss on the phone"), 2);
            _list.Children.Add(Ui.ListRow(n.Title, n.Text.Length > 0 && n.App != n.Title ? $"{n.App} · {n.Text.ReplaceLineEndings(" ")}" : n.Text.Length > 0 ? n.Text.ReplaceLineEndings(" ") : n.App, "preferences-system-notifications", suffix: side));
        }
    }
}

public sealed partial class ClipboardPage : Page
{
    [GeneratedRegex(@"\b\d{5,8}\b")] private static partial Regex Codes();
    static readonly int[] Forget = [1, 10, 60, 1440, 0];
    readonly TextBox _add; readonly StackPanel _list = new(); string _shown = "?";
    public ClipboardPage(MainWindow w) : base(w)
    {
        var s = Set; _add = Ui.Field("Add text to the history", "", Add);
        var bar = new Round { Max = 24, Padding = new Thickness(8, 6, 8, 6), Child = Ui.Columns(8, ("*", _add), ("auto", Ui.Button("Add", null, "primary", Add)), ("auto", Ui.Button("Send clipboard to phone", "phone", "flat", Hub.SendClipboard)), ("auto", Ui.Dim("Hide sensitive")), ("auto", Ui.Switch(s.HideCodes, v => { s.HideCodes = v; s.Save(); _shown = "?"; Tick(); }, "Hide sensitive").Tip("Mask codes and long numbers in the list")), ("auto", Ui.Button(null, "user-trash", "flat", () => { if (Win.Confirm("Clear clipboard history?", "Every entry that isn't pinned is deleted from this computer.", "Clear")) Hub.History.ClearClipboard(); }, "Clear all history"))) }.Fill("surface");
        var sync = Ui.Panel("Sync", null, Ui.Group("", "", true, Ui.SwitchRow("Accept text copied on the phone", "Sending it is switched on in the phone app", s.ClipboardFromPhone, v => { s.PicturesFromPhone ??= s.ClipboardFromPhone; s.ClipboardFromPhone = v; s.Save(); }), Ui.SwitchRow("Accept pictures copied on the phone", "PNG, JPEG and WebP up to 1 MB", s.TakesPictures, v => { s.PicturesFromPhone = v; s.Save(); }),
            Ui.SwitchRow("Send the text I copy here to the phone", "Each time you copy", s.CopyToPhone, v => { s.PicturesToPhone ??= s.CopyToPhone; s.CopyToPhone = v; s.Save(); }), Ui.SwitchRow("Send the pictures I copy here to the phone", "Up to 1 MB", s.SendsPictures, v => { s.PicturesToPhone = v; s.Save(); }),
            Ui.SwitchRow("Copy sign-in codes from the phone's notifications", "The code can be pasted here for a minute, then it is cleared unless you copied something else", s.CopyCodes, v => { s.CopyCodes = v; s.Save(); }), Ui.SwitchRow("Show this history on the phone", "Without anything that looks like a secret", s.HistoryOnPhone, v => { s.HistoryOnPhone = v; s.Save(); }),
            Ui.SettingRow("Forget codes and private text", "Pinned entries stay", Ui.Choice(["After 1 minute", "After 10 minutes", "After 1 hour", "After 1 day", "Never"], Math.Max(0, Array.IndexOf(Forget, s.ForgetMinutes)), i => { s.ForgetMinutes = Forget[i]; s.Save(); }, 170)),
            Ui.SwitchRow("Never sync anything that looks like a secret", "Card numbers, private keys, API tokens and generated passwords stay on this computer", s.ClipboardFilter, v => { s.ClipboardFilter = v; s.Save(); })).At(12, 0, 12, 12));
        Put(Ui.Col(14, Header("clipboard", "Copy on one device, paste on the other. The history is encrypted for your Windows account."), bar, sync, _list));
    }
    void Add() { var t = _add.Text.Trim(); if (t.Length == 0) { Win.Toast("Type something to add"); return; } Win.Toast(Hub.History.Copied(t, "PC") ? "Added to the clipboard history" : "That looks like a password or key, so it isn't kept"); _add.Clear(); }
    public override void Tick()
    {
        var all = Hub.History.Clipboard; var now = $"{all.Count}/{(all.Count > 0 ? all.Max(k => k.Id) : 0)}/{string.Join(",", all.Where(k => k.Pinned).Select(k => k.Id))}/{Hub.History.Problem}/{DateTime.Now:HHmm}"; if (now == _shown) return; _shown = now; _list.Children.Clear();
        if (all.Count == 0) { _list.Children.Add(Ui.Empty("edit-paste", "No clipboard history", "Copy something on the phone, or add an entry above.")); return; }
        if (Hub.History.Problem.Length > 0) _list.Add(Ui.Alert(Hub.History.Problem, "warn"), 8);
        foreach (var k in all)
        {
            var text = Set.HideCodes ? Codes().Replace(k.Text, "••••••") : k.Text; var link = WebLink.First(k.Text); var foot = Ui.Columns(4, ("*", Ui.Dim($"{k.From} · {Ui.When(k.At)}{(k.Pinned ? " · pinned" : "")}")), ("auto", link == null ? new StackPanel() : Ui.Row(4, Ui.Button("Open", null, "flat", () => AppHost.Open(link), link), Ui.Button("Open on phone", "insert-link", "flat", () => Hub.OpenOnPhone(link)))), ("auto", Ui.Button(k.Pinned ? "Unpin" : "Pin", null, "flat", () => Hub.History.Pin(k.Id, !k.Pinned), "Pinned entries stay on top and are never cleared")), ("auto", Ui.Button("Copy", "edit-copy", "flat", () => Hub.CopyHere(k.Text, "Copied"))), ("auto", Ui.Button("Send to phone", "phone", "flat", () => Hub.SendText(k.Text, "Sent to the phone's clipboard"))), ("auto", Ui.Button(null, "user-trash", "flat", () => Hub.History.Remove(k), "Delete entry")));
            _list.Add(Ui.Card(Ui.Col(8, new TextBlock { Text = text.Length > 400 ? Island.Cut(text, 400) + "…" : text, TextWrapping = TextWrapping.Wrap }, foot), 18), 8);
        }
    }
}

public sealed class HandoffPage : Page
{
    readonly TextBox _what; readonly StackPanel _list = new() { Margin = new Thickness(6, 0, 6, 8) }, _arrival = new(); bool _link = true; string _shown = "?", _who = "?";
    public HandoffPage(MainWindow w) : base(w)
    {
        _what = Ui.Field("https://example.com", "", () => Send());
        var row = Ui.Columns(8, ("110", Ui.Choice(["Link", "Text"], 0, i => { _link = i == 0; Ui.SetHint(_what, _link ? "https://example.com" : "Text for the phone's clipboard"); })), ("*", _what), ("auto", Ui.Button("Paste", "edit-paste", "flat", () => { try { if (Clipboard.ContainsText()) _what.Text = Island.Cut(Clipboard.GetText().Trim(), 2000); } catch (System.Runtime.InteropServices.ExternalException) { } })), ("auto", Ui.Button("Send", "mail-send", "primary", () => Send())));
        Put(Ui.Col(14, Header("handoff", "Continue a link, text, a picture or a file on the phone."), Ui.Card(Ui.Col(10, Ui.Section("Continue on the phone"), row, Ui.Row(8, Ui.Button("What I copied", "edit-copy", "", Hub.ContinueCopied, "A link, text, a picture or files, whatever is on the clipboard"), Ui.Button("File…", "document-send", "", PickFile)),
                Ui.Dim("Links open in the phone's browser and text goes on its clipboard. A file is sent, and opens by itself only if you turned that on in the phone app." + (Hub.Collab.ContinueKey ? " Win+Alt+C continues what you copied, from any program." : ""), true))), _arrival,
            Ui.Panel("Recent handoffs", Ui.Button(null, "user-trash", "flat", () => { if (Win.Confirm("Clear handoff history?", "The records are deleted from this computer.", "Clear")) Hub.History.ClearHandoffs(); }, "Clear history"), _list)));
    }
    void Send() { var t = _what.Text.Trim(); if (t.Length == 0) { Win.Toast("Enter something to hand off"); return; } if (!Pass(_link ? "url" : "text", t)) return; Hub.History.HandedOff(_link ? "url" : "text", t); _what.Clear(); }
    void PickFile() { var d = new Microsoft.Win32.OpenFileDialog { Title = "Continue a file on the phone" }; if (d.ShowDialog(Win) == true) Hub.SendFiles([d.FileName], null, true); }
    /// <summary>One switch for each connected phone: may its pictures and PDFs open by themselves.</summary>
    void Arrivals()
    {
        var all = Hub.Phones; var now = string.Join("/", all.Select(p => p.Address + p.Name)); if (now == _who) return; _who = now; _arrival.Children.Clear(); if (all.Count == 0) return;
        _arrival.Children.Add(Ui.Panel("From the phone", null, Ui.Group("", "", true, [.. all.Select(p => Ui.SwitchRow($"Open what {p.Name} continues here", "A picture or PDF sent with Continue on computer opens when it arrives. Other files never do", Set.OpenOnArrival.Contains(p.Address), v => { Set.OpenOnArrival.Remove(p.Address); if (v) Set.OpenOnArrival.Add(p.Address); Set.Save(); }))]).At(12, 0, 12, 12)));
    }
    bool Pass(string kind, string t) => kind == "url" ? Hub.OpenOnPhone(t) : Hub.SendText(t, "Handed off to the phone");
    public override void Tick()
    {
        Arrivals(); var all = Hub.History.Handoffs; var now = $"{all.Count}/{(all.Count > 0 ? all[0].At.Ticks : 0)}/{DateTime.Now:HHmm}"; if (now == _shown) return; _shown = now; _list.Children.Clear(); if (all.Count == 0) _list.Children.Add(Ui.Empty("mail-send", "Nothing handed off yet", "Links and text you send appear here."));
        foreach (var k in all.Take(40)) _list.Children.Add(Ui.ListRow(k.Text.ReplaceLineEndings(" "), $"{(k.Kind == "url" ? "Link" : "Text")} · {Ui.When(k.At)}", k.Kind == "url" ? "insert-link" : "edit-paste", suffix: Ui.Row(2, Ui.Button(null, "mail-send", "flat", () => Pass(k.Kind, k.Text), "Send again"), Ui.Button(null, "user-trash", "flat", () => Hub.History.Remove(k), "Remove"))));
    }
}
