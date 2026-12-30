using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using PhoneLink.Core;
using TVCast.Core;
using WinCommon;
using Windows.Media.Control;

namespace PhoneLinkApp;

/// <summary>Lets the phone be this computer's touchpad, keyboard, media remote, power button and second screen.</summary>
public sealed class Remote(Settings s, Func<JsonObject, bool> send, Func<string, string, Task<bool>> confirm)
{
    static string CommandsFile => Path.Combine(AppHost.DataDir, "commands.json");
    static readonly Dictionary<string, ushort> Keys = new()
    {
        ["Return"] = 0x0D, ["BackSpace"] = 0x08, ["Tab"] = 0x09, ["Escape"] = 0x1B, ["Delete"] = 0x2E, ["Home"] = 0x24, ["Left"] = 0x25, ["Up"] = 0x26, ["Right"] = 0x27, ["Down"] = 0x28,
        ["Page_Up"] = 0x21, ["Page_Down"] = 0x22, ["End"] = 0x23, ["Insert"] = 0x2D, ["Print"] = 0x2C, ["Menu"] = 0x5D, ["space"] = 0x20, ["Shift"] = 0xA0, ["Control"] = 0xA2, ["Alt"] = 0xA4, ["Super"] = 0x5B, ["KP_Add"] = 0x6B, ["KP_Subtract"] = 0x6D,
        ["F1"] = 0x70, ["F2"] = 0x71, ["F3"] = 0x72, ["F4"] = 0x73, ["F5"] = 0x74, ["F6"] = 0x75, ["F7"] = 0x76, ["F8"] = 0x77, ["F9"] = 0x78, ["F10"] = 0x79, ["F11"] = 0x7A, ["F12"] = 0x7B,
    };
    double _restX, _restY, _wheelX, _wheelY;
    volatile bool _screenOff;

    // ------------------------------------------------------------ touchpad and keyboard --
    public void Input(JsonObject m)
    {
        var e = m.Str("e");
        if (e is "key" or "text" ? !s.Keyboard : !s.Pointer) return;
        bool second = m.Str("target") == "extension"; if (second && Extension == null) return;
        Interlocked.Exchange(ref _lastInput, DateTime.Now.Ticks);
        if (_screenOff) { _screenOff = false; ScreenPower(true); }
        switch (e)
        {
            case "move":
                _restX += Math.Clamp(m.Num("dx"), -4000, 4000); _restY += Math.Clamp(m.Num("dy"), -4000, 4000); int dx = (int)_restX, dy = (int)_restY; _restX -= dx; _restY -= dy;
                if ((dx | dy) != 0 && GetCursorPos(out var at)) SetCursorPos(at.X + dx, at.Y + dy); break;       // exact, without Windows' own acceleration on top
            case "abs" when second: var on = Extension!.Value; SetCursorPos(on.X + (int)(Math.Clamp(m.Num("x"), 0, 1) * (on.Width - 1)), on.Y + (int)(Math.Clamp(m.Num("y"), 0, 1) * (on.Height - 1))); break;
            case "gesture": if (s.Gestures) Gesture(m.Str("id"), m.Str("detail")); break;
            case "window": if (s.Gestures) DragWindow(m.Str("a"), m.Num("dx"), m.Num("dy")); break;
            case "abs": Mouse(0x8001, (int)(Math.Clamp(m.Num("x"), 0, 1) * 65535), (int)(Math.Clamp(m.Num("y"), 0, 1) * 65535)); break;
            case "button":
                var (down, up) = m.Str("b") switch { "right" => (0x8u, 0x10u), "middle" => (0x20u, 0x40u), _ => (0x2u, 0x4u) };
                var a = m.Str("a") is { Length: > 0 } x ? x : "click";
                for (int i = 0; i < (a == "double" ? 2 : 1); i++) { if (a != "up") Mouse(down); if (a != "down") Mouse(up); }
                break;
            case "scroll":
                _wheelX += m.Num("dx") * 8; _wheelY -= m.Num("dy") * 8; int wx = (int)_wheelX, wy = (int)_wheelY; _wheelX -= wx; _wheelY -= wy;
                if (wy != 0) Mouse(0x800, data: wy); if (wx != 0) Mouse(0x1000, data: wx); break;
            case "zoom": int z = Math.Clamp(m.Int("steps"), -10, 10); if (z != 0) { Key(Keys["Control"], true); Mouse(0x800, data: z * 120); Key(Keys["Control"], false); } break;
            case "key": Press(m.Str("key"), [.. m.Strings("mods")]); break;
            case "text": Type(m.Str("text")); break;
        }
    }

    /// <summary>The touchpad gestures of the phone and what they do here: the Windows shortcut for what they do on Linux.</summary>
    static readonly Dictionary<string, string> Gestures = new()
    {
        ["S01"] = "volume-up", ["S02"] = "volume-down", ["S03"] = "brighter", ["S04"] = "dimmer", ["S07"] = "next", ["S08"] = "previous", ["S09"] = "previous", ["S10"] = "play", ["S11"] = "next",
        ["E01"] = "Alt+Left", ["E03"] = "Alt+Right", ["E05"] = "Super+n", ["E07"] = "Super", ["E09"] = "Super+x", ["E10"] = "Super+n", ["E11"] = "Super+a", ["E12"] = "Super+t", ["E15"] = "Alt+Tab",
        ["T01"] = "Super+Tab", ["T02"] = "notepad", ["T03"] = "screensaver", ["T04"] = "Super+d", ["T05"] = "Super+Tab", ["T06"] = "Super+n", ["T07"] = "lock", ["T08"] = "display-off", ["T09"] = "Super+e", ["T10"] = "Print",
        ["G12"] = "Super+Tab", ["G13"] = "Super+d", ["G14"] = "Control+Super+Left", ["G15"] = "Control+Super+Right", ["G16"] = "move-window", ["G17"] = "Super", ["G18"] = "Super+d", ["G19"] = "Super+Tab", ["G20"] = "Super+d", ["G21"] = "Control+Super+Left", ["G22"] = "Control+Super+Right",
        ["A08"] = "zoom", ["A09"] = "Super+a", ["A10"] = "Control+Shift+Escape", ["A11"] = "Print", ["A12"] = "Super+m",
    };
    int _dimming;
    void Gesture(string id, string detail)
    {
        if (!Gestures.TryGetValue(id, out var what)) return;
        void Tap(ushort vk) { Key(vk, true); Key(vk, false); }
        switch (what)
        {
            case "volume-up": if (s.Media) Tap(0xAF); break; case "volume-down": if (s.Media) Tap(0xAE); break; case "next": if (s.Media) Tap(0xB0); break; case "previous": if (s.Media) Tap(0xB1); break; case "play": if (s.Media) Tap(0xB3); break;
            case "brighter" or "dimmer": if (s.Media && Interlocked.Exchange(ref _dimming, 1) == 0) Task.Run(() => { try { if (Brightness() is { } b) SetBrightness(b + (what == "brighter" ? 5 : -5)); } catch (Exception e) { AppHost.Log($"brightness: {e.Message}"); } finally { _dimming = 0; } }); break;
            case "lock": if (s.Power) LockWorkStation(); break; case "display-off": if (s.Power) Power("screen_off", ""); break; case "notepad": Process.Start(new ProcessStartInfo("notepad.exe") { UseShellExecute = true })?.Dispose(); break; case "screensaver": PostMessage(0xFFFF, 0x0112, 0xF140, 0); break;
            case "zoom": Press(detail == "in" ? "KP_Add" : "KP_Subtract", ["Super"]); break; case "move-window": break;
            case "Super": Tap(Keys["Super"]); break;
            default: var k = what.Split('+'); Press(k[^1], [.. k[..^1]]); break;
        }
    }

    nint _held; double _heldX, _heldY;
    /// <summary>Three fingers move the window in front.</summary>
    void DragWindow(string a, double dx, double dy)
    {
        if (a == "end") { _held = 0; return; }
        if (a == "begin")
        {
            _held = GetForegroundWindow(); if (_held == GetShellWindow() || !GetWindowRect(_held, out var r0)) { _held = 0; return; }
            if (IsZoomed(_held)) { ShowWindow(_held, 9); GetWindowRect(_held, out r0); } (_heldX, _heldY) = (r0.L, r0.T); return;
        }
        if (_held == 0) return; _heldX += Math.Clamp(dx, -4000, 4000); _heldY += Math.Clamp(dy, -4000, 4000); SetWindowPos(_held, 0, (int)_heldX, (int)_heldY, 0, 0, 0x4015);       // size, order and focus stay; without waiting for it
    }
    struct RECT { public int L, T, R, B; }
    [DllImport("user32")] static extern nint GetForegroundWindow();
    [DllImport("user32")] static extern nint GetShellWindow();
    [DllImport("user32")] static extern bool GetWindowRect(nint h, out RECT r);
    [DllImport("user32")] static extern bool IsZoomed(nint h);
    [DllImport("user32")] static extern bool ShowWindow(nint h, int how);
    [DllImport("user32")] static extern bool SetWindowPos(nint h, nint after, int x, int y, int w, int ht, uint flags);
    /// <summary>A click where the pointer already is.</summary>
    public static void ClickHere() { Mouse(2); Mouse(4); }

    static void Press(string key, List<string> mods)
    {
        ushort vk; bool shift = false;
        if (!Keys.TryGetValue(key, out vk))
        {
            if (key.Length != 1) return;
            short k = VkKeyScan(key[0]);
            if (k == -1) { if (mods.Count == 0) Type(key); return; }
            vk = (ushort)(k & 0xFF); shift = (k & 0x100) != 0 && !mods.Contains("Shift");
        }
        var held = mods.Where(x => x is "Shift" or "Control" or "Alt" or "Super").Select(x => Keys[x]).ToList(); if (shift) held.Add(Keys["Shift"]);
        foreach (var h in held) Key(h, true);
        Key(vk, true); Key(vk, false);
        for (int i = held.Count - 1; i >= 0; i--) Key(held[i], false);
    }

    static void Type(string text)
    {
        foreach (var c in Island.Cut(text, 2000))
            if (c is '\n' or '\r') { Key(0x0D, true); Key(0x0D, false); }
            else if (c == '\t') { Key(0x09, true); Key(0x09, false); }
            else { Send(new() { type = 1, ki = new() { wScan = c, dwFlags = 4 } }); Send(new() { type = 1, ki = new() { wScan = c, dwFlags = 6 } }); }
    }

    static void Mouse(uint flags, int x = 0, int y = 0, int data = 0) => Send(new() { type = 0, mi = new() { dx = x, dy = y, mouseData = data, dwFlags = flags } });
    static void Key(ushort vk, bool down)
    {
        uint ext = vk is >= 0x21 and <= 0x28 or 0x2D or 0x2E or 0x5B or 0x5D or 0x2C ? 1u : 0;       // arrows and friends, or Windows takes them for the number pad
        Send(new() { type = 1, ki = new() { wVk = vk, wScan = (ushort)MapVirtualKey(vk, 0), dwFlags = ext | (down ? 0u : 2u) } });
    }
    static void Send(INPUT i) => SendInput(1, [i], Marshal.SizeOf<INPUT>());

    // ------------------------------------------------------------ buttons --
    public async Task Command(JsonObject m, string phone = "")
    {
        string cmd = m.Str("cmd"), action = m.Str("action");
        bool allowed = cmd switch { "media" or "volume" or "brightness" => s.Media, "power" => m.Str("action") == "open-url" ? s.OpensLinks : s.Power, "run" => s.Commands, _ => true };
        if (!allowed) { send(new() { ["type"] = "remote_status", ["error"] = $"{char.ToUpper(cmd[0])}{cmd[1..]} is turned off on this computer (PhoneLink → Remote PC)" }); return; }
        string? error = null, notice = null;
        try
        {
            switch (cmd)
            {
                case "screen": if (m.Str("token") is { Length: >= 32 and <= 256 } t) { foreach (var old in _tokens.Where(x => x.Value.Until < DateTime.UtcNow)) _tokens.TryRemove(old.Key, out _); _tokens[t] = (DateTime.UtcNow.AddMinutes(15), phone); } return;
                case "media": await Media(action, m); await Task.Delay(250); break;
                case "volume": using (var v = new SpeakerVolume()) { var now = v.Level; if (action == "mute") v.Muted = !v.Muted; else { v.Level = action switch { "up" => now + .05f, "down" => now - .05f, "set" => (float)m.Num("value", now), _ => now }; if (action is "up" or "set") v.Muted = false; } } break;
                case "brightness": var b = Brightness() ?? throw new InvalidOperationException("This screen's brightness can't be changed from Windows"); SetBrightness(action switch { "up" => b + 10, "down" => b - 10, "set" => m.Int("value", b), _ => b }); break;
                case "power":
                    if (s.ConfirmPower && action is "logout" or "suspend" or "poweroff" or "reboot" or "switch_system" && s.ConfirmPower && !await confirm("The phone wants to " + action switch { "logout" => "sign out of this PC", "suspend" => "put this PC to sleep", "reboot" => "restart this PC", "switch_system" => $"restart this PC in {OtherSystem.Name ?? "Linux"}", _ => "shut down this PC" }, "Unsaved work may be lost.")) { error = "Declined on the computer"; break; }
                    notice = Power(action, m.Str("value")); break;
                case "run": Run(m.Int("index", -1), m.Str("name")); break;
            }
        }
        catch (Exception e) { error = e.Message; AppHost.Log($"remote {cmd} {action}: {e.Message}"); }
        var st = await Status(); if (error != null) st["error"] = error; if (notice != null) st["notice"] = notice;
        send(st);
    }

    public async Task<JsonObject> Status()
    {
        float? level = null; bool muted = false; try { using var v = new SpeakerVolume(); (level, muted) = (v.Level, v.Muted); } catch (Exception) { }
        var p = System.Windows.Forms.SystemInformation.PowerStatus; bool battery = (p.BatteryChargeStatus & System.Windows.Forms.BatteryChargeStatus.NoSystemBattery) == 0 && p.BatteryLifePercent <= 1;
        return new()
        {
            ["type"] = "remote_status", ["volume"] = level == null ? null : Math.Round(level.Value, 2), ["muted"] = muted, ["brightness"] = await Task.Run(Brightness),
            ["battery"] = battery ? new JsonObject { ["percent"] = (int)Math.Round(p.BatteryLifePercent * 100), ["charging"] = p.PowerLineStatus == System.Windows.Forms.PowerLineStatus.Online } : null,
            ["player"] = await Player(), ["commands"] = new JsonArray([.. Commands().Select(c => (JsonNode)c.Name)]), ["screen"] = true, ["display_on"] = !_screenOff, ["sound"] = true, ["switch"] = await Task.Run(() => OtherSystem.Name) is { } other ? new JsonObject { ["to"] = other, ["ready"] = true } : null, ["locked"] = Locked, ["gestures"] = new JsonArray(s.Gestures && s.Pointer ? [.. Gestures.Keys.Select(k => (JsonNode)k)] : []),
        };
    }
    public volatile bool Locked;

    static async Task<GlobalSystemMediaTransportControlsSession?> Session() { try { return (await GlobalSystemMediaTransportControlsSessionManager.RequestAsync()).GetCurrentSession(); } catch (Exception) { return null; } }
    /// <summary>What plays on this computer: app, title, artist, playing.</summary>
    public static Task<JsonObject?> Playing() => Player();
    public static Task Play(string action) => Media(action, []);
    static async Task<JsonObject?> Player()
    {
        if (await Session() is not { } x) return null;
        try
        {
            var i = await x.TryGetMediaPropertiesAsync(); var app = x.SourceAppUserModelId.Split('!', '\\')[^1];
            return new() { ["app"] = app.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ? app[..^4] : app, ["title"] = i.Title ?? "", ["artist"] = i.Artist ?? "", ["playing"] = x.GetPlaybackInfo().PlaybackStatus == GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing };
        }
        catch (Exception) { return null; }
    }
    static async Task Media(string action, JsonObject m)
    {
        if (await Session() is not { } x) return;
        switch (action)
        {
            case "playpause": await x.TryTogglePlayPauseAsync(); break; case "next": await x.TrySkipNextAsync(); break; case "previous": await x.TrySkipPreviousAsync(); break; case "stop": await x.TryStopAsync(); break;
            case "seek": var t = x.GetTimelineProperties(); await x.TryChangePlaybackPositionAsync((t.Position + (DateTimeOffset.UtcNow - t.LastUpdatedTime) + TimeSpan.FromSeconds(m.Num("seconds", 10))).Ticks); break;
        }
    }

    List<GlobalSystemMediaTransportControlsSession> _paused = [];
    public async void PauseForCall()
    {
        if (!s.PauseForCalls || _paused.Count > 0) return;
        try { foreach (var x in (await GlobalSystemMediaTransportControlsSessionManager.RequestAsync()).GetSessions()) if (x.GetPlaybackInfo().PlaybackStatus == GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing && await x.TryPauseAsync()) _paused.Add(x); }
        catch (Exception e) { AppHost.Log($"pausing music for the call: {e.Message}"); }
    }
    public async void ResumeAfterCall() { var p = _paused; _paused = []; foreach (var x in p) try { await x.TryPlayAsync(); } catch (Exception) { } }

    static int? Brightness()
    {
        try { using var q = new ManagementObjectSearcher(@"root\wmi", "SELECT CurrentBrightness FROM WmiMonitorBrightness"); foreach (var o in q.Get()) return Convert.ToInt32(o["CurrentBrightness"]); } catch (Exception) { }
        return null;
    }
    static void SetBrightness(int v) { using var q = new ManagementObjectSearcher(@"root\wmi", "SELECT * FROM WmiMonitorBrightnessMethods"); foreach (ManagementObject o in q.Get()) o.InvokeMethod("WmiSetBrightness", [1u, (byte)Math.Clamp(v, 1, 100)]); }

    string? Power(string action, string value)
    {
        AppHost.Log($"remote: {action} (from the phone)");
        static void Shutdown(string a) => Process.Start(new ProcessStartInfo("shutdown.exe", a) { CreateNoWindow = true, UseShellExecute = false })?.Dispose();
        switch (action)
        {
            case "lock": LockWorkStation(); return null;
            case "unlock": throw new InvalidOperationException("Windows doesn't let an app unlock the PC. Use Windows Hello or your PIN.");
            case "screen_off": _screenOff = true; ScreenPower(false); return null;
            case "screen_on": _screenOff = false; ScreenPower(true); return null;
            case "screen_toggle": return Power(_screenOff ? "screen_on" : "screen_off", "");
            case "suspend": Task.Delay(800).ContinueWith(_ => System.Windows.Forms.Application.SetSuspendState(System.Windows.Forms.PowerState.Suspend, false, false)); return "Going to sleep";
            case "poweroff": Shutdown("/s /t 3"); return "Shutting down"; case "reboot": Shutdown("/r /t 3"); return "Restarting";
            case "switch_system": OtherSystem.Choose(); try { Shutdown("/r /t 3"); } catch (System.ComponentModel.Win32Exception) { OtherSystem.Choose(true); throw; } return $"Restarting in {OtherSystem.Name}";
            case "logout": Shutdown("/l"); return null;
            case "open-url": AppHost.Open(WebLink.Check(value) ?? throw new InvalidOperationException("That isn't a web link")); return null;
            case "bluetooth": throw new InvalidOperationException("Turning Bluetooth off would end this connection. Do it in Windows settings.");
            default: throw new InvalidOperationException($"Windows can't do \"{action}\"");
        }
    }
    static void ScreenPower(bool on) { if (on) { Mouse(1, 1, 0); Mouse(1, -1, 0); } else PostMessage(0xFFFF, 0x0112, 0xF170, 2); }

    sealed record Cmd(string Name, string Command);
    static List<Cmd> Commands()
    {
        try
        {
            if (!File.Exists(CommandsFile)) File.WriteAllText(CommandsFile, """
                [
                  {"name": "Open Downloads", "command": "explorer shell:Downloads"},
                  {"name": "Task Manager", "command": "taskmgr"}
                ]
                """);
            return [.. (JsonNode.Parse(File.ReadAllText(CommandsFile)) as JsonArray ?? []).OfType<JsonObject>().Select(o => new Cmd(o.Str("name"), o.Str("command"))).Where(c => c.Name.Length > 0 && c.Command.Length > 0).Take(50)];
        }
        catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException) { AppHost.Log($"commands.json: {e.Message}"); return []; }
    }
    public static void EditCommands() { Commands(); AppHost.Try("commands", () => Process.Start("notepad.exe", $"\"{CommandsFile}\"")?.Dispose()); }
    static void Run(int index, string name)
    {
        // Only what's in this computer's own list: the phone names one, it never sends a command line.
        var all = Commands(); var c = all.Find(x => x.Name == name) ?? (name.Length == 0 && index >= 0 && index < all.Count ? all[index] : null) ?? throw new InvalidOperationException("That command isn't in the list any more");
        Process.Start(new ProcessStartInfo("cmd.exe") { Arguments = $"/c {c.Command}", CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile) })?.Dispose();
    }

    // ------------------------------------------------------------ this screen on the phone --
    readonly ConcurrentDictionary<string, (DateTime Until, string Phone)> _tokens = new();
    int _viewer;
    int _watching; long _lastInput;
    public int Watching => _watching;
    /// <summary>When the phone last moved the pointer or typed here.</summary>
    public DateTime? LastInput => _lastInput == 0 ? null : new DateTime(Interlocked.Read(ref _lastInput));
    int _second;
    /// <summary>Where the display the phone shows as a second screen is, while it does.</summary>
    public System.Drawing.Rectangle? Extension { get; private set; }
    public event Action? Extended;
    public void StopExtension() => Interlocked.Increment(ref _second);
    public void StopWatching() => Interlocked.Increment(ref _viewer);
    /// <summary>The address of the phone that a token came from.</summary>
    public string PhoneOf(string t) => _tokens.TryGetValue(t, out var x) ? x.Phone : "";
    public bool TokenOk(string t)
    {
        for (int i = 0; i < 50 && t.Length > 0; i++) { if (_tokens.TryGetValue(t, out var known) && known.Until > DateTime.UtcNow) return true; Thread.Sleep(100); }      // the token may still be on its way over Bluetooth
        return false;
    }

    public void ServeScreen(Request r)
    {
        if (!TokenOk(r.Q("token"))) { r.Refuse(403, "Not allowed"); return; }
        if (s.PrivacyMode) { r.Refuse(403, "Privacy mode is on: the computer's screen isn't shared. Turn it off in PhoneLink → Remote PC on the computer."); return; }
        if (!s.Screen) { r.Refuse(403, "Screen viewing is turned off on the computer (PhoneLink → Remote PC)"); return; }
        if (Locked) { r.Refuse(503, "The computer is locked."); return; }
        bool second = r.Q("virtual") == "1"; var on = second ? Displays.Pick(s.Extension.Monitor) : null;
        if (second && on == null) { r.Refuse(503, "This computer has no virtual display yet. Set it up in PhoneLink → Screen Extension on the computer."); return; }
        if (on != null) Displays.Shape(on, r.QInt("vw", 1920), r.QInt("vh", 1080));
        int me = second ? Interlocked.Increment(ref _second) : Interlocked.Increment(ref _viewer); int Turn() => second ? _second : _viewer;        // a new viewer takes over from the old one
        using var cap = new ScreenCapture(AppHost.Log, on?.Name); if (second) { Extension = Displays.Bounds(on!); Extended?.Invoke(); }
        int want = r.QInt("w", 1280), q = Math.Clamp(r.QInt("q", 60), 20, 95), fps = second ? Math.Clamp(r.QInt("vfps", 30), 2, 60) : Math.Clamp(r.QInt("fps", 20), 2, 30); if (second) want = 0; bool full = r.Q("chroma") == "444";
        // Over the internet (its relay reaches us from this computer itself) the picture follows the speed of the link.
        var adapt = r.Ip.StartsWith("127.") ? new ScreenQuality(want is > 0 and <= 960) : null; int w = 0, h = 0; byte[] small = [];
        void Use() { if (adapt is { Now: var l }) (want, q, fps, full) = (l.Width, l.Jpeg, l.Fps, l.Full);  (w, h) = Pictures.Fit(cap.Width, cap.Height, want <= 0 ? cap.Width : Math.Clamp(want, 320, 3840), 4320); small = new byte[w * h * 4]; } Use();
        var last = new byte[cap.Width * cap.Height * 4]; bool first = true;
        r.Close = true;
        r.Head(200, "application/x-notifybridge-frames", $"Cache-Control: no-store\r\nX-Screen-Width: {cap.Width}\r\nX-Screen-Height: {cap.Height}\r\nConnection: close\r\n");
        r.Socket.Socket.SendBufferSize = adapt != null ? 16 * 1024 : 192 * 1024;       // skip pictures on a slow network instead of falling behind
        AppHost.Log($"Screen: {r.Ip} is watching ({w}x{h}, {fps} fps)");
        var head = new byte[12]; var clock = Stopwatch.StartNew(); double next = 0, told = 0; int n = 0;
        Interlocked.Increment(ref _watching);
        try
        {
            while (me == Turn() && s.Screen && !s.PrivacyMode && !Locked)
            {
                double wait = next - clock.Elapsed.TotalSeconds; if (wait > 0) Thread.Sleep((int)(wait * 1000) + 1);
                next = clock.Elapsed.TotalSeconds + 1.0 / fps;
                var b = cap.Grab(); byte[] jpeg = [];
                if (first || !b.AsSpan(0, last.Length).SequenceEqual(last)) { Buffer.BlockCopy(b, 0, last, 0, last.Length); Pictures.Scale(last, cap.Width, cap.Height, small, w, h); jpeg = Pictures.Jpeg(small, w, h, q, full); first = false; n++; }
                else if (clock.Elapsed.TotalSeconds - told < 1) continue;
                told = clock.Elapsed.TotalSeconds;
                System.Buffers.Binary.BinaryPrimitives.WriteInt32BigEndian(head, jpeg.Length); System.Buffers.Binary.BinaryPrimitives.WriteInt64BigEndian(head.AsSpan(4), DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
                var start = clock.Elapsed.TotalSeconds; r.Socket.Write(head); r.Socket.Write(jpeg);
                if (adapt != null && jpeg.Length > 0 && adapt.Sent(clock.Elapsed.TotalSeconds - start)) { Use(); first = true; AppHost.Log($"Screen: now {w}px, quality {q}, up to {fps} fps"); }
            }
        }
        finally { Interlocked.Decrement(ref _watching); if (second && me == _second) { Extension = null; Extended?.Invoke(); } AppHost.Log($"Screen: {r.Ip} stopped watching ({n} pictures)"); }
    }

    // ------------------------------------------------------------ terminal --
    Shell? _shell;
    public void Terminal(JsonObject m)
    {
        void Closed(string why) => send(new() { ["type"] = "terminal_closed", ["reason"] = why });
        if (!s.Terminal) { Closed("Terminal is turned off on the computer (PhoneLink → Remote PC)"); return; }
        try
        {
            switch (m.Str("action"))
            {
                case "open": if (_shell is { Alive: true }) _shell.Replay(); else { _shell = new Shell(send); AppHost.Log("terminal opened from the phone"); } break;
                case "input": if (_shell is { Alive: true }) _shell.Write(m.Str("data")); else Closed("No shell open: tap Start"); break;
                case "close": _shell?.End("Closed from the phone"); _shell = null; break;
            }
        }
        catch (Exception e) when (e is IOException or System.ComponentModel.Win32Exception or InvalidOperationException) { Closed($"Terminal error: {e.Message}"); }
    }
    public bool HasTerminal => _shell?.Alive == true;
    public void EndTerminal() { _shell?.End("PhoneLink stopped"); _shell = null; }

    /// <summary>A command prompt whose text goes to the phone.</summary>
    sealed class Shell
    {
        readonly Func<JsonObject, bool> _send; Process _p = null!; readonly StringBuilder _new = new(), _all = new(); readonly Lock _gate = new(); readonly Timer _flush; DateTime _used = DateTime.UtcNow; bool _ended;
        public bool Alive => !_ended && !_p.HasExited;
        public Shell(Func<JsonObject, bool> send) { _send = send; Open(); _flush = new Timer(_ => Flush(), null, 100, 100); }
        void Open()
        {
            var i = new ProcessStartInfo("cmd.exe", "/Q /K chcp 65001>nul") { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, StandardInputEncoding = new UTF8Encoding(false), WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile) };
            var p = _p = Process.Start(i)!;
            foreach (var r in new[] { p.StandardOutput, p.StandardError }) new Thread(() => { var b = new char[4096]; try { int n; while ((n = r.Read(b, 0, b.Length)) > 0) Add(new string(b, 0, n)); } catch (Exception e) when (e is IOException or ObjectDisposedException or InvalidOperationException) { } if (r == p.StandardOutput && p == _p) End("The shell ended"); }) { IsBackground = true }.Start();
        }
        void Add(string t) { t = System.Text.RegularExpressions.Regex.Replace(t, "\x1b\\[[0-9;?]*[A-Za-z]|\r", ""); lock (_gate) { _new.Append(t); _all.Append(t); if (_all.Length > 60000) _all.Remove(0, _all.Length - 60000); if (_new.Length > 60000) _new.Remove(0, _new.Length - 60000); } }
        void Flush()
        {
            if (DateTime.UtcNow - _used > TimeSpan.FromMinutes(30)) { End("Closed after 30 minutes without input"); return; }
            string t; lock (_gate) { if (_new.Length == 0) return; t = _new.ToString(0, Math.Min(3000, _new.Length)); _new.Remove(0, t.Length); }
            _send(new() { ["type"] = "terminal_output", ["data"] = t });
        }
        public void Replay() { string t; lock (_gate) { _new.Clear(); t = _all.ToString(); } _send(new() { ["type"] = "terminal_output", ["data"] = t, ["replay"] = true }); }
        public void Write(string d)
        {
            _used = DateTime.UtcNow;
            if (d.Contains('\x03')) { var old = _p; Add("^C\n"); Open(); try { old.Kill(true); } catch (InvalidOperationException) { } return; }      // Ctrl+C: stop what's running, start afresh
            Add(d); _p.StandardInput.Write(d.Replace("\r\n", "\n").Replace("\n", "\r\n")); _p.StandardInput.Flush();
        }
        public void End(string why) { if (_ended) return; Flush(); _ended = true; _flush?.Dispose(); try { _p.Kill(true); } catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception) { } _send(new() { ["type"] = "terminal_closed", ["reason"] = why }); }
    }

    [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT { public int dx, dy, mouseData; public uint dwFlags, time; public nint extra; }
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk, wScan; public uint dwFlags, time; public nint extra; }
    [StructLayout(LayoutKind.Explicit)] struct INPUT { [FieldOffset(0)] public uint type; [FieldOffset(8)] public MOUSEINPUT mi; [FieldOffset(8)] public KEYBDINPUT ki; }
    struct POINT { public int X, Y; }
    [DllImport("user32")] static extern uint SendInput(uint n, INPUT[] i, int size);
    [DllImport("user32")] static extern bool GetCursorPos(out POINT p);
    [DllImport("user32")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern short VkKeyScan(char c);
    [DllImport("user32")] static extern uint MapVirtualKey(uint c, uint t);
    [DllImport("user32")] static extern bool PostMessage(nint h, uint m, nint w, nint l);
    [DllImport("user32")] public static extern bool LockWorkStation();
}
