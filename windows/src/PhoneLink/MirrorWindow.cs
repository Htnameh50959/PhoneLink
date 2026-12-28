using System.Buffers.Binary;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>The phone's screen, live, with the mouse as a finger and the keyboard as its keyboard.</summary>
public sealed class MirrorWindow : Window
{
    readonly Image _picture = new() { Stretch = Stretch.Uniform };
    readonly TextBlock _hint = new() { Text = "Waiting for the picture…", HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, Opacity = .7 };
    readonly Func<JsonObject, bool> _send;
    WriteableBitmap? _bmp;
    Decoder? _dec;
    int _w, _h; bool _control = true;
    List<double[]>? _stroke; Stopwatch _since = new();

    public MirrorWindow(string name, Func<JsonObject, bool> send, Action hangUp)
    {
        _send = send; Title = $"{name}: phone screen"; Width = 480; Height = 860; MaxHeight = SystemParameters.WorkArea.Height; WindowStartupLocation = WindowStartupLocation.CenterScreen; Icon = BitmapFrame.Create(new Uri("pack://application:,,,/app.ico"));
        var bar = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 6, 0, 6) };
        void B(string t, Action a) { var b = new Button { Content = t, Margin = new Thickness(3, 0, 3, 0), Focusable = false }; b.Click += (_, _) => a(); bar.Children.Add(b); }
        void Say(string e) => _send(new() { ["type"] = "phone_input", ["e"] = e });
        B("Back", () => Say("back")); B("Home", () => Say("home")); B("Recent", () => Say("recents")); B("Alerts", () => Say("notifications")); B("Rotate", () => _send(new() { ["type"] = "rotate" }));
        var q = new ComboBox { ItemsSource = new[] { "Smooth", "Balanced", "Sharp" }, SelectedIndex = 1, Focusable = false, Margin = new Thickness(6, 0, 0, 0) }; q.SelectionChanged += (_, _) => _send(new() { ["type"] = "mirror_config", ["preset"] = ((string)q.SelectedItem).ToLowerInvariant() }); bar.Children.Add(q);
        DockPanel.SetDock(bar, Dock.Bottom); var stage = new Grid { Background = Brushes.Black, Children = { _picture, _hint } };
        Content = new DockPanel { Children = { bar, stage } };
        Closed += (_, _) => { hangUp(); _dec?.Dispose(); };

        stage.MouseLeftButtonDown += (_, e) => { if (At(e) is not { } p) return; _stroke = [[p.X, p.Y, 0]]; _since = Stopwatch.StartNew(); stage.CaptureMouse(); };
        stage.MouseMove += (_, e) => { if (_stroke == null || At(e, true) is not { } p) return; double ms = _since.ElapsedMilliseconds; var l = _stroke[^1]; if (ms - l[2] >= 16 && (Math.Abs(p.X - l[0]) > .002 || Math.Abs(p.Y - l[1]) > .002)) _stroke.Add([p.X, p.Y, ms]); };
        stage.MouseLeftButtonUp += (_, e) =>
        {
            stage.ReleaseMouseCapture(); if (_stroke is not { } s) return; _stroke = null; double ms = _since.ElapsedMilliseconds; var p = At(e, true) ?? new Point(s[^1][0], s[^1][1]);
            if (s.Count > 1 || ms >= 400) s.Add([p.X, p.Y, Math.Max(ms, s[^1][2] + 1)]); else s.Add([s[0][0], s[0][1], 60]);
            if (s.Count > 60) s = [.. Enumerable.Range(0, 60).Select(i => s[(int)(i * s.Count / 60.0)]), s[^1]];
            _send(new() { ["type"] = "phone_input", ["e"] = "stroke", ["pts"] = new JsonArray([.. s.Select(x => (JsonNode)new JsonArray(Math.Round(x[0], 4), Math.Round(x[1], 4), (int)x[2]))]) });
        };
        stage.MouseRightButtonUp += (_, _) => Say("back"); stage.MouseWheel += (_, e) => { if (At(e) is { } p) _send(new() { ["type"] = "phone_input", ["e"] = "scroll", ["x"] = Math.Round(p.X, 4), ["y"] = Math.Round(p.Y, 4), ["dx"] = 0, ["dy"] = Math.Round(-e.Delta / 120.0, 2) }); };
        PreviewTextInput += (_, e) => { if (e.Text.Length > 0 && !char.IsControl(e.Text[0])) { _send(new() { ["type"] = "phone_input", ["e"] = "text", ["text"] = e.Text }); e.Handled = true; } };
        PreviewKeyDown += (_, e) =>
        {
            if (e.Key == Key.V && Keyboard.Modifiers == ModifierKeys.Control) { try { if (Clipboard.ContainsText()) _send(new() { ["type"] = "phone_input", ["e"] = "text", ["text"] = Island.Cut(Clipboard.GetText(), 5000) }); } catch (System.Runtime.InteropServices.ExternalException) { } e.Handled = true; return; }
            if (e.Key == Key.Escape) { Say("back"); e.Handled = true; return; }
            var k = e.Key switch { Key.Back => "BackSpace", Key.Delete => "Delete", Key.Return => "Return", Key.Left => "Left", Key.Right => "Right", Key.Home => "Home", Key.End => "End", _ => "" };
            if (k.Length > 0) { _send(new() { ["type"] = "phone_input", ["e"] = "key", ["key"] = k }); e.Handled = true; }
        };
    }

    Point? At(MouseEventArgs e, bool clamp = false)
    {
        if (!_control || _picture.ActualWidth < 1) return null;
        var p = e.GetPosition(_picture); double x = p.X / _picture.ActualWidth, y = p.Y / _picture.ActualHeight;
        return clamp ? new(Math.Clamp(x, 0, 1), Math.Clamp(y, 0, 1)) : x is < 0 or > 1 || y is < 0 or > 1 ? null : new(x, y);
    }

    /// <summary>Reads the phone's stream until it ends: [length][kind][data]…</summary>
    public void Feed(Stream s)
    {
        var head = new byte[5]; byte[]? config = null; _send(new() { ["type"] = "mirror_keyframe" });
        try
        {
            while (true)
            {
                s.ReadExactly(head); int n = BinaryPrimitives.ReadInt32BigEndian(head); if (n is < 0 or > 32 << 20) { AppHost.Log("phone screen: garbled stream"); return; }
                var d = new byte[n]; s.ReadExactly(d);
                if (head[4] == 0)
                {
                    try
                    {
                        if (JsonNode.Parse(d) is not JsonObject i) continue; int w = i.Int("w"), h = i.Int("h"); bool c = i.Bool("control", true);
                        if (w is > 0 and <= 8192 && h is > 0 and <= 8192 && (w != _w || h != _h)) { (_w, _h) = (w & ~1, h & ~1); config = null; Dispatcher.BeginInvoke(() => Shape(w, h)); }
                        Dispatcher.BeginInvoke(() => { _control = c; if (!c) _hint.Text = "To control the phone from here, turn on PhoneLink under Accessibility on the phone."; });
                    }
                    catch (JsonException) { }
                }
                else if (head[4] == 1)
                {
                    if (_w == 0) (_w, _h) = (1080, 2400);
                    if (config == null || !config.AsSpan().SequenceEqual(d)) { config = d; _dec?.Dispose(); _dec = new Decoder(BundledFfmpeg.Path(), _w, _h, Picture); }
                    _dec!.Push(d);
                }
                else if (head[4] == 2) _dec?.Push(d);
            }
        }
        catch (Exception e) when (e is IOException or ObjectDisposedException) { AppHost.Log($"phone screen ended: {e.Message}"); }
        finally { _dec?.Dispose(); }
    }

    void Shape(int w, int h) { var a = SystemParameters.WorkArea; double k = Math.Min((a.Height - 140) / h, (a.Width - 80) / w) * (w > h ? .8 : .95); Width = Math.Max(480, w * k + 20); Height = Math.Min(a.Height, h * k + 95); }

    int _busy;
    void Picture(byte[] px, int w, int h)
    {
        if (Interlocked.Exchange(ref _busy, 1) == 1) return;     // still drawing the last one: the next is newer anyway
        var copy = System.Buffers.ArrayPool<byte>.Shared.Rent(w * h * 4); Buffer.BlockCopy(px, 0, copy, 0, w * h * 4);
        Dispatcher.BeginInvoke(() =>
        {
            if (_bmp == null || _bmp.PixelWidth != w || _bmp.PixelHeight != h) { _picture.Source = _bmp = new WriteableBitmap(w, h, 96, 96, PixelFormats.Bgr32, null); if (_control) _hint.Visibility = Visibility.Collapsed; else _hint.VerticalAlignment = VerticalAlignment.Bottom; }
            _bmp.WritePixels(new Int32Rect(0, 0, w, h), copy, w * 4, 0); System.Buffers.ArrayPool<byte>.Shared.Return(copy); Volatile.Write(ref _busy, 0);
        });
    }

    /// <summary>H.264 in, pictures out, through ffmpeg.</summary>
    sealed class Decoder : IDisposable
    {
        static readonly byte[] End = [0, 0, 0, 1, 9, 0xF0];      // tells ffmpeg the picture is complete, so it shows it now and not with the next one
        readonly Process _p; bool _gone;
        public Decoder(string exe, int w, int h, Action<byte[], int, int> picture)
        {
            var i = new ProcessStartInfo(exe) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true };
            foreach (var a in $"-loglevel error -fflags nobuffer -flags low_delay -threads 1 -probesize 32 -analyzeduration 0 -f h264 -i pipe:0 -vf scale={w}:{h}:flags=fast_bilinear -fps_mode passthrough -f rawvideo -pix_fmt bgra pipe:1".Split(' ')) i.ArgumentList.Add(a);
            _p = Process.Start(i)!; int said = 0; _p.ErrorDataReceived += (_, e) => { if (e.Data != null && said++ < 5) AppHost.Log($"phone screen: {e.Data}"); }; _p.BeginErrorReadLine();
            new Thread(() => { var b = new byte[w * h * 4]; try { while (true) { _p.StandardOutput.BaseStream.ReadExactly(b); if (!_gone) picture(b, w, h); } } catch (Exception e) when (e is IOException or ObjectDisposedException or InvalidOperationException) { } }) { IsBackground = true, Name = "phone pictures" }.Start();
        }
        public void Push(byte[] d) { try { var s = _p.StandardInput.BaseStream; s.Write(d); s.Write(End); s.Flush(); } catch (Exception e) when (e is IOException or ObjectDisposedException or InvalidOperationException) { } }
        public void Dispose() { if (_gone) return; _gone = true; try { _p.Kill(); } catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception) { } _p.Dispose(); }
    }
}
