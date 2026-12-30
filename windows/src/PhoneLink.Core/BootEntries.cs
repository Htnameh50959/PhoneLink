using System.Text.RegularExpressions;

namespace PhoneLink.Core;

/// <summary>The other system in what "bcdedit /enum firmware" prints. Its words are translated in other languages,
/// so only what isn't gets read: the {identifiers}, the file names, and the order.</summary>
public static partial class BootEntries
{
    public sealed record Entry(string Id, string Path, string Name);
    static readonly string[] Loaders = ["shim", "grub", "systemd-boot", "refind", "limine", "elilo", "vmlinuz"];
    static readonly string[] Systems = ["debian", "ubuntu", "gleamos", "cutefish", "linuxmint", "fedora", "opensuse", "arch", "manjaro", "pop", "zorin", "grub"];

    /// <summary>The first Linux in the firmware's own order, or null.</summary>
    public static Entry? Linux(string text)
    {
        var all = new List<Entry>(); var order = new List<string>();
        foreach (var block in Blank().Split(text.Replace("\r", "")))
        {
            var ids = Id().Matches(block).Select(m => m.Value.ToLowerInvariant()).ToList(); if (ids.Count == 0) continue;
            if (ids[0] == "{fwbootmgr}") { order = ids[1..]; continue; }
            var lines = block.Split('\n').Select(l => Value().Match(l)).Where(m => m.Success).Select(m => m.Groups[1].Value.Trim()).ToList();
            int at = lines.FindIndex(l => l.StartsWith('\\') && l.EndsWith(".efi", StringComparison.OrdinalIgnoreCase)); if (at < 0) continue;
            string path = lines[at].ToLowerInvariant(), file = path[(path.LastIndexOf('\\') + 1)..]; var folders = path.Split('\\');
            if (folders.Contains("microsoft") || file.StartsWith("fwup") || !(Loaders.Any(file.StartsWith) || Systems.Any(s => folders.Contains(s)))) continue;
            all.Add(new(ids[0], lines[at], Nice(at + 1 < lines.Count ? lines[at + 1] : "")));
        }
        return all.OrderBy(e => order.IndexOf(e.Id) is >= 0 and var i ? i : int.MaxValue).FirstOrDefault();
    }
    static string Nice(string name) { name = name.Trim(); return name.Length is 0 or > 40 || name.Contains('{') || name.Contains('\\') ? "Linux" : char.ToUpperInvariant(name[0]) + name[1..]; }

    [GeneratedRegex(@"\n\s*\n")] private static partial Regex Blank();
    [GeneratedRegex(@"\{[0-9A-Za-z-]+\}")] private static partial Regex Id();
    [GeneratedRegex(@"^\S.*?\s{2,}(\S.*)$")] private static partial Regex Value();
}
