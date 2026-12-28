using System.Globalization;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using PhoneLink.Core;

namespace PhoneLinkApp;

/// <summary>The phone's calendar and this computer's own, together.</summary>
public sealed class CalendarPage : Page
{
    static readonly (string Text, int Minutes)[] Reminders = [("No reminder", -1), ("At start", 0), ("5 minutes before", 5), ("15 minutes before", 15), ("30 minutes before", 30), ("1 hour before", 60), ("1 day before", 1440)];
    const string Form = "yyyy-MM-dd HH:mm";
    sealed record Item(string? Pc, long Phone, string Title, DateTime Start, DateTime? End, string Place, string Calendar, int Reminder, bool AllDay, bool Repeats);
    readonly TextBlock _head = Ui.Section("New event"), _state = Ui.Dim("", true).At(22, 0, 22, 6); readonly ComboBox _where, _remind; readonly TextBox _title, _start, _end, _place; readonly Button _save, _cancel; readonly StackPanel _list = new() { Margin = new Thickness(8, 0, 8, 10) };
    List<Item> _phone = []; string _problem = "", _permission = "", _find = ""; Item? _edit; int _asked; PhoneConnection? _of; bool _first = true; int _reminderWas;

    public CalendarPage(MainWindow w) : base(w)
    {
        _where = Ui.Choice(["On the phone", "On this computer"], 0, _ => { }, 170); _remind = Ui.Choice(Reminders.Select(r => r.Text), 3, _ => { }, 180);
        _title = Ui.Field("Title", enter: Save); _start = Ui.Field("Start  YYYY-MM-DD HH:MM", enter: Save); _end = Ui.Field("End (optional)", enter: Save); _place = Ui.Field("Location", enter: Save);
        _save = Ui.Button("Add event", null, "primary", Save); _cancel = Ui.Button("Cancel", null, "flat", Clear); _cancel.Show(false);
        var form = Ui.Card(Ui.Col(10, Ui.Columns(8, ("*", _head), ("auto", Ui.Dim("Save")), ("auto", _where)), Ui.Columns(8, ("*", _title), ("210", _start), ("180", _end)), Ui.Columns(8, ("*", _place), ("auto", _remind), ("auto", _cancel), ("auto", _save))));
        var find = Ui.Field("Search events"); find.Width = 200; find.TextChanged += (_, _) => { _find = find.Text.Trim(); Fill(); };
        Put(Ui.Top(16, Header("calendar", "Your phone's calendar and this computer's, in one place."), form, Ui.Panel("Upcoming and recent", Ui.Row(6, find, Ui.Button(null, "view-refresh", "flat", Load, "Refresh")), _state, Ui.Scroll(_list))), fill: true);
    }
    public override void Shown() { if (!_first) Load(); }
    public override void Tick() { if (!_first && _of == Hub.Phone) return; _first = false; _of = Hub.Phone; Load(); }

    async void Load()
    {
        int me = ++_asked; if (Hub.Phone == null) { _phone = []; _problem = "Connect a phone to see its calendar."; _permission = ""; Fill(); return; }
        long At(int days) => DateTimeOffset.Now.AddDays(days).ToUnixTimeMilliseconds(); var a = await Hub.Ask("GET", "calendar/events", $"&from={At(-14)}&to={At(120)}"); if (me != _asked) return;
        _problem = a.Problem; _permission = a.Permission; _phone = [.. (a.Got?["events"] as JsonArray ?? []).OfType<JsonObject>().Select(e =>
        {
            bool all = e.Bool("all_day"); DateTime Of(string k) { var t = DateTimeOffset.FromUnixTimeMilliseconds((long)e.Num(k)); return all ? DateTime.SpecifyKind(t.UtcDateTime, DateTimeKind.Unspecified) : t.LocalDateTime; }       // whole days are kept in UTC
            return new Item(null, (long)e.Num("id"), e.Str("title") is { Length: > 0 } t ? t : "(no title)", Of("start"), e.Num("end") > 0 ? Of("end") : null, e.Str("location"), e.Str("calendar") is { Length: > 0 } c ? c : "Phone", 15, all, e.Bool("recurring"));
        })];
        Fill();
    }

    void Fill()
    {
        _state.Text = _problem.Length > 0 ? _problem : _phone.Count > 0 ? $"{_phone.Count} event{(_phone.Count == 1 ? "" : "s")} from the phone" : ""; _state.Show(_state.Text.Length > 0);
        var all = Hub.Sync.Calendar.All.Select(e => new Item(e.Id, 0, e.Title, e.Start, e.End, e.Location, "This computer", e.Reminder, false, false)).Concat(_phone)
            .Where(i => $"{i.Title} {i.Place} {i.Calendar}".Contains(_find, StringComparison.CurrentCultureIgnoreCase)).OrderBy(i => i.Start).ToList();
        _list.Children.Clear(); var ask = _permission.Length > 0 ? Ui.Button("Ask the phone for calendar access", "phone", "primary", () => Hub.AskPermission(_permission)) : null;
        if (all.Count == 0) { _list.Children.Add(Ui.Empty("x-office-calendar", "No events", "Add one above, on the phone or on this computer.", ask)); return; }
        if (ask != null) _list.Children.Add(ask.At(14, 4, 14, 6).Left()); DateTime? day = null;
        foreach (var i in all)
        {
            if (i.Start.Date != day) { day = i.Start.Date; _list.Children.Add(Ui.Overline(i.Start.ToString("dddd, d MMMM yyyy").ToUpper()).At(14, 12, 0, 4)); }
            var when = i.AllDay ? "All day" : $"{i.Start:HH:mm}{(i.End is { } e ? $" – {e:HH:mm}" : "")}"; var act = Ui.Row(2, Ui.Pill(i.Pc == null ? "Phone" : "PC", i.Pc == null ? "accent" : "off"));
            if (!i.Repeats) act.Add(Ui.Button(null, "document-edit", "flat", () => Edit(i), "Edit"), 6); act.Add(Ui.Button(null, "user-trash", "flat", () => Delete(i), "Delete"));
            _list.Children.Add(Ui.ListRow(i.Title, $"{when} · {i.Calendar}{(i.Place.Length > 0 ? $" · {i.Place}" : "")}{(i.Repeats ? " · repeats (edit on the phone)" : "")}", "x-office-calendar", i.Pc == null ? "accent" : "good", act));
        }
    }

    void Edit(Item i)
    {
        _edit = i; _head.Text = i.Pc == null ? "Edit event on the phone" : "Edit event on this computer"; _title.Text = i.Title; _start.Text = i.Start.ToString(Form, CultureInfo.InvariantCulture); _end.Text = i.End?.ToString(Form, CultureInfo.InvariantCulture) ?? ""; _place.Text = i.Place;
        _remind.SelectedIndex = _reminderWas = Math.Max(0, Array.FindIndex(Reminders, r => r.Minutes == i.Reminder)); ((TextBlock)_save.Content).Text = "Save changes"; _cancel.Show(true); _where.SelectedIndex = i.Pc == null ? 0 : 1; _where.IsEnabled = false; _title.Focus();
    }
    void Clear() { _edit = null; _head.Text = "New event"; ((TextBlock)_save.Content).Text = "Add event"; _cancel.Show(false); _where.IsEnabled = true; foreach (var f in new[] { _title, _start, _end, _place }) f.Text = ""; }

    async void Save()
    {
        string title = _title.Text.Trim(), place = _place.Text.Trim(); if (title.Length == 0 || _start.Text.Trim().Length == 0) { Win.Toast("A title and start time are required"); return; }
        static bool Read(string t, out DateTime d) => DateTime.TryParseExact(t.Trim(), Form, CultureInfo.InvariantCulture, DateTimeStyles.None, out d); bool ends = _end.Text.Trim().Length > 0; var end = default(DateTime);
        if (!Read(_start.Text, out var start) || ends && !Read(_end.Text, out end)) { Win.Toast("Use YYYY-MM-DD HH:MM for times"); return; }
        if (!ends) end = start.AddHours(1); if (end < start) { Win.Toast("The end is before the start"); return; }
        int minutes = Reminders[_remind.SelectedIndex].Minutes; var edit = _edit;
        if (_where.SelectedIndex == 1)
        {
            try { Hub.Sync.Calendar.Put(new(edit?.Pc ?? Guid.NewGuid().ToString("N"), title, start, ends ? end : null, place, minutes)); } catch (Exception e) when (e is System.IO.IOException or UnauthorizedAccessException) { Win.Toast($"Could not save: {e.Message}"); return; }
            Clear(); Fill(); Win.Toast(edit == null ? "Event created" : "Event updated"); return;
        }
        if (Hub.Phone == null) { Win.Toast("Connect a phone first"); return; }
        long Ms(DateTime d) => new DateTimeOffset(d).ToUnixTimeMilliseconds(); long from = Ms(start), to = Ms(end);
        if (edit?.AllDay == true) { DateTime a = DateTime.SpecifyKind(start.Date, DateTimeKind.Utc), b = DateTime.SpecifyKind(end.Date, DateTimeKind.Utc); from = Ms(a); to = Ms(b > a ? b : a.AddDays(1)); }
        var send = new JsonObject { ["title"] = title, ["start"] = from, ["end"] = to, ["location"] = place }; if (edit == null || _remind.SelectedIndex != _reminderWas) send["reminder_minutes"] = minutes; _save.IsEnabled = false;
        var r = await Hub.Ask("POST", edit == null ? "calendar/create" : "calendar/update", edit == null ? "" : $"&id={edit.Phone}", send); _save.IsEnabled = true; if (r.Permission.Length > 0) { _permission = r.Permission; Fill(); }
        Win.Toast(r.Problem.Length > 0 ? r.Problem : "Saved on the phone"); if (r.Problem.Length == 0) { Clear(); Load(); }
    }
    async void Delete(Item i)
    {
        if (!Win.Confirm("Delete this event?", $"It is removed from {(i.Pc == null ? "the phone's" : "this computer's")} calendar.{(i.Repeats ? " All its repeats go too." : "")}", "Delete")) return; if (_edit == i) Clear();
        if (i.Pc != null) { Hub.Sync.Calendar.Remove(i.Pc); Fill(); Win.Toast("Event deleted"); return; }
        var r = await Hub.Ask("POST", "calendar/delete", $"&id={i.Phone}", []); Win.Toast(r.Problem.Length > 0 ? r.Problem : "Deleted on the phone"); Load();
    }
}
