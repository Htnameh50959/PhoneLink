using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace PhoneLink.Core;

public sealed class Request
{
    public required string Method, Path;
    public required Dictionary<string, string> Query, Headers;
    public required Stream Body;           // reads end where the request ends
    public required NetworkStream Socket;
    public required string Ip;
    public long Length;                    // -1: until the phone hangs up
    public bool Close;
    public string Q(string k) => Query.GetValueOrDefault(k, "");
    public int QInt(string k, int or) => int.TryParse(Q(k), NumberStyles.Integer, CultureInfo.InvariantCulture, out int v) ? v : or;

    public JsonObject Json()
    {
        if (Length is < 0 or > 8_000_000) throw new FormatException("Bad request");
        using var m = new MemoryStream(); Body.CopyTo(m);
        return m.Length == 0 ? [] : JsonNode.Parse(m.ToArray()) as JsonObject ?? [];
    }
    public void Reply(int code, JsonNode? body = null)
    {
        var data = body == null ? [] : Encoding.UTF8.GetBytes(body.ToJsonString());
        // Whatever wasn't read would be taken for the next request.
        if (Length < 0) Close = true;
        else { var skip = new byte[65536]; long max = 64 << 20; int n; while (max > 0 && (n = Body.Read(skip)) > 0) max -= n; if (max <= 0) Close = true; }
        Head(code, body == null ? null : "application/json", $"Content-Length: {data.Length}\r\n{(Close ? "Connection: close\r\n" : "")}");
        Socket.Write(data);
    }
    public void Refuse(int code, string why) => Reply(code, new JsonObject { ["message"] = why });
    public void Head(int code, string? type, string more) =>
        Socket.Write(Encoding.ASCII.GetBytes($"HTTP/1.1 {code} {(HttpStatusCode)code}\r\n{(type == null ? "" : $"Content-Type: {type}\r\n")}{more}\r\n"));
}

/// <summary>The small web server the phone sends files to and watches the screen from.</summary>
public sealed class MiniHttp : IDisposable
{
    readonly TcpListener _l;
    readonly Action<Request> _handle;
    readonly Action<string> _log;
    public int Port { get; }

    public MiniHttp(int[] ports, Action<Request> handle, Action<string> log)
    {
        _handle = handle; _log = log;
        foreach (var p in ports)
            try { _l = new TcpListener(IPAddress.Any, p); _l.Start(64); Port = ((IPEndPoint)_l.LocalEndpoint).Port; break; } catch (SocketException) { _l = null!; }
        if (_l == null) throw new InvalidOperationException($"Ports {string.Join(", ", ports)} are in use by another program");
        new Thread(() =>
        {
            while (true)
                try { var c = _l.AcceptTcpClient(); new Thread(() => Serve(c)) { IsBackground = true, Name = "phone request" }.Start(); }
                catch (Exception e) when (e is SocketException or ObjectDisposedException or InvalidOperationException) { return; }
        }) { IsBackground = true, Name = "phone server" }.Start();
    }

    void Serve(TcpClient c)
    {
        using (c)
            try
            {
                c.NoDelay = true; c.ReceiveTimeout = 60000; c.SendTimeout = 30000;
                var net = c.GetStream(); var input = new BufferedStream(net, 65536);
                var ip = ((IPEndPoint)c.Client.RemoteEndPoint!).Address.ToString();
                while (true)
                {
                    var first = Line(input); if (first == null) return;
                    var parts = first.Split(' '); if (parts.Length < 2) return;
                    var h = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    while (Line(input) is { Length: > 0 } l) { int i = l.IndexOf(':'); if (i > 0 && h.Count < 100) h[l[..i].Trim()] = l[(i + 1)..].Trim(); }
                    int q = parts[1].IndexOf('?');
                    bool chunked = h.GetValueOrDefault("Transfer-Encoding", "").Contains("chunked", StringComparison.OrdinalIgnoreCase);
                    long length = h.TryGetValue("Content-Length", out var cl) && long.TryParse(cl, out var n) && n >= 0 ? n : parts[0] == "POST" ? -1 : 0;
                    if (h.GetValueOrDefault("Expect", "").StartsWith("100")) net.Write("HTTP/1.1 100 Continue\r\n\r\n"u8);
                    var r = new Request
                    {
                        Method = parts[0], Path = q < 0 ? parts[1] : parts[1][..q], Query = Parse(q < 0 ? "" : parts[1][(q + 1)..]), Headers = h, Socket = net, Ip = ip,
                        Length = chunked ? 0 : length, Close = h.GetValueOrDefault("Connection", "").Equals("close", StringComparison.OrdinalIgnoreCase),
                        Body = chunked ? new Chunked(input) : length < 0 ? input : new Limited(input, length),
                    };
                    try { _handle(r); }
                    catch (Exception e) when (e is FormatException or JsonException or InvalidOperationException or KeyNotFoundException or ArgumentException) { r.Refuse(400, e.Message); }
                    if (r.Close || r.Length < 0) return;
                }
            }
            catch (Exception e) when (e is IOException or SocketException or ObjectDisposedException) { }
            catch (Exception e) { _log($"request: {e}"); }
    }

    static Dictionary<string, string> Parse(string q)
    {
        var d = new Dictionary<string, string>();
        foreach (var p in q.Split('&', StringSplitOptions.RemoveEmptyEntries)) { int i = p.IndexOf('='); d[Un(i < 0 ? p : p[..i])] = i < 0 ? "" : Un(p[(i + 1)..]); }
        return d;
        static string Un(string s) => Uri.UnescapeDataString(s.Replace('+', ' '));
    }

    static string? Line(Stream s)
    {
        var b = new StringBuilder();
        while (true)
        {
            int c = s.ReadByte();
            if (c < 0) return b.Length == 0 ? null : b.ToString();
            if (c == '\n') return b.ToString().TrimEnd('\r');
            if (b.Length > 16384) throw new IOException("header too long");
            b.Append((char)c);
        }
    }

    public void Dispose() => _l.Stop();

    abstract class ReadOnly : Stream
    {
        public override bool CanRead => true; public override bool CanSeek => false; public override bool CanWrite => false; public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void Flush() { } public override long Seek(long o, SeekOrigin r) => throw new NotSupportedException(); public override void SetLength(long v) => throw new NotSupportedException(); public override void Write(byte[] b, int o, int c) => throw new NotSupportedException();
    }
    sealed class Limited(Stream s, long left) : ReadOnly
    {
        public override int Read(byte[] b, int o, int c) { if (left <= 0) return 0; int n = s.Read(b, o, (int)Math.Min(c, left)); left -= n; return n; }
    }
    sealed class Chunked(Stream s) : ReadOnly
    {
        long _left; bool _done, _first = true;
        public override int Read(byte[] b, int o, int c)
        {
            if (_done) return 0;
            if (_left == 0)
            {
                if (!_first) Line(s);
                _first = false;
                _left = long.TryParse((Line(s) ?? "0").Split(';')[0].Trim(), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var n) ? n : 0;
                if (_left <= 0) { _done = true; while (Line(s) is { Length: > 0 }) { } return 0; }
            }
            int r = s.Read(b, o, (int)Math.Min(c, _left)); _left -= r; if (r == 0) _done = true; return r;
        }
    }
}
