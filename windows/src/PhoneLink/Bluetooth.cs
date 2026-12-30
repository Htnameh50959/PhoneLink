using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text.RegularExpressions;
using PhoneLink.Core;
using WinCommon;
using Windows.Devices.Bluetooth;
using Windows.Devices.Bluetooth.Rfcomm;
using Windows.Devices.Radios;
using Windows.Networking.Sockets;

namespace PhoneLinkApp;

/// <summary>Waits for paired phones. They call this computer, as they do on Linux.</summary>
public sealed class Bluetooth(Trust trust, Action<PhoneConnection> opened, Action<PhoneConnection, string> closed) : IDisposable
{
    static readonly Guid Service = new("8f3d6a2e-4c1b-4b7e-9a51-2f6c0d9e7b13");
    volatile bool _stop;
    public string Problem { get; private set; } = "";
    public event Action? ProblemChanged;

    // For checking the app without a phone: PHONELINK_TEST_PORT makes it listen on this computer only,
    // with the same pairing and keys.
    public static readonly int TestPort = int.TryParse(Environment.GetEnvironmentVariable("PHONELINK_TEST_PORT"), out int p) ? p : 0;

    public static string? Address()
    {
        if (TestPort > 0) return "AA:BB:CC:DD:EE:FF";
        try { return Task.Run(async () => await BluetoothAdapter.GetDefaultAsync() is { BluetoothAddress: not 0 } a ? Format(a.BluetoothAddress) : null).Result; }
        catch (Exception e) { AppHost.Log($"Bluetooth address: {(e.InnerException ?? e).Message}"); return null; }
    }
    static string Format(ulong a) => string.Join(':', Enumerable.Range(0, 6).Select(i => ((a >> (40 - 8 * i)) & 255).ToString("X2")));

    public void Start() { if (TestPort > 0) new Thread(Test) { IsBackground = true }.Start(); else _ = Task.Run(Listen); }

    static async Task<bool> On()
    {
        if (await BluetoothAdapter.GetDefaultAsync() is not { } a) return false;
        return await a.GetRadioAsync() is not { } r || r.State == RadioState.On;
    }

    async Task Listen()
    {
        while (!_stop)
        {
            RfcommServiceProvider? service = null; StreamSocketListener? l = null;
            try
            {
                if (!await On()) throw new InvalidOperationException("Bluetooth is off, or this PC has none. Turn it on in Windows settings.");
                service = await RfcommServiceProvider.CreateAsync(RfcommServiceId.FromUuid(Service));
                l = new StreamSocketListener(); l.ConnectionReceived += (_, e) => { var t = Accept(e.Socket); };
                // Only phones paired with Windows get in, and what's said is encrypted.
                await l.BindServiceNameAsync(service.ServiceId.AsString(), SocketProtectionLevel.BluetoothEncryptionWithAuthentication);
                service.StartAdvertising(l, true);      // findable, for the first pairing
                Say(""); AppHost.Log("Bluetooth: waiting for the phone");
                while (!_stop && await On()) await Task.Delay(5000);      // turned off: start over when it's back
            }
            catch (Exception e) { if (!_stop) Say(e.Message); }
            finally { try { service?.StopAdvertising(); l?.Dispose(); } catch (Exception e) { AppHost.Log($"Bluetooth: {e.Message}"); } }
            if (!_stop) await Task.Delay(4000);
        }
    }

    async Task Accept(StreamSocket c)
    {
        try
        {
            var host = c.Information.RemoteHostName; var m = Regex.Match(host.RawName, "(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}");
            if (!m.Success) { AppHost.Log("Bluetooth: a connection without an address"); c.Dispose(); return; }
            var name = "Phone";
            try { using var d = await BluetoothDevice.FromHostNameAsync(host); if (d?.Name is { Length: > 0 } n) name = n; } catch (Exception e) { AppHost.Log($"Bluetooth name: {e.Message}"); }
            Serve(new Duplex(c.InputStream.AsStreamForRead(0), c.OutputStream.AsStreamForWrite(0), c), m.Value, name);
        }
        catch (Exception e) { AppHost.Log($"Bluetooth: {e.Message}"); c.Dispose(); }
    }

    /// <summary>Windows gives a connection as one stream for each direction.</summary>
    sealed class Duplex(Stream i, Stream o, IDisposable socket) : Stream
    {
        public override int Read(byte[] b, int at, int n) => i.Read(b, at, n);
        public override void Write(byte[] b, int at, int n) => o.Write(b, at, n);
        public override void Flush() => o.Flush();
        protected override void Dispose(bool d) { if (d) { try { i.Dispose(); } catch (Exception) { } try { o.Dispose(); } catch (Exception) { } socket.Dispose(); } base.Dispose(d); }
        public override bool CanRead => true; public override bool CanWrite => true; public override bool CanSeek => false; public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override long Seek(long a, SeekOrigin r) => throw new NotSupportedException(); public override void SetLength(long v) => throw new NotSupportedException();
    }

    void Say(string p) { if (p == Problem) return; Problem = p; if (p.Length > 0) AppHost.Log($"Bluetooth: {p}"); ProblemChanged?.Invoke(); }

    void Serve(Stream s, string addr, string name) => new Thread(() =>
    {
        var p = new PhoneConnection(s, addr, name, trust, AppHost.Log);
        AppHost.Log($"Bluetooth: {name} ({addr}) is calling"); opened(p);
        string why; try { why = p.Run(); } catch (Exception e) { why = e.Message; AppHost.Log($"phone link: {e}"); }
        p.Dispose(); closed(p, why);       // this closes the connection too, once the last message is out
    }) { IsBackground = true, Name = "phone link" }.Start();

    void Test()
    {
        var l = new TcpListener(IPAddress.Loopback, TestPort); l.Start(); AppHost.Log($"test link on port {TestPort}");
        while (!_stop) { var c = l.AcceptTcpClient(); Serve(c.GetStream(), $"11:22:33:44:55:{65 + ((IPEndPoint)c.Client.RemoteEndPoint!).Address.GetAddressBytes()[^1]}", "Test phone"); }
    }

    public bool Stopped => _stop;
    /// <summary>Brings the Bluetooth link to a phone up by asking for its services, and keeps it while wanted. True when it was reached.</summary>
    public bool Ring(string address, Func<bool> wanted)
    {
        try { return Task.Run(() => RingAsync(Convert.ToUInt64(address.Replace(":", ""), 16), wanted)).Result; }
        catch (Exception e) { AppHost.Log($"calling the phone: {(e.InnerException ?? e).Message}"); return false; }
    }
    static async Task<bool> RingAsync(ulong address, Func<bool> wanted)
    {
        if (!await On()) return false;
        using var d = await BluetoothDevice.FromBluetoothAddressAsync(address); if (d == null) return false;
        bool reached = false; long end = Environment.TickCount64 + 15_000;
        do
        {
            var r = await d.GetRfcommServicesAsync(BluetoothCacheMode.Uncached); foreach (var s in r.Services) s.Dispose();
            if (r.Error != BluetoothError.Success && d.ConnectionStatus != BluetoothConnectionStatus.Connected) return reached;
            reached = true; await Task.Delay(2000);
        } while (wanted() && Environment.TickCount64 < end);
        return true;
    }

    public void Dispose() => _stop = true;
}
