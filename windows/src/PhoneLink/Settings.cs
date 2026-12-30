using System.IO;
using System.Security.Cryptography;
using System.Text.Json;
using PhoneLink.Core;
using WinCommon;

namespace PhoneLinkApp;

public sealed class MirrorQuality
{
    public string Preset { get; set; } = "balanced";    // smooth, balanced, sharp, custom
    public bool Adaptive { get; set; } = true;
    public int Short { get; set; } = 1080; public int Fps { get; set; } = 60; public int Mbit { get; set; } = 8;      // for custom; Short 0: as the phone's
}

/// <summary>The phone as a second screen. Width 0: the phone's own shape. Monitor: the Windows display to use, empty for the first virtual one.</summary>
public sealed class ScreenSetup { public int Width { get; set; } public int Height { get; set; } public bool Portrait { get; set; } public int Fps { get; set; } = 30; public string Monitor { get; set; } = ""; }
public sealed class CameraSetup
{
    public string Mode { get; set; } = "both";      // both, camera, mic
    public bool Front { get; set; } public int Width { get; set; } = 1280; public int Height { get; set; } = 720; public int Fps { get; set; } = 30; public int Turn { get; set; } public bool Mirror { get; set; }
    public bool Mic { get; set; } = true; public string Speaker { get; set; } = "";     // where the phone's sound goes; empty: a virtual cable, if there is one
}

public sealed class Settings
{
    public string Fingerprint { get; set; } = "";
    public string Folder { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads", "Phone");
    public NoteRules Rules { get; set; } = new();
    public string Scheme { get; set; } = "light";       // light, dark, system
    public double Width { get; set; } = 1440; public double Height { get; set; } = 900;
    public bool RailNames { get; set; } = true;
    public DateTime NotesSeen { get; set; }
    public bool HideCodes { get; set; } = true;         // in the clipboard history
    public MirrorQuality Mirror { get; set; } = new();
    public string Privacy { get; set; } = "full";        // full, hide_text, app_only
    public List<string> Replies { get; set; } = ["On my way", "I'll call you later", "Thanks!"];
    public bool ClipboardFromPhone { get; set; } = true;
    /// <summary>On unless turned off. (It was called ClipboardToPhone, and off, up to 1.2.1.)</summary>
    public bool CopyToPhone { get; set; } = true;
    /// <summary>Null: as for text, which one switch covered up to 1.2.7.</summary>
    public bool? PicturesFromPhone { get; set; } public bool? PicturesToPhone { get; set; }
    public bool TakesPictures => PicturesFromPhone ?? ClipboardFromPhone; public bool SendsPictures => PicturesToPhone ?? CopyToPhone;
    public bool CopyCodes { get; set; } = true;
    public int ForgetMinutes { get; set; } = 10; public bool HistoryOnPhone { get; set; } = true;
    /// <summary>Addresses of the phones whose continued pictures and PDFs open by themselves here.</summary>
    public List<string> OpenOnArrival { get; set; } = [];
    public bool ClipboardFilter { get; set; } = true;
    public bool PauseForCalls { get; set; } = true;
    public bool LockOnDisconnect { get; set; }
    public bool Backup { get; set; } public bool BackupVideos { get; set; }
    public string BackupFolder { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyPictures), "PhoneLink Backup");
    public bool AwakeWithPhone { get; set; }
    /// <summary>Say it here when the phone's battery is low or full.</summary>
    public bool BatteryAlerts { get; set; } = true;
    /// <summary>The icon was put next to the clock once; after that the person's own choice in Windows counts.</summary>
    public bool IconShown { get; set; }
    // reaching this computer over the internet, through the user's own Cloudflare Worker
    public bool Internet { get; set; }
    /// <summary>Phones may connect on the same Wi-Fi while Bluetooth isn't there.</summary>
    public bool WifiLink { get; set; } = true;
    /// <summary>A Bluetooth call from this PC has reached a phone: the phone app may rest until it is called.</summary>
    public bool CallsReachPhone { get; set; }
    public bool InternetAwake { get; set; }
    public string RelayUrl { get; set; } = ""; public string RelayToken { get; set; } = "";
    public bool CollabRight { get; set; } = true; public bool CollabEdge { get; set; }
    public ScreenSetup Extension { get; set; } = new();
    public CameraSetup Camera { get; set; } = new();
    /// <summary>Phone address: the Wi-Fi profile that is its hotspot.</summary>
    public Dictionary<string, string> Hotspots { get; set; } = [];
    /// <summary>Seconds without input after which a remote session counts as over.</summary>
    public int IdleAfter { get; set; } = 180;
    /// <summary>Phone address: the name it was given here.</summary>
    public Dictionary<string, string> Names { get; set; } = [];
    // what the phone may do here
    public bool Gestures { get; set; } = true;
    public bool Pointer { get; set; } = true;
    public bool Keyboard { get; set; } = true;
    public bool Screen { get; set; } = true;
    public bool Media { get; set; } = true;
    public bool Power { get; set; } = true;
    /// <summary>Null: as Power, which it was part of up to 1.2.7.</summary>
    public bool? Links { get; set; } public bool OpensLinks => Links ?? Power;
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
        // Empty in a damaged file: the usual folders, or every page that reads them fails.
        var usual = new Settings(); if (string.IsNullOrWhiteSpace(s.Folder)) s.Folder = usual.Folder; if (string.IsNullOrWhiteSpace(s.BackupFolder)) s.BackupFolder = usual.BackupFolder; s.OpenOnArrival ??= [];
        if (s.Fingerprint.Length != 64) { s.Fingerprint = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)); s.Save(); }
        return s;
    }
    public void Save() => AppHost.Try("saving settings", () => File.WriteAllText(FilePath, JsonSerializer.Serialize(this, new JsonSerializerOptions { WriteIndented = true })));
}
