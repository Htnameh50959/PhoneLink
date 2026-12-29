using System.Buffers.Binary;
using System.Collections.Concurrent;
using System.Net;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace PhoneLink.Core;

/// <summary>End-to-end encryption of the internet link and the Wi-Fi link (desktop/relay_crypto.py describes it, RelayCrypto.java is the phone's half). Whoever
/// carries the bytes can't read or change them: both sides prove a key that only ever went over Bluetooth. tests/vectors/ holds the three together.</summary>
public static class RelayCrypto
{
    /// <summary>What a handshake is for; one for the internet is worthless on the Wi-Fi link.</summary>
    public sealed record Purpose(string Label, string IdName)
    {
        public static readonly Purpose Relay = new("phonelink-relay-v1", "phonelink-relay-id"), Lan = new("phonelink-lan-v1", "phonelink-lan-id"), Pair = new("phonelink-pair-v1", "phonelink-pair-id");
    }
    /// <summary>How every P-256 key starts in X.509 DER: anything else isn't one.</summary>
    static readonly byte[] P256 = Convert.FromHexString("3059301306072a8648ce3d020106082a8648ce3d03010703420004");
    public sealed class Refused(string why) : IOException(why);
    static string Name(byte[] key, string what) => Convert.ToHexStringLower(HMACSHA256.HashData(key, Encoding.UTF8.GetBytes(what)))[..32];
    public static string KeyId(byte[] key, Purpose? purpose = null) => Name(key, (purpose ?? Purpose.Relay).IdName);
    /// <summary>Only the one correct way to write it: the text itself goes into the transcript.</summary>
    static byte[] Decode(string text) { try { var d = Convert.FromBase64String(text); if (Convert.ToBase64String(d) == text) return d; } catch (FormatException) { } throw new Refused("bad base64"); }
    /// <summary>The six digits both screens show while pairing over Wi-Fi.</summary>
    public static string Number(byte[] transcript, byte[] reveal) => (BinaryPrimitives.ReadUInt64BigEndian(SHA256.HashData([.. "phonelink-pair-number"u8, .. transcript, .. reveal])) % 1_000_000).ToString("D6");
    /// <summary>phone→pc key, pc→phone key, pc proof, phone proof, transcript.</summary>
    static (byte[] In, byte[] Out, string Mine, string Theirs, byte[] Talk) Derive(byte[] key, byte[] shared, string kid, string nonce, string pub, string pcNonce, string pcPub, Purpose p)
    {
        var talk = SHA256.HashData(Encoding.UTF8.GetBytes(string.Join('\n', p.Label, kid, nonce, pub, pcNonce, pcPub)));
        var k = HKDF.DeriveKey(HashAlgorithmName.SHA256, [.. key, .. shared], 128, talk, Encoding.UTF8.GetBytes(p.Label));
        string Proof(byte[] part) => Convert.ToHexStringLower(HMACSHA256.HashData(part, talk)); return (k[..32], k[32..64], Proof(k[64..96]), Proof(k[96..]), talk);
    }
    static byte[] Agree(ECDiffieHellman me, string pub)
    {
        var der = Decode(pub); if (der.Length != 91 || !der.AsSpan().StartsWith(P256)) throw new Refused("bad public key");
        try { using var them = ECDiffieHellman.Create(); them.ImportSubjectPublicKeyInfo(der, out _); return me.DeriveRawSecretAgreement(them.PublicKey); }
        catch (Exception e) when (e is CryptographicException or ArgumentException) { throw new Refused("bad public key"); }
    }
    /// <summary>Where the phone calls on the relay.</summary>
    public static string Room(byte[] key) => Name(key, "phonelink-room-id");

    /// <summary>Encrypts what we send and decrypts what arrives. A repeated, reordered or changed frame fails.</summary>
    public sealed class Box(byte[] send, byte[] receive)
    {
        readonly AesGcm _send = new(send, 16), _receive = new(receive, 16); ulong _sent, _received;
        static byte[] Nonce(ulong n) { var b = new byte[12]; BinaryPrimitives.WriteUInt64BigEndian(b.AsSpan(4), n); return b; }
        public byte[] Seal(ReadOnlySpan<byte> d) { var o = new byte[d.Length + 16]; _send.Encrypt(Nonce(_sent++), d, o.AsSpan(0, d.Length), o.AsSpan(d.Length)); return o; }
        public byte[] Open(byte[] d)
        {
            if (d.Length < 16) throw new Refused("a frame was too short"); var o = new byte[d.Length - 16];
            try { _receive.Decrypt(Nonce(_received), d.AsSpan(0, o.Length), d.AsSpan(o.Length), o); } catch (CryptographicException) { throw new Refused("a frame was changed, repeated or out of order"); }
            _received++; return o;
        }
    }

    static JsonObject Read(string text) { try { return JsonNode.Parse(text) as JsonObject ?? throw new Refused("bad handshake"); } catch (JsonException) { throw new Refused("bad handshake"); } }

    /// <summary>The computer's side of one call.</summary>
    /// <param name="own">A given throwaway key and nonce: for the tests only.</param>
    public sealed class Handshake(Func<string, byte[]?> keyFor, Purpose? purpose = null, (byte[] Pkcs8, string Nonce)? own = null)
    {
        readonly Purpose _for = purpose ?? Purpose.Relay; public string Kid { get; private set; } = ""; public string Number { get; private set; } = ""; byte[] _in = [], _out = [], _talk = []; string _theirs = "", _nonce = "";
        public string Answer(string hello)
        {
            var h = Read(hello); string kid = h.Str("kid"), nonce = h.Str("nonce"), pub = h.Str("pub"); var key = keyFor(kid) ?? throw new Refused("unknown key");
            if (Decode(nonce).Length != 32) throw new Refused("bad nonce"); (Kid, _nonce) = (kid, nonce); var mine = own?.Nonce ?? Convert.ToBase64String(RandomNumberGenerator.GetBytes(32));
            using var me = ECDiffieHellman.Create(ECCurve.NamedCurves.nistP256); if (own is { } o) me.ImportPkcs8PrivateKey(o.Pkcs8, out _); var myPub = Convert.ToBase64String(me.ExportSubjectPublicKeyInfo());
            (_in, _out, var proof, _theirs, _talk) = Derive(key, Agree(me, pub), kid, nonce, pub, mine, myPub, _for); return new JsonObject { ["nonce"] = mine, ["pub"] = myPub, ["mac"] = proof }.ToJsonString();
        }
        public Box Finish(string message)
        {
            var m = Read(message); if (_theirs.Length == 0 || !CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(m.Str("mac")), Encoding.UTF8.GetBytes(_theirs))) throw new Refused("the phone doesn't have the key");
            if (_for == Purpose.Pair) { var reveal = Decode(m.Str("reveal")); if (reveal.Length != 32 || Convert.ToBase64String(SHA256.HashData(reveal)) != _nonce) throw new Refused("the phone changed its mind"); Number = RelayCrypto.Number(_talk, reveal); }
            return new Box(_out, _in);
        }
    }
}

/// <summary>How much of the live picture may be on its way at once: it grows while confirmations come back quickly and shrinks as soon as they queue.</summary>
public sealed class LiveWindow(Func<double>? clock = null)
{
    const int Least = 128 * 1024, Most = 1 << 20; readonly Func<double> _clock = clock ?? (() => Environment.TickCount64 / 1000.0);
    readonly LinkedList<(int Bytes, double At)> _sent = new(); double _quickest = -1, _shrunk;
    public int Size { get; private set; } = Least;
    public void Left(int n) => _sent.AddLast((n, _clock()));
    /// <param name="full">The window was holding the picture back.</param>
    public void Confirmed(int n, bool full)
    {
        double now = _clock(), at = -1; int arrived = n;
        while (n > 0 && _sent.First is { } f) { at = f.Value.At; int part = Math.Min(n, f.Value.Bytes); n -= part; if (part == f.Value.Bytes) _sent.RemoveFirst(); else f.Value = (f.Value.Bytes - part, at); }
        if (at < 0) return; double took = now - at; if (_quickest < 0) { _quickest = took; return; }
        _quickest = Math.Min(_quickest, took);
        if (took > 2 * _quickest + .1) { if (now - _shrunk > took) { _shrunk = now; Size = Math.Max(Least, (int)(Size * .7)); } }
        else if (full && took < 1.5 * _quickest + .03) Size = Math.Min(Most, Size + arrived / 2);
    }
}

public sealed record RelayKey(string Fingerprint, string Address, string Name, byte[] Key);

/// <summary>Reaching this computer from anywhere, through a small Cloudflare Worker that joins the phone's connection to ours (desktop/remote_access.py).</summary>
public sealed class Relay(Action<string> log, Func<int> transferPort, Func<IReadOnlyList<RelayKey>> keys) : IDisposable
{
    /// <summary>Bluetooth's own handshake, and Wi-Fi Direct: never over the internet.</summary>
    public static readonly HashSet<string> BluetoothOnly = ["auth_response", "auth_challenge", "auth_ok", "auth_failed", "session_reconnect", "remote_access", "p2p_request", "p2p_hosted", "p2p_host_failed", "p2p_failed", "p2p_offer", "p2p_host_request", "p2p_joined", "p2p_close", "p2p_unavailable"];
    const int Chunk = 64 * 1024, MaxFrame = (1 << 20) + 64, Window = 1 << 20, MaxWaiting = 16, MaxStreams = 24; const byte Data = 0, Ack = 1;

    /// <summary>A phone called: a stream of message lines, already proved to be this phone; the last value says whether on the same Wi-Fi. The handler reads it until it ends.</summary>
    public Action<RelayKey, Stream, bool> Opened { get; set; } = (_, s, _) => s.Dispose();
    public event Action? Changed;
    /// <summary>The last phone that had PhoneLink open over the internet closed it.</summary>
    public event Action? Left;
    public bool On => _stop != null; public bool Online { get; private set; } public string Problem { get; private set; } = "";
    public bool InUse => _links.Values.Concat(_near.Values).Any(l => l.InUse);

    CancellationTokenSource? _stop; Wire? _line; string _url = "", _token = ""; int _waiting, _streams;
    readonly ConcurrentDictionary<string, Control> _links = new(), _near = new(); readonly ConcurrentDictionary<string, (string Owner, TaskCompletionSource<(Wire, RelayCrypto.Box, TaskCompletionSource)> Got)> _calls = new();

    public static bool Usable(string url) => Uri.TryCreate(url, UriKind.Absolute, out var u) && (u.Scheme == "https" || u.Scheme == "http" && u.IsLoopback);
    public void Start(string url, string token)
    {
        if (_stop != null && url == _url && token == _token) return; Stop(); (_url, _token) = (url.TrimEnd('/'), token);
        if (!Usable(url) || token.Length == 0) { Problem = "Not set up yet"; Changed?.Invoke(); return; }
        Problem = ""; var s = _stop = new(); _ = Task.Run(() => Keep(s.Token)); Changed?.Invoke();
    }
    public void Stop() { if (_stop is not { } s) return; _stop = null; s.Cancel(); foreach (var l in _links.Values) l.Dispose(); Online = false; Problem = ""; Changed?.Invoke(); }
    public void Dispose() => Stop();
    public void HangUp(string fingerprint) { if (_links.TryGetValue(fingerprint, out var l)) l.Dispose(); if (_near.TryGetValue(fingerprint, out var n)) n.Dispose(); }
    /// <summary>A phone called on the same Wi-Fi (LanDoor): the same messages, without the relay. Files and the picture go directly.</summary>
    public async Task Near(LanWire w, RelayKey who, JsonObject opening)
    {
        if (opening.Str("open") != "control") return; using var link = new Control(w.SendMessage, w.Dispose);
        await Talk(link, w.ReadMessage, who, _near);
    }
    /// <summary>A phone got its key, or was forgotten.</summary>
    public void UpdateRooms() { if (_line is { } l) _ = Rooms(l); }
    async Task Rooms(Wire l) { try { await l.Send(new JsonObject { ["rooms"] = new JsonArray([.. keys().Select(k => (JsonNode)RelayCrypto.Room(k.Key))]) }.ToJsonString()); } catch (Exception e) when (Gone(e)) { } }

    static bool Gone(Exception e) => e is WebSocketException or IOException or SocketException or OperationCanceledException or ObjectDisposedException or InvalidOperationException or HttpRequestException;

    /// <summary>A WebSocket that one task reads and many may write.</summary>
    sealed class Wire(ClientWebSocket ws) : IDisposable
    {
        readonly SemaphoreSlim _turn = new(1); byte[] _buf = new byte[Chunk + 256]; readonly CancellationTokenSource _end = new();
        public async Task Send(string t) { await _turn.WaitAsync(_end.Token); try { await ws.SendAsync(Encoding.UTF8.GetBytes(t), WebSocketMessageType.Text, true, _end.Token); } finally { _turn.Release(); } }
        /// <summary>Sealed and sent in one turn: frames must leave in the order they were sealed.</summary>
        public async Task Send(RelayCrypto.Box box, ReadOnlyMemory<byte> d) { await _turn.WaitAsync(_end.Token); try { await ws.SendAsync(box.Seal(d.Span), WebSocketMessageType.Binary, true, _end.Token); } finally { _turn.Release(); } }
        /// <returns>The next message, or null when the other side hung up.</returns>
        public async Task<(bool Text, byte[] Data)?> Read(CancellationToken late = default)
        {
            using var both = CancellationTokenSource.CreateLinkedTokenSource(_end.Token, late); int n = 0;
            while (true)
            {
                if (n == _buf.Length) { if (n >= MaxFrame) throw new IOException("a frame was too large"); Array.Resize(ref _buf, Math.Min(MaxFrame, n * 2)); }
                var r = await ws.ReceiveAsync(_buf.AsMemory(n), both.Token); if (r.MessageType == WebSocketMessageType.Close) return null;
                n += r.Count; if (r.EndOfMessage) return (r.MessageType == WebSocketMessageType.Text, _buf[..n]);
            }
        }
        public async Task<string> Words(CancellationToken late) => await Read(late) is (true, { Length: <= 1024 } d) ? Encoding.UTF8.GetString(d) : throw new RelayCrypto.Refused("bad handshake");
        public async Task Bye() { try { using var t = new CancellationTokenSource(1500); if (ws.State is WebSocketState.Open or WebSocketState.CloseReceived) await ws.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, "bye", t.Token); } catch (Exception e) when (Gone(e)) { } Dispose(); }
        public void Dispose() { try { _end.Cancel(); ws.Abort(); ws.Dispose(); } catch (ObjectDisposedException) { } }
    }

    async Task<Wire> Connect(string path, double seconds, CancellationToken stop)
    {
        var ws = new ClientWebSocket(); ws.Options.SetRequestHeader("Authorization", "Bearer " + _token); ws.Options.KeepAliveInterval = TimeSpan.FromSeconds(15); ws.Options.KeepAliveTimeout = TimeSpan.FromSeconds(12); ws.Options.CollectHttpResponseDetails = true;
        using var late = CancellationTokenSource.CreateLinkedTokenSource(stop); late.CancelAfter(TimeSpan.FromSeconds(seconds));
        try { await ws.ConnectAsync(new Uri("ws" + _url[4..] + path), late.Token); return new Wire(ws); }
        catch (Exception e) { var code = ws.HttpStatusCode; ws.Dispose(); if (code is HttpStatusCode.Forbidden) throw new IOException("The relay refused this computer's token"); if (code is HttpStatusCode.NotFound) throw new KeyNotFoundException(); if (e is OperationCanceledException && !stop.IsCancellationRequested) throw new IOException("timed out"); throw; }
    }

    /// <summary>Stays on the Worker's switchboard and picks up when a phone calls.</summary>
    async Task Keep(CancellationToken stop)
    {
        int pause = 2;
        while (!stop.IsCancellationRequested)
        {
            Wire? w = null; Timer? watch = null;
            try
            {
                w = await Connect("/pc", 10, stop); using var end = stop.Register(w.Dispose); _line = w; Online = true; Problem = ""; pause = 2; log("Internet: this computer can be reached"); Changed?.Invoke(); await Rooms(w);
                // Another Wi-Fi, or awake again: the old connection is dead, so don't wait for it to time out.
                var net = string.Join(",", Transfer.LocalIps()); var last = DateTime.UtcNow; var line = w;
                watch = new Timer(_ => { var now = DateTime.UtcNow; if (now - last > TimeSpan.FromSeconds(30) || string.Join(",", Transfer.LocalIps()) != net) line.Dispose(); last = now; }, null, 3000, 3000);
                while (await w.Read() is { } m) { string call; try { call = (JsonNode.Parse(m.Data) as JsonObject)?.Str("open") ?? ""; } catch (JsonException) { continue; } if (Regex.IsMatch(call, "^[0-9a-f]{32}$")) _ = Task.Run(() => PickUp(call, stop), stop); }
                Problem = "The relay closed the connection";
            }
            catch (Exception e) when (Gone(e) || e is KeyNotFoundException) { if (stop.IsCancellationRequested) break; var why = e is KeyNotFoundException ? "No relay at this address" : e.Message; if (Online || Problem.Length == 0) log($"Internet: not reachable right now ({why})"); Problem = why; }
            finally { watch?.Dispose(); _line = null; w?.Dispose(); if (!stop.IsCancellationRequested) { Online = false; Changed?.Invoke(); } }
            try { await Task.Delay(TimeSpan.FromSeconds(pause), stop); } catch (OperationCanceledException) { break; }
            pause = Math.Min(pause * 2, 30);
        }
    }

    async Task PickUp(string call, CancellationToken stop)
    {
        Wire? w = null;
        foreach (var seconds in new[] { 4.0, 10 })       // the phone waits 15 s: one stalled connect needn't fail the call
            try { w = await Connect("/pc/" + call, seconds, stop); break; }
            catch (KeyNotFoundException) { return; }      // it hung up
            catch (Exception e) when (Gone(e)) { if (seconds > 4) { log($"Internet: a call failed ({e.Message})"); return; } }
        using var end = stop.Register(w!.Dispose);
        try { await Answer(w); } catch (RelayCrypto.Refused e) { log($"Internet: refused a connection ({e.Message})"); } catch (Exception e) when (Gone(e)) { } catch (Exception e) { log($"Internet: {e}"); }
        finally { await w.Bye(); }
    }

    async Task Answer(Wire w)
    {
        if (Interlocked.Increment(ref _waiting) > MaxWaiting) { Interlocked.Decrement(ref _waiting); return; }
        RelayKey who; RelayCrypto.Box box; JsonObject? opening;
        try
        {
            using var late = new CancellationTokenSource(10000); var known = keys().ToDictionary(k => RelayCrypto.KeyId(k.Key)); var shake = new RelayCrypto.Handshake(k => known.GetValueOrDefault(k)?.Key);
            await w.Send(shake.Answer(await w.Words(late.Token))); box = shake.Finish(await w.Words(late.Token)); who = known[shake.Kid]; if (await w.Read(late.Token) is not { } m) return;
            try { opening = JsonNode.Parse(box.Open(m.Data)) as JsonObject; } catch (JsonException) { throw new RelayCrypto.Refused("bad opening"); }
        }
        finally { Interlocked.Decrement(ref _waiting); }
        var kind = opening?.Str("open"); if (kind == "control") { using var link = new Control(d => w.Send(box, d), w.Dispose); await Talk(link, async () => await w.Read() is { } f ? box.Open(f.Data) : null, who, _links); return; }
        if (_streams >= MaxStreams) return;
        if (kind is "tcp" or "screen")
        {
            using var c = new TcpClient { NoDelay = true }; if (kind == "screen") c.ReceiveBufferSize = 32 * 1024;       // no pictures waiting here
            await c.ConnectAsync(IPAddress.Loopback, transferPort()); await Pump(w, box, c.GetStream(), kind == "screen" ? new LiveWindow() : null);
        }
        else if (kind == "accept" && _calls.TryRemove(opening!.Str("id"), out var ask) && ask.Owner == who.Fingerprint) { var done = new TaskCompletionSource(); if (ask.Got.TrySetResult((w, box, done))) await done.Task; }
    }

    // ------------------------------------------------------------ messages --
    /// <summary>One phone's messages as a stream of lines, so that the rest of the app treats it like Bluetooth.</summary>
    sealed class Control(Func<ReadOnlyMemory<byte>, Task> put, Action close) : Stream
    {
        readonly BlockingCollection<byte[]> _in = new(2000); byte[] _now = []; int _at; public long Heard = Environment.TickCount64; public bool InUse; TcpListener? _server; public TcpListener? Server { get => _server; set => _server = value; }
        public void Add(byte[] line) { try { _in.Add(line); } catch (InvalidOperationException) { } }
        public override int Read(byte[] b, int off, int n)
        {
            if (_at == _now.Length) { try { _now = _in.Take(); _at = 0; } catch (InvalidOperationException) { return 0; } }
            int k = Math.Min(n, _now.Length - _at); Buffer.BlockCopy(_now, _at, b, off, k); _at += k; return k;
        }
        public Task Put(ReadOnlyMemory<byte> d) => put(d);
        public override void Write(byte[] b, int off, int n) { while (n > 0 && b[off + n - 1] == '\n') n--; try { Put(b.AsMemory(off, n)).GetAwaiter().GetResult(); } catch (Exception e) when (Gone(e)) { throw new IOException("the link is closed"); } }
        protected override void Dispose(bool d) { if (d) { _in.CompleteAdding(); _server?.Stop(); close(); } base.Dispose(d); }
        public override void Flush() { }
        public override bool CanRead => true; public override bool CanWrite => true; public override bool CanSeek => false; public override long Length => throw new NotSupportedException(); public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override long Seek(long a, SeekOrigin r) => throw new NotSupportedException(); public override void SetLength(long v) => throw new NotSupportedException();
    }

    async Task Talk(Control link, Func<Task<byte[]?>> read, RelayKey who, ConcurrentDictionary<string, Control> links)
    {
        Control? old = null; links.AddOrUpdate(who.Fingerprint, link, (_, o) => { old = o; return link; }); old?.Dispose(); Opened(who, link, links == _near);
        using var quiet = new Timer(_ => { if (Environment.TickCount64 - link.Heard > 150_000) link.Dispose(); }, null, 5000, 5000);       // it pings every 45 s
        try
        {
            while (await read() is { } data)
            {
                link.Heard = Environment.TickCount64; JsonObject? m; try { m = JsonNode.Parse(data) as JsonObject; } catch (JsonException) { continue; }
                var type = m?.Str("type") ?? "";
                if (type == "relay_ping") await link.Put(Encoding.UTF8.GetBytes(new JsonObject { ["type"] = "relay_pong", ["t"] = m!["t"]?.DeepClone() }.ToJsonString()));
                else if (type == "remote_use") Use(link, m!.Bool("on"));
                else if (!BluetoothOnly.Contains(type)) { if (type == "hello") m!["fingerprint"] = who.Fingerprint; link.Add(Encoding.UTF8.GetBytes(m!.ToJsonString() + "\n")); }      // the key says who it is
            }
        }
        finally { Use(link, false); links.TryRemove(new(who.Fingerprint, link)); }
    }
    void Use(Control l, bool on) { bool before = InUse; l.InUse = on; if (InUse == before) return; Changed?.Invoke(); if (before) Left?.Invoke(); }

    // ------------------------------------------------------------ files and the picture --
    /// <summary>Copies both ways until either side closes, with at most a window of bytes unconfirmed.</summary>
    async Task Pump(Wire w, RelayCrypto.Box box, NetworkStream s, LiveWindow? live)
    {
        Interlocked.Increment(ref _streams); var gate = new Lock(); long away = 0; var room = new SemaphoreSlim(0); bool full = false; int Size() => live?.Size ?? Window;
        async Task Up()
        {
            while (await w.Read() is { } f)
            {
                var d = box.Open(f.Data); if (d.Length == 0) continue;
                if (d[0] == Ack)
                {
                    if (d.Length < 5) continue; int n = (int)BinaryPrimitives.ReadUInt32BigEndian(d.AsSpan(1));
                    lock (gate) { away -= n; live?.Confirmed(n, full); if (full && away < Size()) { full = false; room.Release(); } }
                    continue;
                }
                await s.WriteAsync(d.AsMemory(1)); var ack = new byte[5]; ack[0] = Ack; BinaryPrimitives.WriteUInt32BigEndian(ack.AsSpan(1), (uint)(d.Length - 1)); await w.Send(box, ack);
            }
        }
        async Task Down()
        {
            var b = new byte[Chunk + 1]; b[0] = Data;
            while (true)
            {
                int n = await s.ReadAsync(b.AsMemory(1, Math.Min(Chunk, Size() / 8))); if (n <= 0) return; bool wait;
                lock (gate) { away += n; live?.Left(n); wait = full = away >= Size(); }
                await w.Send(box, b.AsMemory(0, n + 1)); if (wait) await room.WaitAsync();
            }
        }
        Task up = Up(), down = Down(); try { await await Task.WhenAny(up, down); } catch (Exception e) when (Gone(e)) { }
        finally { Interlocked.Decrement(ref _streams); s.Dispose(); await w.Bye(); room.Release(); foreach (var t in new[] { up, down }) try { await t; } catch (Exception e) when (Gone(e)) { } }
    }

    /// <summary>A port on this computer that leads to the phone's own transfer server. Null when the phone isn't connected this way.</summary>
    public int? PhonePort(string fingerprint)
    {
        if (!_links.TryGetValue(fingerprint, out var link)) return null;
        lock (link)
        {
            if (link.Server == null) { var l = new TcpListener(IPAddress.Loopback, 0); l.Start(); link.Server = l; _ = Task.Run(async () => { try { while (true) { var c = await l.AcceptTcpClientAsync(); _ = Dial(c); } } catch (Exception e) when (Gone(e)) { } }); }
            return ((IPEndPoint)link.Server.LocalEndpoint).Port;
        }
        async Task Dial(TcpClient c)
        {
            using (c)
            {
                var id = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16)); var got = new TaskCompletionSource<(Wire, RelayCrypto.Box, TaskCompletionSource)>(TaskCreationOptions.RunContinuationsAsynchronously); _calls[id] = (fingerprint, got);
                try
                {
                    await link.Put(Encoding.UTF8.GetBytes(new JsonObject { ["type"] = "stream_open", ["id"] = id }.ToJsonString())); var (w, box, done) = await got.Task.WaitAsync(TimeSpan.FromSeconds(15));
                    try { await Pump(w, box, c.GetStream(), null); } finally { done.TrySetResult(); }
                }
                catch (Exception e) when (Gone(e) || e is TimeoutException) { }
                finally { _calls.TryRemove(id, out _); got.TrySetCanceled(); }
            }
        }
    }
}
