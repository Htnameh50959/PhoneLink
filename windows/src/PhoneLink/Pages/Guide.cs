using System.Windows;
using System.Windows.Controls;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>How to set up and use each feature: the Linux app's guide, for Windows.</summary>
static class Guide
{
    static readonly (string Title, string Icon, string[] Steps, (string Label, string Go)[] Buttons)[] All =
    [
        ("Getting started", "phone",
            ["Pair the phone and this computer once in Bluetooth settings on both.", "Install the PhoneLink app on the phone and open it.", "Allow notification access. If Android calls it a \"restricted setting\": Settings › Apps › PhoneLink › ⋮ › Allow restricted settings, then try again.",
             "Show the pairing code here and scan it in the phone app, or choose this computer from the paired devices there.", "vivo, Xiaomi, Oppo, Samsung: Settings › Battery › PhoneLink › allow background activity, so Android doesn't close it.", "Turn on \"Start PhoneLink with Windows\" above, and the phone always finds this computer."],
            [("Pair a phone", "pair"), ("Bluetooth settings", "ms-settings:bluetooth")]),
        ("Notifications and calls", "preferences-system-notifications",
            ["Phone notifications appear on the computer. Open, Dismiss and Reply act on the phone.", "When the phone rings, the computer shows the caller with Answer and Decline, and pauses music. The call itself stays on the phone.", "Choose which apps and words pass, and set quiet hours, on the Notifications page.", "Ongoing notifications (music, downloads) are off until you turn them on in the phone app's Features.", "A one-time code goes to this computer's clipboard and leaves it after a minute. Android 15 and newer hide codes from apps until you allow it over USB (see Clipboard)."],
            [("Notification rules", "notifications"), ("Calls", "calls")]),
        ("Clipboard", "edit-paste",
            ["Copy on one device and paste on the other. Turn it on or off in the phone app's Features.", "Phone to computer by itself (Android 10 and later hide copies from apps in the background) needs a one-time setup over USB, with Android's adb tool and USB debugging on:",
             "adb shell pm grant com.notifybridge android.permission.READ_LOGS", "adb shell appops set com.notifybridge SYSTEM_ALERT_WINDOW allow", "adb shell pm grant com.notifybridge android.permission.WRITE_SECURE_SETTINGS", "Android 15 and newer, for one-time codes: adb shell cmd appops set com.notifybridge RECEIVE_SENSITIVE_NOTIFICATIONS allow", "Then open PhoneLink once. On Android 13 and later answer Allow when it asks for log access.", "Pictures sync too, up to 1 MB; the phone makes larger ones smaller first.", "Continue on phone (Win+Alt+C) opens the copied link, picture or file there. On the phone: Share, or select text, then Continue on computer."],
            [("Clipboard history", "clipboard")]),
        ("Files and photos", "folder-download",
            ["Phone to computer: share any file or photo to PhoneLink. It lands in the folder chosen above.", "Computer to phone: Send files, drop them on this window, or turn on \"Send to\" above and right-click them in Explorer. They land in Download/PhoneLink on the phone.", "Both need the same Wi-Fi; the phone's hotspot works too. With neither, the computer joins the phone's own Wi-Fi for the transfer and goes back afterwards.", "Both sides can pause, resume or cancel a transfer.", "Computer files on the phone browses this computer's folders."],
            [("Files", "files"), ("Photo backup", "gallery")]),
        ("Control the computer from the phone", "input-mouse",
            ["Phone app › Remote control.", "Touchpad: one finger moves, tap clicks, two-finger tap right-clicks, two fingers scroll, pinch zooms, three and four fingers switch windows and desktops.", "Screen: this computer's screen, live, with touch control.", "Media, slides, power and your own commands are there too.", "Choose what the phone may do on the Remote PC page."],
            [("Remote PC permissions", "remote")]),
        ("Phone screen on the computer", "video-display",
            ["Show this screen on computer (phone) or Mirror (computer). Android asks once to allow screen sharing.", "Controlling the phone from here needs PhoneLink in the phone's Settings › Accessibility. With the WRITE_SECURE_SETTINGS grant (see Clipboard), PhoneLink turns Accessibility on only while you control it, so payment apps don't flag it."],
            [("Mirror", "mirror")]),
        ("Camera and microphone", "camera-photo",
            ["Turn on the virtual camera once on the Camera & Mic page; Windows asks for approval. Then pick \"PhoneLink Camera\" in Zoom, Teams or the browser.", "For the microphone Windows needs a virtual audio cable, such as the free VB-CABLE. PhoneLink uses it by itself once it's installed."],
            [("Camera & Mic", "camera")]),
        ("Second screen, shared mouse and keyboard", "preferences-desktop-display",
            ["Second screen: install a virtual display driver once; the Screen Extension page links to one. Then choose Extend to the phone.", "Mouse and keyboard on the phone: Win + Alt + P, or push the pointer against the screen's edge if you turn that on.", "For the mouse and keyboard, turn on Control from computer in the phone app."],
            [("Screen Extension", "extension"), ("Shared mouse", "infinite")]),
        ("Lock", "system-lock-screen",
            ["Phone app home: Lock laptop locks this computer.", "Above: lock when the phone disconnects, and keep the computer awake while the phone is connected.", "Windows doesn't let an app unlock the computer, so unlock it here with your PIN, face or fingerprint."], []),
        ("Reach the computer from anywhere", "network-wireless",
            ["PhoneLink stays connected over the internet when the phone is out of Bluetooth range. Phone notifications wait until it's nearby again.", "One-time setup: under Internet access above, choose Set up. It needs a free Cloudflare account and Node.js on this computer.", "Open PhoneLink on the phone once near the computer: it gets its key over Bluetooth.", "The computer must be on, awake and online.", "Everything is encrypted between the phone and the computer. Cloudflare can't read it.", "Lost the phone? Turn internet access off, or remove the phone on the Devices page."],
            [("Devices", "devices")]),
        ("If something isn't working", "help-browser",
            ["Bluetooth on and paired on both? In the phone app, choose the computer again.", "If files don't go through, allow PhoneLink on private networks in Windows Security › Firewall.", "Run the connection diagnostics above."],
            [("Run diagnostics", "diagnose"), ("Error log", "log")]),
    ];

    public static StackPanel Build(MainWindow win, Action diagnose) => Ui.Group("Setup guide", "How to set up and use each feature", false, [.. All.Select(g =>
    {
        var steps = new TextBox { Text = string.Join("\n", g.Steps.Select(x => x.StartsWith("adb ") ? "    " + x : "•  " + x)), IsReadOnly = true, TextWrapping = TextWrapping.Wrap, BorderThickness = new Thickness(0), Background = System.Windows.Media.Brushes.Transparent, Padding = new Thickness(0) }.Ink("text_dim"); steps.SetResourceReference(FrameworkElement.StyleProperty, "plainText");
        var act = new WrapPanel(); foreach (var (label, go) in g.Buttons) { var b = Ui.Button(label, null, act.Children.Count == 0 ? "soft" : "", () => { switch (go) { case "pair": win.Pair(); break; case "diagnose": diagnose(); break; case "log": win.ShowErrorLog(); break; default: if (go.Contains(':')) AppHost.Open(go); else win.Go(go); break; } }); b.Margin = new Thickness(0, 0, 8, 0); act.Children.Add(b); }
        var more = Ui.Col(12, steps, g.Buttons.Length > 0 ? act : null).At(50, 2, 18, 16); more.Show(false); var arrow = new Icon("pan-down", 14);
        return (UIElement)new StackPanel { Children = { Ui.SettingRow(g.Title, "", arrow, new Icon(g.Icon, 18) { Margin = new Thickness(4, 0, 14, 0) }, () => { bool on = more.Visibility != Visibility.Visible; more.Show(on); arrow.RenderTransformOrigin = new Point(.5, .5); arrow.RenderTransform = new System.Windows.Media.RotateTransform(on ? 180 : 0); }), more } };
    })]);
}
