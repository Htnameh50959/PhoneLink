using System.Buffers.Binary;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace PhoneLink.Core;

public static class WifiBands
{
    /// <summary>Whether a Wi-Fi card knows 5 GHz, from what "netsh wlan show drivers" says. The standards' names are the
    /// same in every language. True when it doesn't say: 2.4 GHz is still tried after it.</summary>
    public static bool Has5Ghz(string drivers) => !drivers.Contains("802.11") || System.Text.RegularExpressions.Regex.IsMatch(drivers, @"802\.11(a|ac)\b");
}

/// <summary>Frames on a TCP connection (desktop/wifi_link.py describes them): a 4-byte length, then that many bytes; encrypted once Box is set.</summary>
public sealed class LanWire(TcpClient tcp) : IDisposable
{
    public const int MaxHello = 2048, MaxFrame = 1 << 20, MaxMessage = 4 << 20; public const byte Last = 0, More = 1;
    readonly NetworkStream _net = tcp.GetStream(); readonly SemaphoreSlim _turn = new(1), _message = new(1); readonly CancellationTokenSource _end = new(); public RelayCrypto.Box? Box { get; set; }

    /// <returns>The next frame, or null when the other side closed between two frames.</returns>
    public async Task<byte[]?> ReadPlain(int most, CancellationToken late = default)
    {
        using var both = CancellationTokenSource.CreateLinkedTokenSource(_end.Token, late); var head = new byte[4]; int n = await _net.ReadAtLeastAsync(head, 4, false, both.Token);
        if (n == 0) return null; if (n < 4) throw new EndOfStreamException("the connection was cut");
        uint size = BinaryPrimitives.ReadUInt32BigEndian(head); if (size == 0 || size > most) throw new RelayCrypto.Refused("a frame of the wrong size");      // before any memory is set aside for it
        var d = new byte[size]; await _net.ReadExactlyAsync(d, both.Token); return d;
    }
    public async Task WritePlain(ReadOnlyMemory<byte> d, CancellationToken late = default)
    {
        using var both = CancellationTokenSource.CreateLinkedTokenSource(_end.Token, late); var f = new byte[d.Length + 4]; BinaryPrimitives.WriteUInt32BigEndian(f, (uint)d.Length); d.CopyTo(f.AsMemory(4)); await _net.WriteAsync(f, both.Token);
    }
    public async Task<byte[]?> Read(CancellationToken late = default) => await ReadPlain(MaxFrame + 16, late) is { } d ? Box!.Open(d) : null;
    /// <summary>Sealed and sent in one turn: frames must leave in the order they were sealed.</summary>
    public async Task Send(ReadOnlyMemory<byte> d) { if (d.Length > MaxFrame) throw new IOException("too much for one frame"); await _turn.WaitAsync(_end.Token); try { await WritePlain(Box!.Seal(d.Span)); } finally { _turn.Release(); } }
    /// <summary>A message of the control connection, in as many frames as it needs.</summary>
    public async Task SendMessage(ReadOnlyMemory<byte> d)
    {
        if (d.Length > MaxMessage) throw new IOException("the message is too long"); await _message.WaitAsync(_end.Token);
        try { int at = 0; do { int n = Math.Min(MaxFrame - 1, d.Length - at); var f = new byte[n + 1]; f[0] = at + n < d.Length ? More : Last; d.Slice(at, n).CopyTo(f.AsMemory(1)); await Send(f); at += n; } while (at < d.Length); } finally { _message.Release(); }
    }
    public async Task<byte[]?> ReadMessage()
    {
        MemoryStream? whole = null;
        while (true)
        {
            if (await Read() is not { } f) return whole == null ? null : throw new EndOfStreamException("the connection was cut");
            if (f.Length == 0 || f[0] is not (Last or More) || f.Length - 1 + (whole?.Length ?? 0) > MaxMessage) throw new RelayCrypto.Refused("a message of the wrong kind or size");
            if (f[0] == Last && whole == null) return f[1..]; whole ??= new(); whole.Write(f, 1, f.Length - 1); if (f[0] == Last) return whole.ToArray();
        }
    }
    public void Dispose() { try { _end.Cancel(); tcp.Dispose(); } catch (ObjectDisposedException) { } }
}

/// <summary>Listens for phones on the same Wi-Fi and lets in only who proves a key. Whoever can't gets no answer and no reason, and there is room for only a few such callers at once.</summary>
public sealed class LanDoor(Action<string> log, Func<string, (byte[] Key, RelayCrypto.Purpose For, object Who)?> find, Func<LanWire, object, JsonObject, RelayCrypto.Handshake, Task> opened, double handshakeSeconds = 10) : IDisposable
{
    const int MaxWaiting = 8, MaxWaitingEach = 3; readonly Dictionary<IPAddress, int> _waiting = []; readonly HashSet<LanWire> _busy = []; TcpListener? _l;
    public int Port { get; private set; }
    public static bool Gone(Exception e) => e is IOException or SocketException or OperationCanceledException or ObjectDisposedException or InvalidOperationException;
    public void Start(IPAddress on, params int[] ports)
    {
        foreach (var p in ports) try { var l = new TcpListener(on, p); if (OperatingSystem.IsWindows()) l.ExclusiveAddressUse = true; l.Start(); _l = l; Port = ((IPEndPoint)l.LocalEndpoint).Port; _ = Task.Run(() => Accept(l)); return; } catch (SocketException) { }
        throw new IOException("no free port for the Wi-Fi link");
    }
    async Task Accept(TcpListener l)
    {
        while (true)
        {
            TcpClient c; try { c = await l.AcceptTcpClientAsync(); } catch (Exception e) when (e is ObjectDisposedException or InvalidOperationException) { return; } catch (SocketException) { if (_l != l) return; await Task.Delay(100); continue; }
            _ = Task.Run(() => Call(c));
        }
    }
    async Task Call(TcpClient c)
    {
        LanWire w; IPAddress from; try { c.NoDelay = true; from = ((IPEndPoint)c.Client.RemoteEndPoint!).Address; w = new(c); } catch (Exception e) when (Gone(e)) { c.Dispose(); return; }
        lock (_waiting) { if (_waiting.Values.Sum() >= MaxWaiting || _waiting.GetValueOrDefault(from) >= MaxWaitingEach) { w.Dispose(); return; } _waiting[from] = _waiting.GetValueOrDefault(from) + 1; }
        object who; JsonObject opening; RelayCrypto.Handshake shake;
        try { using var late = new CancellationTokenSource(TimeSpan.FromSeconds(handshakeSeconds)); (who, opening, shake) = await Prove(w, late.Token); }
        catch (Exception e) { log($"Wi-Fi link: refused a connection from {from} ({(e is OperationCanceledException ? "too slow" : e.Message)})"); w.Dispose(); return; }
        finally { lock (_waiting) if (--_waiting[from] == 0) _waiting.Remove(from); }
        lock (_busy) _busy.Add(w);
        try { await opened(w, who, opening, shake); } catch (Exception e) when (Gone(e)) { } catch (Exception e) { log($"Wi-Fi link: {e.Message}"); } finally { lock (_busy) _busy.Remove(w); w.Dispose(); }
    }
    async Task<(object, JsonObject, RelayCrypto.Handshake)> Prove(LanWire w, CancellationToken late)
    {
        async Task<byte[]> Next() => await w.ReadPlain(LanWire.MaxHello, late) ?? throw new RelayCrypto.Refused("it hung up");
        static JsonObject Read(byte[] d) { try { return JsonNode.Parse(d) as JsonObject ?? throw new RelayCrypto.Refused("bad handshake"); } catch (JsonException) { throw new RelayCrypto.Refused("bad handshake"); } }
        var hello = await Next(); var (key, purpose, who) = find(Read(hello).Str("kid")) ?? throw new RelayCrypto.Refused("unknown key"); var shake = new RelayCrypto.Handshake(_ => key, purpose);
        await w.WritePlain(Encoding.UTF8.GetBytes(shake.Answer(Encoding.UTF8.GetString(hello))), late); w.Box = shake.Finish(Encoding.UTF8.GetString(await Next())); return (who, Read(w.Box.Open(await Next())), shake);
    }
    public void Dispose() { var l = _l; _l = null; l?.Stop(); lock (_busy) foreach (var w in _busy.ToArray()) w.Dispose(); }
}
