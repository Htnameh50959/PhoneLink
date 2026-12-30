using System.IO;
using System.Windows;
using System.Windows.Shell;
using Microsoft.Win32;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>PhoneLink at the bottom of the screen: its icon next to the clock, and the menu of its taskbar button.
/// Windows lets no program pin itself to the taskbar; the person does that once.</summary>
static class Taskbar
{
    const string Icons = @"Control Panel\NotifyIconSettings";

    /// <summary>Whether Windows 11 keeps the icon in view, not behind the arrow. Null: Windows doesn't say (Windows 10, or it hasn't seen the icon yet).</summary>
    public static bool? IconInView
    {
        get { bool? shown = null; AppHost.Try("taskbar icon", () => Each(k => shown = (shown ?? false) || k.GetValue("IsPromoted") is 1)); return shown; }
        set => AppHost.Try("taskbar icon", () => Each(k => k.SetValue("IsPromoted", value == true ? 1 : 0, RegistryValueKind.DWord)));
    }

    static void Each(Action<RegistryKey> run)
    {
        using var all = Registry.CurrentUser.OpenSubKey(Icons); if (all == null) return;
        foreach (var name in all.GetSubKeyNames()) { using var k = all.OpenSubKey(name, true); if (k?.GetValue("ExecutablePath") is string at && at.Equals(Environment.ProcessPath, StringComparison.OrdinalIgnoreCase)) run(k); }
    }

    /// <summary>What a right-click on the taskbar button offers, also while PhoneLink is closed there.</summary>
    public static readonly (string Name, string Text)[] Tasks = [("files", "Send files…"), ("screen", "Show phone screen"), ("continue", "Continue what I copied on the phone"), ("ring", "Ring my phone")];

    public static void AddMenu(Application app) => AppHost.Try("taskbar menu", () =>
    {
        var list = new JumpList { ShowFrequentCategory = false, ShowRecentCategory = false };
        foreach (var (name, text) in Tasks) list.JumpItems.Add(new JumpTask { Title = text, Arguments = $"--do {name}", ApplicationPath = Environment.ProcessPath, IconResourcePath = Environment.ProcessPath });
        JumpList.SetJumpList(app, list); list.Apply();
    });

    static string Waiting => Path.Combine(AppHost.DataDir, "task.next");
    /// <summary>Leaves a chosen task for the PhoneLink that is running.</summary>
    public static void Leave(string name) => File.WriteAllText(Waiting, name);
    /// <summary>The task that was left, once; one from a while ago is forgotten.</summary>
    public static string? Take()
    {
        if (!File.Exists(Waiting)) return null; string? name = null;
        AppHost.Try("taskbar menu", () => { bool old = DateTime.UtcNow - File.GetLastWriteTimeUtc(Waiting) > TimeSpan.FromSeconds(30); name = File.ReadAllText(Waiting); File.Delete(Waiting); if (old || name != "panel" && !Tasks.Any(t => t.Name == name)) name = null; });
        return name;
    }
}
