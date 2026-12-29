using System.Diagnostics;
using System.IO;

namespace PhoneLinkApp;

/// <summary>Lets the phone reach this app when it sends files: Windows Firewall turns such calls away unless there is a rule, and only an administrator can add one.</summary>
public static class Firewall
{
    const string Name = "PhoneLink (files from the phone)";
    static string Exe => Environment.ProcessPath!;

    static (int Code, string Text) Netsh(string args)
    {
        using var p = Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "netsh.exe"), "advfirewall firewall " + args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true })!;
        var text = p.StandardOutput.ReadToEnd(); p.WaitForExit(); return (p.ExitCode, text);
    }
    /// <summary>There is a rule for this copy of the program.</summary>
    public static bool Allowed { get { try { var (code, text) = Netsh($"show rule name=\"{Name}\" verbose"); return code == 0 && text.Contains(Exe, StringComparison.OrdinalIgnoreCase); } catch (Exception e) when (e is System.ComponentModel.Win32Exception or IOException) { return false; } } }

    /// <summary>Asks Windows' question and adds the rule. Null when that worked, else what went wrong.</summary>
    public static string? Allow()
    {
        try { using var p = Process.Start(new ProcessStartInfo(Exe, "--firewall on") { UseShellExecute = true, Verb = "runas" })!; if (!p.WaitForExit(60000)) return "Windows didn't finish in time"; return Allowed ? null : "Windows didn't accept the rule"; }
        catch (System.ComponentModel.Win32Exception e) { return e.NativeErrorCode == 1223 ? "Not changed: Windows needs your approval for this" : e.Message; }
    }
    /// <summary>"check", or the part that runs as administrator. 0 is yes or done.</summary>
    public static int Run(string how)
    {
        if (how == "check") return Allowed ? 0 : 1;
        // Also Windows' own rules for this program: "Cancel" in its question leaves one that blocks, and blocking wins.
        Netsh($"delete rule name=\"{Name}\""); Netsh($"delete rule name=all dir=in program=\"{Exe}\"");
        // Every kind of network, as a phone's hotspot counts as public, but only devices on the same one.
        return how == "on" ? Netsh($"add rule name=\"{Name}\" dir=in action=allow program=\"{Exe}\" profile=any remoteip=localsubnet").Code : 0;
    }
}
