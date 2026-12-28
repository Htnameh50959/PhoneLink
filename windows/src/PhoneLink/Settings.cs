using System.IO;
using System.Security.Cryptography;
using System.Text.Json;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

public sealed class Settings
{
    public string Fingerprint { get; set; } = "";
    public string Folder { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads", "Phone");
    public NoteRules Rules { get; set; } = new();
    public string Privacy { get; set; } = "full";        // full, hide_text, app_only
    public List<string> Replies { get; set; } = ["On my way", "I'll call you later", "Thanks!"];
    public bool ClipboardFromPhone { get; set; } = true;
    public bool ClipboardToPhone { get; set; }
    public bool ClipboardFilter { get; set; } = true;
    public bool PauseForCalls { get; set; } = true;
    public bool LockOnDisconnect { get; set; }
    // what the phone may do here
    public bool Pointer { get; set; } = true;
    public bool Keyboard { get; set; } = true;
    public bool Screen { get; set; } = true;
    public bool Media { get; set; } = true;
    public bool Power { get; set; } = true;
    public bool Commands { get; set; } = true;
    public bool Terminal { get; set; } = true;
    public bool Files { get; set; } = true;
    public bool PrivacyMode { get; set; }
    public bool ConfirmPower { get; set; }

    static string FilePath => Path.Combine(AppHost.DataDir, "settings.json");
    public static Settings Load()
    {
        Settings s;
        try { s = JsonSerializer.Deserialize<Settings>(File.ReadAllText(FilePath)) ?? new(); } catch (Exception e) when (e is IOException or JsonException) { s = new(); }
        if (s.Fingerprint.Length != 64) { s.Fingerprint = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)); s.Save(); }
        return s;
    }
    public void Save() => AppHost.Try("saving settings", () => File.WriteAllText(FilePath, JsonSerializer.Serialize(this, new JsonSerializerOptions { WriteIndented = true })));
}
