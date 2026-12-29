using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Windows;
using System.Xml;
using System.Xml.Linq;
using Microsoft.Win32;
using Windows.UI.Notifications;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>What a notification of the phone says, and what can be done with it.</summary>
public sealed record PhoneNote(string Key, string App, string Title, string Text, byte[]? Icon, string Extra, string Link, bool Reply, bool Open, bool Dismiss);

/// <summary>Normal Windows notifications: a banner, then the notification centre.</summary>
static class Toasts
{
    const string Id = "PhoneLink", Group = "phone";
    static readonly List<ToastNotification> Kept = [];      // their buttons work only while we hold on to them
    static ToastNotifier? _notifier;

    static ToastNotifier Notifier()
    {
        if (_notifier != null) return _notifier;
        // Programs without a package tell Windows their name and icon here.
        var picture = Path.Combine(AppHost.DataDir, "icon.png");
        using (var i = System.Drawing.Icon.ExtractAssociatedIcon(Environment.ProcessPath!)) using (var b = i!.ToBitmap()) b.Save(picture, System.Drawing.Imaging.ImageFormat.Png);
        using (var k = Registry.CurrentUser.CreateSubKey(@"Software\Classes\AppUserModelId\" + Id)) { k.SetValue("DisplayName", "PhoneLink"); k.SetValue("IconUri", picture); }
        return _notifier = ToastNotificationManager.CreateToastNotifier(Id);
    }

    /// <summary>False when Windows can't show it, so that PhoneLink shows it itself.</summary>
    /// <param name="act">open, dismiss, link, reply (with its text), or show for a click beside the buttons.</param>
    public static bool Show(PhoneNote n, Action<string, string> act)
    {
        try
        {
            var notifier = Notifier(); var allowed = NotificationSetting.Enabled;
            try { allowed = notifier.Setting; } catch (Exception) { }       // Windows doesn't know us before the first one
            if (allowed == NotificationSetting.DisabledForApplication) return true;      // switched off for PhoneLink in Windows' settings
            if (allowed != NotificationSetting.Enabled) return false;
            var doc = new global::Windows.Data.Xml.Dom.XmlDocument(); doc.LoadXml(Xml(n).ToString(SaveOptions.DisableFormatting));
            var t = new ToastNotification(doc) { Group = Group, Tag = n.Key.Length > 0 ? Tag(n.Key) : Guid.NewGuid().ToString("N") };
            if (n.Extra.Length > 0) t.ExpirationTime = DateTimeOffset.Now.AddMinutes(10);        // a code
            t.Activated += (_, e) =>
            {
                var a = e as ToastActivatedEventArgs; string what = a?.Arguments ?? "show", reply = a != null && a.UserInput.TryGetValue("reply", out var r) ? r as string ?? "" : "";
                Application.Current?.Dispatcher.BeginInvoke(() => act(what, reply.Trim()));
            };
            notifier.Show(t); lock (Kept) { Kept.Add(t); if (Kept.Count > 60) Kept.RemoveAt(0); }
            return true;
        }
        catch (Exception e) { AppHost.Log($"Windows notification: {e.Message}"); return false; }
    }
    public static void Remove(string key) => AppHost.Try("taking a notification back", () => ToastNotificationManager.History.Remove(Tag(key), Group, Id));
    public static void Clear() { if (_notifier != null) AppHost.Try("clearing notifications", () => ToastNotificationManager.History.Clear(Id)); }

    static string Tag(string key) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(key)))[..32];
    static string Clean(string t) => string.Concat(t.Where(c => char.IsSurrogate(c) || XmlConvert.IsXmlChar(c)));

    static XElement Xml(PhoneNote n)
    {
        var face = new XElement("binding", new XAttribute("template", "ToastGeneric"), new XElement("text", Clean(n.Title == n.App ? n.Title : $"{n.App} · {n.Title}")));
        if (n.Text.Length > 0) face.Add(new XElement("text", Clean(n.Text)));
        face.Add(new XElement("text", new XAttribute("placement", "attribution"), n.Extra.Length > 0 ? n.Extra : "From your phone"));
        if (Picture(n.Icon) is { } p) face.Add(new XElement("image", new XAttribute("placement", "appLogoOverride"), new XAttribute("src", new Uri(p).AbsoluteUri)));
        var buttons = new XElement("actions");
        void Add(string label, string what, params XAttribute[] more) => buttons.Add(new XElement("action", new XAttribute("content", label), new XAttribute("arguments", what), more));
        if (n.Reply) { buttons.Add(new XElement("input", new XAttribute("id", "reply"), new XAttribute("type", "text"), new XAttribute("placeHolderContent", "Write a reply"))); Add("Send", "reply", new XAttribute("hint-inputId", "reply")); }
        if (n.Link.Length > 0) Add("Open link", "link");
        if (n.Open) Add("Open on phone", "open");
        if (n.Dismiss) Add("Dismiss", "dismiss");
        return new XElement("toast", new XAttribute("launch", "show"), new XElement("visual", face), buttons);
    }

    /// <summary>Windows reads pictures from files.</summary>
    static string? Picture(byte[]? png)
    {
        if (png is not { Length: > 0 }) return null;
        try
        {
            var dir = Directory.CreateDirectory(Path.Combine(AppHost.DataDir, "icons")); var f = Path.Combine(dir.FullName, Convert.ToHexStringLower(SHA256.HashData(png))[..32] + ".png");
            if (File.Exists(f)) return f;
            var old = dir.GetFiles(); if (old.Length > 300) foreach (var o in old.OrderBy(o => o.LastWriteTimeUtc).Take(150)) o.Delete();
            File.WriteAllBytes(f, png); return f;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return null; }
    }
}
