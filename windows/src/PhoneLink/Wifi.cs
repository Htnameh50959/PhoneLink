using System.ComponentModel;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security;
using System.Text;

namespace PhoneLinkApp;

/// <summary>This computer's Wi-Fi: joins the phone's own network, for a while or because it was asked for. Everything here may block.</summary>
public static class Wifi
{
    const string Direct = "PhoneLink Direct";
    /// <summary>Whether this computer's Wi-Fi can use 5 GHz, which is several times faster.</summary>
    public static bool Has5Ghz()
    {
        try
        {
            using var p = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("netsh", "wlan show drivers") { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true })!;
            var said = p.StandardOutput.ReadToEndAsync(); if (!said.Wait(4000)) { p.Kill(); return true; } return PhoneLink.Core.WifiBands.Has5Ghz(said.Result);
        }
        catch (Exception) { return true; }
    }
    /// <summary>The Wi-Fi in use, or null: none, no Wi-Fi card, or Windows doesn't tell (it wants location access for that).</summary>
    public static string? Profile() => Use((h, card) => WlanQueryInterface(h, ref card, 7, 0, out _, out nint p, 0) == 0 ? Freed(p, () => Marshal.PtrToStringUni(p + 8)) : null);
    public static List<string> Saved() => Use((h, card) =>
    {
        var all = new List<string>(); if (WlanGetProfileList(h, ref card, 0, out nint p) != 0) return all; return Freed(p, () => { for (int i = 0; i < Marshal.ReadInt32(p); i++) all.Add(Marshal.PtrToStringUni(p + 8 + i * 516)!); return all; });      // name[256] and a number
    }) ?? [];

    static string Xml(string ssid, string pass)
    {
        string S(string x) => SecurityElement.Escape(x); return $"""
            <?xml version="1.0"?><WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1"><name>{Direct}</name><SSIDConfig><SSID><hex>{Convert.ToHexString(Encoding.UTF8.GetBytes(ssid))}</hex><name>{S(ssid)}</name></SSID></SSIDConfig><connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption><sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>{S(pass)}</keyMaterial></sharedKey></security></MSM></WLANProfile>
            """;
    }
    /// <summary>Joins the phone's Wi-Fi Direct group and gives this computer's address on it.</summary>
    public static string JoinGroup(string ssid, string pass)
    {
        if (ssid.Length == 0 || pass.Length < 8) throw new InvalidOperationException("The phone sent an incomplete Wi-Fi Direct invitation");
        Use<object>((h, card) => { WlanDeleteProfile(h, ref card, Direct, 0); Check(WlanSetProfile(h, ref card, 2, Xml(ssid, pass), null, true, 0, out _)); return null; }, true);       // 2: this user's, no administrator needed
        return Connect(Direct, ip => ip.StartsWith("192.168.49.")) ?? throw new InvalidOperationException("Couldn't join the phone's Wi-Fi Direct");
    }
    /// <summary>Joins a network that Windows knows already.</summary>
    public static bool Join(string profile) => Connect(profile, _ => true) != null;
    static string? Connect(string profile, Func<string, bool> right)
    {
        for (int go = 0; go < 3; go++)
        {
            Use<object>((h, card) => { WlanScan(h, ref card, 0, 0, 0); return null; }, true); Thread.Sleep(go == 0 ? 2500 : 4000);         // it may have come up only now
            var c = new CONNECT { Mode = 0, Profile = profile, Bss = 1 }; if (Use((h, card) => (object)(WlanConnect(h, ref card, ref c, 0) == 0), true) is not true) continue;
            for (int i = 0; i < 24; i++) { Thread.Sleep(500); if (Connected() && Address() is { } ip && right(ip) && Profile() is var at && (at == null || at == profile)) return ip; }
        }
        return null;
    }
    /// <summary>Leaves the phone's group for the network from before. Without a name Windows goes back to one it knows by itself.</summary>
    public static void LeaveGroup(string? back) => Use<object>((h, card) => { WlanDeleteProfile(h, ref card, Direct, 0); WlanDisconnect(h, ref card, 0); if (back is { Length: > 0 } && back != Direct) { var c = new CONNECT { Mode = 0, Profile = back, Bss = 1 }; WlanConnect(h, ref card, ref c, 0); } return null; });

    static IEnumerable<NetworkInterface> Cards => NetworkInterface.GetAllNetworkInterfaces().Where(n => n.NetworkInterfaceType == NetworkInterfaceType.Wireless80211 && n.OperationalStatus == OperationalStatus.Up);
    static bool Connected() => Use((h, card) => WlanQueryInterface(h, ref card, 6, 0, out _, out nint p, 0) == 0 ? (object)Freed(p, () => Marshal.ReadInt32(p) == 1) : Cards.Any()) is true;
    static string? Address() => Cards.SelectMany(n => n.GetIPProperties().UnicastAddresses).Select(a => a.Address).FirstOrDefault(a => a.AddressFamily == AddressFamily.InterNetwork && !a.ToString().StartsWith("169.254."))?.ToString();
    /// <summary>The router of the Wi-Fi in use: on a phone's hotspot that is the phone.</summary>
    public static string? Gateway() => Cards.SelectMany(n => n.GetIPProperties().GatewayAddresses).Select(g => g.Address).FirstOrDefault(a => a.AddressFamily == AddressFamily.InterNetwork && !a.Equals(IPAddress.Any))?.ToString();

    static T Freed<T>(nint p, Func<T> read) { try { return read(); } finally { WlanFreeMemory(p); } }
    static void Check(uint r) { if (r != 0) throw new Win32Exception((int)r); }
    static T? Use<T>(Func<nint, Guid, T?> work, bool must = false) where T : class
    {
        nint h = 0, list = 0;
        try
        {
            uint r = WlanOpenHandle(2, 0, out _, out h); if (r == 0) r = WlanEnumInterfaces(h, 0, out list);
            if (r != 0 || Marshal.ReadInt32(list) == 0) return must ? throw new InvalidOperationException("This computer's Wi-Fi is off or it has none") : null; return work(h, Marshal.PtrToStructure<Guid>(list + 8));
        }
        catch (Exception e) when (e is DllNotFoundException or EntryPointNotFoundException) { return must ? throw new InvalidOperationException("This computer has no Wi-Fi") : null; }
        finally { if (list != 0) WlanFreeMemory(list); if (h != 0) WlanCloseHandle(h, 0); }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct CONNECT { public int Mode; [MarshalAs(UnmanagedType.LPWStr)] public string Profile; public nint Ssid, Bssids; public int Bss; public uint Flags; }
    [DllImport("wlanapi")] static extern uint WlanOpenHandle(uint version, nint r, out uint got, out nint h);
    [DllImport("wlanapi")] static extern uint WlanCloseHandle(nint h, nint r);
    [DllImport("wlanapi")] static extern uint WlanEnumInterfaces(nint h, nint r, out nint list);
    [DllImport("wlanapi")] static extern uint WlanQueryInterface(nint h, ref Guid card, int what, nint r, out int size, out nint data, nint type);
    [DllImport("wlanapi")] static extern uint WlanGetProfileList(nint h, ref Guid card, nint r, out nint list);
    [DllImport("wlanapi", CharSet = CharSet.Unicode)] static extern uint WlanSetProfile(nint h, ref Guid card, uint flags, string xml, string? sec, bool over, nint r, out uint why);
    [DllImport("wlanapi", CharSet = CharSet.Unicode)] static extern uint WlanDeleteProfile(nint h, ref Guid card, string name, nint r);
    [DllImport("wlanapi", CharSet = CharSet.Unicode)] static extern uint WlanConnect(nint h, ref Guid card, ref CONNECT c, nint r);
    [DllImport("wlanapi")] static extern uint WlanDisconnect(nint h, ref Guid card, nint r);
    [DllImport("wlanapi")] static extern uint WlanScan(nint h, ref Guid card, nint ssid, nint ie, nint r);
    [DllImport("wlanapi")] static extern void WlanFreeMemory(nint p);
}
