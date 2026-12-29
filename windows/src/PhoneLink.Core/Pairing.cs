using System.Collections.Concurrent;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace PhoneLink.Core;

/// <summary>A phone that proved it scanned this computer's code.</summary>
public sealed class TrustedPhone
{
    public string Address { get; set; } = "";
    public string Name { get; set; } = "";
    public string Secret { get; set; } = "";
    public string Fingerprint { get; set; } = "";
    /// <summary>For the internet link: it only ever travels over Bluetooth.</summary>
    public string InternetKey { get; set; } = "";
    public DateTime Added { get; set; }
}

/// <summary>Pairing codes and the keys of paired phones.</summary>
/// <remarks>The code holds the computer's address and a new 256-bit key. The phone signs with that key
/// and the computer's address, so a waiting code is tried for any phone that isn't known yet, and the
/// key is then kept under that phone's own address.</remarks>
public sealed class Trust(string file, Func<string?> computerAddress)
{
    readonly Lock _gate = new();
    List<TrustedPhone>? _phones;
    (string Secret, long Ends)? _waiting;        // by the time since Windows started: a clock that gets corrected doesn't matter

    List<TrustedPhone> Load()
    {
        if (_phones != null) return _phones;
        try { _phones = JsonSerializer.Deserialize<List<TrustedPhone>>(File.ReadAllText(file)) ?? []; }
        catch (Exception e) when (e is IOException or JsonException) { _phones = []; }
        return _phones;
    }
    void Save() { var tmp = file + ".tmp"; File.WriteAllText(tmp, JsonSerializer.Serialize(Load())); File.Move(tmp, file, true); }

    public IReadOnlyList<TrustedPhone> Phones { get { lock (_gate) return [.. Load()]; } }
    public bool IsPartner(string? fingerprint) { lock (_gate) return !string.IsNullOrEmpty(fingerprint) && Load().Any(p => p.Fingerprint == fingerprint); }

    /// <summary>What the QR code says: BTPAIR2|address|name|key.</summary>
    /// <remarks>No expiry in it: the phone would compare that with its own clock and refuse a new code when the
    /// two clocks differ. This computer stops accepting the key by itself.</remarks>
    public string NewCode(string computerName, TimeSpan valid)
    {
        var address = computerAddress() ?? throw new InvalidOperationException("Turn Bluetooth on first.");
        lock (_gate)
        {
            _waiting = (Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)), Environment.TickCount64 + (long)valid.TotalMilliseconds); CodeUsedBy = null;
            var name = string.Join(' ', computerName.Replace('|', ' ').Split(' ', StringSplitOptions.RemoveEmptyEntries));
            return $"BTPAIR2|{address}|{name}|{_waiting.Value.Secret}";
        }
    }
    /// <summary>How long the newest code still works; zero when it was used or ran out.</summary>
    public TimeSpan CodeLeft { get { lock (_gate) return _waiting is { } w ? TimeSpan.FromMilliseconds(Math.Max(0, w.Ends - Environment.TickCount64)) : TimeSpan.Zero; } }
    /// <summary>The address of the phone that used the newest code, also when it was paired before.</summary>
    public string? CodeUsedBy { get; private set; }

    /// <summary>Keys that a phone at this address may prove: its own, and the code on screen.</summary>
    internal List<string> KeysFor(string address)
    {
        lock (_gate)
        {
            var keys = new List<string>();
            if (_waiting is { } w && w.Ends > Environment.TickCount64) keys.Add(w.Secret);
            if (Load().Find(p => p.Address == address) is { } known) keys.Add(known.Secret);
            return keys;
        }
    }

    internal void Proved(string address, string name, string secret)
    {
        lock (_gate)
        {
            if (_waiting?.Secret == secret) { _waiting = null; CodeUsedBy = address; }       // one code, one phone
            var p = Load().Find(x => x.Address == address);
            if (p == null) Load().Add(p = new TrustedPhone { Address = address, Added = DateTime.Now });
            bool changed = p.Secret != secret || p.Name != name;
            (p.Secret, p.Name) = (secret, name);
            if (changed || p.Fingerprint.Length == 0) Save();
        }
    }
    public void Learn(string address, string name, string fingerprint)
    {
        lock (_gate)
        {
            if (Load().Find(x => x.Address == address) is not { } p || p.Fingerprint == fingerprint && p.Name == name) return;
            (p.Fingerprint, p.Name) = (fingerprint, name); Save();
        }
    }
    public string InternetKeyFor(string address)
    {
        lock (_gate)
        {
            if (Load().Find(x => x.Address == address) is not { Fingerprint.Length: > 0 } p) return "";
            if (p.InternetKey.Length != 64) { p.InternetKey = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)); Save(); }
            return p.InternetKey;
        }
    }
    public IReadOnlyList<RelayKey> InternetKeys { get { lock (_gate) return [.. Load().Where(p => p.InternetKey.Length == 64 && p.Fingerprint.Length > 0).DistinctBy(p => p.Fingerprint).Select(p => new RelayKey(p.Fingerprint, p.Address, p.Name, Convert.FromHexString(p.InternetKey)))]; } }
    public void Forget(string address) { lock (_gate) { Load().RemoveAll(p => p.Address == address); Save(); } }

    public static string PhoneMac(string secret, string nonce, string computer) => Mac(secret, $"phonelink-auth-v1|{nonce}|{computer.ToUpperInvariant()}");
    public static string ComputerMac(string secret, string nonce) => Mac(secret, $"phonelink-auth-v1-pc|{nonce}");
    static string Mac(string secret, string text) => Convert.ToHexStringLower(HMACSHA256.HashData(Convert.FromHexString(secret), Encoding.UTF8.GetBytes(text)));
    internal string? ComputerAddress => computerAddress();
}

/// <summary>One phone's connection: a line of JSON per message, nothing but its introduction until it has proved its key.</summary>
public sealed class PhoneConnection : IDisposable
{
    const int MaxLine = 4_000_000;
    readonly Stream _s;
    readonly Trust _trust;
    readonly Action<string> _log;
    readonly BlockingCollection<byte[]> _out = new(4000);
    readonly Thread _writer;
    readonly CancellationTokenSource _stop = new();
    string _nonce = "";
    readonly List<JsonObject> _early = []; int _earlySize;      // sent before the key was proved: acted on only once it is

    public string Address { get; }
    /// <summary>What the phone calls itself.</summary>
    public string OwnName { get; private set; }
    /// <summary>Its make and model, which stay when the phone is renamed.</summary>
    public string Model { get => field.Length > 0 ? field : OwnName; private set; } = "";
    /// <summary>The name given to it on this computer, if any.</summary>
    public string Nick { get; set; } = "";
    public string Name => Nick.Length > 0 ? Nick : OwnName;
    public DateTime Since { get; } = DateTime.Now;
    public string Fingerprint { get; private set; } = "";
    public int Port { get; private set; } = 53318;
    public List<string> Ips { get; private set; } = [];
    public HashSet<string> Can { get; private set; } = [];
    public bool Verified { get; private set; }
    /// <summary>Through the relay or the same Wi-Fi instead of over Bluetooth. Its key was proved before the first message.</summary>
    public bool Internet { get; }
    /// <summary>On the same Wi-Fi: only messages take this link, files and pictures go directly.</summary>
    public bool Lan { get; }
    /// <summary>Everything has to go through the relay.</summary>
    public bool Far => Internet && !Lan;
    JsonObject? _hello;

    /// <summary>The phone proved its key and said who it is.</summary>
    public event Action<PhoneConnection>? Ready;
    public event Action<PhoneConnection, JsonObject>? Message;

    public PhoneConnection(Stream stream, string address, string name, Trust trust, Action<string> log, bool internet = false, bool lan = false)
    {
        Lan = lan; Internet = Verified = internet; _s = stream; _trust = trust; _log = log;
        Address = address.ToUpperInvariant(); OwnName = name;
        _writer = new Thread(Write) { IsBackground = true, Name = "to phone" }; _writer.Start();
    }

    /// <summary>Sending waits for the radio, so it has a thread of its own.</summary>
    void Write()
    {
        try { foreach (var d in _out.GetConsumingEnumerable()) { _s.Write(d); _s.Flush(); } }
        catch (Exception e) { if (!_stop.IsCancellationRequested) _log($"{Name}: sending: {e.Message}"); Dispose(); }
    }

    /// <summary>Reads until the phone leaves. Returns why it ended.</summary>
    public string Run()
    {
        if (!Internet && _trust.KeysFor(Address).Count == 0)
        {
            Send(new() { ["type"] = "auth_failed", ["reason"] = "This computer doesn't know the phone: scan the QR code in PhoneLink on the computer" });
            return "not paired";
        }
        _nonce = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        if (!Internet) Send(new() { ["type"] = "auth_challenge", ["v"] = 1, ["nonce"] = _nonce });
        // Someone who connects and says nothing doesn't get to hold the line.
        using var late = new Timer(_ => { if (!Verified) { _log($"{Name}: no key in time"); Dispose(); } }, null, 20000, Timeout.Infinite);
        try
        {
            foreach (var line in Lines())
            {
                JsonObject? m;
                try { m = JsonNode.Parse(line) as JsonObject; } catch (JsonException) { continue; }
                if (m == null) continue;
                try { if (!Handle(m)) return "wrong key"; }
                catch (Exception e) when (e is InvalidOperationException or FormatException or ArgumentException or KeyNotFoundException) { _log($"{Name}: {m.Str("type")}: {e.Message}"); }
            }
            return "";
        }
        catch (Exception e) when (e is IOException or ObjectDisposedException or OperationCanceledException) { return _stop.IsCancellationRequested ? "" : e.Message; }
    }

    IEnumerable<string> Lines()
    {
        var line = new MemoryStream(); var buf = new byte[32768];
        while (true)
        {
            int n = _s.Read(buf, 0, buf.Length);
            if (n <= 0) yield break;
            int from = 0;
            for (int i = 0; i < n; i++)
                if (buf[i] == '\n')
                {
                    line.Write(buf, from, i - from); from = i + 1;
                    if (line.Length > 1) yield return Encoding.UTF8.GetString(line.GetBuffer(), 0, (int)line.Length);
                    line.SetLength(0);
                }
            line.Write(buf, from, n - from);
            if (line.Length > (Verified ? MaxLine : 65536)) throw new IOException("message too long");
        }
    }

    bool Handle(JsonObject m)
    {
        var type = m.Str("type");
        if (type == "hello") { _hello = m; if (Verified) Introduce(); return true; }
        if (type == "auth_response" && !Verified)
        {
            var mac = m.Str("mac").ToLowerInvariant(); var pc = _trust.ComputerAddress ?? "";
            // Left over from a connection that dropped: the reply to this one's question is still to come.
            if (m.Str("nonce") != _nonce) { _log($"{Name}: a reply to an earlier connection"); return true; }
            foreach (var key in _trust.KeysFor(Address))
                if (CryptographicOperations.FixedTimeEquals(Encoding.ASCII.GetBytes(Trust.PhoneMac(key, _nonce, pc)), Encoding.ASCII.GetBytes(mac)))
                {
                    Verified = true;
                    Send(new() { ["type"] = "auth_ok", ["v"] = 1, ["mac"] = Trust.ComputerMac(key, _nonce) });
                    _nonce = "";
                    _trust.Proved(Address, OwnName, key);
                    if (_hello != null) Introduce();
                    foreach (var e in _early) Message?.Invoke(this, e); _early.Clear();
                    return true;
                }
            _log($"{Name} ({Address}): wrong pairing key");
            // The phone answers once, so tell it now: it then says why instead of looking connected.
            Send(new() { ["type"] = "auth_failed", ["reason"] = "wrong session key: scan the computer's QR code again" });
            return false;
        }
        if (Verified) Message?.Invoke(this, m); else if (_early.Count < 200 && (_earlySize += m.ToJsonString().Length) < 1_000_000) _early.Add(m);
        return true;
    }

    void Introduce()
    {
        if (_hello == null) return;
        OwnName = Arrival.Name(_hello.Str("phone"), OwnName); Model = Arrival.Name(_hello.Str("model"), OwnName);
        Fingerprint = _hello.Str("fingerprint"); Port = _hello.Int("port", 53318);
        Ips = [.. _hello.Strings("ips")]; Can = [.. _hello.Strings("capabilities")];
        if (Fingerprint.Length > 0 && !Internet) _trust.Learn(Address, OwnName, Fingerprint);
        Ready?.Invoke(this);
    }

    public bool Send(JsonObject m)
    {
        if (Internet && Relay.BluetoothOnly.Contains(m.Str("type"))) return false;
        var data = Encoding.UTF8.GetBytes(m.ToJsonString() + "\n");
        try { return _out.TryAdd(data); } catch (InvalidOperationException) { return false; }        // hung up
    }

    public void Dispose() { if (_stop.IsCancellationRequested) return; _stop.Cancel(); _out.CompleteAdding();
        if (Thread.CurrentThread == _writer) Hang(); else Task.Run(() => { _writer.Join(1500); Hang(); });      // lets the last words out
    }
    void Hang() { try { _s.Dispose(); } catch (Exception e) when (e is IOException or ObjectDisposedException) { } }
}

public static class Json
{
    public static string Str(this JsonObject o, string k) => o.TryGetPropertyValue(k, out var v) && v is JsonValue x ? x.TryGetValue(out string? s) ? s ?? "" : x.ToString() : "";
    public static double Num(this JsonObject o, string k, double or = 0) => o.TryGetPropertyValue(k, out var v) && v is JsonValue x && x.GetValueKind() == JsonValueKind.Number && double.TryParse(x.ToJsonString(), System.Globalization.CultureInfo.InvariantCulture, out var d) && double.IsFinite(d) ? d : or;
    public static int Int(this JsonObject o, string k, int or = 0) => (int)Math.Clamp(o.Num(k, or), int.MinValue, int.MaxValue);
    public static bool Bool(this JsonObject o, string k, bool or = false) => o.TryGetPropertyValue(k, out var v) && v is JsonValue x && x.TryGetValue(out bool b) ? b : or;
    public static IEnumerable<string> Strings(this JsonObject o, string k) => o.TryGetPropertyValue(k, out var v) && v is JsonArray a ? a.OfType<JsonValue>().Select(x => x.TryGetValue(out string? s) ? s ?? "" : "").Where(s => s.Length > 0) : [];
}
