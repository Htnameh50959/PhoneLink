using System.Buffers.Binary;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>What the phone's screen and the phone's camera have in common: a live picture from the phone in a window of its own.</summary>
public abstract class VideoWindow : Window
{
    protected readonly Image Shown = new() { Stretch = Stretch.Uniform }; protected readonly TextBlock Hint; protected readonly Grid Stage; protected readonly DockPanel Face = new(); protected readonly StackPanel Bar = new() { Orientation = Orientation.Horizontal };
    protected readonly Round Numbers; readonly TextBlock _numbers; readonly Round _note; readonly TextBlock _noteText; readonly Round _banner; readonly TextBlock _bannerText; readonly DispatcherTimer _tick = new() { Interval = TimeSpan.FromSeconds(2) }, _gone = new() { Interval = TimeSpan.FromSeconds(4) };
    readonly string _what; long _first; bool _told; protected WriteableBitmap? Bmp; Stopwatch _since = Stopwatch.StartNew(); long _rx, _rx0; int _drawn0, _busy, _drawn; internal Decoder? Dec; protected bool Ended { get; private set; }
    /// <summary>Between the phone taking a picture and it arriving here, if the clocks agree well enough to tell.</summary>
    protected int? Latency; protected bool Frozen;
    /// <summary>Measured here over the last two seconds.</summary>
    public (int W, int H, double Fps, int Kbps, int? Ms) Now { get; private set; }

    protected VideoWindow(string title, string what, Action hangUp)
    {
        _what = what; Title = title; FontFamily = Ui.Font; this.Fill("bg").Ink("text"); WindowStartupLocation = WindowStartupLocation.CenterScreen; Icon = BitmapFrame.Create(new Uri("pack://application:,,,/app.ico")); MaxHeight = double.PositiveInfinity;
        Hint = new() { Text = "Waiting for the picture…", Foreground = Brushes.White, FontSize = 17, FontWeight = FontWeights.Bold, TextWrapping = TextWrapping.Wrap, TextAlignment = TextAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(24), Opacity = .8, IsHitTestVisible = false };
        Round Over(TextBlock t, HorizontalAlignment h, VerticalAlignment v) => new() { Max = 12, Background = new SolidColorBrush(Color.FromArgb(190, 20, 20, 24)), Padding = new Thickness(12, 7, 12, 7), Margin = new Thickness(10), Child = t, HorizontalAlignment = h, VerticalAlignment = v, IsHitTestVisible = false, Visibility = Visibility.Collapsed };
        TextBlock White(double size) => new() { Foreground = Brushes.White, FontSize = size, TextWrapping = TextWrapping.Wrap };
        Numbers = Over(_numbers = White(12), HorizontalAlignment.Left, VerticalAlignment.Bottom); _note = Over(_noteText = White(13.5), HorizontalAlignment.Center, VerticalAlignment.Top); _banner = new Round { Max = 0, Padding = new Thickness(16, 9, 12, 9), Visibility = Visibility.Collapsed }.Fill("accent_soft"); _bannerText = Ui.Text("", 13).Wrap();
        Stage = new Grid { Background = Brushes.Black, Children = { Shown, Hint, Numbers, _note } }; var capsule = new Round { Max = 999, Padding = new Thickness(10, 4, 10, 4), Margin = new Thickness(0, 8, 0, 10), HorizontalAlignment = HorizontalAlignment.Center, Child = Bar }.Fill("surface_glass");
        DockPanel.SetDock(capsule, Dock.Bottom); DockPanel.SetDock(_banner, Dock.Top); Face.Children.Add(_banner); Face.Children.Add(capsule); Face.Children.Add(Stage); Content = Face; Ui.DarkTitle(this);
        _gone.Tick += (_, _) => { _gone.Stop(); _note.Show(false); }; _tick.Tick += (_, _) => Measure(); _tick.Start(); Closed += (_, _) => { Ended = true; _tick.Stop(); _gone.Stop(); hangUp(); Dec?.Dispose(); Done(); };
        PreviewKeyDown += (_, e) => { if (e.Key == Key.F11) { Full(); e.Handled = true; } };
    }
    /// <summary>The window is closed.</summary>
    protected virtual void Done() { }
    protected abstract void Packet(int kind, byte[] d);
    protected virtual string More => "";
    protected Button B(string tip, string icon, Action a) { var b = Ui.Button(null, icon, "head", a, tip); b.MinWidth = 42; b.Focusable = false; Bar.Children.Add(b); return b; }
    protected void Note(string t) { _noteText.Text = t; _note.Show(true); _gone.Stop(); _gone.Start(); }
    protected void Banner(string t, UIElement? button = null) { _banner.Show(t.Length > 0); _bannerText.Text = t; _banner.Child = null; if (_bannerText.Parent is Panel old) old.Children.Clear(); _banner.Child = button == null ? Ui.Columns(12, ("*", _bannerText)) : Ui.Columns(12, ("*", _bannerText), ("auto", button)); }
    /// <summary>A small window under a button, with whatever settings.</summary>
    protected static Popup Under(Button b, FrameworkElement what)
    {
        var p = new Popup { PlacementTarget = b, Placement = PlacementMode.Top, StaysOpen = false, AllowsTransparency = true, PopupAnimation = PopupAnimation.Fade, Child = new Round { Max = 18, Padding = new Thickness(16), Margin = new Thickness(8), MinWidth = 300, Child = what }.Fill("popover").Ink("text") };
        TextElement(p, b); return p;
    }
    static void TextElement(Popup p, Button b) { if (p.Child is FrameworkElement f) System.Windows.Documents.TextElement.SetFontFamily(f, Ui.Font); }
    bool _full; WindowState _was;
    protected void Full() { _full = !_full; if (_full) { _was = WindowState; WindowState = WindowState.Normal; WindowStyle = WindowStyle.None; WindowState = WindowState.Maximized; } else { WindowStyle = WindowStyle.SingleBorderWindow; WindowState = _was; } }

    /// <summary>Reads the phone's stream until it ends: [length][kind][data]…</summary>
    public void Feed(Stream s)
    {
        var head = new byte[5]; string why = $"The phone stopped {_what}";
        try
        {
            while (true)
            {
                s.ReadExactly(head); int n = BinaryPrimitives.ReadInt32BigEndian(head); if (n is < 0 or > 32 << 20) { why = "The stream from the phone was garbled"; break; }
                var d = new byte[n]; s.ReadExactly(d); Interlocked.Add(ref _rx, n);
                if (head[4] == 4) { try { var ms = JsonNode.Parse(d) is JsonObject j ? DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() - (long)j.Num("capture") : -1; Latency = ms is >= 0 and < 5000 ? (int)ms : null; } catch (JsonException) { Latency = null; } }
                else Packet(head[4], d);
                if (head[4] is 1 or 2 && !_told && Bmp == null) { if (_first == 0) _first = Environment.TickCount64; else if (Environment.TickCount64 - _first > 6000) { _told = true; AppHost.Log($"{_what}: {_rx / 1024} KB came, but no picture"); Dispatcher.BeginInvoke(() => { if (!Ended && Bmp == null) Hint.Text = "The phone sends its picture, but this computer can't show it. The reason is in Settings › Error log."; }); } }
            }
        }
        catch (Exception e) when (e is System.ComponentModel.Win32Exception or UnauthorizedAccessException or InvalidOperationException or InvalidDataException) { why = $"This computer can't show the picture: {e.Message}"; AppHost.Log($"{_what}: {e}"); }
        catch (Exception e) when (e is IOException or ObjectDisposedException) { if (e is not EndOfStreamException) { why = "The connection to the phone broke"; AppHost.Log($"{_what}: {e.Message}"); } }
        AppHost.Log(why); Dispatcher.BeginInvoke(() => { if (Ended) return; Ended = true; Dec?.Dispose(); Finished(); Hint.Text = why; Hint.VerticalAlignment = VerticalAlignment.Center; Hint.Show(true); Shown.Opacity = .35; Banner(""); var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(3) }; t.Tick += (_, _) => { t.Stop(); Close(); }; t.Start(); });
    }
    /// <summary>The phone ended it; the window closes in a moment.</summary>
    protected virtual void Finished() { }

    void Measure()
    {
        double s = Math.Max(.001, _since.Elapsed.TotalSeconds); _since.Restart(); long rx = Interlocked.Read(ref _rx); Now = (Bmp?.PixelWidth ?? 0, Bmp?.PixelHeight ?? 0, Math.Round((_drawn - _drawn0) / s, 1), (int)((rx - _rx0) * 8 / 1000 / s), Latency); (_rx0, _drawn0) = (rx, _drawn);
        if (Now.W > 0) _numbers.Text = $"{Now.W}×{Now.H} · {Now.Fps:0.#} fps · {(Now.Kbps >= 1000 ? $"{Now.Kbps / 1000.0:0.0} Mb/s" : $"{Now.Kbps} kb/s")}{(Latency is { } l ? $" · ~{l} ms" : "")}{More}";
    }

    protected virtual void Picture(byte[] px, int w, int h)
    {
        if (Frozen || Interlocked.Exchange(ref _busy, 1) == 1) return;     // still drawing the last one: the next is newer anyway
        var copy = System.Buffers.ArrayPool<byte>.Shared.Rent(w * h * 4); Buffer.BlockCopy(px, 0, copy, 0, w * h * 4);
        Dispatcher.BeginInvoke(() =>
        {
            if (Bmp == null || Bmp.PixelWidth != w || Bmp.PixelHeight != h) Shown.Source = Bmp = new WriteableBitmap(w, h, 96, 96, PixelFormats.Bgr32, null); if (!Ended && Hint.IsVisible) Hint.Show(false);
            Bmp.WritePixels(new Int32Rect(0, 0, w, h), copy, w * 4, 0); _drawn++; System.Buffers.ArrayPool<byte>.Shared.Return(copy); Volatile.Write(ref _busy, 0);
        });
    }
}

/// <summary>The phone's screen, live, with the mouse as a finger and the keyboard as its keyboard.</summary>
public sealed class MirrorWindow : VideoWindow
{
    public static readonly int[] Shorts = [480, 720, 1080, 1440, 0], Rates = [30, 60], Mbits = [2, 4, 6, 8, 12, 16, 24, 32, 40];
    readonly Func<JsonObject, bool> _send; readonly Finger _finger = new(); readonly Button _record, _pause; readonly string _name; Recorder? _rec;
    int _w, _h; bool _control = true; byte[]? _config; string _preset = "";
    public DateTime Since { get; } = DateTime.Now;

    public MirrorWindow(string name, Settings set, Func<JsonObject, bool> send, Action<IReadOnlyList<string>> files, Action hangUp) : base($"{name}: phone screen", "sharing its screen", hangUp)
    {
        _send = send; _name = name; Width = 560; Height = Math.Min(900, SystemParameters.WorkArea.Height);
        void Say(string e) => _send(new() { ["type"] = "phone_input", ["e"] = e });
        B("Back", "go-previous", () => Say("back")); B("Home", "go-home", () => Say("home")); B("Recent apps", "view-grid", () => Say("recents")); B("Notifications", "preferences-system-notifications", () => Say("notifications")); B("Rotate the phone's screen", "object-rotate-right", () => _send(new() { ["type"] = "rotate" }));
        B("Screenshot (Ctrl+S)", "applets-screenshooter", Screenshot); _record = B("Record the screen to a video", "media-record", Record); _pause = B("Freeze the picture (the stream keeps running)", "media-playback-pause", Freeze); B("Resolution, frame rate and bitrate", "dialog-information", () => Numbers.Show(!Numbers.IsVisible));
        Popup? menu = null; var q = B("Streaming quality", "emblem-system", () => menu!.IsOpen = !menu.IsOpen); menu = Under(q, Quality(set.Mirror, () => menu!.IsOpen = false)); B("Fullscreen (F11)", "view-fullscreen", Full);
        Closed += (_, _) => menu.IsOpen = false;

        Stage.MouseLeftButtonDown += (_, e) => { if (At(e) is not { } p) return; _finger.Press(p); Stage.CaptureMouse(); }; Stage.MouseMove += (_, e) => { if (_finger.Down && At(e, true) is { } p) _finger.Move(p); };
        Stage.MouseLeftButtonUp += (_, e) => { Stage.ReleaseMouseCapture(); if (_finger.Lift(At(e, true)) is { } j) _send(j); };
        Stage.MouseRightButtonUp += (_, _) => { if (_control) Say("back"); }; Stage.MouseWheel += (_, e) => { if (At(e) is { } p) _send(Finger.Wheel(p, e.Delta)); };
        PreviewKeyDown += (_, e) => { if (e.Key == Key.S && Keyboard.Modifiers == ModifierKeys.Control) { e.Handled = true; Screenshot(); } }; Finger.Typing(this, _send);
        AllowDrop = true; DragOver += (_, e) => { e.Effects = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None; e.Handled = true; }; Drop += (_, e) => { if (e.Data.GetData(DataFormats.FileDrop) is string[] f && f.Length > 0) { files(f); Note($"Sending {f.Length} {(f.Length == 1 ? "file" : "files")} to the phone"); } };
        _send(new() { ["type"] = "mirror_keyframe" });
    }

    FrameworkElement Quality(MirrorQuality saved, Action close)
    {
        void Ask(JsonObject j) { j["type"] = "mirror_config"; Note(_send(j) ? "Asked the phone for the new quality; the picture restarts in a moment" : "The phone isn't connected"); close(); }
        int res = Math.Max(0, Array.IndexOf(Shorts, saved.Short)), fps = Math.Max(0, Array.IndexOf(Rates, saved.Fps)), rate = Math.Max(0, Array.IndexOf(Mbits, saved.Mbit)); bool adapt = saved.Adaptive;
        Button P(string key, string name, string tip) => Ui.Button(name, null, "soft", () => Ask(new() { ["preset"] = key }), tip); Grid Line(string t, UIElement e) => Ui.Columns(10, ("110", Ui.Dim(t)), ("*", e));
        return Ui.Col(9, Ui.Text("Streaming quality", 15, true), Ui.Row(6, P("smooth", "Smooth", "720p, 60 fps, 4 Mb/s"), P("balanced", "Balanced", "1080p, 60 fps, 8 Mb/s"), P("sharp", "Sharp", "Native size, 60 fps, 16 Mb/s")), Ui.Line(),
            Line("Resolution", Ui.Choice(Shorts.Select(x => x == 0 ? "Native" : $"{x}p"), res, i => res = i)), Line("Frame rate", Ui.Choice(Rates.Select(x => $"{x} fps"), fps, i => fps = i)), Line("Bitrate", Ui.Choice(Mbits.Select(x => $"{x} Mb/s"), rate, i => rate = i)), Line("Adaptive", Ui.Switch(adapt, v => adapt = v, "Adaptive bitrate").Left()),
            Ui.Button("Apply custom", "emblem-ok", "primary", () => Ask(new() { ["preset"] = "custom", ["max_short"] = Shorts[res], ["fps"] = Rates[fps], ["bitrate"] = Mbits[rate] * 1_000_000, ["adaptive"] = adapt })));
    }

    Point? At(MouseEventArgs e, bool clamp = false)
    {
        if (!_control || Shown.ActualWidth < 1) return null;
        var p = e.GetPosition(Shown); double x = p.X / Shown.ActualWidth, y = p.Y / Shown.ActualHeight;
        return clamp ? new(Math.Clamp(x, 0, 1), Math.Clamp(y, 0, 1)) : x is < 0 or > 1 || y is < 0 or > 1 ? null : new(x, y);
    }

    protected override string More => _preset.Length > 0 ? $" · {_preset}" : "";
    protected override void Packet(int kind, byte[] d)
    {
        if (kind == 0)
        {
            try
            {
                if (JsonNode.Parse(d) is not JsonObject i) return; int w = i.Int("w"), h = i.Int("h"); bool c = i.Bool("control", true); _preset = i.Str("preset");
                if (w is > 0 and <= 8192 && h is > 0 and <= 8192 && (w != _w || h != _h)) { (_w, _h) = (w & ~1, h & ~1); _config = null; Dispatcher.BeginInvoke(() => Shape(w, h)); }
                Dispatcher.BeginInvoke(() => { _control = c; Banner(c ? "" : "To click and type here, turn on “PhoneLink: control from computer” under Accessibility on the phone."); });
            }
            catch (JsonException) { }
        }
        else if (kind == 1)
        {
            if (_w == 0) (_w, _h) = (1080, 2400);
            if (_config == null || !_config.AsSpan().SequenceEqual(d)) { _config = d; Dec?.Dispose(); Dec = new Decoder(BundledFfmpeg.Path(), _w, _h, Picture); }
            Dec!.Push(d);
        }
        else if (kind == 2) Dec?.Push(d);
        if (kind is 1 or 2) _rec?.Feed(kind, d);
    }

    void Shape(int w, int h) { if (WindowState != WindowState.Normal) return; var a = SystemParameters.WorkArea; double k = Math.Min((a.Height - 140) / h, (a.Width - 80) / w) * (w > h ? .8 : .95); Width = Math.Max(560, w * k + 20); Height = Math.Min(a.Height, h * k + 95); Top = Math.Max(a.Top, Math.Min(Top, a.Bottom - Height)); }

    // ------------------------------------------------------------ tools --
    static string NewFile(Environment.SpecialFolder where, string name, string kind)
    {
        var dir = Path.Combine(Environment.GetFolderPath(where), "PhoneLink"); Directory.CreateDirectory(dir); foreach (var c in Path.GetInvalidFileNameChars()) name = name.Replace(c, '_');
        return Path.Combine(dir, $"{name} {DateTime.Now:yyyy-MM-dd HH-mm-ss}.{kind}");
    }
    void Screenshot()
    {
        if (Bmp == null) { Note("No picture yet"); return; }
        try { var path = NewFile(Environment.SpecialFolder.MyPictures, _name, "png"); var e = new PngBitmapEncoder(); e.Frames.Add(BitmapFrame.Create(Bmp)); using (var f = File.Create(path)) e.Save(f); Note($"Screenshot saved to {path}"); AppHost.Log($"screenshot {path}"); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { Note($"Screenshot failed: {e.Message}"); }
    }
    void Freeze() { Frozen = !Frozen; _pause.Set("", Frozen ? "media-playback-start" : "media-playback-pause"); _pause.Tip(Frozen ? "Resume the picture" : "Freeze the picture (the stream keeps running)"); }
    void Record()
    {
        if (_rec != null) { _rec.Stop(); return; }
        try { _rec = new Recorder(NewFile(Environment.SpecialFolder.MyVideos, _name, "mp4"), (state, detail) => Dispatcher.BeginInvoke(() => Recorded(state, detail))); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception) { Note($"Cannot record: {e.Message}"); return; }
        _record.Set("", "media-playback-stop"); _record.Tip("Stop recording").Ink("error"); _send(new() { ["type"] = "mirror_keyframe" }); Note("Recording starts at the next keyframe…");
    }
    void Recorded(string state, string detail)
    {
        AppHost.Log($"recording {state}: {detail}"); if (state == "recording") { Note("Recording"); return; }
        _rec = null; _record.Set("", "media-record"); _record.Tip("Record the screen to a video").ClearValue(System.Windows.Documents.TextElement.ForegroundProperty); Note(state == "saved" ? $"Recording saved to {detail}" : $"Recording failed: {detail}"); if (!IsVisible) Cards.Tell(state == "saved" ? "Recording saved" : "Recording failed", detail);
    }
    protected override void Finished() => _rec?.Stop();
    protected override void Done() => _rec?.Stop();
}

/// <summary>The phone's own H.264 into an MP4 file, as it is. It can only begin where the phone sends a whole picture, which its settings come right before.</summary>
sealed class Recorder
{
    readonly Process _p; readonly string _path; readonly Action<string, string> _say; readonly Lock _gate = new(); bool _waiting = true, _stopping; string _error = "";
    public Recorder(string path, Action<string, string> say)
    {
        _path = path; _say = say; var i = new ProcessStartInfo(BundledFfmpeg.Path()) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardError = true };
        foreach (var a in new[] { "-y", "-loglevel", "error", "-use_wallclock_as_timestamps", "1", "-probesize", "32", "-analyzeduration", "0", "-f", "h264", "-i", "pipe:0", "-c", "copy", "-copyinkf", "-movflags", "+faststart", path }) i.ArgumentList.Add(a);      // started now, so that it reads the first picture when it comes
        _p = Process.Start(i)!; _p.ErrorDataReceived += (_, e) => { if (!string.IsNullOrWhiteSpace(e.Data)) _error = e.Data; }; _p.BeginErrorReadLine();
    }
    public void Feed(int kind, byte[] d)
    {
        lock (_gate)
        {
            if (_stopping || _waiting && kind != 1) return; if (_waiting) { _waiting = false; _say("recording", _path); }
            try { _p.StandardInput.BaseStream.Write(d); _p.StandardInput.BaseStream.Flush(); } catch (Exception e) when (e is IOException or ObjectDisposedException or InvalidOperationException) { Stop(); }
        }
    }
    /// <summary>Finishes the file in the background.</summary>
    public void Stop()
    {
        lock (_gate) { if (_stopping) return; _stopping = true; }
        Task.Run(() =>
        {
            try { _p.StandardInput.Close(); } catch (IOException) { }
            if (!_p.WaitForExit(15000)) _p.Kill(); bool ok = !_waiting && File.Exists(_path) && new FileInfo(_path).Length > 0; if (!ok) try { File.Delete(_path); } catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
            _say(ok ? "saved" : "failed", ok ? _path : _waiting ? "no keyframe arrived, nothing was recorded" : _error); _p.Dispose();
        });
    }
}

/// <summary>H.264 in, pictures out, through ffmpeg.</summary>
sealed class Decoder : IDisposable
{
    static readonly byte[] End = [0, 0, 0, 1, 9, 0xF0];      // tells ffmpeg the picture is complete, so it shows it now and not with the next one
    readonly Process _p; bool _gone;
    /// <param name="first">Filters before the scaling, each ending in a comma: turning, mirroring.</param>
    public Decoder(string exe, int w, int h, Action<byte[], int, int> picture, string first = "", string name = "phone screen")
    {
        var i = new ProcessStartInfo(exe) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true };
        // No "-fflags nobuffer": it throws away what ffmpeg looked at first, which is the first whole picture. Nothing shows until
        // the next one, and a phone that sends only one at the start stays black.
        foreach (var a in $"-loglevel error -flags low_delay -threads 1 -probesize 32 -analyzeduration 0 -f h264 -i pipe:0 -vf {first}scale={w}:{h}:flags=fast_bilinear -fps_mode passthrough -f rawvideo -pix_fmt bgra pipe:1".Split(' ')) i.ArgumentList.Add(a);
        _p = Process.Start(i)!; int said = 0; _p.ErrorDataReceived += (_, e) => { if (e.Data != null && said++ < 5) AppHost.Log($"{name}: {e.Data}"); }; _p.BeginErrorReadLine();
        new Thread(() => { var b = new byte[w * h * 4]; try { while (true) { _p.StandardOutput.BaseStream.ReadExactly(b); if (!_gone) picture(b, w, h); } } catch (Exception e) when (e is IOException or ObjectDisposedException or InvalidOperationException) { } }) { IsBackground = true, Name = "phone pictures" }.Start();
    }
    public void Push(byte[] d) { try { var s = _p.StandardInput.BaseStream; s.Write(d); s.Write(End); s.Flush(); } catch (Exception e) when (e is IOException or ObjectDisposedException or InvalidOperationException) { } }
    public void Dispose() { if (_gone) return; _gone = true; try { _p.Kill(); } catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception) { } _p.Dispose(); }
}
