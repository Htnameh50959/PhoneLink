using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace PhoneLinkApp;

/// <summary>The phone, the features, and what happened last.</summary>
public sealed class HomePage : Page
{
    readonly Ui.PhoneArt _art = new(176, 352, "PhoneLink"); readonly TextBlock _name = Ui.Text("", 23, true).Wrap(true), _state = Ui.Dim("", true).Wrap(true), _day = Ui.Overline(""), _hello = Ui.Title(""), _trusted = Ui.Dim("", true).At(18, 4, 14, 16);
    readonly StackPanel _pills = Ui.Row(6), _activity = new() { Margin = new Thickness(6, 0, 6, 8) }, _devices = new() { Margin = new Thickness(6, 0, 6, 4) }; readonly TextBlock _battery, _signal, _sync; readonly Button _main, _open, _send; readonly Grid _lower = new(); readonly Round _recent, _mine; string _shown = "", _notes = "?";
    public HomePage(MainWindow w) : base(w)
    {
        (var b, _battery) = Ui.StatCell("Battery", "—"); (var s, _signal) = Ui.StatCell("Signal", "—"); (var l, _sync) = Ui.StatCell("Last sync", "Never");
        _main = Ui.Button("Pair a device", "list-add", "primary", () => { if (Hub.Phone != null) Hub.ShowPhoneScreen(); else Win.Pair(); }); _open = Ui.Button("Open device", "window-new", "soft", () => { if (Hub.Phone is { } p) DeviceWindow.Open(Hub, p.Address, p.Name); else Win.Go("devices"); }); _send = Ui.Button("Send files", "document-send", "soft", Win.PickFiles); foreach (var x in new[] { _open, _send }) x.Padding = new Thickness(8, 9, 8, 9);
        var stage = new Round { Max = 22, Width = 316, Padding = new Thickness(22, 28, 22, 22), VerticalAlignment = VerticalAlignment.Top, Child = Ui.Col(12, _art, _name.At(top: 8), _state, _pills.Centre(), Ui.Columns(8, ("*", b), ("*", s), ("*", l)).At(top: 4), _main.At(top: 6), Ui.Columns(8, ("*", _open), ("*", _send))) }.Fill("surface");

        var links = Ui.Row(8, Ui.Button("Pair a device", "list-add", "soft", Win.Pair), Ui.Button("Manage devices", "bluetooth-active", "soft", () => Win.Go("devices"))); links.VerticalAlignment = VerticalAlignment.Center;
        var head = Ui.Columns(14, ("*", Ui.Col(2, _day, _hello, Ui.Dim("Your phone and this computer, working as one.", true, 14))), ("auto", links)).At(top: 4);
        var more = Ui.Columns(8, ("*", Ui.Section("Features")), ("auto", Ui.Button("All features ›", null, "flat", () => Win.Go("apps"))));
        var grid = Ui.Tiles(150, 4, Features.Home.Select(id => Features.All[id]).Select(f => Ui.FeatureTile(f.Title, f.Text, f.Icon, f.Hue, () => Win.Go(f.Id))));
        _recent = Ui.Panel("Recent activity", Ui.Button("See all", null, "flat", () => Win.Go("notifications")), _activity); _mine = Ui.Panel("My devices", null, _devices, _trusted);
        _lower.Children.Add(_recent); _lower.Children.Add(_mine);
        Put(Ui.Columns(26, ("auto", stage), ("*", Ui.Col(20, head, more, grid, _lower))), widest: 1320);
    }
    public override void Compact(bool on)
    {
        _lower.ColumnDefinitions.Clear(); _lower.RowDefinitions.Clear();
        if (on) { _lower.RowDefinitions.Add(new() { Height = GridLength.Auto }); _lower.RowDefinitions.Add(new() { Height = GridLength.Auto }); Grid.SetColumn(_mine, 0); Grid.SetRow(_mine, 1); _mine.Margin = new Thickness(0, 18, 0, 0); }
        else { _lower.ColumnDefinitions.Add(new()); _lower.ColumnDefinitions.Add(new() { Width = new GridLength(318) }); Grid.SetRow(_mine, 0); Grid.SetColumn(_mine, 1); _mine.Margin = new Thickness(18, 0, 0, 0); }
    }
    public override void Tick()
    {
        var p = Hub.Phone; int hour = DateTime.Now.Hour; _day.Text = DateTime.Now.ToString("dddd, dd MMMM").ToUpper(); _hello.Text = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
        _sync.Text = Hub.Notes.Count > 0 ? Ui.When(Hub.Notes[0].At) : "Never"; var battery = Hub.Battery is { } n ? $"{n}%" : "—"; var trusted = Hub.Trust.Phones;
        var now = $"{p?.Address}{p?.Name}{battery}{Hub.Charging}{Hub.Signal}{Hub.Hotspot}{Hub.BluetoothProblem}{string.Join(",", Hub.Phones.Select(x => x.Address))}{trusted.Count}";
        if (now != _shown)
        {
            _shown = now; bool on = p != null; _art.Online = on; _art.Caption = !on ? "Not connected" : battery == "—" ? "Linked" : $"Linked · {battery}"; _name.Text = p?.Name ?? "No phone connected"; _battery.Text = battery; _signal.Text = Hub.Signal.Length > 0 ? $"{Hub.Signal} / 4" : "—";
            _state.Text = on ? Hub.Route(p) : Hub.BluetoothProblem.Length > 0 ? Hub.BluetoothProblem : "Open PhoneLink on your phone and pair once; it reconnects by itself after that."; _main.Set(on ? "Mirror phone screen" : "Pair a device", on ? "phone" : "list-add"); _open.IsEnabled = _send.IsEnabled = on;
            _pills.Children.Clear(); _pills.Add(on ? Ui.Pill("Connected") : Ui.Pill("Waiting", "warn")); if (Hub.Charging) _pills.Add(Ui.Pill("Charging", "accent"), 6); if (Hub.Hotspot) _pills.Add(Ui.Pill("Hotspot", "accent"), 6);
            _devices.Children.Clear(); foreach (var x in Hub.Phones) _devices.Children.Add(Ui.ListRow(x.Name, Hub.Route(x) + (Hub.StatusOf(x) is { } st && st["battery"] != null ? $" · {st["battery"]}%" : ""), Ui.HueIcon("phone", "blue", 36, 17), Ui.Dot()));
            if (!on) _devices.Children.Add(Ui.ListRow("This computer", "Waiting for a paired phone", Ui.HueIcon("computer", "indigo", 36, 17), Ui.Dot("warn")));
            _trusted.Text = trusted.Count == 0 ? "No trusted phone yet: pair once to enable reconnection" : $"{trusted.Count} trusted phone{(trusted.Count == 1 ? " reconnects" : "s reconnect")} automatically";
        }
        var notes = Hub.Notes.Count + "/" + (Hub.Notes.Count > 0 ? Hub.Notes[0].At.Ticks : 0) + DateTime.Now.ToString("HHmm"); if (notes == _notes) return; _notes = notes; _activity.Children.Clear();
        if (Hub.Notes.Count == 0) _activity.Children.Add(Ui.Empty("mail-unread", "No activity yet", "Notifications from your phone show up here."));
        foreach (var x in Hub.Notes.Take(6)) _activity.Children.Add(Ui.ListRow(x.Title, x.Text.ReplaceLineEndings(" "), Ui.HueIcon("preferences-system-notifications", "pink", 34, 16), Ui.Dim(Ui.When(x.At))));
    }
}

/// <summary>Every feature as a tile.</summary>
public sealed class AppsPage : Page
{
    public AppsPage(MainWindow w) : base(w)
    {
        var all = Ui.Col(0, Ui.PageHeader("All features", "Everything PhoneLink can do with your phone.", "view-app-grid", "indigo"));
        foreach (var (group, items) in Features.Groups) { all.Add(Ui.Row(10, Ui.Section(group), Ui.Pill(items.Length.ToString(), "accent")), 26); all.Add(Ui.Tiles(170, 5, items.Select(f => Ui.FeatureTile(f.Title, f.Text, f.Icon, f.Hue, () => Win.Go(f.Id)))), 14); }
        Put(all, widest: 1320);
    }
}

