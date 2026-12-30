using System.Diagnostics;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using Microsoft.Win32;
using NAudio.CoreAudioApi;
using NAudio.Wave;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>"PhoneLink Camera", which other apps offer as a camera. It is a small DLL that Windows loads into
/// those apps, so it goes where only an administrator can change it: turning it on asks Windows' question once.</summary>
public static class VirtualCamera
{
    public const string Name = "PhoneLink Camera"; const string Key = @"CLSID\{6E0B5C52-7A0D-4B3B-9C55-3F1C2A8E9D41}\InprocServer32"; const int Head = 64, Most = 1920 * 1080 * 4;
    static byte[] Dll() { using var s = typeof(VirtualCamera).Assembly.GetManifestResourceStream("PhoneLinkCamera.dll")!; var b = new byte[s.Length]; s.ReadExactly(b); return b; }
    static string FileName() => $"PhoneLinkCamera-{Convert.ToHexString(SHA256.HashData(Dll()))[..8]}.dll";
    static string? Installed() { using var k = Registry.ClassesRoot.OpenSubKey(Key); return k?.GetValue(null) as string is { } p && File.Exists(p) ? p : null; }
    public static bool On => Installed() != null;
    /// <summary>On, but from an older PhoneLink.</summary>
    public static bool Old => Installed() is { } p && !Path.GetFileName(p).Equals(FileName(), StringComparison.OrdinalIgnoreCase);

    /// <summary>Starts this program once more as administrator to add or remove the camera. Null when that worked, else what went wrong.</summary>
    public static string? Switch(bool on)
    {
        try { using var p = Process.Start(new ProcessStartInfo(Environment.ProcessPath!, on ? "--camera on" : "--camera off") { UseShellExecute = true, Verb = "runas" })!; if (!p.WaitForExit(60000)) return "Windows didn't finish in time"; return p.ExitCode == 0 && On == on ? null : $"Windows couldn't {(on ? "add" : "remove")} the camera ({p.ExitCode})"; }
        catch (System.ComponentModel.Win32Exception e) { return e.NativeErrorCode == 1223 ? "Not turned on: Windows needs your approval for this" : e.Message; }
    }
    /// <summary>The part that runs as administrator.</summary>
    public static int Install(bool on)
    {
        int Reg(string how, string dll) { using var p = Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "regsvr32.exe"), $"/s {how}\"{dll}\"") { UseShellExecute = false })!; p.WaitForExit(); return p.ExitCode; }
        try
        {
            var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "PhoneLink"); var file = Path.Combine(dir, FileName()); int r = 0;
            if (on) { Directory.CreateDirectory(dir); var dll = Dll(); if (!File.Exists(file) || !File.ReadAllBytes(file).AsSpan().SequenceEqual(dll)) File.WriteAllBytes(file, dll); r = Reg("", file); } else if (Installed() is { } now) r = Reg("/u ", now);
            if (r == 0 && Directory.Exists(dir)) foreach (var old in Directory.GetFiles(dir, "PhoneLinkCamera-*.dll")) if (!on || !old.Equals(file, StringComparison.OrdinalIgnoreCase)) try { File.Delete(old); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }      // in use by another app: stays, harmless
            return r;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception) { return Marshal.GetHRForException(e); }
    }

    /// <summary>Hands pictures to the camera, in memory shared with the apps that use it.</summary>
    public sealed class Feed : IDisposable
    {
        readonly MemoryMappedFile _map = MemoryMappedFile.CreateOrOpen(@"Local\PhoneLinkCamera", Head + Most); readonly MemoryMappedViewAccessor _v; readonly Lock _gate = new(); int _seq; bool _done;
        public Feed() { _v = _map.CreateViewAccessor(); _seq = (_v.ReadInt32(4) | 1) + 1; _v.Write(4, _seq); _v.Write(0, 0x4D434C50); }
        public void Show(byte[] bgra, int w, int h)
        {
            if (w * h * 4 > Most) return;
            lock (_gate) { if (_done) return; _v.Write(4, ++_seq); Thread.MemoryBarrier(); _v.Write(8, w); _v.Write(12, h); _v.WriteArray(Head, bgra, 0, w * h * 4); _v.Write(16, Environment.TickCount64); Thread.MemoryBarrier(); _v.Write(4, ++_seq); }
        }
        public void Dispose() { lock (_gate) { if (_done) return; _done = true; _v.Write(16, 0L); _v.Dispose(); _map.Dispose(); } }      // black at once in the other apps
    }
}

/// <summary>The phone's microphone. Windows lets no program make up a microphone, so the sound is played into a virtual
/// audio cable, a device whose other end is a microphone. Without one it can go to speakers.</summary>
public sealed class PhoneMic : IDisposable
{
    static readonly string[] Cables = ["cable input", "voicemeeter", "virtual cable", "virtual audio"];
    public static bool IsCable(string name) => Cables.Any(c => name.Contains(c, StringComparison.OrdinalIgnoreCase));
    public static List<Speaker> Outputs()
    {
        try { using var all = new MMDeviceEnumerator(); return [.. all.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active).Select(d => new Speaker(d.ID, d.FriendlyName))]; }
        catch (Exception e) when (e is COMException or InvalidCastException) { return []; }
    }
    /// <summary>Where the sound goes: what was chosen, else a cable. Null: nowhere.</summary>
    public static Speaker? Target(string chosen) { var all = Outputs(); return (chosen.Length > 0 ? all.Find(s => s.Id == chosen) : null) ?? all.Find(s => IsCable(s.Name)); }
    /// <summary>What Windows plays on now, unless that is a cable: nobody hears those.</summary>
    public static Speaker? Loudspeaker()
    {
        try { using var all = new MMDeviceEnumerator(); using var d = all.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia); if (!IsCable(d.FriendlyName)) return new(d.ID, d.FriendlyName); }
        catch (Exception e) when (e is COMException or InvalidCastException) { }
        return Outputs().Find(s => !IsCable(s.Name));
    }
    /// <summary>What to pick as the microphone in other apps.</summary>
    public static string OtherEnd(string name) => name.Replace("CABLE Input", "CABLE Output", StringComparison.OrdinalIgnoreCase).Replace("VoiceMeeter Input", "VoiceMeeter Output", StringComparison.OrdinalIgnoreCase);

    readonly WasapiOut _out; readonly BufferedWaveProvider _in; public string Name { get; } public bool Muted { get; set; }
    public PhoneMic(Speaker to)
    {
        using var all = new MMDeviceEnumerator(); Name = to.Name; _in = new BufferedWaveProvider(new WaveFormat(48000, 16, 2), TimeSpan.FromSeconds(1)) { DiscardOnBufferOverflow = true }; _out = new WasapiOut(all.GetDevice(to.Id), AudioClientShareMode.Shared, true, 40); _out.Init(_in); _out.Play();
    }
    /// <param name="pcm">16-bit, one channel, 48 kHz.</param>
    public void Push(byte[] pcm)
    {
        if (_in.BufferedDuration > TimeSpan.FromMilliseconds(300)) _in.ClearBuffer();        // a hiccup in the network must not leave the voice late for good
        int n = pcm.Length / 2; var b = new byte[n * 4]; if (!Muted) for (int i = 0; i < n; i++) { b[i * 4] = b[i * 4 + 2] = pcm[i * 2]; b[i * 4 + 1] = b[i * 4 + 3] = pcm[i * 2 + 1]; } _in.AddSamples(b, 0, b.Length);
    }
    public void Dispose() { try { _out.Dispose(); } catch (COMException e) { AppHost.Log($"microphone: {e.Message}"); } }
}

/// <summary>The phone's camera and microphone as this computer's.</summary>
public sealed class CameraWindow : VideoWindow
{
    public static readonly (string Name, int W, int H)[] Sizes = [("480p", 640, 480), ("720p", 1280, 720), ("1080p", 1920, 1080)]; public static readonly int[] Rates = [15, 24, 30, 60];
    public static readonly (string Key, string Name)[] Modes = [("both", "Camera and microphone"), ("camera", "Camera only"), ("mic", "Microphone only")];
    readonly Settings _set; readonly Func<JsonObject, bool> _send; readonly Button _mic, _switch, _flip; VirtualCamera.Feed? _feed; PhoneMic? _sound; bool _soundTried; byte[]? _config; int _w, _h; string _name; volatile string _mode; volatile bool _again;
    CameraSetup S => _set.Camera;
    public string Mode => _mode;
    public string Facing { get; private set; } = "";
    public bool ToApps => _feed != null;

    public CameraWindow(string name, Settings set, Func<JsonObject, bool> send, Action hangUp) : base($"{name} · Camera & Mic", "its camera", hangUp)
    {
        _set = set; _send = send; _name = name; _mode = S.Mode; Width = 860; Height = 600; Numbers.Show(true);
        _switch = B("Switch camera", "camera-photo", () => { S.Front = !S.Front; Apply(); Note($"Switching to the {(S.Front ? "front" : "back")} camera…"); }); _mic = B("", "audio-input-microphone", () => { S.Mic = !S.Mic; _set.Save(); Apply(false); });
        B("Turn the picture", "object-rotate-right", () => { S.Turn = (S.Turn + 90) % 360; Again(); }); _flip = B("Mirror the picture", "object-flip-horizontal", () => { S.Mirror = !S.Mirror; Again(); });
        Popup? menu = null; Button gear = null!; gear = B("Camera settings", "emblem-system", () => { menu = Under(gear, Options(() => menu!.IsOpen = false)); menu.IsOpen = true; }); B("Fullscreen (F11)", "view-fullscreen", Full); Closed += (_, _) => { if (menu != null) menu.IsOpen = false; };
        Loaded += (_, _) => Follow();
    }

    FrameworkElement Options(Action close)
    {
        int mode = Math.Max(0, Array.FindIndex(Modes, x => x.Key == S.Mode)), size = Math.Max(0, Array.FindIndex(Sizes, x => x.W == S.Width)), rate = Math.Max(0, Array.IndexOf(Rates, S.Fps)); Grid Line(string t, UIElement e) => Ui.Columns(10, ("100", Ui.Dim(t)), ("*", e));
        return Ui.Col(9, Line("Use", Ui.Choice(Modes.Select(x => x.Name), mode, i => mode = i)), Line("Resolution", Ui.Choice(Sizes.Select(x => x.Name), size, i => size = i)), Line("Frame rate", Ui.Choice(Rates.Select(x => $"{x} fps"), rate, i => rate = i)),
            Ui.Button("Apply", "emblem-ok", "primary", () => { close(); S.Mode = Modes[mode].Key; (_, S.Width, S.Height) = Sizes[size]; S.Fps = Rates[rate]; Apply(); Note("Camera settings applied"); }));
    }
    void Again() { _set.Save(); _again = true; }
    /// <summary>The settings as they are now, here and on the phone.</summary>
    public void Apply(bool phone = true) { _set.Save(); if (phone) { var j = Config(S); j["type"] = "camera_config"; _send(j); } Follow(); }
    public static JsonObject Config(CameraSetup s) => new() { ["mode"] = s.Mode, ["facing"] = s.Front ? "front" : "back", ["width"] = s.Width, ["height"] = s.Height, ["fps"] = s.Fps };
    /// <summary>Shows what is used: camera, microphone or both.</summary>
    public void Follow()
    {
        bool picture = S.Mode != "mic", sound = S.Mode != "camera"; if (_mode != S.Mode) { _mode = S.Mode; _config = null; _again = true; Latency = null; Shown.Source = Bmp = null; }
        _switch.IsEnabled = picture; _mic.Show(sound); _mic.Set(S.Mic ? "Mic on" : "Mic off", S.Mic ? "audio-input-microphone" : "microphone-disabled"); _mic.Tip(S.Mic ? "Turn the phone's microphone off" : "Turn the phone's microphone on"); if (_sound != null) _sound.Muted = !S.Mic; Numbers.Show(picture);
        if (Bmp == null) { Hint.Text = picture ? "Starting the phone's camera…" : "Microphone only. The phone's camera is off."; Hint.Show(true); }
        if (picture && VirtualCamera.On && _feed == null) try { _feed = new(); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { AppHost.Log($"virtual camera: {e.Message}"); }
        if (!picture) { _feed?.Dispose(); _feed = null; }
        // One doesn't hide the other: with neither set up, the banner says both.
        bool alone = picture && _feed == null, silent = sound && PhoneMic.Target(S.Speaker) == null; var say = new List<string>(); var fix = new List<UIElement>();
        if (alone) { say.Add("Only this window has the picture. Turn on the virtual camera to use it in Zoom, Teams and other apps."); fix.Add(Ui.Button("Turn on", "camera-photo", "primary", () => TurnOn(Note, Follow))); }
        if (silent) { say.Add("The phone's sound goes nowhere yet: as a microphone it needs VB-CABLE (Camera & Mic page)."); if (PhoneMic.Loudspeaker() is { } here) fix.Add(Ui.Button("Play here", "audio-volume-high", "soft", () => { S.Speaker = here.Id; _set.Save(); SoundMoved(); }, $"Hear the phone on {here.Name}. Use headphones, or it may echo.")); }
        Banner(string.Join(" ", say), fix.Count == 0 ? null : Ui.Row(8, [.. fix]));
    }
    public static async void TurnOn(Action<string> say, Action done) { var why = await Task.Run(() => VirtualCamera.Switch(true)); say(why ?? $"Now pick “{VirtualCamera.Name}” as the camera in Zoom, Teams or any other app. Apps that are open need a restart."); done(); }

    protected override string More => _feed != null ? $" · to “{VirtualCamera.Name}”" : " · this window only";
    protected override void Packet(int kind, byte[] d)
    {
        bool picture = _mode != "mic", sound = _mode != "camera"; if (!sound && _sound != null) { _sound.Dispose(); _sound = null; _soundTried = false; }
        switch (kind)
        {
            case 0:
                try
                {
                    if (JsonNode.Parse(d) is not JsonObject i) return; int w = i.Int("w"), h = i.Int("h"); if (w is > 0 and <= 4096 && h is > 0 and <= 4096 && (w != _w || h != _h)) { (_w, _h) = (w & ~1, h & ~1); _config = null; } Facing = i.Str("facing"); bool old = _mode != "both" && !i.ContainsKey("mode");
                    Dispatcher.BeginInvoke(() => { Title = $"{_name} · Camera & Mic{(picture && w > 0 ? $" · {(Facing == "front" ? "Front" : "Back")} camera" : "")}"; if (old) Note("Update PhoneLink on the phone: this version always uses its camera and microphone"); });
                }
                catch (JsonException) { }
                break;
            case 1 when picture: if (_config == null || !_config.AsSpan().SequenceEqual(d)) { _config = d; Start(); } Dec?.Push(d); break;
            case 2 when picture: if (_again && _config != null) { Start(); Dec?.Push(_config); } Dec?.Push(d); break;
            case 5 when sound:
                if (_sound == null && !_soundTried)
                {
                    _soundTried = true; var to = PhoneMic.Target(S.Speaker); string say;
                    try { if (to != null) _sound = new PhoneMic(to) { Muted = !S.Mic }; say = to == null ? "The phone's sound goes nowhere yet: choose a device on the Camera & Mic page" : PhoneMic.IsCable(to.Name) ? $"The phone's microphone is “{PhoneMic.OtherEnd(to.Name)}” in other apps" : $"The phone's microphone plays on {to.Name}"; }
                    catch (Exception e) { say = $"The phone's microphone couldn't be played: {e.Message}"; }
                    AppHost.Log(say); Dispatcher.BeginInvoke(() => { if (!Ended) Note(say); });
                }
                _sound?.Push(d); break;
        }
    }
    /// <summary>The sound goes to another device from now on.</summary>
    public void SoundMoved() { var old = _sound; _sound = null; _soundTried = false; old?.Dispose(); Follow(); }
    void Start()
    {
        _again = false; if (_w == 0) (_w, _h) = (S.Width, S.Height); int turn = S.Turn; bool side = turn is 90 or 270; string f = turn switch { 90 => "transpose=1,", 180 => "hflip,vflip,", 270 => "transpose=2,", _ => "" } + (S.Mirror ? "hflip," : "");
        double k = Math.Min(1, Math.Min(1920.0 / Math.Max(_w, _h), 1080.0 / Math.Min(_w, _h))); int w = (int)(_w * k) & ~1, h = (int)(_h * k) & ~1; Dec?.Dispose(); Dec = new Decoder(BundledFfmpeg.Path(), side ? h : w, side ? w : h, Picture, f, "phone camera");
    }
    protected override void Picture(byte[] px, int w, int h) { if (Ended) return; _feed?.Show(px, w, h); base.Picture(px, w, h); }
    protected override void Finished() => Done();
    protected override void Done() { _feed?.Dispose(); _feed = null; _sound?.Dispose(); _sound = null; _soundTried = true; }
}
