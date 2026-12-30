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

public sealed record PastNote(DateTime At, string App, string Title, string Text, string Package = "", string Key = "", bool CanReply = false, bool CanOpen = false, bool CanDismiss = false);
public sealed record PastCall(string Name, string Number, string Kind, DateTime At, int Seconds)
{
    public string Who => Name.Length > 0 ? Name : Number.Length > 0 ? Number : "Private number";
}
/// <summary>A call that rings or is on.</summary>
public sealed class Call
{
    public required string Key; public string Name = "", Detail = ""; public bool Ringing, CanAnswer, CanDecline, CanSilence, CanReply, Silenced; public DateTime Since = DateTime.Now;
}

/// <summary>Everything between the phone and this computer. Public members are for the window's thread.</summary>
public sealed partial class Hub : IDisposable
{
    const int MaxClipboard = 100_000, MaxImage = 1_000_000;
    readonly Dispatcher _ui;
    readonly Bluetooth _bt;
    readonly List<PhoneConnection> _links = [];
    readonly DispatcherTimer _ipTimer = new() { Interval = TimeSpan.FromSeconds(5) };
    readonly Dictionary<string, (Call Call, CallCard Card)> _calls = [];
    readonly Dictionary<PhoneConnection, JsonObject> _status = [];
    readonly Dictionary<string, Action> _cards = [];
    readonly ClipboardWatch _clip;
    string _ips = "";

    public Settings Settings { get; }
    public Trust Trust { get; }
    public Transfer Files { get; }
    public Remote Remote { get; }
    public PhoneConnection? Phone { get; private set; }
    /// <summary>Every phone that is connected; Phone is the one the buttons act on.</summary>
    /// <summary>Each connected phone once, by the link in use.</summary>
    public IReadOnlyList<PhoneConnection> Phones => [.. _links.OrderBy(l => l != Phone).ThenBy(l => l.Internet).DistinctBy(l => l.Address).OrderBy(l => l.Address)];
    public static string Route(PhoneConnection? p) => p?.Lan == true ? "Connected over Wi-Fi" : p?.Internet == true ? "Connected over the internet" : "Connected over Bluetooth";
    public JsonObject? StatusOf(PhoneConnection? p) => p == null ? null : _status.GetValueOrDefault(p);
    JsonObject? Now => StatusOf(Phone);
    public int? Battery => Now?["battery"] == null ? null : Now.Int("battery");
    public bool Charging => Now?.Bool("charging") == true;
    public string Signal => Now?.Str("signal") ?? "";
    public bool Hotspot => Now?.Bool("hotspot") == true;
    public Call? Call => _calls.Values.Select(c => c.Call).OrderByDescending(c => c.Ringing).FirstOrDefault();
    public History History { get; }
    /// <summary>Transfers since the app started, newest first.</summary>
    public List<Batch> Jobs { get; } = [];
    /// <summary>When the call list last came from the phone.</summary>
    public DateTime? CallsAt { get; private set; }
    public bool Ringing { get; private set; }
    public Batch? Batch { get; private set; }
    public List<PastNote> Notes { get; } = [];
    public List<PastCall> Calls { get; private set; } = [];
    public string CallsProblem { get; private set; } = "";
    public string BluetoothProblem => _bt.Problem;
    /// <summary>The last phone that was turned away for its key.</summary>
    public string Refused { get; set; } = "";
    public event Action? Changed;
    public event Action? NotesChanged;
    public event Action? CallsChanged;
    public event Action<string>? Said;
    public void Say(string text) => Said?.Invoke(text);
    /// <summary>How something the person started went: in the window, or as a card while that is closed or minimized.</summary>
    void Report(string text) { Said?.Invoke(text); Unseen(text); }
    static void Unseen(string text) { if (!Application.Current.Windows.OfType<MainWindow>().Any(w => w.IsVisible && w.WindowState != WindowState.Minimized)) Cards.Tell("PhoneLink", text); }
    (string Key, int Port, List<string> Ips)? _api;
    TaskCompletionSource<bool>? _apiWait;

    public Hub(Dispatcher ui)
    {
        _ui = ui; Settings = Settings.Load();
        History = new History(AppHost.DataDir, b => System.Security.Cryptography.ProtectedData.Protect(b, null, System.Security.Cryptography.DataProtectionScope.CurrentUser), b => System.Security.Cryptography.ProtectedData.Unprotect(b, null, System.Security.Cryptography.DataProtectionScope.CurrentUser), () => Settings.ForgetMinutes, AppHost.Log);
        Trust = new Trust(Path.Combine(AppHost.DataDir, "trusted.json"), () => _address ??= Bluetooth.Address());
        Files = new Transfer(Environment.MachineName, Settings.Fingerprint, Settings.Folder, Trust.IsPartner, AppHost.Log, Bluetooth.TestPort > 0 ? 54318 : 53318) { Ask = AskFiles, IgnoreLocal = Bluetooth.TestPort == 0 };
        Remote = new Remote(Settings, Send, (title, text) => Cards.Ask(title, text, "Allow", "Don't allow", 30));
        Files.Routes[("GET", Transfer.Api + "/screen")] = Remote.ServeScreen;
        Files.Routes[("GET", Transfer.Api + "/sound")] = r => { if (Remote.TokenOk(r.Q("token"))) PcSound.Serve(r, Settings); else r.Refuse(403, "Not allowed"); };
        Files.Routes[("POST", Transfer.Api + "/mirror")] = r => ServeVideo(r, false);
        Files.Routes[("POST", Transfer.Api + "/camera")] = r => ServeVideo(r, true);
        Files.Progress += OnProgress;
        Files.Received += (from, paths, folder) => On(() => Cards.Tell($"Received from {from}", paths.Count == 1 ? Path.GetFileName(paths[0]) : $"{paths.Count} files in {Path.GetFileName(folder)}", ("Open", () => AppHost.Open(paths.Count == 1 ? paths[0] : folder)), ("Show in folder", () => AppHost.ShowInFolder(paths[0]))));
        Files.Arrived += (path, from) => On(() => { if (_links.Find(l => l.Fingerprint == from) is { } l && Settings.OpenOnArrival.Contains(l.Address) && Arrival.MayOpen(path)) AppHost.Open(path); });
        _bt = new Bluetooth(Trust, p => { p.Ready += x => On(() => OnReady(x)); p.Message += Heard; }, (p, why) => On(() => OnClosed(p, why)));
        _bt.ProblemChanged += () => On(() => Changed?.Invoke());
        _clip = new ClipboardWatch(OnCopied, OnCopied); _tunnel = new Tunnel(m => Send(m));
        Relay = new Relay(AppHost.Log, () => Files.Port, () => Trust.InternetKeys) { Opened = (k, stream, lan) => new Thread(() =>
        {
            var p = new PhoneConnection(stream, k.Address, k.Name, Trust, AppHost.Log, true, lan); p.Ready += x => On(() => OnReady(x)); p.Message += Heard;
            string why; try { why = p.Run(); } catch (Exception e) { why = e.Message; AppHost.Log($"internet link: {e}"); } p.Dispose(); On(() => OnClosed(p, why));
        }) { IsBackground = true, Name = "internet link" }.Start() };
        Relay.Changed += () => On(() => { KeepAwake(); Changed?.Invoke(); }); Relay.Left += () => On(() => { if (!Nearby) LockSoon(60); });
        _ipTimer.Tick += (_, _) =>
        {
            var now = string.Join(",", Transfer.LocalIps()); if (now == _ips) { DirectIdle(); LearnHotspot(); return; }
            _ips = now; Files.JoinAll(); if (Phone is { } p) SayHello(p);      // joined another network: tell the phone the new address
        };
        _door = new LanDoor(AppHost.Log, kid => { foreach (var k in Trust.InternetKeys) if (RelayCrypto.KeyId(k.Key, RelayCrypto.Purpose.Lan) == kid) return (k.Key, RelayCrypto.Purpose.Lan, k); return null; }, (w, who, opening, _) => Relay.Near(w, (RelayKey)who, opening));
        SystemEvents.SessionSwitch += OnSession;
        LoadNotes(); Sync = new(this); Collab = new(this); Changed += Collab.Follow;
    }
    readonly LanDoor _door; string? _address; readonly Tunnel _tunnel; public Relay Relay { get; } public Sync Sync { get; } public Collab Collab { get; }
    /// <summary>Something the pages show has changed.</summary>
    public void Touch() => Changed?.Invoke();

    void On(Action a) => _ui.BeginInvoke(() => { try { a(); } catch (Exception e) { AppHost.Log($"{e}"); } });
    public void Start() { LookForWake(); _ips = string.Join(",", Transfer.LocalIps()); _ipTimer.Start(); _ping.Tick += (_, _) => { Ping(); TellBattery(); }; _ping.Start(); if (Settings.WifiLink) try { _door.Start(System.Net.IPAddress.Any, 53321, 53322, 53323, 0); Files.Link = _door.Port; } catch (IOException e) { AppHost.Log($"Wi-Fi link: {e.Message}"); } _bt.Start(); CallPhones(); ApplyInternet(); }

    volatile string[] _near = [];
    /// <summary>Calls phones that aren't here (PhoneCaller). The phone app only relies on it, and rests meanwhile, once a call has reached a phone from this PC.</summary>
    void CallPhones()
    {
        if (Bluetooth.TestPort > 0) return;
        new Thread(() =>
        {
            var caller = new PhoneCaller(() => Trust.Phones.Select(p => p.Address), () => _near, _bt.Ring); long last = Environment.TickCount64; caller.Hurry(last);
            while (!_bt.Stopped)
            {
                long now = Environment.TickCount64; if (now - last > 60_000) caller.Hurry(now);      // it slept
                try { if (caller.Tick(now) && !Settings.CallsReachPhone) On(() => { Settings.CallsReachPhone = true; Settings.Save(); foreach (var l in _links) SayHello(l); }); }
                catch (Exception e) { AppHost.Log($"calling the phone: {e.Message}"); }
                last = Environment.TickCount64; Thread.Sleep(2000);
            }
        }) { IsBackground = true, Name = "phone caller" }.Start();
    }
    void Near() => _near = [.. _links.Where(l => !l.Internet).Select(l => l.Address)];

    // ------------------------------------------------------------ internet --
    /// <summary>A phone is here itself, not over the internet.</summary>
    bool Nearby => _links.Any(l => !l.Internet);
    /// <summary>Turns the internet link on or off as the settings say, and tells the phones.</summary>
    public void ApplyInternet() { if (Settings.Internet) Relay.Start(Settings.RelayUrl, Settings.RelayToken); else Relay.Stop(); foreach (var l in _links) Invite(l); KeepAwake(); Changed?.Invoke(); }
    /// <summary>Gives the phone its key, the relay's address and the port on Wi-Fi: only over Bluetooth, once it has proved who it is.</summary>
    void Invite(PhoneConnection p)
    {
        if (p.Internet || !p.Verified || !p.Can.Contains("remote_access")) return;
        bool far = Settings.Internet && Relay.On; var key = far || _door.Port > 0 ? Trust.InternetKeyFor(p.Address) : ""; if (key.Length == 0) { p.Send(new() { ["type"] = "remote_access", ["enabled"] = false }); return; }
        var m = new JsonObject { ["type"] = "remote_access", ["enabled"] = far, ["key"] = key, ["lan"] = _door.Port }; if (far) m["relay"] = Settings.RelayUrl.TrimEnd('/'); p.Send(m); Relay.UpdateRooms();
    }
    /// <summary>No sleep while a phone may need this computer, as far as the settings allow. Called on the window's thread, which the request belongs to.</summary>
    public void KeepAwake()
    {
        bool mains = System.Windows.Forms.SystemInformation.PowerStatus.PowerLineStatus != System.Windows.Forms.PowerLineStatus.Offline;
        uint want = 0x80000000; if (Relay.InUse) want |= 3; else if (Settings.AwakeWithPhone && Nearby || Settings.Internet && Settings.InternetAwake && mains) want |= 1;      // 1: no sleep, 2: nor the screen
        if (want == _awake) return; _awake = want; SetThreadExecutionState(want);
    }
    uint _awake = 0x80000000; [DllImport("kernel32")] static extern uint SetThreadExecutionState(uint flags);
    int _epoch;
    void LockSoon(int seconds) { if (!Settings.LockOnDisconnect) return; int epoch = _epoch; Task.Delay(seconds * 1000).ContinueWith(_ => On(() => { if (!Nearby && !Relay.InUse && epoch == _epoch) Remote.LockWorkStation(); })); }
    void OnSession(object _, SessionSwitchEventArgs e) { if (e.Reason is SessionSwitchReason.SessionLock or SessionSwitchReason.SessionUnlock) { Remote.Locked = e.Reason == SessionSwitchReason.SessionLock; _ = Task.Run(async () => Send(await Remote.Status())); } }

    public bool Send(JsonObject m) => Phone?.Send(m) == true;
    /// <param name="to">A phone's address; without one, the selected phone.</param>
    public bool Tell(JsonObject m, string done = "", string? to = null) { bool ok = (to == null ? Phone : LinkTo(to))?.Send(m) == true; if (ok) Said?.Invoke(done); else Report("The phone isn't connected. Open PhoneLink on the phone."); return ok; }

    // ------------------------------------------------------------ the link --
    /// <summary>Which network cards can wake this computer: known a moment after the start, and told then.</summary>
    public void LookForWake() => Task.Run(() => { Wake.Look(); _ui.BeginInvoke(() => { foreach (var l in _links) SayHello(l); Changed?.Invoke(); }); });
    static JsonArray? WakeFor => Wake.Cards is { } c ? new JsonArray([.. c.Where(n => n.On).Select(n => (JsonNode)n.Mac)]) : null;
    void SayHello(PhoneConnection p) => p.Send(new() { ["type"] = "pc_hello", ["protocol"] = 2, ["auth"] = "hmac-sha256", ["fingerprint"] = Settings.Fingerprint, ["port"] = Files.Port, ["alias"] = Environment.MachineName, ["os"] = "windows", ["os_name"] = "Windows", ["capabilities"] = new JsonArray([.. new[] { "clipboard_text", "clipboard_image", "files", "pc_files", "remote", "terminal", "open_url", "clip_history", "open_transfer" }.Concat(Settings.CallsReachPhone ? ["calls_phone"] : []).Select(c => (JsonNode)c)]), ["ips"] = new JsonArray([.. Transfer.LocalIps().Select(i => (JsonNode)i)]), ["wake"] = WakeFor });

    void OnReady(PhoneConnection p)
    {
        foreach (var old in _links.Where(l => l != p && l.Address == p.Address && l.Internet == p.Internet).ToList()) old.Dispose();      // it came back before the old link was noticed to be gone
        p.Nick = Settings.Names.GetValueOrDefault(p.Address) ?? "";
        if (!_links.Contains(p)) { LinkLog.Add(p.Address, "connected", p.Lan ? "Over Wi-Fi" : p.Internet ? "Over the internet" : "Over Bluetooth"); _links.Add(p); Near(); _quality[p] = new(() => Environment.TickCount64 / 1000.0); if (p.Can.Contains("ping")) p.Send(new() { ["type"] = "ping", ["seq"] = _quality[p].Sent() }); if (!p.Internet) _epoch++; AppHost.Log($"connected: {p.Name}{(p.Lan ? " (Wi-Fi)" : p.Internet ? " (internet)" : "")}"); }
        Phone = p; _api = null; _where = null; SayHello(p); Invite(p); KeepAwake(); Changed?.Invoke();
        if (p.Can.Contains("calls")) p.Send(new() { ["type"] = "call_log_request", ["limit"] = 50 });
        _ = Task.Run(async () => p.Send(await Remote.Status()));
    }

    public void Select(PhoneConnection p) { if (Phone == p || !_links.Contains(p)) return; Phone = p; _api = null; Ringing = false; Calls = []; CallsAt = null; if (p.Can.Contains("calls")) AskCalls(); Changed?.Invoke(); }

    void OnClosed(PhoneConnection p, string why)
    {
        if (!p.Verified) { AppHost.Log($"turned away: {p.Name} ({p.Address}): {(why.Length > 0 ? why : "it left without proving its key")}"); if (why is "not paired" or "wrong key") Refused = p.Name; }
        _status.Remove(p); _quality.Remove(p); if (!_links.Remove(p)) return; Near(); LinkLog.Add(p.Address, "disconnected", why); _drops.RemoveAll(d => DateTime.UtcNow - d.At > TimeSpan.FromHours(1)); if (!p.Internet && !_links.Any(l => l.Address == p.Address && !l.Internet)) _drops.Add((p.Address, DateTime.UtcNow));
        AppHost.Log($"disconnected: {p.Name}{(why.Length > 0 ? $" ({why})" : "")}");
        if (Phone != p) { Changed?.Invoke(); return; }
        // The phone can be here twice (Bluetooth and internet, while it switches): go on with its other link.
        var spare = _links.Where(l => l.Address == p.Address).OrderBy(l => l.Internet).FirstOrDefault(); Phone = spare ?? _links.OrderBy(l => l.Internet).LastOrDefault(); _api = null; _where = null; _tunnel.Fail();
        if (!p.Internet && !Nearby) { _epoch++; LockSoon(15); }
        if (spare == null) { Ringing = false; RingCard(false); foreach (var c in _calls.Values.ToList()) c.Card.Close(); _calls.Clear(); Remote.ResumeAfterCall(); Remote.EndTerminal(); }
        KeepAwake(); Changed?.Invoke();
    }

    public void Forget(TrustedPhone t) { Trust.Forget(t.Address); Relay.UpdateRooms(); Relay.HangUp(t.Fingerprint); foreach (var l in _links.Where(l => l.Address == t.Address).ToList()) l.Dispose(); Changed?.Invoke(); }

    // ------------------------------------------------------------ how good the link is --
    readonly Dictionary<PhoneConnection, LinkQuality> _quality = []; readonly List<(string Address, DateTime At)> _drops = []; readonly DispatcherTimer _ping = new() { Interval = TimeSpan.FromSeconds(LinkQuality.Every) };
    public int Drops => DropsOf(Phone?.Address); public int DropsOf(string? a) => _drops.Count(d => d.Address == a && DateTime.UtcNow - d.At < TimeSpan.FromHours(1));
    /// <summary>The selected phone's link as measured, or null while none is connected.</summary>
    public LinkQuality.Verdict? Quality => QualityOf(Phone);
    public LinkQuality.Verdict? QualityOf(PhoneConnection? p) => p != null && _quality.TryGetValue(p, out var q) ? q.Now(DropsOf(p.Address)) : null;
    void Ping() { foreach (var (p, q) in _quality) if (p.Can.Contains("ping")) p.Send(new() { ["type"] = "ping", ["seq"] = q.Sent() }); }

    readonly Dictionary<string, BatteryRule> _batteries = []; readonly BatteryRule _own = new(); long _batteryAt;
    void PhoneBattery(PhoneConnection p, JsonObject m)
    {
        if (m["battery"] == null) return; if (!_batteries.TryGetValue(p.Address, out var rule)) _batteries[p.Address] = rule = new();
        int now = m.Int("battery", -1); var what = rule.Next(now, m.Bool("charging")); if (what == null || !Settings.BatteryAlerts) return;
        if (what == "low") Cards.Tell($"{p.Name}: battery low", $"{now}% left. Charge the phone."); else Cards.Tell($"{p.Name} is charged", "You can unplug it.");
    }
    /// <summary>Tells the phones when this computer's battery is low or full.</summary>
    void TellBattery()
    {
        if (_links.Count == 0 || Environment.TickCount64 - _batteryAt < 60_000) return; _batteryAt = Environment.TickCount64;
        var s = System.Windows.Forms.SystemInformation.PowerStatus; if ((s.BatteryChargeStatus & System.Windows.Forms.BatteryChargeStatus.NoSystemBattery) != 0 || s.BatteryLifePercent > 1) return;
        int now = (int)Math.Round(s.BatteryLifePercent * 100); if (_own.Next(now, s.PowerLineStatus == System.Windows.Forms.PowerLineStatus.Online) is not { } what) return;
        foreach (var l in _links) l.Send(new() { ["type"] = "pc_battery", ["event"] = what, ["percent"] = now });
    }

    /// <summary>"The phone is ringing", with a way to stop it, as long as it rings.</summary>
    void RingCard(bool on) { _ringCard?.Close(); _ringCard = null; if (on) _ringCard = Cards.Show($"{Phone?.Name ?? "The phone"} is ringing", "Found it? Stop it here or on the phone.", 21, ("Stop ringing", Ring)); }
    Card? _ringCard;

    readonly Lock _input = new();
    /// <summary>The pointer and keys go straight on: on the window's thread they would wait whenever a page is being drawn.</summary>
    void Heard(PhoneConnection p, JsonObject m)
    {
        if (m.Str("type") != "input") { On(() => OnMessage(p, m)); return; }
        try { lock (_input) Remote.Input(m); } catch (Exception e) { AppHost.Log($"input: {e.Message}"); }
    }

    void OnMessage(PhoneConnection p, JsonObject m)
    {
        if (_quality.TryGetValue(p, out var heard)) heard.Heard();
        switch (m.Str("type"))
        {
            case "notification": OnNote(m); break;
            case "notification_removed": if (_cards.Remove(m.Str("key"), out var gone)) gone(); break;
            case "notification_action_result": if (!m.Bool("ok")) Cards.Tell("That didn't work on the phone", m.Str("error")); break;
            case "remote": _ = Task.Run(() => Remote.Command(m, p.Address)); break;
            case "terminal": Remote.Terminal(m); break;
            case "pc_files": _ = Task.Run(() => PcFiles(p, m)); break;
            case "clipboard": FromPhone(m.Str("text"), m.Bool("sensitive")); break;
            case "open_url": p.Send(OpenFromPhone(m)); break;
            case "clip_history": p.Send(History.Answer(m, Settings.HistoryOnPhone)); break;
            case "clipboard_image": ImageFromPhone(m); break;
            case "transfer_pause": Files.Paused = m.Bool("paused"); break;
            case "p2p_request": GoDirect(p, m.Str("reason") == "files"); break; case "p2p_hosted" or "p2p_host_failed": _hosted?.TrySetResult(m); break; case "p2p_failed": AppHost.Log($"Wi-Fi Direct: {m.Str("error")}"); break;
            case "phone_status": if (!m.ContainsKey("hotspot") && StatusOf(p)?["hotspot"] is { } was) m["hotspot"] = was.DeepClone(); _status[p] = m; PhoneBattery(p, m); if (m.Bool("hotspot")) _hotspotOn = p.Address; Changed?.Invoke(); break;
            case "pong": if (_quality.TryGetValue(p, out var lq)) lq.Answered((long)m.Num("seq")); break;
            case "phone_api_reply": _tunnel.Reply(m); break;
            case "ring_state": if (Phone == p) RingCard(m.Bool("on")); Ringing = m.Bool("on"); if (m.Str("error") is { Length: > 0 } e) Said?.Invoke($"The phone didn't ring: {e}"); Changed?.Invoke(); break;
            case "hotspot_result": if (m.Bool("on") && m.Str("error").Length == 0) _hotspotOn = p.Address; Said?.Invoke(m.Str("error") is { Length: > 0 } h ? h : m.Str("message")); break;
            case "call": OnCall(m); break;
            case "call_result": if (m.Str("action") != "silence" || !m.Bool("ok")) Cards.Tell(m.Bool("ok") ? "PhoneLink" : "That didn't work", m.Str("message")); break;
            case "call_log":
                if (p != Phone) break;
                CallsProblem = m.Str("error"); CallsAt = DateTime.Now;
                Calls = [.. (m["calls"] as JsonArray ?? []).OfType<JsonObject>().Select(c => new PastCall(c.Str("name"), c.Str("number"), c.Str("kind") is { Length: > 0 } k ? k : "other", DateTimeOffset.FromUnixTimeMilliseconds((long)c.Num("at")).LocalDateTime, c.Int("seconds")))]; CallsChanged?.Invoke(); break;
            case "api_key": if (p == Phone) _api = (m.Str("key"), m.Int("port", 53318), [.. m.Strings("ips")]); _apiWait?.TrySetResult(true); break;
            case "feature_setting": if (m.Str("name") == "lock_on_disconnect") { Settings.LockOnDisconnect = m.Bool("enabled"); Settings.Save(); } break;
        }
    }

    void PcFiles(PhoneConnection p, JsonObject m)
    {
        if (!Settings.Files) { p.Send(new() { ["type"] = "pc_files_reply", ["id"] = m["id"]?.DeepClone(), ["action"] = m.Str("action"), ["ok"] = false, ["error"] = "Computer files is turned off on this computer (PhoneLink → Remote PC)" }); return; }
        var f = new ComputerFiles(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), Recycle);
        p.Send(f.Handle(m, paths => { On(() => SendFiles(paths, p.Address)); return paths.Count; }, folder => { if (p.Fingerprint.Length == 0) return false; Files.Expect(p.Fingerprint, folder); return true; }));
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
    public void ClearNotes() { Notes.Clear(); Toasts.Clear(); AppHost.Try("clearing history", () => File.Delete(NotesFile)); NotesChanged?.Invoke(); }

    void OnNote(JsonObject m)
    {
        if (!Settings.Rules.Show(m, DateTime.Now)) return;
        string app = m.Str("app") is { Length: > 0 } a ? a : "Phone", title = m.Str("title") is { Length: > 0 } t ? t : app, text = m.Str("text"), otp = m.Str("otp"), key = m.Str("key");
        string Hide(string x) => otp.Length > 0 ? x.Replace(otp, "[code]") : x;
        var past = new PastNote(DateTime.Now, app, Hide(title), Hide(text), m.Str("package"), key, m.Bool("canReply"), m.Bool("canOpen"), key.Length > 0 && m.Bool("canDismiss", true)); Notes.Insert(0, past); if (Notes.Count > 300) Notes.RemoveAt(300);
        AppHost.Try("history", () => File.AppendAllText(NotesFile, JsonSerializer.Serialize(past) + "\n")); NotesChanged?.Invoke();
        bool copied = Settings.CopyCodes && otp.Length is >= 4 and <= 12 && otp.All(c => char.IsAsciiLetterOrDigit(c) || c == '-') && CopyCode(otp);
        if (Settings.Privacy == "hide_text") text = "New notification"; else if (Settings.Privacy == "app_only") (title, text) = (app, "New notification");
        if (_cards.Remove(key, out var old)) old();
        byte[]? icon = null; try { icon = Convert.FromBase64String(m.Str("icon")); } catch (FormatException) { }
        var url = m.Str("url"); if (!Uri.TryCreate(url, UriKind.Absolute, out var u) || u.Scheme is not ("http" or "https")) url = "";
        _ = ShowNote(new(key, app, title, Island.Cut(text, 1000), icon, copied ? "Code copied for one minute" : "", url, m.Bool("canReply"), m.Bool("canOpen"), key.Length > 0 && m.Bool("canDismiss", true)));
    }

    /// <summary>On the island if there is one, else as a normal Windows notification. Our own card is for when Windows shows none at all.</summary>
    async Task ShowNote(PhoneNote n)
    {
        var gone = new CancellationTokenSource(); Action back = gone.Cancel; if (n.Key.Length > 0) _cards[n.Key] = back;
        void Act(string what, string reply = "")
        {
            switch (what)
            {
                case "link": AppHost.Open(n.Link); break;
                case "show": using (var wake = EventWaitHandle.OpenExisting(@"Local\PhoneLink-show")) wake.Set(); break;
                case "reply" when reply.Length == 0: var c = Card(); c.Pop(0); c.Reply(Settings.Replies, r => NoteAct(n.Key, "reply", r)); break;
                default: NoteAct(n.Key, what, reply); break;
            }
        }
        NoteCard Card()
        {
            var card = new NoteCard(n.App, n.Title, n.Text, n.Icon, n.Extra);
            if (n.Link.Length > 0) card.Add("Open link", () => Act("link"));
            if (n.Reply) card.AddReply(Settings.Replies, r => NoteAct(n.Key, "reply", r));
            if (n.Open) card.Add("Open on phone", () => Act("open"));
            if (n.Dismiss) card.Add("Dismiss", () => Act("dismiss"));
            Action close = card.Close; if (n.Key.Length > 0) { _cards[n.Key] = close; card.Closed += (_, _) => { if (_cards.GetValueOrDefault(n.Key) == close) _cards.Remove(n.Key); }; }
            return card;
        }
        if (await Island.Show(n, what => On(() => Act(what)), gone.Token) || gone.IsCancellationRequested) return;
        if (Toasts.Show(n, Act)) { if (n.Key.Length > 0) _cards[n.Key] = () => Toasts.Remove(n.Key); }
        else Card().Pop(8);
    }

    public void NoteAct(string key, string what, string reply = "") { var j = new JsonObject { ["type"] = "notification_action", ["key"] = key, ["action"] = what }; if (reply.Length > 0) j["text"] = reply; Tell(j, reply.Length > 0 ? "Reply sent" : ""); }

    int _code;
    bool CopyCode(string code)
    {
        if (!_clip.Set(code, true)) return false;
        int mine = ++_code;
        Task.Delay(60000).ContinueWith(_ => On(() => { if (mine == _code) _clip.ClearIf(code); })); return true;
    }

    // ------------------------------------------------------------ calls --
    void OnCall(JsonObject m)
    {
        string key = m.Str("key"), state = m.Str("state"); if (key.Length == 0 || state is not ("ringing" or "active" or "ended")) return;
        if (state == "ended")
        {
            if (_calls.Remove(key, out var over)) { over.Card.Close(); var p = Phone; Task.Delay(2500).ContinueWith(_ => p?.Send(new() { ["type"] = "call_log_request", ["limit"] = 50 })); }
            if (_calls.Count == 0) Remote.ResumeAfterCall();
            Changed?.Invoke(); return;
        }
        if (_calls.Count == 0) Remote.PauseForCall();
        if (!_calls.TryGetValue(key, out var x)) { var c = new Call { Key = key }; _calls[key] = x = (c, new CallCard(this, c)); }
        var call = x.Call; bool ringing = state == "ringing"; if (call.Ringing && !ringing) call.Since = DateTime.Now;
        call.Name = m.Str("name") is { Length: > 0 } n ? n : "Unknown caller"; call.Detail = string.Join(" · ", new[] { m.Str("detail"), m.Str("app") }.Where(t => t.Length > 0)); call.Ringing = ringing;
        call.CanAnswer = m.Bool("can_answer", true); call.CanDecline = m.Bool("can_decline", true); call.CanSilence = m.Bool("can_silence"); call.CanReply = m.Bool("can_reply");
        if (!x.Card.IsVisible && !x.Card.Hidden) x.Card.Pop(0); x.Card.Now(); Changed?.Invoke();
    }
    public void CallAct(Call c, string action, string text = "")
    {
        var j = new JsonObject { ["type"] = "call_action", ["key"] = c.Key, ["action"] = action }; if (text.Length > 0) j["text"] = Island.Cut(text, 500);
        if (!Send(j)) { Said?.Invoke("The phone isn't connected"); return; }
        if (action == "silence") c.Silenced = true; if (action == "reply") Said?.Invoke("Declined; sending your message");
        if (_calls.TryGetValue(c.Key, out var x)) x.Card.Now(); Changed?.Invoke();
    }
    public void Dial(string number)
    {
        var d = new string([.. number.Where(c => char.IsAsciiDigit(c) || c is '+' or '*' or '#')]);
        if (!d.Any(char.IsAsciiDigit)) { Said?.Invoke("Enter a phone number"); return; }
        Tell(new() { ["type"] = "call_dial", ["number"] = d }, $"Calling {d} on the phone…");
    }
    public void AskCalls() => Tell(new() { ["type"] = "call_log_request", ["limit"] = 100 });

    // ------------------------------------------------------------ clipboard --
    /// <summary>"Continue on computer": a web link, in this computer's browser.</summary>
    JsonObject OpenFromPhone(JsonObject m)
    {
        var why = !Settings.OpensLinks ? "Opening links from the phone is turned off on the computer" : WebLink.Check(m.Str("url")) is not { } url ? "That isn't a web link" : AppHost.Try("opening a link", () => AppHost.Open(url)) ? "" : "The computer couldn't open it";
        var r = new JsonObject { ["type"] = "open_url_result", ["ok"] = why.Length == 0 }; if (why.Length > 0) r["error"] = why; return r;
    }
    void FromPhone(string text, bool sensitive)
    {
        if (!Settings.ClipboardFromPhone || text.Length == 0) return;
        Island.Tell(new() { ["copied"] = Island.Cut(text, 20000) }, true); History.Copied(text, "Phone", sensitive);
        if (_clip.Set(Island.Cut(text, MaxClipboard), false)) Said?.Invoke("Copied on the phone, ready to paste here");
    }
    void ImageFromPhone(JsonObject m)
    {
        if (!Settings.TakesPictures || m.Str("data").Length > MaxImage * 4 / 3 + 8) return;
        try { var b = new BitmapImage(); b.BeginInit(); b.CacheOption = BitmapCacheOption.OnLoad; b.StreamSource = new MemoryStream(Convert.FromBase64String(m.Str("data"))); b.EndInit(); b.Freeze(); if (_clip.Set(b)) Said?.Invoke("Picture copied on the phone, ready to paste here"); }
        catch (Exception e) when (e is FormatException or NotSupportedException or IOException or COMException) { AppHost.Log($"picture from the phone: {e.Message}"); }
    }
    void OnCopied(string text)
    {
        if (!Settings.CopyToPhone || Phone == null || text.Length is 0 or > MaxClipboard) return;
        if (Settings.ClipboardFilter && Secrets.Reason(text) is { } why) { AppHost.Log($"clipboard: not sent, it looked like {why}"); return; }
        Send(new() { ["type"] = "clipboard", ["text"] = text }); History.Copied(text, "PC");
    }
    void OnCopied(BitmapSource pic) { if (Settings.SendsPictures && Phone != null && Picture(pic) is { } m) Send(m); }
    /// <summary>A picture as the phone takes it, or null when it is too big.</summary>
    static JsonObject? Picture(BitmapSource pic)
    {
        foreach (BitmapEncoder e in new BitmapEncoder[] { new PngBitmapEncoder(), new JpegBitmapEncoder { QualityLevel = 85 }, new JpegBitmapEncoder { QualityLevel = 60 } })
        {
            using var ms = new MemoryStream(); e.Frames.Add(BitmapFrame.Create(pic)); e.Save(ms); if (ms.Length > MaxImage) continue;
            return new() { ["type"] = "clipboard_image", ["mime"] = e is PngBitmapEncoder ? "image/png" : "image/jpeg", ["data"] = Convert.ToBase64String(ms.ToArray()) };
        }
        return null;
    }
    public bool SendText(string text, string done) => Tell(new() { ["type"] = "clipboard", ["text"] = Island.Cut(text, MaxClipboard) }, done);
    /// <summary>Onto this computer's clipboard, without sending it on to the phone.</summary>
    public void CopyHere(string text, string done) => Said?.Invoke(_clip.Set(text, false) ? done : "Another app is using the clipboard. Try again.");
    public void SendClipboard() => SendClipboard(null);
    public void SendClipboard(string? to)
    {
        try
        {
            if (Clipboard.ContainsText()) { Tell(new() { ["type"] = "clipboard", ["text"] = Island.Cut(Clipboard.GetText(), MaxClipboard) }, "Copied to the phone", to); return; }
            if (Clipboard.ContainsFileDropList()) { SendFiles([.. Clipboard.GetFileDropList().OfType<string>()], to); return; }
            if (Clipboard.GetImage() is not { } pic) { Said?.Invoke("Nothing to send: copy some text or a picture first"); return; }
            if (Picture(pic) is { } m) { Tell(m, "Picture copied to the phone", to); return; }
            Said?.Invoke("That picture is too big for the clipboard. Save it and send it as a file.");
        }
        catch (Exception e) when (e is ExternalException or OutOfMemoryException) { Said?.Invoke("Another app is using the clipboard. Try again."); }
    }

    /// <summary>"Continue on phone": the copied link opens there, text and pictures go on its clipboard, files are sent.</summary>
    public void ContinueCopied()
    {
        try
        {
            if (Phone == null) { Report("Connect a phone first"); return; }
            if (Clipboard.ContainsFileDropList()) { SendFiles([.. Clipboard.GetFileDropList().OfType<string>()], null, true); return; }
            if (Clipboard.ContainsText()) { ContinueText(Clipboard.GetText()); return; }
            if (Clipboard.GetImage() is not { } pic) { Report("Nothing to continue: copy a link, text, a picture or files first"); return; }
            if (Picture(pic) is { } m) { if (Tell(m)) Report("Picture copied to the phone"); } else Report("That picture is too big for the clipboard. Save it and send it as a file.");
        }
        catch (Exception e) when (e is ExternalException or OutOfMemoryException) { Report("Another app is using the clipboard. Try again."); }
    }
    void ContinueText(string text)
    {
        if (text.Trim().Length == 0) { Report("Nothing to continue: copy a link, text, a picture or files first"); return; }
        var url = WebLink.Only(text); if (!Tell(url != null ? new() { ["type"] = "open_url", ["url"] = url } : new() { ["type"] = "clipboard", ["text"] = Island.Cut(text, MaxClipboard) })) return;
        History.HandedOff(url != null ? "url" : "text", url ?? text); Report(url != null ? "Opened on the phone" : "Copied to the phone");
    }

    // ------------------------------------------------------------ files --
    /// <summary>For installer_test.ps1: a question about a file, then more notifications than there is room for.</summary>
    public async void TestCards()
    {
        _ = AskFiles(new("Phone", ["photo.jpg"], 1 << 20)).ContinueWith(t => AppHost.Log($"test question: {t.Result}")); await Task.Delay(500);
        for (int i = 0; i < 8; i++) Cards.Tell($"Message {i}", "Hello");
        await Task.Delay(500); Report("Not sent: test");
    }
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
        On(() => { Batch = b; if (!Jobs.Contains(b)) { Jobs.Insert(0, b); if (Jobs.Count > 40) Jobs.RemoveAt(40); } Changed?.Invoke(); });
        double secs = Math.Max(.2, (DateTime.UtcNow - b.Started).TotalSeconds);
        Island.Tell(new() { ["direction"] = b.Sending ? "send" : "receive", ["peer"] = b.Peer, ["files"] = b.Files, ["done"] = b.Done, ["total"] = b.Total, ["finished"] = b.Finished, ["failed"] = b.Failed, ["speed"] = $"{b.Done * 8 / secs / 1e6:0} Mbit/s" }, b.Finished);
    }

    async Task<Peer?> Where(PhoneConnection? of = null)
    {
        if ((of ?? Phone) is not { Fingerprint.Length: > 0 } p) { Said?.Invoke("The phone isn't connected. Open PhoneLink on the phone."); return null; }
        if (p.Far) { if (Relay.PhonePort(p.Fingerprint) is { } port) return new Peer("127.0.0.1", port, p.Fingerprint, p.Name); Said?.Invoke("The phone's internet link closed. Try again."); return null; }
        var to = await Files.Find(p.Fingerprint, p.Name, p.Ips, p.Port);
        if (to == null && !p.Internet && p.Can.Contains("p2p_host")) { Said?.Invoke("No shared network: joining the phone's own Wi-Fi…"); to = await Direct(p, true); }
        if (to == null) Said?.Invoke("Can't reach the phone over the network. Connect both to the same Wi-Fi (the phone's hotspot works too)."); else _directUsed = DateTime.UtcNow;
        return to;
    }

    public async void SendFiles(IReadOnlyList<string> paths, string? phone = null, bool open = false)
    {
        var files = paths.SelectMany(p => Directory.Exists(p) ? Directory.EnumerateFiles(p) : File.Exists(p) ? [p] : []).ToList();
        if (files.Count == 0) { Said?.Invoke("No files to send"); return; }
        Said?.Invoke("Looking for the phone…");
        var link = phone == null ? null : LinkTo(phone); if (phone != null && link == null) { Report("That phone isn't connected any more"); return; }
        string? said = null; void Hear(string t) => said = t; Peer? to; Said += Hear; try { to = await Where(link); } finally { Said -= Hear; }
        if (to == null) { if (said != null) Unseen(said); return; }
        var b = new Batch { Sending = true, Peer = to.Name, Files = files.Count, Total = files.Sum(f => new FileInfo(f).Length) };
        Said?.Invoke("Accept the files on the phone if it asks."); Files.Paused = false; OnProgress(b);
        await Task.Run(() => Files.Send(to, files, b, open));
        Report(b.Failed ? $"Not sent: {b.Error}" : files.Count == 1 ? "Sent" : $"{files.Count} files sent");
    }
    public void ClearJobs() { Jobs.RemoveAll(j => j.Finished); if (Batch?.Finished == true) Batch = null; Changed?.Invoke(); }
    public void Pause(bool on) { Files.Paused = on; Send(new() { ["type"] = "transfer_pause", ["paused"] = on }); Changed?.Invoke(); }
    public void StopTransfer(Batch b) { if (b.Finished) return; if (b.Sending) b.Stop.Cancel(); else if (b.Fetched) b.Stop.Cancel(); else { Files.CancelReceiving(); Send(new() { ["type"] = "transfer_cancel" }); b.Stop.Cancel(); } }

    readonly SemaphoreSlim _one = new(1); (Peer Peer, DateTime Until)? _where;
    DateTime _noWay; async Task<string?> Key()
    {
        if (_api is { } a) return a.Key; _apiWait = new(); Send(new() { ["type"] = "api_key_request" });
        if (await Task.WhenAny(_apiWait.Task, Task.Delay(6000)) == _apiWait.Task && _api is { } b) return b.Key; Said?.Invoke("The phone didn't answer. Update PhoneLink on the phone."); return null;
    }
    /// <summary>Where the phone's file and photo service is, and the key to it.</summary>
    /// <param name="small">A request that also fits over Bluetooth: then the Peer may be null, meaning that way.</param>
    async Task<(Peer? Peer, string Key)?> Api(bool small = false)
    {
        await _one.WaitAsync();
        try
        {
            if (Phone is not { } p) { Said?.Invoke("The phone isn't connected. Open PhoneLink on the phone."); return null; }
            if (await Key() is not { } key) return null; if (small && p.Internet) return (null, key);      // like Bluetooth: the control link carries it
            if (_where is not { } w || w.Until < DateTime.UtcNow || w.Peer.Fingerprint != p.Fingerprint)
            {
                Peer? to = null;
                if (small) { if (DateTime.UtcNow > _noWay) { to = await Files.Find(p.Fingerprint, p.Name, p.Ips, p.Port); if (to == null) _noWay = DateTime.UtcNow.AddSeconds(30); } if (to == null) return (null, key); }
                else { to = await Where(); if (to == null) { _where = null; return null; } _noWay = default; }
                _where = w = (to, DateTime.UtcNow.AddSeconds(30));
            }
            return (p.Far ? w.Peer : w.Peer with { Port = _api!.Value.Port }, key);
        }
        finally { _one.Release(); }
    }
    /// <summary>One request, over the network if there is one between the two, else over the message link.</summary>
    async Task<byte[]> Small(string method, string what, string query, Peer? to, string key, byte[]? send = null)
    {
        if (to != null) return await Files.PhoneBytes(to, key, what, query, method, send); var (status, body) = await _tunnel.Call(method, what, key, query, send);
        return status is >= 200 and < 300 ? body : throw Transfer.No(status, System.Text.Encoding.UTF8.GetString(body));
    }
    /// <summary>Asks the phone's own file and photo service. What went wrong comes back as Problem, with the Android permission that would fix it, if that's it.</summary>
    public async Task<Answer> Ask(string method, string what, string query = "", JsonObject? send = null)
    {
        if (Phone == null) return new(null, "Connect a phone first.");
        string? said = null; void Hear(string t) => said = t;
        for (int go = 0; ; go++)
        {
            Said += Hear; (Peer?, string)? got; try { got = await Api(true); } finally { Said -= Hear; }
            if (got is not { } a) return new(null, said ?? "The phone didn't answer.");
            try { var d = await Small(method, what, query, a.Item1, a.Item2, send == null ? null : System.Text.Encoding.UTF8.GetBytes(send.ToJsonString())); return new(d.Length == 0 ? [] : JsonNode.Parse(d) as JsonObject ?? [], ""); }
            catch (Transfer.PhoneSaidNo e) when (e.Permission.Length == 0 && e.Code == 403 && go == 0) { _api = null; }      // the phone app restarted: its key is new
            catch (Transfer.PhoneSaidNo e) { return new(null, e.Message, e.Permission); }
            catch (Exception e) when (e is IOException or System.Net.Http.HttpRequestException or OperationCanceledException or JsonException) { _where = null; if (a.Item1 != null && go < 2 && (send == null || e is System.Net.Http.HttpRequestException { HttpRequestError: System.Net.Http.HttpRequestError.ConnectionError })) { _noWay = DateTime.UtcNow.AddSeconds(30); continue; } return new(null, "Can't reach the phone: " + e.Message); }      // the Wi-Fi went away: over Bluetooth then
        }
    }
    public sealed record Answer(JsonObject? Got, string Problem, string Permission = "");
    /// <summary>Copies one photo or video for the backup, quietly.</summary>
    /// <param name="p">The phone the backup is of: it stops if another one takes over.</param>
    public async Task<long> SavePhoto(PhoneConnection p, string kind, string id, string path, CancellationToken stop)
    {
        if (Phone != p) throw new IOException("The phone disconnected.");
        if (await Api(!p.Far) is not ({ } peer, var key)) throw new IOException("Connect the phone and this computer to the same Wi-Fi to back up photos.");
        return await Files.Save(peer, key, "media/file", $"&kind={kind}&id={id}", path, stop);
    }
    public void AskPermission(string name) => Tell(new() { ["type"] = "request_permission", ["name"] = name }, "Tap the notification on the phone to allow it");

    /// <summary>A small picture of a photo or video on the phone.</summary>
    public async Task<byte[]?> Thumb(string kind, string id, int size = 0)
    {
        try { return await Api(true) is { } a ? await Small("GET", "media/thumb", $"&kind={kind}&id={id}{(size > 0 ? $"&size={size}" : "")}", a.Peer, a.Key) : null; }
        catch (Exception e) when (e is IOException or System.Net.Http.HttpRequestException or OperationCanceledException) { return null; }
    }

    readonly SemaphoreSlim _two = new(2);
    /// <param name="what">files/get with a path, or media/file with a kind and id.</param>
    async Task<bool> Get(string what, string query, string name, long size, string folder, bool open)
    {
        await _two.WaitAsync();
        try
        {
            if (await Api() is not ({ } peer, var key)) return false;
            var b = new Batch { Sending = false, Fetched = true, Peer = peer.Name, Files = 1, Total = size, Current = name }; OnProgress(b);
            await Task.Run(() => Files.Fetch(peer, key, what, query, name, folder, b)); if (b.Failed) Said?.Invoke($"Not downloaded: {b.Error}"); else if (open && b.Saved.Length > 0) AppHost.Open(b.Saved);
            return !b.Failed;
        }
        finally { _two.Release(); }
    }
    public Task<bool> Fetch(string path, long size, bool open = false) => Get("files/get", "&path=" + Uri.EscapeDataString(path), path[(path.LastIndexOf('/') + 1)..], size, Settings.Folder, open);
    public Task<bool> FetchMedia(string kind, string id, string name, long size, string album, bool open = false) => Get("media/file", $"&kind={kind}&id={id}", name, size, Path.Combine(Settings.Folder, "Gallery", Transfer.SafeName(album)), open);

    /// <summary>Puts files into a folder of the phone (or its photos, when folder is null).</summary>
    public async Task Upload(IReadOnlyList<string> paths, string? folder)
    {
        var files = paths.Where(File.Exists).ToList(); if (files.Count == 0) { Said?.Invoke("No files to send"); return; }
        if (await Api() is not ({ } peer, var key)) return;
        var b = new Batch { Sending = true, Direct = true, Peer = peer.Name, Files = files.Count, Total = files.Sum(f => new FileInfo(f).Length) }; OnProgress(b);
        await Task.Run(() => Files.Put(peer, key, files, folder, b)); Said?.Invoke(b.Failed ? $"Not sent: {b.Error}" : files.Count == 1 ? "Sent" : $"{files.Count} files sent");
    }

    // ------------------------------------------------------------ buttons --
    public void Ring() { if (Ringing) Tell(new() { ["type"] = "ring_stop" }, "Stopped ringing"); else if (Tell(new() { ["type"] = "ring" }, "Ringing the phone")) Ringing = true; Changed?.Invoke(); }
    public void PhoneMedia(string a, string? to = null) => Tell(new() { ["type"] = "phone_media", ["action"] = a }, "", to);
    /// <summary>A phone's name here: the one it was given, else its own.</summary>
    public string NameOf(string address, string own) => Settings.Names.GetValueOrDefault(address) is { Length: > 0 } n ? n : own;
    public void Rename(string address, string name) { name = Island.Cut(name.Trim(), 60); if (name.Length == 0) Settings.Names.Remove(address); else Settings.Names[address] = name; Settings.Save(); foreach (var l in _links.Where(l => l.Address == address)) l.Nick = name; Changed?.Invoke(); }
    public void Drop(PhoneConnection p) => p.Dispose();
    /// <summary>Has the phone drop the link and build it up again, so that this is tried and not assumed.</summary>
    public void Reconnect() => Reconnect(Phone);
    public async void Reconnect(PhoneConnection? p) { if (p == null || !Tell(new() { ["type"] = "session_reconnect" }, "Asked the phone to reconnect", p.Address)) return; LinkLog.Add(p.Address, "reconnect requested", "Asked the phone to reconnect"); await Task.Delay(600); p.Dispose(); }
    public void SetHotspot(bool on) { if (Tell(new() { ["type"] = "hotspot", ["on"] = on }, on ? "Turning on the phone's hotspot…" : "Turning off the phone's hotspot…") && on && Phone is { } p) JoinHotspot(p); }
    public bool OpenOnPhone(string url, string? to = null)
    {
        if (WebLink.Check(url) is { } u) return Tell(new() { ["type"] = "open_url", ["url"] = u }, "Opened on the phone", to);
        Said?.Invoke("That isn't a web address"); return false;
    }
    JsonObject PictureQuality() { var q = Settings.Mirror; var j = new JsonObject { ["preset"] = q.Preset, ["adaptive"] = q.Adaptive }; if (q.Preset == "custom") { j["max_short"] = q.Short; j["fps"] = q.Fps; j["bitrate"] = q.Mbit * 1_000_000; } return j; }
    public void ShowPhoneScreen() => ShowPhoneScreen(null);
    public void ShowPhoneScreen(PhoneConnection? of) { var m = new JsonObject { ["type"] = "mirror_request", ["quality"] = PictureQuality() }; Said?.Invoke((of ?? Phone)?.Send(m) == true ? "Approve the screen-sharing request on your phone" : "The phone isn't connected. Open PhoneLink on the phone."); }
    public void ApplyQuality()
    {
        Settings.Save(); if (_mirrors.Count == 0) { Said?.Invoke("Saved; new sessions start at this quality"); return; }
        foreach (var a in _mirrors.Keys) { var j = PictureQuality(); j["type"] = "mirror_config"; LinkTo(a)?.Send(j); } Said?.Invoke("Applied to the live session; saved for new ones");
    }

    public void Dispose() { Collab.Stop(); if (_group != null) Wifi.LeaveGroup(_group.Value.Back); SystemEvents.SessionSwitch -= OnSession; Remote.EndTerminal(); foreach (var l in _links.ToList()) l.Dispose(); _bt.Dispose(); _door.Dispose(); Relay.Dispose(); Files.Dispose(); }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct SHFILEOPSTRUCT { public nint hwnd; public uint wFunc; [MarshalAs(UnmanagedType.LPWStr)] public string pFrom; [MarshalAs(UnmanagedType.LPWStr)] public string? pTo; public ushort fFlags; [MarshalAs(UnmanagedType.Bool)] public bool fAnyOperationsAborted; public nint hNameMappings; [MarshalAs(UnmanagedType.LPWStr)] public string? lpszProgressTitle; }
    [DllImport("shell32", CharSet = CharSet.Unicode)] static extern int SHFileOperation(ref SHFILEOPSTRUCT op);
}

/// <summary>This computer's clipboard: tells about new copies, except the ones made here on the phone's behalf.</summary>
sealed class ClipboardWatch
{
    readonly Action<string> _copied; readonly Action<BitmapSource> _picture; string? _ours; long _oursPicture;
    public ClipboardWatch(Action<string> copied, Action<BitmapSource> picture)
    {
        _copied = copied; _picture = picture;
        var h = new System.Windows.Interop.HwndSource(new System.Windows.Interop.HwndSourceParameters("PhoneLink clipboard") { ParentWindow = -3 });
        h.AddHook((nint _, int msg, nint _, nint _, ref bool _) => { if (msg == 0x031D) { var n = ++_change; Application.Current.Dispatcher.BeginInvoke(DispatcherPriority.Normal, () => Look(n, 5)); } return 0; });
        AddClipboardFormatListener(h.Handle); _keep = h;
    }
    readonly object _keep; int _change;

    /// <summary>
    /// Reads a new copy, not at once and not on the window's thread: while the other program is still handing it
    /// over, reading waits for that program, and if it is busy PhoneLink would freeze with it.
    /// </summary>
    async void Look(int change, int tries)
    {
        await Task.Delay(150); if (change != _change) return;       // something newer was copied: that has its own turn
        try
        {
            var (t, pic) = await Read(); if (change != _change) return;
            if (pic != null) { if (Environment.TickCount64 - _oursPicture > 3000) _picture(pic); return; }
            if (t == null || t == _ours) return;
            _ours = null; _copied(t);
        }
        catch (OutOfMemoryException) { }
        catch (ExternalException e) { if (tries > 1) Look(change, tries - 1); else AppHost.Log($"clipboard: couldn't read a copy: {e.Message}"); }
    }

    static Task<(string?, BitmapSource?)> Read()
    {
        var done = new TaskCompletionSource<(string?, BitmapSource?)>(TaskCreationOptions.RunContinuationsAsynchronously);
        var reader = new Thread(() =>
        {
            try { done.SetResult(Now()); } catch (Exception e) { done.SetException(e); }
            Dispatcher.CurrentDispatcher.InvokeShutdown();
        }) { IsBackground = true, Name = "clipboard" };
        reader.SetApartmentState(ApartmentState.STA); reader.Start(); return done.Task;

        static (string?, BitmapSource?) Now()
        {
            var d = Clipboard.GetDataObject(); if (d == null) return default;
            if (d.GetDataPresent("ExcludeClipboardContentFromMonitorProcessing") || d.GetDataPresent("Clipboard Viewer Ignore")) return default;       // a password manager's
            if (d.GetDataPresent(DataFormats.UnicodeText)) return (d.GetData(DataFormats.UnicodeText) as string ?? "", null);
            if (d.GetDataPresent(DataFormats.FileDrop) || !d.GetDataPresent(DataFormats.Bitmap) || Clipboard.GetImage() is not { } pic) return default;
            var own = new WriteableBitmap(pic); own.Freeze(); return (null, own);        // frozen: for the window's thread
        }
    }

    /// <param name="secret">Keeps it out of Windows' clipboard history and cloud clipboard.</param>
    public bool Set(string text, bool secret)
    {
        _ours = text; var d = new DataObject(DataFormats.UnicodeText, text);
        if (secret) { d.SetData("ExcludeClipboardContentFromMonitorProcessing", new MemoryStream(new byte[4])); d.SetData("CanIncludeInClipboardHistory", new MemoryStream(new byte[4])); d.SetData("CanUploadToCloudClipboard", new MemoryStream(new byte[4])); }
        return Put(d);
    }
    public bool Set(BitmapSource pic) { _oursPicture = Environment.TickCount64; var d = new DataObject(); d.SetImage(pic); return Put(d); }
    static bool Put(DataObject d) { try { Clipboard.SetDataObject(d, true); return true; } catch (ExternalException e) { AppHost.Log($"clipboard: {e.Message}"); return false; } }
    public void ClearIf(string text) { try { if (Clipboard.ContainsText() && Clipboard.GetText() == text) Clipboard.Clear(); } catch (ExternalException) { } }
    [DllImport("user32")] static extern bool AddClipboardFormatListener(nint h);
}
