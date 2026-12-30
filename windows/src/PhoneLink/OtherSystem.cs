using System.Diagnostics;
using System.IO;
using System.Management;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Security;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>Restarts this computer in its Linux. The firmware's list may only be changed by an administrator, so setting it up asks Windows' question
/// once and leaves two scheduled tasks. Each runs nothing but Windows' own bcdedit with fixed words: "Linux, the next time only", or not.</summary>
public static class OtherSystem
{
    const string Folder = "PhoneLink", Set = "Start Linux next time", Cancel = "Start Windows as usual";
    static string Bcdedit => Path.Combine(Environment.SystemDirectory, "bcdedit.exe");

    static dynamic Service() { dynamic s = Activator.CreateInstance(Type.GetTypeFromProgID("Schedule.Service", true)!)!; s.Connect(); return s; }
    static dynamic? Task(string name) { try { return Service().GetFolder("\\" + Folder).GetTask(name); } catch (Exception e) when (e is COMException or IOException or UnauthorizedAccessException) { return null; } }
    static string? _name; static bool _looked;
    /// <summary>The other system's name, once it's set up.</summary>
    public static string? Name { get { if (!_looked) { _looked = true; _name = null; if (Task(Set) is { } t) _name = (string)t.Definition.RegistrationInfo.Source is { Length: > 0 } n ? n : "Linux"; } return _name; } }

    /// <summary>Starts this program once more as administrator. Null when that worked, else what went wrong.</summary>
    public static string? Switch(bool on)
    {
        try
        {
            using var p = Process.Start(new ProcessStartInfo(Environment.ProcessPath!, on ? "--switch on" : "--switch off") { UseShellExecute = true, Verb = "runas" })!;
            if (!p.WaitForExit(60000)) return "Windows didn't finish in time"; _looked = false;
            return p.ExitCode switch { 0 => null, 3 => "No Linux was found in this computer's start list (it needs UEFI)", _ => $"Windows couldn't set it up ({p.ExitCode})" };
        }
        catch (System.ComponentModel.Win32Exception e) { return e.NativeErrorCode == 1223 ? "Not changed: Windows needs your approval for this" : e.Message; }
    }

    /// <summary>The part that runs as administrator.</summary>
    public static int Install(bool on)
    {
        try
        {
            var s = Service(); dynamic root = s.GetFolder("\\");
            if (!on) { try { dynamic f = s.GetFolder("\\" + Folder); foreach (var t in new[] { Set, Cancel }) try { f.DeleteTask(t, 0); } catch (Exception e) when (e is COMException or IOException) { } root.DeleteFolder(Folder, 0); } catch (Exception e) when (e is COMException or IOException) { } return 0; }
            using var p = Process.Start(new ProcessStartInfo(Bcdedit, "/enum firmware") { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true })!; var text = p.StandardOutput.ReadToEnd(); p.WaitForExit();
            if (BootEntries.Linux(text) is not { } linux) return 3;
            return Register(root, Set, $"/set {{fwbootmgr}} bootsequence {linux.Id}", linux.Name) && Register(root, Cancel, "/deletevalue {fwbootmgr} bootsequence", linux.Name) ? 0 : 4;
        }
        catch (Exception e) when (e is COMException or IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception) { return 5; }
    }
    static bool Register(dynamic root, string name, string words, string system)
    {
        // SYSTEM runs it; whoever is at this computer may start it and look at it, not change it.
        var xml = $"""
            <Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><RegistrationInfo><Source>{SecurityElement.Escape(system)}</Source><Description>PhoneLink: lets the phone restart this computer in its other system.</Description></RegistrationInfo>
            <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
            <Settings><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><AllowStartOnDemand>true</AllowStartOnDemand><ExecutionTimeLimit>PT1M</ExecutionTimeLimit></Settings>
            <Actions Context="Author"><Exec><Command>{SecurityElement.Escape(Bcdedit)}</Command><Arguments>{SecurityElement.Escape(words)}</Arguments></Exec></Actions></Task>
            """;
        return root.RegisterTask($"{Folder}\\{name}", xml, 6, null, null, 5, "D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;IU)") != null;
    }

    /// <summary>Chooses Linux for the next start (or takes that back) and waits until it's done.</summary>
    public static void Choose(bool cancel = false)
    {
        if (Task(cancel ? Cancel : Set) is not { } t) throw new InvalidOperationException("Restarting in Linux isn't set up yet: PhoneLink → Remote PC on the computer");
        DateTime before = t.LastRunTime; dynamic run = t.Run(null);
        for (int i = 0; i < 100; i++) { Thread.Sleep(100); if ((int)t.State != 4 && (int)t.LastTaskResult is not (0x41301 or 0x41303 or 0x41325) && (DateTime)t.LastRunTime > before) break; }
        int r = t.LastTaskResult; AppHost.Log($"start list: {(cancel ? "as usual" : "Linux next")}, result {r}");
        if (r != 0) throw new InvalidOperationException("The computer's start list couldn't be changed. Set it up again in PhoneLink → Remote PC on the computer.");
    }
}

/// <summary>Waking this computer from sleep: its network card can wait for a packet with its own address in it. The phone learns the address in "pc_hello".</summary>
public static class Wake
{
    public sealed record Net(string Mac, string Name, bool On);
    const string Scope = @"root\StandardCimv2", Class = "MSFT_NetAdapterPowerManagementSettingData";
    static volatile IReadOnlyList<Net>? _cards;
    /// <summary>The cards that can; null before the first look.</summary>
    public static IReadOnlyList<Net>? Cards => _cards;
    public static void Look()
    {
        var found = new List<Net>();
        try
        {
            var all = NetworkInterface.GetAllNetworkInterfaces(); using var q = new ManagementObjectSearcher(Scope, $"SELECT Name, InterfaceDescription, WakeOnMagicPacket FROM {Class}");
            foreach (var o in q.Get())
            {
                int how = Convert.ToInt32(o["WakeOnMagicPacket"] ?? 0); if (how is not (1 or 2)) continue;
                var n = all.FirstOrDefault(n => n.Description == o["InterfaceDescription"] as string) ?? all.FirstOrDefault(n => n.Name == o["Name"] as string);
                if (n != null && n.GetPhysicalAddress().GetAddressBytes() is { Length: 6 } mac) found.Add(new(string.Join(":", mac.Select(b => b.ToString("x2"))), n.Name, how == 2));
            }
        }
        catch (Exception e) when (e is ManagementException or COMException or UnauthorizedAccessException or NetworkInformationException or FormatException or InvalidCastException) { AppHost.Log($"wake: {e.Message}"); }
        _cards = found;
    }
    public static string? Switch(bool on)
    {
        try { using var p = Process.Start(new ProcessStartInfo(Environment.ProcessPath!, on ? "--wake on" : "--wake off") { UseShellExecute = true, Verb = "runas" })!; if (!p.WaitForExit(60000)) return "Windows didn't finish in time"; Look(); return p.ExitCode == 0 ? null : "The network card didn't accept it"; }
        catch (System.ComponentModel.Win32Exception e) { return e.NativeErrorCode == 1223 ? "Not changed: Windows needs your approval for this" : e.Message; }
    }
    /// <summary>The part that runs as administrator.</summary>
    public static int Install(bool on)
    {
        int done = 0, want = on ? 2 : 1;
        try
        {
            using var q = new ManagementObjectSearcher(Scope, $"SELECT * FROM {Class}");
            foreach (ManagementObject o in q.Get()) if (Convert.ToInt32(o["WakeOnMagicPacket"] ?? 0) is 1 or 2) { if (Convert.ToInt32(o["WakeOnMagicPacket"]) != want) { o["WakeOnMagicPacket"] = (uint)want; o.Put(); } done++; }
        }
        catch (Exception e) when (e is ManagementException or COMException or UnauthorizedAccessException) { return 5; }
        return done > 0 ? 0 : 3;
    }
}
