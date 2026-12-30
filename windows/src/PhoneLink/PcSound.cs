using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using NAudio.CoreAudioApi;
using NAudio.Wave;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>This computer's sound on the phone: 16-bit stereo, as it plays, until the phone hangs up (desktop/pc_sound.py on Linux).</summary>
public static class PcSound
{
    static int _listener;
    public static void Serve(Request r, Settings s)
    {
        string? No() => s.PrivacyMode ? "Privacy mode is on: the computer's sound isn't shared. Turn it off in PhoneLink → Remote PC on the computer." : !s.Media ? "Media is turned off on the computer (PhoneLink → Remote PC)" : null;
        if (No() is { } no) { r.Refuse(403, no); return; }
        if (r.Ip.StartsWith("127.") && Bluetooth.TestPort == 0) { r.Refuse(503, "The computer's sound needs the same Wi-Fi. It doesn't go over the internet."); return; }     // the relay reaches us from this computer itself
        MMDevice d; try { using var all = new MMDeviceEnumerator(); d = all.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia); } catch (COMException) { r.Refuse(503, "The computer has no speakers or headphones right now"); return; }
        int me = Interlocked.Increment(ref _listener); var ready = new BlockingCollection<byte[]>(16); bool ended = false; long sent = 0;
        using (d) try
        {
            using var c = new WasapiLoopbackCapture(d); var f = c.WaveFormat; var id = d.ID;
            c.DataAvailable += (_, e) => { var b = SoundFormat.Stereo16(e.Buffer.AsSpan(0, e.BytesRecorded), f.Channels, f.BitsPerSample, f.Encoding == WaveFormatEncoding.IeeeFloat || f is WaveFormatExtensible { SubFormat: var g } && g == new Guid("00000003-0000-0010-8000-00aa00389b71")); if (b.Length > 0 && !ready.TryAdd(b)) { ready.TryTake(out byte[]? late); ready.TryAdd(b); } };       // full: a gap rather than sound that stays late
            c.RecordingStopped += (_, _) => ended = true; c.StartRecording();
            r.Close = true; r.Head(200, "application/x-notifybridge-pcm", $"Cache-Control: no-store\r\nX-Sound-Rate: {f.SampleRate}\r\nConnection: close\r\n"); r.Socket.Socket.NoDelay = true; r.Socket.Socket.SendBufferSize = 32 * 1024;
            AppHost.Log($"Sound: {r.Ip} is listening ({f.SampleRate} Hz)"); var quiet = new byte[f.SampleRate / 50 * 4]; var looked = Stopwatch.StartNew(); var last = Stopwatch.StartNew();
            while (me == _listener && !ended && No() == null)
            {
                // Windows gives nothing at all while nothing plays; the phone needs to know that we're still here.
                if (ready.TryTake(out var b, 20)) { r.Socket.Write(b); last.Restart(); sent += b.Length; } else if (last.ElapsedMilliseconds > 100) r.Socket.Write(quiet);
                if (looked.ElapsedMilliseconds > 2000) { looked.Restart(); try { using var all = new MMDeviceEnumerator(); using var now = all.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia); if (now.ID != id) break; } catch (COMException) { break; } }     // headphones came or went: the phone asks again at once
            }
            c.StopRecording();
        }
        catch (Exception e) when (e is COMException or InvalidOperationException or NotSupportedException) { AppHost.Log($"Sound: {e.Message}"); if (!r.Close) r.Refuse(503, $"The computer's sound can't be recorded: {e.Message}"); }
        catch (IOException) { }      // the phone left
        finally { if (r.Close) AppHost.Log($"Sound: {r.Ip} stopped listening ({sent / 1e6:0.0} MB)"); }
    }
}
