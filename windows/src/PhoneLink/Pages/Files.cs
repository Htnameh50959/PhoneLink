using System.Collections.Concurrent;
using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Microsoft.Win32;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>What the transfers panel shows, on both views of the Files page.</summary>
sealed class JobList : StackPanel
{
    readonly Hub _hub; readonly Dictionary<Batch, (Ui.Bar Bar, TextBlock Text, Round Row)> _rows = []; string _shown = "?";
    public JobList(Hub hub) => _hub = hub;
    static string Line(Batch b, bool paused)
    {
        double secs = Math.Max(.2, (DateTime.UtcNow - b.Started).TotalSeconds), speed = b.Done / secs; var left = speed > 0 && b.Total > b.Done ? TimeSpan.FromSeconds((b.Total - b.Done) / speed) : TimeSpan.Zero;
        return b.Failed ? b.Error : b.Finished ? $"{(b.Sending ? "Sent" : "Received")} · {Ui.Size(b.Total)}" : paused && b.Sending && !b.Direct ? "Paused" : $"{(b.Total > 0 ? 100.0 * b.Done / b.Total : 0):0}% · {Ui.Size(speed)}/s{(left.TotalSeconds >= 2 ? $" · {(left.TotalMinutes < 1 ? $"{left.TotalSeconds:0} s" : $"{left.TotalMinutes:0} min")} left" : "")}";
    }
    public void Tick()
    {
        var now = string.Join("|", _hub.Jobs.Select(j => $"{j.GetHashCode()}{j.Finished}")) + _hub.Files.Paused; if (now != _shown) { _shown = now; Fill(); }
        foreach (var (b, r) in _rows) { r.Bar.Value = b.Finished && !b.Failed ? 1 : b.Total > 0 ? (double)b.Done / b.Total : 0; r.Text.Text = Line(b, _hub.Files.Paused); }
    }
    void Fill()
    {
        Children.Clear(); _rows.Clear(); if (_hub.Jobs.Count == 0) { Children.Add(Ui.Dim("No transfer running").At(18, 0, 14)); Children.Add(Ui.Dim("Send files with the button above, or share from the phone. You can also drop files on this window.", true).At(18, 4, 14, 8)); return; }
        foreach (var b in _hub.Jobs)
        {
            var bar = new Ui.Bar(); var text = Ui.Dim("", true, 12.5); var name = Ui.Text(b.Files == 1 && b.Current.Length > 0 ? b.Current : b.Files == 1 ? "1 file" : $"{b.Files} files"); var side = Ui.Row(0);
            if (!b.Finished && b.Sending && !b.Direct) side.Children.Add(Ui.Button(null, _hub.Files.Paused ? "media-playback-start" : "media-playback-pause", "flat", () => _hub.Pause(!_hub.Files.Paused), _hub.Files.Paused ? "Resume" : "Pause"));
            if (!b.Finished) side.Children.Add(Ui.Button(null, "window-close", "flat", () => _hub.StopTransfer(b), "Cancel transfer")); else if (b.Saved.Length > 0) side.Children.Add(Ui.Button(null, "folder-open", "flat", () => AppHost.ShowInFolder(b.Saved), "Show in folder"));
            var row = new Round { Max = 16, Padding = new Thickness(12, 9, 8, 9), Child = Ui.Columns(10, ("auto", Ui.IconTile(b.Failed ? "dialog-error" : b.Sending ? "document-send" : "folder-download", b.Failed ? "error" : "accent", 17)), ("*", Ui.Col(3, name, bar.Show(!b.Finished), text)), ("auto", side)) }; Children.Add(row); _rows[b] = (bar, text, row);
        }
    }
}

public sealed class FilesPage : Page
{
    static readonly (string Path, string Name, string Icon)[] Places = [("", "Internal storage", "drive-harddisk"), ("Download", "Downloads", "folder-download"), ("Documents", "Documents", "folder-documents"), ("DCIM/Camera", "Camera", "camera-photo"), ("Pictures", "Pictures", "folder-pictures"), ("Movies", "Videos", "folder-videos"), ("Music", "Audio", "folder-music")];
    static readonly (string Key, string Name, string Icon)[] Kinds = [("all", "All files", "folder"), ("photo", "Photos", "emblem-photos"), ("video", "Videos", "video-x-generic"), ("audio", "Audio", "audio-x-generic"), ("document", "Documents", "x-office-document")];
    sealed record Entry(string Name, bool Dir, long Size, DateTime At, int Items);
    static string IconOf(string name) => Ui.KindOf(name) switch { "photo" => "image-x-generic", "video" => "video-x-generic", "audio" => "audio-x-generic", _ => "text-x-generic" };
    static string HueOf(string name) => Ui.KindOf(name) switch { "photo" => "green", "video" => "red", "audio" => "purple", _ => "blue" };

    readonly FrameworkElement _phone, _here; readonly JobList _jobs1, _jobs2; bool _received;
    // the phone's storage
    string _path = "", _find = ""; int _sort; bool _busy; PhoneConnection? _of; List<Entry> _all = []; readonly HashSet<string> _picked = []; readonly StackPanel _crumbs = new() { Orientation = Orientation.Horizontal }; readonly Border _banner = new(); readonly ItemsControl _list; readonly Border _empty = new(); readonly Button _up; readonly TextBlock _count = Ui.Dim(""), _space = Ui.Dim("", true); readonly Ui.Bar _meter = new(); readonly Dictionary<string, Button> _do = [];
    // what it sent here
    readonly StackPanel _kinds = new() { Margin = new Thickness(6, 0, 6, 10) }, _usage = new() { Margin = new Thickness(6, 0, 6, 10) }; readonly ItemsControl _got; readonly Border _gotEmpty = new(); string _kind = "all", _gotFind = "", _gotSig = "?"; int _gotSort; DateTime _looked;

    public FilesPage(MainWindow w) : base(w)
    {
        _jobs1 = new JobList(Hub); _jobs2 = new JobList(Hub); _list = Ui.List<Entry>(Row); _list.Margin = new Thickness(6); _got = Ui.List<FileInfo>(GotRow);
        _up = Ui.Button(null, "go-up", "flat", () => Open(_path.Contains('/') ? _path[.._path.LastIndexOf('/')] : ""), "Up one folder"); _phone = Phone(); _here = Received().Show(false);
        var tabs = Ui.Segments([("Phone storage", "phone"), ("Received on this PC", "folder-download")], 0, i => { _received = i == 1; _phone.Show(i == 0); _here.Show(i == 1); Shown(); });
        Put(Ui.Top(14, Header("files", "Browse and manage the phone's storage, and everything it has sent here.", Ui.Button("Send files to phone", "document-send", "primary", Win.PickFiles)), tabs, new Grid { Children = { _phone, _here } }), fill: true);
    }
    Round Transfers(JobList jobs) => Ui.Panel("Transfers", Ui.Button(null, "edit-clear-all", "flat", Hub.ClearJobs, "Clear finished"), Ui.Scroll(jobs).At(4, 0, 4, 8));
    static Round Bar(params (string, UIElement)[] all) => new Round { Max = 24, Padding = new Thickness(8, 6, 8, 6), Child = Ui.Columns(6, all) }.Fill("surface");

    // ------------------------------------------------------------ the phone's storage --
    FrameworkElement Phone()
    {
        var find = Ui.Field("Filter this folder"); find.TextChanged += (_, _) => { _find = find.Text.Trim(); Fill(); };
        var bar = Bar(("auto", _up), ("*", new ScrollViewer { Content = _crumbs, HorizontalScrollBarVisibility = ScrollBarVisibility.Hidden, VerticalScrollBarVisibility = ScrollBarVisibility.Disabled, VerticalAlignment = VerticalAlignment.Center, Focusable = false }), ("190", find), ("120", Ui.Choice(["Name", "Newest", "Largest"], 0, i => { _sort = i; Fill(); }).Tip("Sort")), ("auto", Ui.Button(null, "view-refresh", "flat", () => Open(_path), "Refresh")));
        var acts = new WrapPanel(); void Act(string key, string text, string icon, Action run) { var b = _do[key] = Ui.Button(text, icon, "flat", run); b.Margin = new Thickness(0, 0, 4, 0); acts.Children.Add(b); }
        Act("upload", "Upload files", "document-send", () => { var d = new OpenFileDialog { Multiselect = true, Title = "Upload to the phone" }; if (d.ShowDialog(Win) == true) Upload(d.FileNames); }); Act("download", "Download", "folder-download", Download); Act("mkdir", "New folder", "list-add", async () => { if (Win.Prompt("New folder", "", "Create", hint: "Name") is { } n) await Change("files/mkdir", $"&path={E(_path)}&name={E(n)}"); });
        Act("rename", "Rename", "document-edit", async () => { if (_picked.Count == 1 && _picked.First() is var old && Win.Prompt("Rename", "", "Rename", old) is { } n && n != old) await Change("files/rename", $"&path={E(Join(old))}&name={E(n)}"); }); Act("delete", "Delete", "user-trash", Delete); Act("all", "Select all", "edit-select-all", () => { var v = Visible_().Select(e => e.Name).ToList(); if (v.All(_picked.Contains)) _picked.Clear(); else _picked.UnionWith(v); Fill(); });
        var places = new StackPanel { Margin = new Thickness(6, 0, 6, 0) }; foreach (var (path, name, icon) in Places) places.Children.Add(Ui.Plain(Ui.Columns(10, ("auto", new Icon(icon, 16)), ("*", Ui.Text(name))), "row", () => Open(path)));
        var list = new Round { Max = 18, Child = new Grid { Children = { _list, _empty } }, AllowDrop = true, Background = Brushes.White }.Fill("surface"); list.Drop += (_, e) => { if (Hub.Phone != null && e.Data.GetData(DataFormats.FileDrop) is string[] f) { e.Handled = true; Upload(f); } };
        return Ui.Top(12, bar, Ui.Columns(6, ("*", acts), ("auto", _count)), _banner, Ui.Columns(14, ("210", Ui.Panel("Phone", null, places, _space.At(20, 10, 14, 6), _meter.At(20, 0, 20, 16)).Also(p => p.VerticalAlignment = VerticalAlignment.Top)), ("*", list), ("300", Transfers(_jobs1))));
    }
    static string E(string s) => Uri.EscapeDataString(s);
    string Join(string name) => _path.Length == 0 ? name : _path + "/" + name;
    IEnumerable<Entry> Visible_() { var v = _all.Where(e => e.Name.Contains(_find, StringComparison.CurrentCultureIgnoreCase)).OrderBy(e => !e.Dir); return _sort switch { 1 => v.ThenByDescending(e => e.At), 2 => v.ThenByDescending(e => e.Size), _ => v.ThenBy(e => e.Name, StringComparer.CurrentCultureIgnoreCase) }; }

    int _asked;
    async void Open(string path)
    {
        int me = ++_asked; if (path != _path) _picked.Clear(); _path = path; _busy = true; Crumbs(); Fill();
        var a = await Hub.Ask("GET", "files/list", "&path=" + E(path)); if (me != _asked) return; _busy = false;
        Banner(a.Problem, a.Permission); _all = a.Got is { } r ? [.. (r["entries"] as JsonArray ?? []).OfType<JsonObject>().Select(e => new Entry(e.Str("name"), e.Bool("dir"), (long)e.Num("size"), DateTimeOffset.FromUnixTimeSeconds((long)e.Num("mtime")).LocalDateTime, e.Int("items")))] : [];
        if (a.Got != null) _path = a.Got.Str("path").Trim('/'); _picked.IntersectWith(_all.Select(e => e.Name)); Crumbs(); Fill();
    }
    void Banner(string text, string permission) => _banner.Child = text.Length == 0 ? null : permission.Length == 0 ? Ui.Alert(text, "error") : Ui.Columns(10, ("*", Ui.Alert(text)), ("auto", Ui.Button("Ask on the phone", "phone", "primary", () => Hub.AskPermission(permission))));
    void Crumbs()
    {
        _crumbs.Children.Clear(); var parts = _path.Split('/', StringSplitOptions.RemoveEmptyEntries);
        for (int i = 0; i <= parts.Length; i++) { var to = string.Join('/', parts[..i]); if (i > 0) _crumbs.Children.Add(Ui.Dim("›")); var b = Ui.Button(i == 0 ? "Phone" : parts[i - 1], null, "flat", () => Open(to)); b.Padding = new Thickness(8, 5, 8, 5); _crumbs.Children.Add(b); }
        _up.IsEnabled = parts.Length > 0;
    }
    void Fill()
    {
        var v = Visible_().ToList(); _list.ItemsSource = v; _empty.Child = v.Count > 0 ? null : _busy ? Ui.Empty("folder", "Loading…", "") : Ui.Empty("folder", Hub.Phone == null ? "No phone" : "Nothing here", Hub.Phone == null ? "Connect a phone to browse its storage." : "Drop files here to upload them to this folder."); Buttons();
    }
    void Buttons() { bool on = Hub.Phone != null; foreach (var (k, b) in _do) b.IsEnabled = on && k switch { "download" or "delete" => _picked.Count > 0, "rename" => _picked.Count == 1, _ => true }; _count.Text = _picked.Count > 0 ? $"{_picked.Count} selected" : ""; }
    UIElement Row(Entry e)
    {
        var c = new CheckBox { IsChecked = _picked.Contains(e.Name), Margin = new Thickness(0, 0, 10, 0) }; System.Windows.Automation.AutomationProperties.SetName(c, e.Name); c.Click += (_, _) => { if (c.IsChecked == true) _picked.Add(e.Name); else _picked.Remove(e.Name); Buttons(); };
        var icon = Ui.HueIcon(e.Dir ? "folder" : IconOf(e.Name), e.Dir ? "orange" : HueOf(e.Name), 34, 17); var r = Ui.ListRow(e.Name, $"{(e.Dir ? $"{e.Items} item{(e.Items == 1 ? "" : "s")}" : Ui.Size(e.Size))} · {e.At:dd MMM yyyy HH:mm}", Ui.Row(0, c, icon), null);
        r.MouseLeftButtonDown += (_, a) => { if (a.ClickCount != 2) return; if (e.Dir) Open(Join(e.Name)); else { Win.Toast($"Downloading {e.Name} to open it…"); _ = Hub.Fetch(Join(e.Name), e.Size, true); } }; return r;
    }
    async Task Change(string what, string query) { var a = await Hub.Ask("POST", what, query); if (a.Problem.Length > 0) { if (a.Permission.Length > 0) Banner(a.Problem, a.Permission); else Win.Toast(a.Problem); return; } Open(_path); }
    async void Upload(string[] paths) { var to = _path; await Hub.Upload([.. paths.SelectMany(p => Directory.Exists(p) ? Directory.EnumerateFiles(p) : [p])], to); if (to == _path) Open(_path); }
    async void Download()
    {
        var some = _all.Where(e => _picked.Contains(e.Name)).ToList(); var at = _path; var files = some.Where(e => !e.Dir).ToList(); if (some.Count > files.Count) Win.Toast("Folders are skipped: open them and choose files"); if (files.Count == 0) return;
        Win.Toast($"Downloading {files.Count} file{(files.Count == 1 ? "" : "s")} to {Set.Folder}"); await Task.WhenAll(files.Select(e => Hub.Fetch(at.Length == 0 ? e.Name : at + "/" + e.Name, e.Size)));
    }
    async void Delete()
    {
        var names = _picked.ToList(); if (names.Count == 0 || !Win.Confirm(names.Count == 1 ? $"Delete {names[0]}?" : $"Delete {names.Count} items?", "They are deleted from the phone for good.", "Delete")) return; var at = _path;
        foreach (var n in names) { var a = await Hub.Ask("POST", "files/delete", $"&path={E(at.Length == 0 ? n : at + "/" + n)}&recursive=1"); if (a.Problem.Length > 0) { Win.Toast($"{n}: {a.Problem}"); break; } }
        if (at == _path) { _picked.Clear(); Open(_path); }
    }

    // ------------------------------------------------------------ received --
    FrameworkElement Received()
    {
        var find = Ui.Field("Search received files"); find.TextChanged += (_, _) => { _gotFind = find.Text.Trim(); Got(true); };
        var bar = Bar(("*", find), ("150", Ui.Choice(["Newest first", "Name", "Largest first"], 0, i => { _gotSort = i; Got(true); }).Tip("Sort")), ("auto", Ui.Button(null, "view-refresh", "flat", () => Got(true), "Refresh")), ("auto", Ui.Button(null, "folder-open", "flat", () => { Directory.CreateDirectory(Set.Folder); AppHost.Open(Set.Folder); }, "Open the received folder")));
        var list = new Round { Max = 18, Padding = new Thickness(6), Child = new Grid { Children = { _got, _gotEmpty } } }.Fill("surface"); var left = Ui.Panel("Library", null, _kinds); left.VerticalAlignment = VerticalAlignment.Top; var usage = Ui.Panel("Received storage", null, _usage);
        var side = new Grid { RowDefinitions = { new(), new() { Height = GridLength.Auto } } }; var t = Transfers(_jobs2); side.Children.Add(t); usage.Margin = new Thickness(0, 14, 0, 0); SetRow(usage, 1); side.Children.Add(usage);
        return Ui.Top(12, bar, Ui.Columns(14, ("210", left), ("*", list), ("300", side)));
    }
    void Got(bool now = false)
    {
        if (!now && DateTime.UtcNow - _looked < TimeSpan.FromSeconds(3)) return; _looked = DateTime.UtcNow; List<FileInfo> all = [];
        try { if (Directory.Exists(Set.Folder)) all = [.. new DirectoryInfo(Set.Folder).EnumerateFiles("*", new EnumerationOptions { RecurseSubdirectories = true, MaxRecursionDepth = 3 }).Where(f => f.Extension != ".part" && f.Name != "desktop.ini").OrderByDescending(f => f.LastWriteTime).Take(3000)]; } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { AppHost.Log($"received files: {e.Message}"); }
        var sig = $"{all.Count}/{(all.Count > 0 ? all[0].FullName + all[0].Length : "")}/{_kind}/{_gotFind}/{_gotSort}"; if (!now && sig == _gotSig) return; _gotSig = sig; var by = all.ToLookup(f => Ui.KindOf(f.Name));
        _kinds.Children.Clear(); foreach (var (key, name, icon) in Kinds) { var b = Ui.Plain(Ui.Columns(10, ("auto", new Icon(icon, 16)), ("*", Ui.Text(name)), ("auto", Ui.Dim((key == "all" ? all.Count : by[key].Count()).ToString()))), "row", () => { _kind = key; Got(true); }); if (key == _kind) b.SetResourceReference(BackgroundProperty, "accent_soft"); _kinds.Children.Add(b); }
        _usage.Children.Clear(); foreach (var (key, name, icon) in Kinds.Skip(1)) if (by[key].Any()) _usage.Children.Add(Ui.ListRow(name, $"{by[key].Count()} file(s) · {Ui.Size(by[key].Sum(f => f.Length))}", icon)); _usage.Children.Add(all.Count == 0 ? Ui.Dim("Nothing received yet").At(14, 0, 0, 6) : Ui.ListRow("Total", $"{all.Count} file(s) · {Ui.Size(all.Sum(f => f.Length))}", "drive-harddisk", "good"));
        var v = all.Where(f => (_kind == "all" || Ui.KindOf(f.Name) == _kind) && f.Name.Contains(_gotFind, StringComparison.CurrentCultureIgnoreCase)); var l = (_gotSort switch { 1 => v.OrderBy(f => f.Name, StringComparer.CurrentCultureIgnoreCase), 2 => v.OrderByDescending(f => f.Length), _ => v }).ToList(); _got.ItemsSource = l;
        _gotEmpty.Child = l.Count > 0 ? null : Ui.Empty("folder-download", "Nothing here yet", "Send a file from the phone with Share → PhoneLink; it appears here as soon as it arrives.");
    }
    UIElement GotRow(FileInfo f)
    {
        var r = Ui.ListRow(f.Name, $"{Ui.Size(f.Exists ? f.Length : 0)} · {Ui.When(f.LastWriteTime)}", Ui.HueIcon(IconOf(f.Name), HueOf(f.Name), 34, 17), Ui.Row(0, Ui.Button(null, "document-open", "flat", () => AppHost.Open(f.FullName), "Open"), Ui.Button(null, "folder-open", "flat", () => AppHost.ShowInFolder(f.FullName), "Show in folder"), Ui.Button(null, "edit-copy", "flat", () => Hub.CopyHere(f.FullName, "Path copied"), "Copy path"),
            Ui.Button(null, "user-trash", "flat", () => { if (!Win.Confirm("Delete this file?", $"{f.Name} is removed from this computer. It stays on the phone.", "Delete")) return; try { File.Delete(f.FullName); Win.Toast($"Deleted {f.Name}"); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { Win.Toast($"Could not delete: {e.Message}"); } Got(true); }, "Delete from this computer")));
        r.MouseLeftButtonDown += (_, a) => { if (a.ClickCount == 2) AppHost.Open(f.FullName); }; return r;
    }

    // ------------------------------------------------------------
    public override void Shown() { if (_received) Got(true); else if (Hub.Phone != null) { Open(_path); Space(); } }
    async void Space() { if ((await Hub.Ask("GET", "status")).Got?["storage"] is not JsonObject s || s.Num("total") <= 0) return; double total = s.Num("total"), used = total - s.Num("free"); _space.Text = $"{Ui.Size(used)} used of {Ui.Size(total)}"; _meter.Value = used / total; }
    public override void Tick()
    {
        (_received ? _jobs2 : _jobs1).Tick(); if (_received) { Got(); return; } if (_of == Hub.Phone && (_of != null || _empty.Child != null)) return;
        _of = Hub.Phone; _path = ""; _all = []; _picked.Clear(); _space.Text = ""; _meter.Show(_of != null); Banner("", ""); Crumbs(); if (_of != null) { Open(""); Space(); } else { _asked++; _busy = false; Fill(); }
    }
}

public sealed class GalleryPage : Page
{
    sealed record Item(string Id, string Kind, string Name, string Album, long Size, DateTime At, int Seconds) { public string Key => Kind + Id; }
    sealed record Strip(string? Month, Item[] Items);
    readonly TextBlock _count = Ui.Dim("").At(18, 14, 0, 4); readonly Border _banner = new(), _empty = new(); readonly ItemsControl _list; readonly ComboBox _album; readonly Button _more, _get; readonly ConcurrentDictionary<string, Task<BitmapSource?>> _thumbs = new(); readonly SemaphoreSlim _four = new(4);
    List<Item> _all = []; int _total, _asked, _across = 5; string _kind = "image", _find = ""; string? _in; bool _filling, _choosing, _busy; readonly HashSet<string> _picked = []; PhoneConnection? _of; bool _first = true;
    public GalleryPage(MainWindow w) : base(w)
    {
        _list = Ui.List<Strip>(Row); _list.Margin = new Thickness(10, 0, 4, 10); _list.SizeChanged += (_, e) => { int n = Math.Max(3, (int)((e.NewSize.Width - 8) / 140)); if (n != _across) { _across = n; Fill(); } };
        _album = Ui.Choice(["All albums"], 0, i => { if (_filling) return; _in = i > 0 ? (string)_album!.SelectedItem : null; Load(true); }, 170); var find = Ui.Field("Search by name"); find.TextChanged += (_, _) => { _find = find.Text.Trim(); Fill(); };
        var choose = Ui.Button(null, "selection-mode", "flat", () => { _choosing = !_choosing; if (!_choosing) _picked.Clear(); Fill(); }, "Select several"); _get = Ui.Button("Download", "folder-download", "flat", Download); _more = Ui.Button("Load more", null, "flat", () => Load(true, true)).Centre().At(bottom: 10);
        var bar = new Round { Max = 24, Padding = new Thickness(8, 6, 8, 6), Child = Ui.Columns(6, ("auto", Ui.Segments([("Photos", null), ("Videos", null)], 0, i => { _kind = i == 0 ? "image" : "video"; _in = null; _picked.Clear(); Load(false); })), ("auto", _album), ("*", find), ("auto", choose), ("auto", _get), ("auto", Ui.Button("Upload", "document-send", "flat", () => { var d = new OpenFileDialog { Multiselect = true, Title = "Add photos or videos to the phone", Filter = "Photos and videos|*.jpg;*.jpeg;*.png;*.webp;*.gif;*.heic;*.bmp;*.mp4;*.mov;*.mkv;*.webm;*.3gp;*.avi" }; if (d.ShowDialog(Win) == true) Upload(d.FileNames); }, "Add photos or videos to the phone")), ("auto", Ui.Button(null, "view-refresh", "flat", () => Load(false), "Refresh"))) }.Fill("surface");
        var inside = new DockPanel(); DockPanel.SetDock(_count, Dock.Top); DockPanel.SetDock(_more, Dock.Bottom); inside.Children.Add(_count); inside.Children.Add(_more); inside.Children.Add(new Grid { Children = { _list, _empty } });
        var panel = new Round { Max = 18, Child = inside, AllowDrop = true }.Fill("surface"); panel.Drop += (_, e) => { if (Hub.Phone != null && e.Data.GetData(DataFormats.FileDrop) is string[] f) { e.Handled = true; Upload(f); } };
        var split = Ui.Columns(16, ("*", panel), ("330", BackupPanel())); Put(Ui.Top(12, Header("gallery", "The photos and videos on your phone."), bar, _banner, split), fill: true); Hub.Sync.Changed += ShowBackup; w.Closed += (_, _) => Hub.Sync.Changed -= ShowBackup;
    }

    readonly StackPanel _backup = new() { Margin = new Thickness(18, 10, 18, 12) }; Button? _now; int _sizing;
    FrameworkElement BackupPanel()
    {
        var s = Set; var folder = Ui.Dim(s.BackupFolder, true, 13);
        var place = new Border { Padding = new Thickness(14, 9, 8, 9), Child = Ui.Columns(6, ("*", Ui.Col(1, Ui.Text("Folder", 14, true), folder)), ("auto", Ui.Button("Change", null, "flat", () => { var d = new OpenFolderDialog { Title = "Backup folder" }; if (d.ShowDialog(Win) == true) { s.BackupFolder = folder.Text = d.FolderName; s.Save(); ShowBackup(); } }))) };
        var rows = Ui.Group("", "", true, Ui.SwitchRow("Back up new photos automatically", "Every 30 minutes while connected, not over the internet", s.Backup, v => { s.Backup = v; s.Save(); }), Ui.SwitchRow("Include videos", "", s.BackupVideos, v => { s.BackupVideos = v; s.Save(); }), place).At(12, 0, 12, 10);
        _now = Ui.Button("Back up now", "emblem-synchronizing", "primary", () => { if (Hub.Sync.Running) { Hub.Sync.Stop(); return; } if (Hub.Phone == null) { Win.Toast("Connect a phone first"); return; } Win.Toast("Backing up new photos…"); _ = Hub.Sync.Backup(); });
        var act = Ui.Row(6, _now, Ui.Button("Open folder", null, "flat", () => { Directory.CreateDirectory(s.BackupFolder); AppHost.Open(s.BackupFolder); })).At(16);
        return Ui.Panel("Photo backup", null, rows, act, Ui.Scroll(_backup));
    }
    async void ShowBackup()
    {
        var y = Hub.Sync; var p = y.Photos; var last = p.Runs.FirstOrDefault(); int me = ++_sizing; _now!.Set(y.Running ? "Stop" : "Back up now", y.Running ? "media-playback-stop" : "emblem-synchronizing");
        static TextBlock Value(string v) => new() { Text = v, TextAlignment = TextAlignment.Right, TextWrapping = TextWrapping.Wrap }; void Line(string k, TextBlock v) => _backup.Children.Add(Ui.Columns(10, ("auto", Ui.Dim(k)), ("*", v)).At(4, 4, 4, 4)); var uses = Value("…");
        _backup.Children.Clear(); Line("Status", Value(y.Running ? "Running now…" : last == null ? "Not run yet" : $"Last run {Ui.When(last.Started)}: {last.Copied} new{(last.Duplicates > 0 ? $", {last.Duplicates} already here" : "")}{(last.Failed > 0 ? $", {last.Failed} failed" : "")}")); Line("Backed up", Value($"{p.Items} items · {Ui.Size(p.Bytes)}")); Line("Folder uses", uses);
        if (last is { Error.Length: > 0 } && last.Error != "Stopped" && !y.Running) _backup.Children.Add(Ui.Dim(last.Error, true).At(4, 4, 4, 4));
        if (last != null) { _backup.Children.Add(Ui.Overline("HISTORY").At(4, 10, 0, 2)); foreach (var r in p.Runs.Take(8)) Line(Ui.When(r.Started), Value($"{r.Copied} new · {Ui.Size(r.Bytes)}{(r.Failed > 0 ? $" · {r.Failed} failed" : "")}")); }
        var folder = Set.BackupFolder; long size = await Task.Run(() => { try { return new DirectoryInfo(folder).EnumerateFiles("*", new EnumerationOptions { RecurseSubdirectories = true, IgnoreInaccessible = true }).Sum(f => f.Length); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return 0L; } }); if (me == _sizing) uses.Text = Ui.Size(size);
    }
    public override void Shown() => ShowBackup();
    async void Upload(string[] paths) { var some = paths.Where(p => Ui.KindOf(p) is "photo" or "video").ToList(); if (some.Count == 0) { Win.Toast("Only photos and videos can go to the phone's gallery"); return; } await Hub.Upload(some, null); Load(false); }
    async void Load(bool keepAlbums, bool more = false)
    {
        int me = ++_asked; if (Hub.Phone == null) { _all = []; Banner("Connect a phone to see its photos.", ""); Fill(); return; } _busy = true; if (!more) { _all = []; Fill(); }
        var a = await Hub.Ask("GET", "media/list", $"&kind={_kind}&offset={(more ? _all.Count : 0)}&limit=120{(_in != null ? "&album=" + Uri.EscapeDataString(_in) : "")}"); if (me != _asked) return; _busy = false; Banner(a.Problem, a.Permission);
        var got = (a.Got?["items"] as JsonArray ?? []).OfType<JsonObject>().Select(i => new Item(i.Str("id"), i.Str("kind"), i.Str("name"), i.Str("album") is { Length: > 0 } b ? b : "Camera", (long)i.Num("size"), DateTimeOffset.FromUnixTimeSeconds((long)(i.Num("taken") is > 0 and var t ? t : i.Num("modified"))).LocalDateTime, i.Int("duration"))).ToList();
        _all = more ? [.. _all, .. got] : got; _total = a.Got?.Int("total", _all.Count) ?? 0; if (!keepAlbums) { _filling = true; _album.ItemsSource = _all.Select(i => i.Album).Distinct().Order().Prepend("All albums").ToList(); _album.SelectedIndex = 0; _filling = false; } Fill();
    }
    void Banner(string text, string permission) => _banner.Child = text.Length == 0 ? null : permission.Length == 0 ? Ui.Alert(text) : Ui.Columns(10, ("*", Ui.Alert(text)), ("auto", Ui.Button("Ask on the phone", "phone", "primary", () => Hub.AskPermission(permission))));
    List<Item> View() => [.. _all.Where(i => i.Name.Contains(_find, StringComparison.CurrentCultureIgnoreCase))];
    void Fill()
    {
        var v = View(); _count.Text = Hub.Phone == null ? "" : $"{_all.Count} of {_total} {(_kind == "image" ? "photos" : "videos")}{(_in != null ? $" in {_in}" : "")}"; var strips = new List<Strip>();
        foreach (var month in v.GroupBy(i => (i.At.Year, i.At.Month))) { bool head = true; foreach (var c in month.Chunk(_across)) { strips.Add(new(head ? c[0].At.ToString("MMMM yyyy") : null, c)); head = false; } }
        _list.ItemsSource = strips; _more.Show(_all.Count < _total && !_busy); if (_total > _all.Count) ((TextBlock)_more.Content).Text = $"Load more ({_total - _all.Count} left)";
        _empty.Child = v.Count > 0 ? null : _busy ? Ui.Empty("emblem-photos", "Loading…", "") : Ui.Empty("emblem-photos", "Nothing to show", "Photos and videos on the phone appear here. Drop files here to add them to the phone."); Buttons();
    }
    void Buttons() { _get.IsEnabled = _all.Count > 0 && (_picked.Count > 0 || !_choosing); _get.Set(_picked.Count > 0 ? $"Download {_picked.Count}" : _choosing ? "Download" : "Download all shown", "folder-download"); }
    UIElement Row(Strip s)
    {
        var g = new System.Windows.Controls.Primitives.UniformGrid { Rows = 1, Columns = _across }; foreach (var i in s.Items) g.Children.Add(Tile(i));
        return s.Month == null ? g : Ui.Col(6, Ui.Section(s.Month).At(8, 10, 0, 0), g);
    }
    UIElement Tile(Item i)
    {
        var pic = new ImageBrush { Stretch = Stretch.UniformToFill }; var face = new Round { Max = 14, Background = pic }; var all = new Grid { Height = 134, Margin = new Thickness(3), Cursor = Cursors.Hand, Children = { new Round { Max = 14 }.Fill("surface_sunken"), face } }; all.Tip($"{i.Name} · {Ui.Size(i.Size)}");
        if (i.Kind == "video") all.Children.Add(new Round { Max = 8, Background = new SolidColorBrush(Color.FromArgb(170, 0, 0, 0)), Padding = new Thickness(6, 2, 6, 2), Margin = new Thickness(6), HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Bottom, Child = new TextBlock { Text = $"▶ {i.Seconds / 60}:{i.Seconds % 60:00}", Foreground = Brushes.White, FontSize = 11 } });
        CheckBox? c = null; if (_choosing) { c = new CheckBox { IsChecked = _picked.Contains(i.Key), HorizontalAlignment = HorizontalAlignment.Left, VerticalAlignment = VerticalAlignment.Top, Margin = new Thickness(7), IsHitTestVisible = false }; all.Children.Add(c); }
        all.MouseLeftButtonUp += (_, _) => { if (c == null) { var v = View(); new Viewer(this, v, v.IndexOf(i)).Show(); return; } if (!_picked.Remove(i.Key)) _picked.Add(i.Key); c.IsChecked = _picked.Contains(i.Key); Buttons(); };
        Thumb(); return all; async void Thumb() { if (await _thumbs.GetOrAdd(i.Key, _ => Load(i, 0)) is { } b) pic.ImageSource = b; else _thumbs.TryRemove(i.Key, out var _); }
    }
    async Task<BitmapSource?> Load(Item i, int size)
    {
        await _four.WaitAsync(); try { return await Hub.Thumb(i.Kind, i.Id, size) is { } d ? Picture(d) : null; } finally { _four.Release(); }
    }
    static BitmapSource? Picture(byte[] d) { try { var b = new BitmapImage(); b.BeginInit(); b.CacheOption = BitmapCacheOption.OnLoad; b.StreamSource = new MemoryStream(d); b.EndInit(); b.Freeze(); return b; } catch (Exception e) when (e is NotSupportedException or IOException or System.Runtime.InteropServices.COMException or ArgumentException) { return null; } }
    async void Download()
    {
        var some = View().Where(i => !_choosing || _picked.Contains(i.Key)).ToList(); if (some.Count == 0) return; Win.Toast($"Downloading {some.Count} item{(some.Count == 1 ? "" : "s")} to {Path.Combine(Set.Folder, "Gallery")}");
        foreach (var part in some.Chunk(2)) await Task.WhenAll(part.Select(i => Hub.FetchMedia(i.Kind, i.Id, i.Name, i.Size, i.Album)));
    }
    public override void Tick() { if (!_first && _of == Hub.Phone) return; _first = false; _of = Hub.Phone; _thumbs.Clear(); _in = null; Load(false); }

    /// <summary>One picture, large, with the others a key away.</summary>
    sealed class Viewer : Window
    {
        public Viewer(GalleryPage g, List<Item> all, int at)
        {
            Owner = g.Win; Icon = g.Win.Icon; FontFamily = Ui.Font; FontSize = 14; Width = Math.Min(1100, SystemParameters.WorkArea.Width); Height = Math.Min(800, SystemParameters.WorkArea.Height); WindowStartupLocation = WindowStartupLocation.CenterOwner; this.Fill("bg").Ink("text"); Ui.DarkTitle(this);
            var pic = new Image { Stretch = Stretch.Uniform, StretchDirection = StretchDirection.DownOnly }; var name = Ui.Text("", 15, true); var about = Ui.Dim(""); var stage = new Grid { Background = Brushes.Black, Children = { pic } }; int asked = 0;
            async void To(int i) { if (i < 0 || i >= all.Count) return; at = i; int me = ++asked; var x = all[i]; Title = name.Text = x.Name; about.Text = $"{x.Album} · {x.At:d MMM yyyy HH:mm} · {Ui.Size(x.Size)}"; pic.Source = await g._thumbs.GetOrAdd(x.Key, _ => g.Load(x, 0)); if (me != asked) return; if (await g.Load(x, 1600) is { } big && me == asked) pic.Source = big; }
            Button B(string icon, string tip, Action run) => Ui.Button(null, icon, "flat", run, tip); void Get(bool open) { var x = all[at]; _ = g.Hub.FetchMedia(x.Kind, x.Id, x.Name, x.Size, x.Album, open); g.Win.Toast($"Downloading {x.Name}"); }
            var bar = Ui.Columns(8, ("auto", B("go-previous", "Previous", () => To(at - 1))), ("auto", B("go-next", "Next", () => To(at + 1))), ("*", Ui.Col(1, name, about)), ("auto", Ui.Button("Open", "document-open", "soft", () => Get(true))), ("auto", Ui.Button("Download", "folder-download", "primary", () => Get(false)))).At(14, 10, 14, 10);
            DockPanel.SetDock(bar, Dock.Bottom); Content = new DockPanel { Children = { bar, stage } }; KeyDown += (_, e) => { if (e.Key == Key.Left) To(at - 1); else if (e.Key == Key.Right) To(at + 1); else if (e.Key == Key.Escape) Close(); }; To(at);
        }
    }
}
