using System.Diagnostics;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using PhoneLink.Core;

namespace PhoneLinkApp;

/// <summary>The phone's SMS chats, to read and answer here. Nothing is kept on this computer: the phone is asked each time.
/// Reading SMS needs the second phone app, NotifyBridge-messages.apk.</summary>
public sealed class MessagesPage : Page
{
    sealed record Chat(long Id, string Address, string Name, string Text, DateTime When, bool Mine, int Unread) { public bool New => Id < 0; public string Title => Name.Length > 0 ? Name : Address.Length > 0 ? Address : "Unknown"; }
    readonly StackPanel _list = new() { Margin = new Thickness(6, 0, 6, 8) }, _bubbles = new() { Margin = new Thickness(18, 6, 18, 8) }; readonly TextBlock _title = Ui.Section(""); readonly TextBox _find, _number, _text; readonly Button _send; readonly ScrollViewer _scroll;
    readonly FrameworkElement _write, _chats; readonly Border _notice = new();
    List<Chat> _all = []; Chat? _open; string? _shown; PhoneConnection? _of; bool _first = true, _loading, _sending; int _asked; readonly Stopwatch _since = new();

    public MessagesPage(MainWindow w) : base(w)
    {
        _find = Ui.Field("Search"); _find.TextChanged += (_, _) => Fill(); _number = Ui.Field("Phone number"); _text = Ui.Field("Text message", enter: Send); _text.MaxLength = 1600; _send = Ui.Button("Send", "mail-send", "primary", Send); _scroll = Ui.Scroll(_bubbles);
        _write = Ui.Columns(8, ("*", _text), ("auto", _send)).At(16, 8, 16, 16);
        var left = Ui.Panel("Chats", Ui.Row(4, Ui.Button(null, "list-add", "flat", New, "New message"), Ui.Button(null, "view-refresh", "flat", Load, "Refresh")), _find.At(14, 0, 14, 8), Ui.Scroll(_list));
        var inside = new DockPanel(); var head = Ui.Columns(10, ("auto", _title), ("*", _number)).At(20, 18, 20, 8); DockPanel.SetDock(head, Dock.Top); DockPanel.SetDock(_write, Dock.Bottom); inside.Children.Add(head); inside.Children.Add(_write); inside.Children.Add(_scroll);
        _chats = Ui.Columns(14, ("300", left), ("*", Ui.Card(inside, 0))); var both = new Grid(); both.Children.Add(_chats); both.Children.Add(_notice);
        Put(Ui.Top(16, Header("messages", "Read and answer your phone's SMS here."), both), fill: true); Open(null); Say("", "");
    }
    public override void Shown() { if (!_first) Load(); }
    public override void Tick() { if (_first || _of != Hub.Phone || _since.Elapsed.TotalSeconds > 20) { _first = false; Load(); } }

    async void Load()
    {
        if (_of != Hub.Phone) { _of = Hub.Phone; _all = []; _asked++; _loading = false; Open(null); } else if (_loading) return;      // never one phone's chats under another's name
        _since.Restart(); if (Hub.Phone == null) { Say("No phone connected", "Connect a phone to see its messages."); return; }
        int me = ++_asked; _loading = true; var a = await Hub.Ask("GET", "sms/threads"); if (me != _asked) return; _loading = false;
        if (a.Got == null) { if (_all.Count == 0 || a.Permission.Length > 0) Say("No messages from the phone", Problem(a), a.Permission); return; }      // a lost connection: keep what's shown
        Say(null, ""); List<Chat> all = [.. (a.Got["threads"] as JsonArray ?? []).OfType<JsonObject>().Select(t => new Chat((long)t.Num("id"), t.Str("address"), t.Str("name"), t.Str("text"), At(t), t.Bool("mine"), (int)t.Num("unread")))];
        if (all.Count == 0 || !all.SequenceEqual(_all)) { _all = all; Fill(); } if (_open is { New: false }) LoadChat();
    }
    static DateTime At(JsonObject m) => DateTimeOffset.FromUnixTimeMilliseconds((long)m.Num("date")).LocalDateTime;
    static string Problem(Hub.Answer a) => a.Problem == "Unknown request" ? "Update PhoneLink on the phone: SMS chats need phone app 1.11 or newer." : a.Problem;
    async void LoadChat()
    {
        var c = _open!; var a = await Hub.Ask("GET", "sms/messages", $"&thread={c.Id}"); if (_open != c) return;
        if (a.Got == null) { if (_shown == null) Middle(Problem(a)); return; }
        var now = a.Got.ToJsonString(); if (now == _shown) return; _shown = now; var all = (a.Got["messages"] as JsonArray ?? []).OfType<JsonObject>().ToList();
        Middle(all.Count > 0 ? "" : "No text messages here. Pictures and group chats stay on the phone."); DateTime? day = null;
        foreach (var m in all)
        {
            var t = At(m); if (t.Date != day) { day = t.Date; _bubbles.Children.Add(Ui.Overline(t.ToString("dddd, d MMMM yyyy")).At(0, 10, 0, 6).Centre()); }
            bool mine = m.Bool("mine"); var words = new TextBox { Text = m.Str("text"), IsReadOnly = true, TextWrapping = TextWrapping.Wrap, BorderThickness = new Thickness(0), Background = Brushes.Transparent, Padding = new Thickness(0), MinHeight = 0, FontSize = 14, IsTabStop = false, Template = Bare };
            var time = Ui.Dim(t.ToString("HH:mm") + (m.Bool("failed") ? " · not sent" : ""), size: 11); if (mine) { words.Foreground = Brushes.White; time.Foreground = Brushes.White; time.Opacity = 0.75; } else words.SetResourceReference(Control.ForegroundProperty, "text");
            var b = new Round { Max = 18, Padding = new Thickness(14, 8, 14, 8), Child = Ui.Col(2, words, time), MaxWidth = 460, Margin = new Thickness(0, 3, 0, 3), HorizontalAlignment = mine ? HorizontalAlignment.Right : HorizontalAlignment.Left }.Fill(mine ? "accent" : "surface_alt"); _bubbles.Children.Add(b);
        }
        _ = Dispatcher.BeginInvoke(System.Windows.Threading.DispatcherPriority.Background, _scroll.ScrollToEnd);
    }
    /// <summary>A text box without its box: only so that the words can be selected.</summary>
    static readonly ControlTemplate Bare = new(typeof(TextBox)) { VisualTree = new FrameworkElementFactory(typeof(ScrollViewer), "PART_ContentHost") };

    void Say(string? title, string text, string permission = "")
    {
        _notice.Show(title != null); _chats.Show(title == null); if (title == null) return;
        _notice.Child = title.Length == 0 ? null : Ui.Empty("mail-unread", title, text, permission.Length > 0 ? Ui.Button("Ask the phone for SMS access", "phone", "primary", () => Hub.AskPermission(permission)) : null);
    }
    void Fill()
    {
        _list.Children.Clear(); var q = _find.Text.Trim(); var some = _all.Where(c => $"{c.Name} {c.Address} {c.Text}".Contains(q, StringComparison.CurrentCultureIgnoreCase)).ToList();
        foreach (var c in some)
        {
            var name = Ui.Text(c.Title, 14, c.Unread > 0); name.TextTrimming = TextTrimming.CharacterEllipsis; var text = Ui.Dim((c.Mine ? "You: " : "") + string.Join(" ", c.Text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries)), size: 12.5); text.TextTrimming = TextTrimming.CharacterEllipsis;
            var top = c.Unread > 0 ? Ui.Columns(6, ("*", name), ("auto", Ui.Pill($"{c.Unread}", "accent")), ("auto", Ui.Dim(Chats.When(c.When, DateTime.Now), size: 12))) : Ui.Columns(6, ("*", name), ("auto", Ui.Dim(Chats.When(c.When, DateTime.Now), size: 12)));
            var row = new Round { Max = 14, Padding = new Thickness(12, 9, 12, 9), Child = Ui.Col(2, top, text) }; if (_open?.Id == c.Id) row.Fill("accent_soft"); var b = Ui.Plain(row, "row", () => Open(c), c.Title); b.HorizontalContentAlignment = HorizontalAlignment.Stretch; b.Padding = new Thickness(0); _list.Children.Add(b);
        }
        if (some.Count == 0) _list.Children.Add(Ui.Empty("mail-unread", "No chats", "SMS on the phone appear here."));
    }
    void New() { Open(new(-1, "", "", "", default, false, 0)); _number.Focus(); }
    void Open(Chat? c)
    {
        _open = c; _shown = null; bool fresh = c?.New == true; _number.Show(fresh); _number.Text = ""; _text.Text = ""; _title.Text = c == null ? "" : fresh ? "To" : c.Title; _title.ToolTip = c?.Address; _write.Show(c != null && (fresh || Chats.CanAnswer(c.Address)));
        Middle(c == null ? "Choose a chat" : fresh ? "" : "Loading…"); Fill(); if (c != null && !fresh) { LoadChat(); _text.Focus(); }
    }
    void Middle(string text) { _bubbles.Children.Clear(); if (text.Length > 0) { var t = Ui.Dim(text, true); t.TextAlignment = TextAlignment.Center; _bubbles.Children.Add(t.At(0, 40, 0, 0)); } }

    async void Send()
    {
        var text = _text.Text.Trim(); if (text.Length == 0 || _sending || _open is not { } c) return; var to = c.New ? _number.Text.Trim() : c.Address;
        if (!Chats.CanAnswer(to)) { Win.Toast("Type a phone number first"); return; }
        _sending = true; _send.IsEnabled = false; var a = await Hub.Ask("POST", "sms/send", send: new JsonObject { ["address"] = to, ["text"] = text }); _sending = false; _send.IsEnabled = true;
        if (a.Got == null) { Win.Toast(Problem(a)); return; }      // the text stays in the box; never sent twice by itself
        Win.Toast("Sent"); if (_open == c) { _text.Text = ""; if (c.New) Open(null); } Load();
    }
}
