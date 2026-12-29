using System.Collections.Concurrent;
using System.Net;
using System.Net.Http.Headers;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace PhoneLink.Core;

/// <summary>A group of files on the move, for the window and the island.</summary>
public sealed class Batch
{
    public required bool Sending; public required string Peer; public required int Files; public required long Total;
    public long Done; public int FilesDone; public bool Finished, Failed; public string Current = "", Error = ""; public DateTime Started = DateTime.UtcNow;
    /// <summary>Asked for from here, not sent by the phone; where it was saved; put straight into a phone folder (can't be paused).</summary>
    public bool Fetched, Direct; public string Saved = "";
    public CancellationTokenSource Stop { get; } = new();
}
public sealed record Offer(string From, IReadOnlyList<string> Names, long Total);
public sealed record Peer(string Ip, int Port, string Fingerprint, string Name);

/// <summary>Files to and from the phone, over the shared network. The same protocol as PhoneLink on Linux and on the phone.</summary>
public sealed partial class Transfer : IDisposable
{
    public const string Api = "/api/notifybridge/v1";
    const int Chunk = 1 << 20, Together = 3;
    static readonly IPAddress Group = IPAddress.Parse("224.0.0.168");

    readonly Action<string> _log;
    readonly Func<string?, bool> _isPartner;
    readonly MiniHttp _http;
    readonly int _mcastPort;
    readonly UdpClient? _udp;
    readonly ConcurrentDictionary<string, Peer> _peers = new();
    readonly ConcurrentDictionary<string, (string Folder, DateTime Until)> _expected = new();
    readonly HttpClient _client = new(new SocketsHttpHandler { ConnectTimeout = TimeSpan.FromSeconds(4), UseProxy = false }) { Timeout = Timeout.InfiniteTimeSpan };
    readonly Lock _gate = new();
    Incoming? _in;

    public string Fingerprint { get; }
    public string Alias { get; }
    public int Port => _http.Port;
    /// <summary>Phones that arrive through the internet relay come from this computer itself: not an address to look for them at later.</summary>
    public bool IgnoreLocal { get; set; }
    public string Folder { get; set; }
    public volatile bool Paused;
    /// <summary>Asks the person whether to take these files.</summary>
    public Func<Offer, Task<bool>> Ask { get; set; } = _ => Task.FromResult(false);
    /// <summary>More requests the server answers, such as the screen.</summary>
    public Dictionary<(string Method, string Path), Action<Request>> Routes { get; } = [];
    public event Action<Batch>? Progress;
    public event Action<string, List<string>, string>? Received;
    /// <summary>One file came with "open": its path and the sender's fingerprint. Whether it opens is up to whoever listens.</summary>
    public event Action<string, string>? Arrived;

    sealed class Item { public required string Name, Token, Path, Sha; public required long Size; public bool Done, Moving; }
    sealed class Incoming { public required string Id, Ip, From, Fingerprint, Folder; public required Dictionary<string, Item> Files; public required Batch Batch; public DateTime Last = DateTime.UtcNow; public volatile bool Cancelled; public bool Open; }

    public Transfer(string alias, string fingerprint, string folder, Func<string?, bool> isPartner, Action<string> log, int port = 53318)
    {
        (Alias, Fingerprint, Folder, _isPartner, _log, _mcastPort) = (alias, fingerprint, folder, isPartner, log, port);
        _http = new MiniHttp([port, port + 1, port + 2], Route, log);
        try
        {
            _udp = new UdpClient { ExclusiveAddressUse = false };
            _udp.Client.SetSocketOption(SocketOptionLevel.Socket, SocketOptionName.ReuseAddress, true);
            _udp.Client.Bind(new IPEndPoint(IPAddress.Any, port));
            JoinAll();
            _ = Task.Run(Listen);
        }
        catch (SocketException e) { log($"finding phones on the network: {e.Message}"); }
        log($"Files: '{alias}' on port {Port}");
    }

    // ------------------------------------------------------------ finding each other --
    public static List<string> LocalIps()
    {
        var all = new List<string>();
        foreach (var n in NetworkInterface.GetAllNetworkInterfaces())
        {
            if (n.OperationalStatus != OperationalStatus.Up || n.NetworkInterfaceType is NetworkInterfaceType.Loopback or NetworkInterfaceType.Tunnel) continue;
            var d = n.Description + " " + n.Name;
            if (new[] { "vEthernet", "Hyper-V", "VirtualBox", "VMware", "docker", "veth", "virbr" }.Any(v => d.Contains(v, StringComparison.OrdinalIgnoreCase))) continue;
            try { all.AddRange(n.GetIPProperties().UnicastAddresses.Where(a => a.Address.AddressFamily == AddressFamily.InterNetwork && !a.Address.ToString().StartsWith("169.254.")).Select(a => a.Address.ToString())); }
            catch (NetworkInformationException) { }
        }
        return all;
    }

    public void JoinAll()
    {
        foreach (var ip in LocalIps()) try { _udp?.JoinMulticastGroup(Group, IPAddress.Parse(ip)); } catch (Exception e) when (e is SocketException or ObjectDisposedException) { }
        Announce(true);
    }

    /// <summary>The port where phones connect without Bluetooth (LanDoor); 0: none.</summary>
    public int Link { get; set; }
    JsonObject Info(bool net = true)
    {
        var o = new JsonObject { ["alias"] = Alias, ["version"] = "1.0", ["deviceModel"] = "Windows", ["deviceType"] = "desktop", ["fingerprint"] = Fingerprint, ["download"] = false };
        if (Link > 0) o["link"] = Link;
        if (net) { o["port"] = Port; o["protocol"] = "http"; }
        return o;
    }

    void Announce(bool ask)
    {
        var o = Info(); o["announce"] = ask; var data = Encoding.UTF8.GetBytes(o.ToJsonString());
        foreach (var ip in LocalIps())
            try { using var s = new UdpClient(new IPEndPoint(IPAddress.Parse(ip), 0)); s.Client.SetSocketOption(SocketOptionLevel.IP, SocketOptionName.MulticastTimeToLive, 1); s.Client.SetSocketOption(SocketOptionLevel.IP, SocketOptionName.MulticastInterface, IPAddress.Parse(ip).GetAddressBytes()); s.Send(data, new IPEndPoint(Group, _mcastPort)); }
            catch (SocketException) { }
    }

    async Task Listen()
    {
        while (true)
        {
            try
            {
                var r = await _udp!.ReceiveAsync();
                if (JsonNode.Parse(r.Buffer) is not JsonObject o || o.Str("fingerprint") is not { Length: > 0 } fp || fp == Fingerprint) continue;
                var p = Remember(r.RemoteEndPoint.Address.ToString(), o);
                if (o.Bool("announce") && _isPartner(fp)) _ = Task.Run(async () => { try { await Call(p, "POST", "/register", Info(), 2); } catch (Exception e) when (Expected(e)) { Announce(false); } });
            }
            catch (ObjectDisposedException) { return; }
            catch (Exception e) when (e is JsonException or SocketException or InvalidOperationException) { }
        }
    }

    Peer Remember(string ip, JsonObject o)
    {
        var p = new Peer(ip, o.Int("port", _mcastPort), o.Str("fingerprint"), o.Str("alias") is { Length: > 0 } a ? a : ip);
        if (_isPartner(p.Fingerprint)) _peers[p.Fingerprint] = p;
        return p;
    }

    /// <summary>Where the phone is now, checked by asking it.</summary>
    public async Task<Peer?> Find(string fingerprint, string name, IEnumerable<string> ips, int port)
    {
        var tries = ips.Select(ip => new Peer(ip, port, fingerprint, name)).ToList();
        if (_peers.TryGetValue(fingerprint, out var known)) tries.Insert(0, known);
        Announce(true);
        var asks = tries.Distinct().Select(Check).ToList();
        while (asks.Count > 0) { var t = await Task.WhenAny(asks); asks.Remove(t); if (await t is { } ok) return ok; }
        await Task.Delay(1200);         // it may have answered the announcement
        return _peers.TryGetValue(fingerprint, out known) ? await Check(known) : null;

        async Task<Peer?> Check(Peer p)
        {
            try { return (await Call(p, "GET", "/info", null, 2.5))?.Str("fingerprint") == fingerprint ? _peers[fingerprint] = p with { Name = name } : null; }
            catch (Exception e) when (Expected(e)) { return null; }
        }
    }

    static bool Expected(Exception e) => e is HttpRequestException or IOException or SocketException or OperationCanceledException or JsonException or UriFormatException;

    async Task<JsonObject?> Call(Peer p, string method, string path, JsonObject? body, double seconds, CancellationToken stop = default)
    {
        using var late = CancellationTokenSource.CreateLinkedTokenSource(stop); late.CancelAfter(TimeSpan.FromSeconds(seconds));
        using var q = new HttpRequestMessage(new HttpMethod(method), $"http://{p.Ip}:{p.Port}{Api}{path}");
        if (body != null) { q.Content = new ByteArrayContent(Encoding.UTF8.GetBytes(body.ToJsonString())); q.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json"); }
        using var r = await _client.SendAsync(q, late.Token);
        var text = await r.Content.ReadAsStringAsync(late.Token);
        if (!r.IsSuccessStatusCode) throw new HttpRequestException(Reason(text) ?? $"the phone answered {(int)r.StatusCode}", null, r.StatusCode);
        return text.Length == 0 ? null : JsonNode.Parse(text) as JsonObject;
    }
    static string? Reason(string text) { try { return (JsonNode.Parse(text) as JsonObject)?.Str("message") is { Length: > 0 } m ? m : null; } catch (JsonException) { return null; } }

    // ------------------------------------------------------------ receiving --
    /// <summary>The phone's next upload goes to this folder without asking: the person chose it on the phone.</summary>
    public void Expect(string fingerprint, string folder) => _expected[fingerprint] = (folder, DateTime.UtcNow.AddMinutes(3));

    void Route(Request r)
    {
        switch (r.Method, r.Path)
        {
            case ("GET", Api + "/info"): r.Reply(200, Info(false)); break;
            case ("POST", Api + "/register"): var o = r.Json(); if (o.Str("fingerprint") is { Length: > 0 } fp && fp != Fingerprint && !(IgnoreLocal && r.Ip.StartsWith("127."))) Remember(r.Ip, o); r.Reply(200, Info(false)); break;
            case ("POST", Api + "/prepare-upload"): Prepare(r); break;
            case ("POST", Api + "/upload"): Upload(r); break;
            case ("GET", Api + "/offset"): Offset(r); break;
            case ("POST", Api + "/cancel"): lock (_gate) if (_in != null && _in.Id == r.Q("sessionId")) CancelIn("Stopped on the phone"); r.Reply(200); break;
            default: if (Routes.TryGetValue((r.Method, r.Path), out var f)) f(r); else r.Reply(404); break;
        }
    }

    [GeneratedRegex(@"[/\\:*?""<>|\x00-\x1f]+")] private static partial Regex BadChars();
    [GeneratedRegex(@"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", RegexOptions.IgnoreCase)] private static partial Regex Reserved();
    /// <summary>A name Windows accepts, with no way out of the folder.</summary>
    public static string SafeName(string? name)
    {
        var n = BadChars().Replace((name ?? "").Replace('\\', '/').Split('/')[^1], "_").Trim().TrimEnd('.', ' ');
        if (Reserved().IsMatch(n)) n = "_" + n;
        if (n.Length > 180) { var ext = Path.GetExtension(n); n = n[..(180 - Math.Min(ext.Length, 20))] + (ext.Length <= 20 ? ext : ""); }
        return n is "" or "." or ".." ? "file" : n;
    }

    public static string Free(string folder, string name)
    {
        var (b, e) = (Path.GetFileNameWithoutExtension(name), Path.GetExtension(name)); var p = Path.Combine(folder, name);
        for (int n = 1; File.Exists(p) || Directory.Exists(p) || File.Exists(p + ".part"); n++) p = Path.Combine(folder, $"{b} ({n}){e}");
        return p;
    }

    /// <summary>An unfinished earlier try at this same file, so sending it again carries on.</summary>
    static string? Unfinished(string folder, string name, long size, string sha, string from)
    {
        var (b, e) = (Path.GetFileNameWithoutExtension(name), Path.GetExtension(name));
        for (int n = 0; n < 50; n++)
        {
            var p = Path.Combine(folder, n == 0 ? name : $"{b} ({n}){e}"); var part = new FileInfo(p + ".part");
            if (!part.Exists) { if (!File.Exists(p)) return null; continue; }
            try { if (!File.Exists(p) && part.Length <= size && JsonNode.Parse(File.ReadAllText(p + ".part.json")) is JsonObject m && (long)m.Num("size", -1) == size && m.Str("sha256") == sha && m.Str("from") == from) return p; }
            catch (Exception x) when (x is IOException or JsonException) { }
        }
        return null;
    }

    void Prepare(Request r)
    {
        var q = r.Json(); var info = q["info"] as JsonObject ?? []; var files = q["files"] as JsonObject ?? [];
        if (files.Count == 0) { r.Reply(204); return; }
        if (files.Count > 5000) { r.Refuse(400, "Too many files at once"); return; }
        var fp = info.Str("fingerprint");
        if (!_isPartner(fp)) { r.Refuse(403, "Only the paired device can send files"); return; }
        lock (_gate)
        {
            if (_in is { Cancelled: false } s && !s.Batch.Finished)
            {
                if (s.Fingerprint != fp && DateTime.UtcNow - s.Last < TimeSpan.FromSeconds(60)) { r.Refuse(409, "Blocked by another session"); return; }
                s.Cancelled = true; s.Batch.Finished = s.Batch.Failed = true;       // it came back after a drop: what arrived is kept
            }
        }
        Remember(r.Ip, info);
        var from = info.Str("alias") is { Length: > 0 } a ? a : "Phone";
        var list = files.Where(f => f.Value is JsonObject).Select(f => (Id: f.Key, F: (JsonObject)f.Value!)).Select(f => (f.Id, Name: SafeName(f.F.Str("fileName")), Size: Math.Max(0, (long)f.F.Num("size")), Sha: f.F.Str("sha256").ToLowerInvariant())).ToList();
        long total = list.Sum(f => f.Size);
        string folder;
        if (_expected.TryRemove(fp, out var x) && x.Until > DateTime.UtcNow && Directory.Exists(x.Folder)) folder = x.Folder;
        else
        {
            folder = Folder;
            var ask = Ask(new Offer(from, [.. list.Select(f => f.Name)], total));
            if (!ask.Wait(TimeSpan.FromSeconds(60)) || !ask.Result) { r.Refuse(403, "Declined"); return; }
        }
        Directory.CreateDirectory(folder);
        if (new DriveInfo(Path.GetFullPath(folder)) is { IsReady: true } d && d.AvailableFreeSpace < total + (50L << 20)) { r.Refuse(507, "Not enough space on the computer"); return; }
        var items = new Dictionary<string, Item>(); var tokens = new JsonObject();
        lock (_gate)
        {
            foreach (var f in list)
            {
                var p = Unfinished(folder, f.Name, f.Size, f.Sha, fp);
                if (p == null || items.Values.Any(i => i.Path == p)) { p = Free(folder, f.Name); File.Create(p + ".part").Dispose(); }
                File.WriteAllText(p + ".part.json", new JsonObject { ["size"] = f.Size, ["sha256"] = f.Sha, ["from"] = fp }.ToJsonString());
                var it = new Item { Name = f.Name, Token = Hex(16), Path = p, Sha = f.Sha, Size = f.Size };
                items[f.Id] = it; tokens[f.Id] = it.Token;
            }
            _in = new Incoming { Id = Hex(12), Ip = r.Ip, From = from, Fingerprint = fp, Folder = folder, Files = items, Batch = new Batch { Sending = false, Peer = from, Files = items.Count, Total = total }, Open = q.Bool("open") && items.Count == 1 };
        }
        _log($"Files: receiving {items.Count} from {from} into {folder}"); Progress?.Invoke(_in.Batch);
        r.Reply(200, new JsonObject { ["sessionId"] = _in.Id, ["files"] = tokens });
    }
    static string Hex(int n) => Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(n));

    (Incoming S, Item F)? Known(Request r)
    {
        lock (_gate) return _in is { Cancelled: false } s && s.Id == r.Q("sessionId") && s.Ip == r.Ip && s.Files.TryGetValue(r.Q("fileId"), out var f) && f.Token == r.Q("token") ? (s, f) : null;
    }

    void Offset(Request r)
    {
        if (Known(r) is not { } k) { r.Refuse(403, "Invalid token or IP address"); return; }
        var part = new FileInfo(k.F.Path + ".part");
        r.Reply(200, new JsonObject { ["offset"] = k.F.Done ? k.F.Size : part.Exists ? part.Length : 0, ["done"] = k.F.Done });
    }

    void Upload(Request r)
    {
        if (Known(r) is not { } k) { r.Refuse(403, "Invalid token or IP address"); return; }
        var (s, f) = k; var part = f.Path + ".part"; long at = long.TryParse(r.Q("offset"), out var v) ? v : 0;
        lock (_gate) { if (f.Moving || f.Done) { r.Refuse(409, "This file is already arriving"); return; } f.Moving = true; }
        bool ok = false; long got = 0;
        try
        {
            if (at < 0 || at > f.Size || (File.Exists(part) ? new FileInfo(part).Length : 0) != at || r.Length != f.Size - at) { r.Refuse(409, "Upload offset does not match partial file"); return; }
            using var sha = IncrementalHash.CreateHash(HashAlgorithmName.SHA256); var buf = new byte[Chunk];
            using (var file = new FileStream(part, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.Read))
            {
                int n; while (file.Position < at && (n = file.Read(buf, 0, (int)Math.Min(buf.Length, at - file.Position))) > 0) sha.AppendData(buf, 0, n);
                if (at > 0) Interlocked.Add(ref s.Batch.Done, at);
                got = at; s.Batch.Current = f.Name;
                while (got < f.Size)
                {
                    n = r.Body.Read(buf, 0, buf.Length);
                    if (n <= 0) throw new IOException("the connection was lost");
                    if (s.Cancelled) throw new IOException("cancelled");
                    file.Write(buf, 0, n); sha.AppendData(buf, 0, n); got += n; s.Last = DateTime.UtcNow;
                    Interlocked.Add(ref s.Batch.Done, n); Progress?.Invoke(s.Batch);
                }
            }
            if (f.Sha.Length > 0 && Convert.ToHexStringLower(sha.GetHashAndReset()) != f.Sha)
            {
                File.Delete(part); File.Delete(part + ".json"); Interlocked.Add(ref s.Batch.Done, -got);
                _log($"Files: {f.Name} arrived damaged"); r.Refuse(422, "Checksum mismatch"); return;
            }
            File.Move(part, f.Path); File.Delete(part + ".json");
            ok = true;
        }
        finally
        {
            bool last = false;
            lock (_gate)
            {
                f.Moving = false;
                if (ok) { f.Done = true; s.Batch.FilesDone++; last = s.Files.Values.All(i => i.Done); }
                else { Interlocked.Add(ref s.Batch.Done, -Math.Min(got, s.Batch.Done)); if (s.Cancelled) { Drop(f); } }
                if (last) s.Batch.Finished = true;
            }
            Progress?.Invoke(s.Batch);
            if (last) { _log($"Files: received {s.Files.Count} from {s.From}"); Received?.Invoke(s.From, [.. s.Files.Values.Select(i => i.Path)], s.Folder); if (s.Open) Arrived?.Invoke(s.Files.Values.First().Path, s.Fingerprint); }
        }
        r.Reply(200);
    }

    static void Drop(Item f) { foreach (var p in new[] { f.Path + ".part", f.Path + ".part.json" }) try { File.Delete(p); } catch (IOException) { } }
    void CancelIn(string why)
    {
        if (_in is not { Cancelled: false } s || s.Batch.Finished) return;
        s.Cancelled = true; s.Batch.Finished = s.Batch.Failed = true; s.Batch.Error = why; _in = null;
        foreach (var f in s.Files.Values) if (!f.Done && !f.Moving) Drop(f);
        Progress?.Invoke(s.Batch);
    }
    public void CancelReceiving() { lock (_gate) CancelIn("Stopped"); }

    // ------------------------------------------------------------ sending --
    public async Task Send(Peer to, IReadOnlyList<string> paths, Batch b, bool open = false)
    {
        var stop = b.Stop.Token; string? sid = null;
        try
        {
            var files = new Dictionary<string, (string Path, string Name, long Size)>(); var list = new JsonObject();
            foreach (var p in paths)
            {
                await using var f = Open(p); var sha = Convert.ToHexStringLower(await SHA256.HashDataAsync(f, stop)); var id = Hex(8); var name = Path.GetFileName(p);
                files[id] = (p, name, f.Length);
                list[id] = new JsonObject { ["id"] = id, ["fileName"] = name, ["size"] = f.Length, ["fileType"] = Mime(name), ["sha256"] = sha, ["preview"] = null, ["metadata"] = new JsonObject { ["modified"] = File.GetLastWriteTimeUtc(p).ToString("yyyy-MM-ddTHH:mm:ssZ"), ["accessed"] = null } };
            }
            var ask = new JsonObject { ["info"] = Info(), ["files"] = list }; if (open && files.Count == 1) ask["open"] = true;        // a wish: the phone's owner decides
            var got = await Call(to, "POST", "/prepare-upload", ask, 90, stop);
            if (got == null) { b.Finished = true; return; }
            sid = got.Str("sessionId"); var tokens = got["files"] as JsonObject ?? [];
            using var three = new SemaphoreSlim(Together);
            await Task.WhenAll(tokens.Where(t => files.ContainsKey(t.Key)).Select(async t =>
            {
                await three.WaitAsync(stop);
                try { await SendOne(to, sid, t.Key, (string)t.Value!, files[t.Key], b); lock (_gate) b.FilesDone++; } finally { three.Release(); }
            }));
            b.Done = b.Total; _log($"Files: sent {b.Files} to {to.Name}");
        }
        catch (Exception e) when (Expected(e) || e is UnauthorizedAccessException)
        {
            b.Failed = true; b.Error = stop.IsCancellationRequested ? "Stopped" : e is HttpRequestException { StatusCode: HttpStatusCode.Forbidden } ? "The phone didn't accept the files" : e.Message;
            _log($"Files: sending to {to.Name}: {b.Error}");
            if (stop.IsCancellationRequested && sid != null) try { await Call(to, "POST", $"/cancel?sessionId={sid}", null, 5); } catch (Exception x) when (Expected(x)) { }
        }
        finally { b.Finished = true; Progress?.Invoke(b); }
    }

    // ------------------------------------------------------------ the phone's own files --
    public sealed class PhoneSaidNo(string why, int code, string permission) : IOException(why) { public int Code => code; public string Permission => permission; }
    public static PhoneSaidNo No(int status, string text) { JsonObject? j = null; try { j = JsonNode.Parse(text) as JsonObject; } catch (JsonException) { } return new(j?.Str("message") is { Length: > 0 } m ? m : $"The phone answered {status}", status, j?.Str("permission") ?? ""); }
    async Task<byte[]> AskPhone(Peer p, string key, string method, string what, string query, double seconds, byte[]? body = null)
    {
        using var late = new CancellationTokenSource(TimeSpan.FromSeconds(seconds)); using var q = new HttpRequestMessage(new HttpMethod(method), $"http://{p.Ip}:{p.Port}{Api}/phone/{what}?key={key}{query}");
        if (method == "POST") q.Content = new ByteArrayContent(body ?? []);
        using var r = await _client.SendAsync(q, late.Token); var data = await r.Content.ReadAsByteArrayAsync(late.Token);
        return r.IsSuccessStatusCode ? data : throw No((int)r.StatusCode, Encoding.UTF8.GetString(data));
    }
    public Task<byte[]> PhoneBytes(Peer p, string key, string what, string query, string method = "GET", byte[]? body = null) => AskPhone(p, key, method, what, query, 45, body);

    /// <summary>One file from the phone into <paramref name="path"/>, without a card: for the photo backup. Nothing is left behind if it fails.</summary>
    public async Task<long> Save(Peer p, string key, string what, string query, string path, CancellationToken stop)
    {
        var part = path + ".part";
        try
        {
            using var r = await _client.GetAsync($"http://{p.Ip}:{p.Port}{Api}/phone/{what}?key={key}{query}", HttpCompletionOption.ResponseHeadersRead, stop);
            if (!r.IsSuccessStatusCode) throw No((int)r.StatusCode, await r.Content.ReadAsStringAsync(stop));
            long n; await using (var f = File.Create(part)) { await using var s = await r.Content.ReadAsStreamAsync(stop); await s.CopyToAsync(f, 256 << 10, stop); n = f.Length; }
            if (r.Content.Headers.ContentLength is { } want && want != n) throw new IOException("the connection was lost");
            File.Move(part, path); return n;
        }
        catch { try { File.Delete(part); } catch (IOException) { } throw; }
    }

    /// <summary>Puts files into one of the phone's folders, or into its photos (folder null).</summary>
    public async Task Put(Peer p, string key, IReadOnlyList<string> paths, string? folder, Batch b)
    {
        var stop = b.Stop.Token;
        try
        {
            foreach (var path in paths)
            {
                long at = 0, before = b.Done; b.Current = Path.GetFileName(path); var name = Uri.EscapeDataString(b.Current);
                for (int go = 0; ; go++)
                {
                    await using var src = Open(path); src.Seek(at, SeekOrigin.Begin); b.Done = before + at;
                    var where = folder == null ? $"media/upload?key={key}&name={name}" : $"files/put?key={key}&dir={Uri.EscapeDataString(folder)}&name={name}&size={src.Length}&offset={at}&conflict=rename";
                    using var m = new HttpRequestMessage(HttpMethod.Post, $"http://{p.Ip}:{p.Port}{Api}/phone/{where}") { Content = new Body(src, src.Length - at, n => { b.Done += n; Progress?.Invoke(b); }, () => false, stop) };
                    using var r = await _client.SendAsync(m, stop); var text = await r.Content.ReadAsStringAsync(stop);
                    if (r.IsSuccessStatusCode) break;
                    // The phone already has the start of this file: go on from there.
                    if (r.StatusCode == HttpStatusCode.Conflict && go < 3 && JsonNode.Parse(text) is JsonObject j && j.ContainsKey("offset") && j.Num("offset") is >= 0 and var o && o <= src.Length) { at = (long)o; continue; }
                    throw No((int)r.StatusCode, text);
                }
                b.FilesDone++;
            }
            _log($"Files: put {b.Files} on {p.Name}");
        }
        catch (Exception e) when (Expected(e) || e is UnauthorizedAccessException) { b.Failed = true; b.Error = stop.IsCancellationRequested ? "Stopped" : e.Message; _log($"Files: putting files on {p.Name}: {b.Error}"); }
        finally { b.Finished = true; Progress?.Invoke(b); }
    }

    /// <param name="what">files/get or media/file, with what it needs in query.</param>
    public async Task Fetch(Peer p, string key, string what, string query, string name, string folder, Batch b)
    {
        var to = Free(folder, SafeName(name)); var part = to + ".part"; var stop = b.Stop.Token;
        try
        {
            Directory.CreateDirectory(folder);
            using var r = await _client.GetAsync($"http://{p.Ip}:{p.Port}{Api}/phone/{what}?key={key}{query}", HttpCompletionOption.ResponseHeadersRead, stop);
            if (!r.IsSuccessStatusCode) throw new IOException(Reason(await r.Content.ReadAsStringAsync(stop)) ?? $"the phone answered {(int)r.StatusCode}");
            await using (var f = File.Create(part)) await using (var s = await r.Content.ReadAsStreamAsync(stop))
            {
                var buf = new byte[256 << 10]; int n;
                while ((n = await s.ReadAsync(buf, stop)) > 0) { await f.WriteAsync(buf.AsMemory(0, n), stop); b.Done += n; Progress?.Invoke(b); }
                if (r.Content.Headers.ContentLength is { } want && want != f.Length) throw new IOException("the connection was lost");
            }
            File.Move(part, to); b.Saved = to; b.FilesDone++; Received?.Invoke(p.Name, [to], folder);
        }
        catch (Exception e) when (Expected(e) || e is UnauthorizedAccessException) { b.Failed = true; b.Error = stop.IsCancellationRequested ? "Stopped" : e.Message; try { File.Delete(part); } catch (IOException) { } }
        finally { b.Finished = true; Progress?.Invoke(b); }
    }

    static FileStream Open(string p) => new(p, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, 1 << 16, true);

    async Task SendOne(Peer to, string sid, string id, string token, (string Path, string Name, long Size) f, Batch b)
    {
        var stop = b.Stop.Token; var q = $"?sessionId={sid}&fileId={id}&token={token}"; long counted = 0; var moved = DateTime.UtcNow; string why = "";
        for (int wait = 1; DateTime.UtcNow - moved < TimeSpan.FromMinutes(2); wait = Math.Min(wait * 2, 8))
        {
            while (Paused) { await Task.Delay(300, stop); moved = DateTime.UtcNow; }
            try
            {
                var at = await Call(to, "GET", "/offset" + q, null, 10, stop) ?? [];
                if (at.Bool("done")) return;
                long from = (long)at.Num("offset"); if (from < 0 || from > f.Size) throw new IOException("the phone reported a wrong position");
                Interlocked.Add(ref b.Done, from - counted); counted = from; b.Current = f.Name;
                await using var src = Open(f.Path); src.Seek(from, SeekOrigin.Begin);
                using var m = new HttpRequestMessage(HttpMethod.Post, $"http://{to.Ip}:{to.Port}{Api}/upload{q}&offset={from}")
                { Content = new Body(src, f.Size - from, n => { Interlocked.Add(ref b.Done, n); counted += n; moved = DateTime.UtcNow; Progress?.Invoke(b); }, () => Paused, stop) };
                using var r = await _client.SendAsync(m, stop);
                if (r.IsSuccessStatusCode) return;
                why = r.StatusCode == HttpStatusCode.UnprocessableEntity ? "it arrived damaged" : Reason(await r.Content.ReadAsStringAsync(stop)) ?? $"the phone answered {(int)r.StatusCode}";
                if (r.StatusCode == HttpStatusCode.Forbidden) break;
            }
            catch (Exception e) when (Expected(e) && !stop.IsCancellationRequested) { why = e.Message; if (Paused) continue; if (e is HttpRequestException { StatusCode: HttpStatusCode.Forbidden }) break; }
            await Task.Delay(wait * 1000, stop);
        }
        throw new IOException($"{f.Name}: {why}");
    }

    sealed class Body(Stream src, long size, Action<int> moved, Func<bool> paused, CancellationToken stop) : HttpContent
    {
        protected override bool TryComputeLength(out long n) { n = size; return true; }
        protected override async Task SerializeToStreamAsync(Stream to, TransportContext? _)
        {
            var buf = new byte[256 << 10]; long left = size;
            while (left > 0)
            {
                if (paused()) throw new IOException("paused");
                int n = await src.ReadAsync(buf.AsMemory(0, (int)Math.Min(buf.Length, left)), stop); if (n == 0) throw new IOException("the file changed while it was being sent");
                await to.WriteAsync(buf.AsMemory(0, n), stop); left -= n; moved(n);
            }
        }
    }

    public static string Mime(string name) => Path.GetExtension(name).ToLowerInvariant() switch
    {
        ".jpg" or ".jpeg" => "image/jpeg", ".png" => "image/png", ".gif" => "image/gif", ".webp" => "image/webp", ".heic" => "image/heic", ".mp4" or ".m4v" => "video/mp4", ".mkv" => "video/x-matroska", ".mov" => "video/quicktime",
        ".mp3" => "audio/mpeg", ".m4a" => "audio/mp4", ".flac" => "audio/flac", ".wav" => "audio/wav", ".pdf" => "application/pdf", ".txt" => "text/plain", ".zip" => "application/zip", ".apk" => "application/vnd.android.package-archive",
        ".docx" => "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".xlsx" => "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _ => "application/octet-stream",
    };

    public void Dispose() { _http.Dispose(); _udp?.Dispose(); _client.Dispose(); }
}
