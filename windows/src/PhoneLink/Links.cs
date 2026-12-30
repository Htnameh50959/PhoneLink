using System.Text.Json.Nodes;
using System.Windows;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

// The parts of the hub that open a link of their own to the phone: its screen, its camera, Wi-Fi Direct and its hotspot.
public sealed partial class Hub
{
    /// <summary>The phone with this address, by its best link.</summary>
    public PhoneConnection? LinkTo(string address) => _links.Where(l => l.Address == address).OrderBy(l => l.Internet).FirstOrDefault();

    // ------------------------------------------------------------ screen and camera --
    readonly Dictionary<string, MirrorWindow> _mirrors = []; readonly Dictionary<string, CameraWindow> _cameras = [];
    public MirrorWindow? MirrorOf(PhoneConnection? p) => p == null ? null : _mirrors.GetValueOrDefault(p.Address);
    /// <summary>The camera window that is open, of the selected phone if it has one.</summary>
    public (string Name, CameraWindow Window)? Camera { get { var k = Phone is { } p && _cameras.ContainsKey(p.Address) ? p.Address : _cameras.Keys.FirstOrDefault(); return k == null ? null : (LinkTo(k)?.Name ?? "Phone", _cameras[k]); } }
    public void StartCamera() { var m = CameraWindow.Config(Settings.Camera); m["type"] = "camera_start"; Tell(m, $"Confirm on the phone to start its {(Settings.Camera.Mode == "mic" ? "microphone" : "camera")}"); }
    public void StopCamera() { foreach (var (a, w) in _cameras.ToList()) { LinkTo(a)?.Send(new() { ["type"] = "camera_stop" }); w.Close(); } if (_cameras.Count == 0) Send(new() { ["type"] = "camera_stop" }); }

    void ServeVideo(Request r, bool camera)
    {
        if (!Remote.TokenOk(r.Q("token"))) { r.Refuse(403, "Not allowed"); return; }
        var from = Remote.PhoneOf(r.Q("token")); r.Close = true; r.Head(200, "text/plain", "Connection: close\r\n"); r.Socket.Socket.NoDelay = true;
        void HangUp() { try { r.Socket.Socket.Shutdown(System.Net.Sockets.SocketShutdown.Both); } catch (Exception e) when (e is System.Net.Sockets.SocketException or ObjectDisposedException) { } }
        bool Say(JsonObject m) => LinkTo(from)?.Send(m) == true;
        var w = _ui.Invoke(() =>
        {
            var name = LinkTo(from)?.Name ?? "Phone"; VideoWindow x;
            if (camera) { _cameras.GetValueOrDefault(from)?.Close(); x = _cameras[from] = new CameraWindow(name, Settings, Say, HangUp); } else { _mirrors.GetValueOrDefault(from)?.Close(); x = _mirrors[from] = new MirrorWindow(name, Settings, Say, f => SendFiles(f, from), HangUp); }       // a new stream from the same phone replaces its old window
            x.Closed += (_, _) => { if (_mirrors.GetValueOrDefault(from) == x) _mirrors.Remove(from); if (_cameras.GetValueOrDefault(from) == x) _cameras.Remove(from); Changed?.Invoke(); }; AppHost.Log($"{(camera ? "phone camera" : "phone screen")}: {name} ({r.Ip}) is streaming"); x.Show(); Changed?.Invoke(); return x;
        });
        r.Socket.ReadTimeout = 30000; w.Feed(r.Body);
    }

    // ------------------------------------------------------------ Wi-Fi Direct --
    // With no network between the two, the phone opens a private one and this computer joins it, then goes back to its own.
    (string Phone, string? Back)? _group; Task<Peer?>? _joining; TaskCompletionSource<JsonObject>? _hosted; DateTime _directFailed, _directUsed;
    void GoDirect(PhoneConnection p, bool force) => On(async () => { try { await Direct(p, force); } catch (Exception e) { AppHost.Log($"Wi-Fi Direct: {e}"); } });
    /// <summary>Gets onto the phone's own network. Null when that can't be done; the phone is told then.</summary>
    Task<Peer?> Direct(PhoneConnection p, bool force)
    {
        if (_joining is { IsCompleted: false }) return _joining; const string Instead = "Connect the phone and the computer to the same Wi-Fi (the phone's hotspot works too)";
        if (!p.Can.Contains("p2p_host") || !force && DateTime.UtcNow - _directFailed < TimeSpan.FromMinutes(5)) { p.Send(new() { ["type"] = "p2p_unavailable", ["reason"] = Instead }); return Task.FromResult<Peer?>(null); }
        return _joining = Go();

        async Task<Peer?> Go()
        {
            _directUsed = DateTime.UtcNow; if (_group?.Phone == p.Address && await Files.Find(p.Fingerprint, p.Name, p.Ips, p.Port) is { } there) return there;
            string error = ""; var began = DateTime.UtcNow; string? back = _group?.Back ?? await Task.Run(Wifi.Profile); bool left = false;
            foreach (var band in await Task.Run(Wifi.Has5Ghz) ? new[] { "auto", "2g" } : ["2g"])        // 5 GHz where both can, else 2.4, which every card can join
            {
                if (band != "auto" && DateTime.UtcNow - began > TimeSpan.FromSeconds(50)) break;
                try
                {
                    _hosted = new(TaskCreationOptions.RunContinuationsAsynchronously); p.Send(new() { ["type"] = "p2p_host_request", ["band"] = band });
                    if (await Task.WhenAny(_hosted.Task, Task.Delay(25000)) != _hosted.Task) { error = "The phone didn't start Wi-Fi Direct"; break; }
                    var h = _hosted.Task.Result; if (h.Str("type") == "p2p_host_failed" || h.Str("ssid").Length == 0) { error = h.Str("error") is { Length: > 0 } e ? e : "The phone couldn't start Wi-Fi Direct"; break; }
                    AppHost.Log($"the phone started Wi-Fi Direct ({h.Int("freq")} MHz)"); left = true; var ip = await Task.Run(() => Wifi.JoinGroup(h.Str("ssid"), h.Str("passphrase"))); _group = (p.Address, back); AppHost.Log($"joined the phone's Wi-Fi Direct as {ip}"); Files.JoinAll();
                    Peer? to = null; for (int i = 0; i < 6 && to == null; i++) { to = await Files.Find(p.Fingerprint, p.Name, [h.Str("ip") is { Length: > 0 } a ? a : "192.168.49.1"], h.Int("port") is > 0 and var port ? port : p.Port); if (to == null) await Task.Delay(500); }
                    p.Send(new() { ["type"] = "p2p_joined", ["ip"] = ip, ["port"] = Files.Port, ["fingerprint"] = Settings.Fingerprint }); _directUsed = DateTime.UtcNow; if (to != null) return to; error = "Joined the phone's Wi-Fi Direct but couldn't reach PhoneLink on it"; break;
                }
                catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception) { error = e.Message; AppHost.Log($"Wi-Fi Direct ({band}): {error}"); p.Send(new() { ["type"] = "p2p_close", ["reason"] = "retry" }); }
                finally { _hosted = null; }
            }
            _directFailed = DateTime.UtcNow; p.Send(new() { ["type"] = "p2p_close", ["reason"] = "done" }); _group = null; if (left) await Task.Run(() => Wifi.LeaveGroup(back)); p.Send(new() { ["type"] = "p2p_unavailable", ["reason"] = $"{error}. {Instead}" }); AppHost.Log($"Wi-Fi Direct: {error}"); return null;
        }
    }
    /// <summary>Back to the usual Wi-Fi once nothing moves any more.</summary>
    void DirectIdle()
    {
        if (_group is not { } g || _joining is { IsCompleted: false }) return; if (Jobs.Any(j => !j.Finished) || Remote.Watching > 0 || _mirrors.Count + _cameras.Count > 0) { _directUsed = DateTime.UtcNow; return; }
        if (DateTime.UtcNow - _directUsed < TimeSpan.FromSeconds(120)) return; AppHost.Log("Wi-Fi Direct idle: closing it"); _group = null; _where = null; LinkTo(g.Phone)?.Send(new() { ["type"] = "p2p_close", ["reason"] = "idle" }); Task.Run(() => Wifi.LeaveGroup(g.Back));
    }

    // ------------------------------------------------------------ the phone's hotspot --
    volatile string _hotspotOn = ""; int _hotspotTry; string _looked = "";
    /// <summary>Joins the hotspot that was just asked for. Windows does that by itself only when it is on no other network.</summary>
    async void JoinHotspot(PhoneConnection p)
    {
        int me = ++_hotspotTry; _hotspotOn = ""; var until = DateTime.UtcNow.AddSeconds(120); while (DateTime.UtcNow < until && _hotspotOn != p.Address) { await Task.Delay(1000); if (me != _hotspotTry) return; }        // the phone may first ask its owner to press the switch
        if (_hotspotOn != p.Address) return; var saved = await Task.Run(Wifi.Saved); var name = Settings.Hotspots.GetValueOrDefault(p.Address) is { } known && saved.Contains(known) ? known : saved.Find(s => s == p.OwnName || s == p.Model);
        if (name == null) { Cards.Tell("Phone hotspot is on", "Connect this computer to it once from Windows' Wi-Fi menu. After that PhoneLink does it for you."); return; }
        if (await Task.Run(Wifi.Profile) == name) return; bool ok = await Task.Run(() => Wifi.Join(name)); AppHost.Log(ok ? "joined the phone's hotspot" : "couldn't join the phone's hotspot"); if (!ok && me == _hotspotTry) Cards.Tell("Couldn't join the phone's hotspot", $"“{name}” isn't in range of this computer");
    }
    /// <summary>Remembers the Wi-Fi in use if its router is a phone.</summary>
    async void LearnHotspot()
    {
        if (_ips == _looked || _group != null || _joining is { IsCompleted: false } || Phone is not { Far: false, Fingerprint.Length: > 0 } p) return; _looked = _ips;
        try { var (name, router) = await Task.Run(() => (Wifi.Profile(), Wifi.Gateway())); if (name == null || router == null || Settings.Hotspots.GetValueOrDefault(p.Address) == name) return; if (await Files.Find(p.Fingerprint, p.Name, [router], p.Port) is { } at && at.Ip == router) { Settings.Hotspots[p.Address] = name; Settings.Save(); AppHost.Log("this Wi-Fi is the phone's hotspot: remembered"); } }
        catch (Exception e) when (e is System.Net.NetworkInformation.NetworkInformationException or System.IO.IOException) { AppHost.Log($"hotspot: {e.Message}"); }
    }
}
