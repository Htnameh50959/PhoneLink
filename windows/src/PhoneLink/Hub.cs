using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Microsoft.Win32;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

public sealed record PastNote(DateTime At, string App, string Title, string Text) { public string When => At.Date == DateTime.Today ? At.ToShortTimeString() : At.ToString("g"); }
public sealed record PastCall(string Name, string Number, string Kind, DateTime At, int Seconds)
{
    public string Who => Name.Length > 0 ? Name : Number.Length > 0 ? Number : "Private number";
    public string Detail => $"{char.ToUpper(Kind[0])}{Kind[1..]} · {At:g}{(Seconds > 0 ? $" · {TimeSpan.FromSeconds(Seconds):m\\:ss}" : "")}";
}

/// <summary>Everything between the phone and this computer. Public members are for the window's thread.</summary>
public sealed class Hub : IDisposable
{
    const int MaxClipboard = 100_000, MaxImage = 1_000_000;
    readonly Dispatcher _ui;
    readonly Bluetooth _bt;
    readonly List<PhoneConnection> _links = [];
    readonly DispatcherTimer _ipTimer = new() { Interval = TimeSpan.FromSeconds(5) };
    readonly Dictionary<string, CallCard> _calls = [];
    readonly Dictionary<string, NoteCard> _cards = [];
    readonly ClipboardWatch _clip;
    string _ips = "";

    public Settings Settings { get; }
    public Trust Trust { get; }
    public Transfer Files { get; }
    public Remote Remote { get; }
    public PhoneConnection? Phone { get; private set; }
    public int? Battery { get; private set; }
    public bool Charging { get; private set; }
    public string Signal { get; private set; } = "";
    public bool Hotspot { get; private set; }
    public bool Ringing { get; private set; }
    public Batch? Batch { get; private set; }
    public List<PastNote> Notes { get; } = [];
    public List<PastCall> Calls { get; private set; } = [];
    public string CallsProblem { get; private set; } = "";
    public string BluetoothProblem => _bt.Problem;
    public event Action? Changed;
    public event Action? NotesChanged;
    public event Action? CallsChanged;
    public event Action<string>? Said;
    (string Key, int Port, List<string> Ips)? _api;
    TaskCompletionSource<bool>? _apiWait;

    public Hub(Dispatcher ui)
    {
        _ui = ui; Settings = Settings.Load();
        Trust = new Trust(Path.Combine(AppHost.DataDir, "trusted.json"), () => _address ??= Bluetooth.Address());
        Files = new Transfer(Environment.MachineName, Settings.Fingerprint, Settings.Folder, Trust.IsPartner, AppHost.Log) { Ask = AskFiles };
        Remote = new Remote(Settings, Send, (title, text) => Cards.Ask(title, text, "Allow", "Don't allow", 30));
        Files.Routes[("GET", Transfer.Api + "/screen")] = Remote.ServeScreen;
        Files.Routes[("POST", Transfer.Api + "/mirror")] = ServeMirror;
        Files.Progress += OnProgress;
        Files.Received += (from, paths, folder) => On(() => Cards.Tell($"Received from {from}", paths.Count == 1 ? Path.GetFileName(paths[0]) : $"{paths.Count} files in {Path.GetFileName(folder)}", ("Open", () => AppHost.Open(paths.Count == 1 ? paths[0] : folder)), ("Show in folder", () => AppHost.ShowInFolder(paths[0]))));
        _bt = new Bluetooth(Trust, p => { p.Ready += x => On(() => OnReady(x)); p.Message += (x, m) => On(() => OnMessage(x, m)); }, (p, why) => On(() => OnClosed(p, why)));
        _bt.ProblemChanged += () => On(() => Changed?.Invoke());
        _clip = new ClipboardWatch(OnCopied);
        _ipTimer.Tick += (_, _) =>
        {
            var now = string.Join(",", Transfer.LocalIps()); if (now == _ips) return;
            _ips = now; Files.JoinAll(); if (Phone is { } p) SayHello(p);      // joined another network: tell the phone the new address
        };
        SystemEvents.SessionSwitch += OnSession;
        LoadNotes();
    }
    string? _address;

    void On(Action a) => _ui.BeginInvoke(() => { try { a(); } catch (Exception e) { AppHost.Log($"{e}"); } });
    public void Start() { _ips = string.Join(",", Transfer.LocalIps()); _ipTimer.Start(); _bt.Start(); }
    void OnSession(object _, SessionSwitchEventArgs e) { if (e.Reason is SessionSwitchReason.SessionLock or SessionSwitchReason.SessionUnlock) { Remote.Locked = e.Reason == SessionSwitchReason.SessionLock; _ = Task.Run(async () => Send(await Remote.Status())); } }

    public bool Send(JsonObject m) => Phone?.Send(m) == true;
    bool Tell(JsonObject m, string done = "") { bool ok = Send(m); Said?.Invoke(ok ? done : "The phone isn't connected. Open PhoneLink on the phone."); return ok; }

    // ------------------------------------------------------------ the link --
    void SayHello(PhoneConnection p) => p.Send(new() { ["type"] = "pc_hello", ["protocol"] = 2, ["auth"] = "hmac-sha256", ["fingerprint"] = Settings.Fingerprint, ["port"] = Files.Port, ["alias"] = Environment.MachineName, ["ips"] = new JsonArray([.. Transfer.LocalIps().Select(i => (JsonNode)i)]) });

    void OnReady(PhoneConnection p)
    {
        foreach (var old in _links.Where(l => l != p && l.Address == p.Address).ToList()) old.Dispose();      // it came back before the old link was noticed to be gone
        if (!_links.Contains(p)) { _links.Add(p); AppHost.Log($"connected: {p.Name}"); }
        Phone = p; SayHello(p); Changed?.Invoke();
        if (p.Can.Contains("calls")) p.Send(new() { ["type"] = "call_log_request", ["limit"] = 50 });
        _ = Task.Run(async () => p.Send(await Remote.Status()));
    }

    void OnClosed(PhoneConnection p, string why)
    {
        if (!_links.Remove(p)) return;
        AppHost.Log($"disconnected: {p.Name}{(why.Length > 0 ? $" ({why})" : "")}");
        if (Phone != p) return;
        Phone = _links.LastOrDefault(); Battery = null; Signal = ""; Hotspot = Ringing = false; _api = null;
        foreach (var c in _calls.Values.ToList()) c.Close(); _calls.Clear(); Remote.ResumeAfterCall(); Remote.EndTerminal();
        Changed?.Invoke();
        if (Phone == null && Settings.LockOnDisconnect) { var at = DateTime.UtcNow; Task.Delay(15000).ContinueWith(_ => On(() => { if (Phone == null) Remote.LockWorkStation(); })); }
    }

    public void Forget(TrustedPhone t) { Trust.Forget(t.Address); foreach (var l in _links.Where(l => l.Address == t.Address).ToList()) l.Dispose(); Changed?.Invoke(); }

    void OnMessage(PhoneConnection p, JsonObject m)
    {
        switch (m.Str("type"))
        {
            case "notification": OnNote(m); break;
            case "notification_removed": if (_cards.Remove(m.Str("key"), out var gone)) gone.Close(); break;
            case "notification_action_result": if (!m.Bool("ok")) Cards.Tell("That didn't work on the phone", m.Str("error")); break;
            case "input": Remote.Input(m); break;
            case "remote": _ = Task.Run(() => Remote.Command(m)); break;
            case "terminal": Remote.Terminal(m); break;
            case "pc_files": _ = Task.Run(() => PcFiles(p, m)); break;
            case "clipboard": FromPhone(m.Str("text")); break;
            case "clipboard_image": ImageFromPhone(m); break;
            case "transfer_pause": Files.Paused = m.Bool("paused"); break;
            case "p2p_request": p.Send(new() { ["type"] = "p2p_unavailable", ["reason"] = "Connect the phone and the computer to the same Wi-Fi (the phone's hotspot works too)" }); break;
            case "phone_status": Battery = m.ContainsKey("battery") && m["battery"] != null ? m.Int("battery") : null; Charging = m.Bool("charging"); Signal = m.Str("signal"); if (m.ContainsKey("hotspot")) Hotspot = m.Bool("hotspot"); Changed?.Invoke(); break;
            case "ring_state": Ringing = m.Bool("on"); if (m.Str("error") is { Length: > 0 } e) Said?.Invoke($"The phone didn't ring: {e}"); Changed?.Invoke(); break;
            case "hotspot_result": Said?.Invoke(m.Str("error") is { Length: > 0 } h ? h : m.Str("message")); break;
            case "call": OnCall(m); break;
            case "call_result": if (m.Str("action") != "silence" || !m.Bool("ok")) Cards.Tell(m.Bool("ok") ? "PhoneLink" : "That didn't work", m.Str("message")); break;
            case "call_log":
                CallsProblem = m.Str("error");
                Calls = [.. (m["calls"] as JsonArray ?? []).OfType<JsonObject>().Select(c => new PastCall(c.Str("name"), c.Str("number"), c.Str("kind") is { Length: > 0 } k ? k : "other", DateTimeOffset.FromUnixTimeMilliseconds((long)c.Num("at")).LocalDateTime, c.Int("seconds")))]; CallsChanged?.Invoke(); break;
            case "api_key": _api = (m.Str("key"), m.Int("port", 53318), [.. m.Strings("ips")]); _apiWait?.TrySetResult(true); break;
            case "feature_setting": if (m.Str("name") == "lock_on_disconnect") { Settings.LockOnDisconnect = m.Bool("enabled"); Settings.Save(); } break;
        }
    }

    void PcFiles(PhoneConnection p, JsonObject m)
    {
        if (!Settings.Files) { p.Send(new() { ["type"] = "pc_files_reply", ["id"] = m["id"]?.DeepClone(), ["action"] = m.Str("action"), ["ok"] = false, ["error"] = "Computer files is turned off on this computer (PhoneLink → Remote control)" }); return; }
        var f = new ComputerFiles(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), Recycle);
        p.Send(f.Handle(m, paths => { On(() => SendFiles(paths)); return paths.Count; }, folder => { if (p.Fingerprint.Length == 0) return false; Files.Expect(p.Fingerprint, folder); return true; }));
    }
    static void Recycle(IReadOnlyList<string> paths)
    {
        var op = new SHFILEOPSTRUCT { wFunc = 3, pFrom = string.Join('\0', paths) + "\0\0", fFlags = 0x40 | 0x10 | 0x4 | 0x400 | 0x4000 };      // to the Recycle Bin; rather fail than delete for good
        if (SHFileOperation(ref op) is not 0 and var code || op.fAnyOperationsAborted) throw new IOException("Couldn't move to the Recycle Bin");
    }

    // ------------------------------------------------------------ notifications --
    static string NotesFile => Path.Combine(AppHost.DataDir, "notifications.jsonl");
    void LoadNotes()
    {
        try
        {
            if (!File.Exists(NotesFile)) return;
            var lines = File.ReadAllLines(NotesFile); if (lines.Length > 1000) File.WriteAllLines(NotesFile, lines = lines[^500..]);
            foreach (var l in lines.TakeLast(300)) try { if (JsonSerializer.Deserialize<PastNote>(l) is { } n) Notes.Insert(0, n); } catch (JsonException) { }
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { AppHost.Log($"history: {e.Message}"); }
    }
    public void ClearNotes() { Notes.Clear(); AppHost.Try("clearing history", () => File.Delete(NotesFile)); NotesChanged?.Invoke(); }

    void OnNote(JsonObject m)
    {
        if (!Settings.Rules.Show(m, DateTime.Now)) return;
        string app = m.Str("app") is { Length: > 0 } a ? a : "Phone", title = m.Str("title") is { Length: > 0 } t ? t : app, text = m.Str("text"), otp = m.Str("otp"), key = m.Str("key");
        string Hide(string x) => otp.Length > 0 ? x.Replace(otp, "[code]") : x;
        var past = new PastNote(DateTime.Now, app, Hide(title), Hide(text)); Notes.Insert(0, past); if (Notes.Count > 300) Notes.RemoveAt(300);
        AppHost.Try("history", () => File.AppendAllText(NotesFile, JsonSerializer.Serialize(past) + "\n")); NotesChanged?.Invoke();
        if (otp.Length > 0) CopyCode(otp);
        if (Settings.Privacy == "hide_text") text = "New notification"; else if (Settings.Privacy == "app_only") (title, text) = (app, "New notification");
        if (_cards.Remove(key, out var old)) old.Close();
        byte[]? icon = null; try { icon = Convert.FromBase64String(m.Str("icon")); } catch (FormatException) { }
        var card = new NoteCard(app, title, Island.Cut(text, 1000), icon, otp.Length > 0 ? "Code copied for one minute" : "");
        void Act(string what, string reply = "") { var j = new JsonObject { ["type"] = "notification_action", ["key"] = key, ["action"] = what }; if (reply.Length > 0) j["text"] = reply; Send(j); }
        if (m.Str("url") is { Length: > 0 } url && Uri.TryCreate(url, UriKind.Absolute, out var u) && u.Scheme is "http" or "https") card.Add("Open link", () => AppHost.Open(url));
        if (m.Bool("canReply")) card.AddReply(Settings.Replies, r => Act("reply", r));
        if (m.Bool("canOpen")) card.Add("Open on phone", () => Act("open"));
        if (m.Bool("canDismiss", true)) card.Add("Dismiss", () => Act("dismiss"));
        if (key.Length > 0) { _cards[key] = card; card.Closed += (_, _) => { if (_cards.GetValueOrDefault(key) == card) _cards.Remove(key); }; }
        card.Pop(8);
    }

    int _code;
    void CopyCode(string code)
    {
        if (!_clip.Set(code, true)) return;
        int mine = ++_code;
        Task.Delay(60000).ContinueWith(_ => On(() => { if (mine == _code) _clip.ClearIf(code); }));
    }

    // ------------------------------------------------------------ calls --
    void OnCall(JsonObject m)
    {
        string key = m.Str("key"), state = m.Str("state"); if (key.Length == 0 || state is not ("ringing" or "active" or "ended")) return;
        if (state == "ended")
        {
            if (_calls.Remove(key, out var over)) { over.Close(); var p = Phone; Task.Delay(2500).ContinueWith(_ => p?.Send(new() { ["type"] = "call_log_request", ["limit"] = 50 })); }
            if (_calls.Count == 0) Remote.ResumeAfterCall();
            return;
        }
        if (_calls.Count == 0) Remote.PauseForCall();
        if (!_calls.TryGetValue(key, out var card)) { _calls[key] = card = new CallCard((a, text) => { var j = new JsonObject { ["type"] = "call_action", ["key"] = key, ["action"] = a }; if (text.Length > 0) j["text"] = Island.Cut(text, 500); if (!Send(j)) Said?.Invoke("The phone isn't connected"); }, Settings.Replies); card.Pop(0); }
        card.Update(m.Str("name") is { Length: > 0 } n ? n : "Unknown caller", string.Join(" · ", new[] { m.Str("detail"), m.Str("app") }.Where(x => x.Length > 0)), state == "ringing", m.Bool("can_answer", true), m.Bool("can_decline", true), m.Bool("can_silence"), m.Bool("can_reply"));
    }
    public void Dial(string number)
    {
        var d = new string([.. number.Where(c => char.IsAsciiDigit(c) || c is '+' or '*' or '#')]);
        if (!d.Any(char.IsAsciiDigit)) { Said?.Invoke("Enter a phone number"); return; }
        Tell(new() { ["type"] = "call_dial", ["number"] = d }, $"Calling {d} on the phone…");
    }
    public void AskCalls() => Tell(new() { ["type"] = "call_log_request", ["limit"] = 100 });

    // ------------------------------------------------------------ clipboard --
    void FromPhone(string text)
    {
        if (!Settings.ClipboardFromPhone || text.Length == 0) return;
        Island.Tell(new() { ["copied"] = Island.Cut(text, 20000) }, true);
        if (_clip.Set(Island.Cut(text, MaxClipboard), false)) Said?.Invoke("Copied on the phone, ready to paste here");
    }
    void ImageFromPhone(JsonObject m)
    {
        if (!Settings.ClipboardFromPhone || m.Str("data").Length > MaxImage * 4 / 3 + 8) return;
        try { var b = new BitmapImage(); b.BeginInit(); b.CacheOption = BitmapCacheOption.OnLoad; b.StreamSource = new MemoryStream(Convert.FromBase64String(m.Str("data"))); b.EndInit(); b.Freeze(); if (_clip.Set(b)) Said?.Invoke("Picture copied on the phone, ready to paste here"); }
        catch (Exception e) when (e is FormatException or NotSupportedException or IOException or COMException) { AppHost.Log($"picture from the phone: {e.Message}"); }
    }
    void OnCopied(string text)
    {
        if (!Settings.ClipboardToPhone || Phone == null || text.Length is 0 or > MaxClipboard) return;
        if (Settings.ClipboardFilter && Secrets.Reason(text) is { } why) { AppHost.Log($"clipboard: not sent, it looked like {why}"); return; }
        Send(new() { ["type"] = "clipboard", ["text"] = text });
    }
    public void SendClipboard()
    {
        try
        {
            if (Clipboard.ContainsText()) { Tell(new() { ["type"] = "clipboard", ["text"] = Island.Cut(Clipboard.GetText(), MaxClipboard) }, "Copied to the phone"); return; }
            if (Clipboard.GetImage() is not { } pic) { Said?.Invoke("Nothing to send: copy some text or a picture first"); return; }
            foreach (BitmapEncoder e in new BitmapEncoder[] { new PngBitmapEncoder(), new JpegBitmapEncoder { QualityLevel = 85 }, new JpegBitmapEncoder { QualityLevel = 60 } })
            {
                using var ms = new MemoryStream(); e.Frames.Add(BitmapFrame.Create(pic)); e.Save(ms); if (ms.Length > MaxImage) continue;
                Tell(new() { ["type"] = "clipboard_image", ["mime"] = e is PngBitmapEncoder ? "image/png" : "image/jpeg", ["data"] = Convert.ToBase64String(ms.ToArray()) }, "Picture copied to the phone"); return;
            }
            Said?.Invoke("That picture is too big for the clipboard. Save it and send it as a file.");
        }
        catch (Exception e) when (e is ExternalException or OutOfMemoryException) { Said?.Invoke("Another app is using the clipboard. Try again."); }
    }

    // ------------------------------------------------------------ files --
    Task<bool> AskFiles(Offer o)
    {
        static string Size(long n) => n < 1 << 20 ? $"{Math.Max(1, n >> 10)} KB" : n < 1 << 30 ? $"{n / 1048576.0:0.0} MB" : $"{n / 1073741824.0:0.0} GB";
        var names = string.Join("\n", o.Names.Take(4)) + (o.Names.Count > 4 ? $"\n+{o.Names.Count - 4} more" : "");
        return Cards.Ask($"{o.From} wants to send you {(o.Names.Count == 1 ? "a file" : $"{o.Names.Count} files")}", $"{Size(o.Total)}\n{names}", "Accept", "Decline", 58);
    }

    long _shown;
    void OnProgress(Batch b)
    {
        // Called for every piece: pass on at most five a second, and the end always.
        long now = Environment.TickCount64; if (!b.Finished && now - Interlocked.Read(ref _shown) < 200) return;
        Interlocked.Exchange(ref _shown, now);
        On(() => { Batch = b; Changed?.Invoke(); });
        double secs = Math.Max(.2, (DateTime.UtcNow - b.Started).TotalSeconds);
        Island.Tell(new() { ["direction"] = b.Sending ? "send" : "receive", ["peer"] = b.Peer, ["files"] = b.Files, ["done"] = b.Done, ["total"] = b.Total, ["finished"] = b.Finished, ["failed"] = b.Failed, ["speed"] = $"{b.Done * 8 / secs / 1e6:0} Mbit/s" }, b.Finished);
    }

    async Task<Peer?> Where()
    {
        if (Phone is not { Fingerprint.Length: > 0 } p) { Said?.Invoke("The phone isn't connected. Open PhoneLink on the phone."); return null; }
        var to = await Files.Find(p.Fingerprint, p.Name, p.Ips, p.Port);
        if (to == null) Said?.Invoke("Can't reach the phone over the network. Connect both to the same Wi-Fi (the phone's hotspot works too).");
        return to;
    }

    public async void SendFiles(IReadOnlyList<string> paths)
    {
        var files = paths.SelectMany(p => Directory.Exists(p) ? Directory.EnumerateFiles(p) : File.Exists(p) ? [p] : []).ToList();
        if (files.Count == 0) { Said?.Invoke("No files to send"); return; }
        Said?.Invoke("Looking for the phone…");
        if (await Where() is not { } to) return;
        var b = new Batch { Sending = true, Peer = to.Name, Files = files.Count, Total = files.Sum(f => new FileInfo(f).Length) };
        Said?.Invoke("Accept the files on the phone if it asks."); Files.Paused = false; OnProgress(b);
        await Task.Run(() => Files.Send(to, files, b));
        Said?.Invoke(b.Failed ? $"Not sent: {b.Error}" : files.Count == 1 ? "Sent" : $"{files.Count} files sent");
    }
    public void StopTransfer() { if (Batch is not { Finished: false } b) return; if (b.Sending) b.Stop.Cancel(); else { Files.CancelReceiving(); Send(new() { ["type"] = "transfer_cancel" }); b.Stop.Cancel(); } }

    async Task<(Peer, string)?> Api()
    {
        if (await Where() is not { } to) return null;
        if (_api == null)
        {
            _apiWait = new(); Send(new() { ["type"] = "api_key_request" });
            if (await Task.WhenAny(_apiWait.Task, Task.Delay(6000)) != _apiWait.Task) { Said?.Invoke("The phone didn't answer. Update PhoneLink on the phone."); return null; }
        }
        return (to with { Port = _api!.Value.Port }, _api.Value.Key);
    }
    public async Task<JsonObject?> PhoneFolder(string path)
    {
        if (await Api() is not { } a) return null;
        try { return await Files.Phone(a.Item1, a.Item2, "files/list", "&path=" + Uri.EscapeDataString(path)); }
        catch (Exception e) when (e is IOException or System.Net.Http.HttpRequestException or OperationCanceledException) { Said?.Invoke(e.Message.Length > 0 ? e.Message : "The phone needs the All files permission for this"); return null; }
    }
    public async void Fetch(string path, long size)
    {
        if (await Api() is not { } a) return;
        var b = new Batch { Sending = false, Peer = a.Item1.Name, Files = 1, Total = size }; Said?.Invoke("Allow the download on the phone if it asks.");
        await Task.Run(() => Files.Fetch(a.Item1, a.Item2, path, Settings.Folder, b)); Said?.Invoke(b.Failed ? $"Not downloaded: {b.Error}" : "Downloaded");
    }

    // ------------------------------------------------------------ buttons --
    public void Ring() { if (Ringing) Tell(new() { ["type"] = "ring_stop" }, "Stopped ringing"); else if (Tell(new() { ["type"] = "ring" }, "Ringing the phone")) Ringing = true; Changed?.Invoke(); }
    public void PhoneMedia(string a) => Tell(new() { ["type"] = "phone_media", ["action"] = a });
    public void SetHotspot(bool on) => Tell(new() { ["type"] = "hotspot", ["on"] = on }, on ? "Turning on the phone's hotspot…" : "Turning off the phone's hotspot…");
    public void OpenOnPhone(string url)
    {
        if (!url.Contains("://")) url = "https://" + url;
        if (Uri.TryCreate(url, UriKind.Absolute, out var u) && u.Scheme is "http" or "https") Tell(new() { ["type"] = "open_url", ["url"] = u!.AbsoluteUri }, "Opened on the phone"); else Said?.Invoke("That isn't a web address");
    }
    public void ShowPhoneScreen() => Tell(new() { ["type"] = "mirror_request", ["quality"] = new JsonObject { ["preset"] = "balanced", ["adaptive"] = true } }, "Allow screen sharing on the phone…");

    MirrorWindow? _mirror;
    void ServeMirror(Request r)
    {
        if (!Remote.TokenOk(r.Q("token"))) { r.Refuse(403, "Not allowed"); return; }
        r.Close = true; r.Head(200, "text/plain", "Connection: close\r\n");
        var w = _ui.Invoke(() => { _mirror?.Close(); var x = _mirror = new MirrorWindow(Phone?.Name ?? "Phone", m => Send(m), () => { try { r.Socket.Socket.Shutdown(System.Net.Sockets.SocketShutdown.Both); } catch (Exception e) when (e is System.Net.Sockets.SocketException or ObjectDisposedException) { } }); x.Closed += (_, _) => { if (_mirror == x) _mirror = null; }; x.Show(); return x; });
        r.Socket.ReadTimeout = 30000;
        try { w.Feed(r.Body); } finally { _ui.BeginInvoke(w.Close); }
    }

    public void Dispose() { SystemEvents.SessionSwitch -= OnSession; Remote.EndTerminal(); foreach (var l in _links.ToList()) l.Dispose(); _bt.Dispose(); Files.Dispose(); }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct SHFILEOPSTRUCT { public nint hwnd; public uint wFunc; [MarshalAs(UnmanagedType.LPWStr)] public string pFrom; [MarshalAs(UnmanagedType.LPWStr)] public string? pTo; public ushort fFlags; [MarshalAs(UnmanagedType.Bool)] public bool fAnyOperationsAborted; public nint hNameMappings; [MarshalAs(UnmanagedType.LPWStr)] public string? lpszProgressTitle; }
    [DllImport("shell32", CharSet = CharSet.Unicode)] static extern int SHFileOperation(ref SHFILEOPSTRUCT op);
}

/// <summary>This computer's clipboard: tells about new copies, except the ones made here on the phone's behalf.</summary>
sealed class ClipboardWatch
{
    readonly Action<string> _copied; string? _ours;
    public ClipboardWatch(Action<string> copied)
    {
        _copied = copied;
        var h = new System.Windows.Interop.HwndSource(new System.Windows.Interop.HwndSourceParameters("PhoneLink clipboard") { ParentWindow = -3 });
        h.AddHook((nint _, int msg, nint _, nint _, ref bool _) => { if (msg == 0x031D) Application.Current.Dispatcher.BeginInvoke(DispatcherPriority.Background, Look); return 0; });
        AddClipboardFormatListener(h.Handle); _keep = h;
    }
    readonly object _keep;

    void Look()
    {
        try
        {
            var d = Clipboard.GetDataObject(); if (d == null || !d.GetDataPresent(DataFormats.UnicodeText)) return;
            if (d.GetDataPresent("ExcludeClipboardContentFromMonitorProcessing") || d.GetDataPresent("Clipboard Viewer Ignore")) return;       // a password manager's
            var t = d.GetData(DataFormats.UnicodeText) as string ?? ""; if (t == _ours) return;
            _ours = null; _copied(t);
        }
        catch (Exception e) when (e is ExternalException or OutOfMemoryException) { }
    }

    /// <param name="secret">Keeps it out of Windows' clipboard history and cloud clipboard.</param>
    public bool Set(string text, bool secret)
    {
        _ours = text; var d = new DataObject(DataFormats.UnicodeText, text);
        if (secret) { d.SetData("ExcludeClipboardContentFromMonitorProcessing", new MemoryStream(new byte[4])); d.SetData("CanIncludeInClipboardHistory", new MemoryStream(new byte[4])); d.SetData("CanUploadToCloudClipboard", new MemoryStream(new byte[4])); }
        return Put(d);
    }
    public bool Set(BitmapSource pic) { var d = new DataObject(); d.SetImage(pic); return Put(d); }
    static bool Put(DataObject d) { try { Clipboard.SetDataObject(d, true); return true; } catch (ExternalException e) { AppHost.Log($"clipboard: {e.Message}"); return false; } }
    public void ClearIf(string text) { try { if (Clipboard.ContainsText() && Clipboard.GetText() == text) Clipboard.Clear(); } catch (ExternalException) { } }
    [DllImport("user32")] static extern bool AddClipboardFormatListener(nint h);
}
