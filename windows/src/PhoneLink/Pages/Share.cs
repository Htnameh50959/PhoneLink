using System.Windows;
using System.Windows.Controls;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>The phone's camera and microphone in other apps.</summary>
public sealed class CameraPage : Page
{
    readonly TextBlock _title = Ui.Text("", 20, true).Centre(), _text = Ui.Dim("", true).Wrap(true); readonly Button _start, _stop, _mic; readonly StackPanel _camera = Ui.Col(6), _sound = Ui.Col(8), _picture; string _shown = "?"; bool _busy;
    public CameraPage(MainWindow w) : base(w)
    {
        var c = Set.Camera; _text.MaxWidth = 460; _start = Ui.Button("Start webcam", "camera-photo", "primary", Hub.StartCamera); _stop = Ui.Button("Stop", "media-playback-stop", "flat", () => { Hub.StopCamera(); Win.Toast(c.Mode == "mic" ? "Microphone stopped" : "Camera stopped"); }); _mic = Ui.Button("Mic on", "audio-input-microphone", "flat", () => { c.Mic = !c.Mic; Set.Save(); Live?.Apply(false); Mode(); });
        var stage = Ui.Panel("Webcam", null, Ui.Col(12, Ui.IconTile("camera-photo", "accent", 32, 72).Centre(), _title, _text, Ui.Row(8, _start, _stop, _mic).Centre()).At(22, 60, 22, 70));
        void Saved() { Set.Save(); Live?.Apply(); Mode(); } int At<X>(X[] all, Predicate<X> is_) => Math.Max(0, Array.FindIndex(all, is_));
        _picture = Ui.Group("", "", true, Ui.SettingRow("Camera", "", Ui.Choice(["Back", "Front"], c.Front ? 1 : 0, i => { c.Front = i == 1; Saved(); }, 120)), Ui.SettingRow("Resolution", "", Ui.Choice(CameraWindow.Sizes.Select(x => x.Name), At(CameraWindow.Sizes, x => x.W == c.Width), i => { (_, c.Width, c.Height) = CameraWindow.Sizes[i]; Saved(); }, 120)), Ui.SettingRow("Frame rate", "", Ui.Choice(CameraWindow.Rates.Select(x => $"{x} fps"), At(CameraWindow.Rates, x => x == c.Fps), i => { c.Fps = CameraWindow.Rates[i]; Saved(); }, 120)));
        var use = Ui.Choice(CameraWindow.Modes.Select(x => x.Name), At(CameraWindow.Modes, x => x.Key == c.Mode), i => { c.Mode = CameraWindow.Modes[i].Key; Saved(); }).Tip("Use");
        Put(Ui.Col(18, Header("camera", "Use the phone's camera and microphone in Zoom, Teams and any other app."), Ui.Columns(16, ("*", stage), ("340", Ui.Col(14, Ui.Panel("Camera and microphone", null, use.At(14, 0, 14, 8), _picture.At(12, 0, 12, 12)), Ui.Panel("Virtual camera", null, _camera.At(14, 0, 14, 16)), Ui.Panel("Virtual microphone", null, _sound.At(14, 0, 14, 16)))))));
        Mode();
    }
    CameraWindow? Live => Hub.Camera?.Window;
    void Mode() { var c = Set.Camera; bool picture = c.Mode != "mic"; _picture.IsEnabled = picture; _picture.Opacity = picture ? 1 : .5; _mic.Show(c.Mode != "camera"); _mic.Set(c.Mic ? "Mic on" : "Mic off", c.Mic ? "audio-input-microphone" : "microphone-disabled"); _start.Set(picture ? "Start webcam" : "Start microphone", picture ? "camera-photo" : "audio-input-microphone"); _shown = "?"; Tick(); }
    public override void Shown() { base.Shown(); Devices(); Mode(); }
    void Devices()
    {
        _camera.Children.Clear(); _sound.Children.Clear(); void Done() { _busy = false; Devices(); Live?.Follow(); }
        async void Off() { if (_busy) return; _busy = true; var why = await Task.Run(() => VirtualCamera.Switch(false)); Win.Toast(why ?? "The virtual camera is off"); Done(); }
        var on = Ui.Button(VirtualCamera.Old ? "Update" : "Turn on", "camera-photo", "primary", () => { if (_busy) return; _busy = true; CameraWindow.TurnOn(Win.Toast, Done); }).Left();
        if (VirtualCamera.On) { _camera.Children.Add(Ui.ListRow(VirtualCamera.Name, "Pick it as the camera in the other app", "camera-photo", "good", VirtualCamera.Old ? null : Ui.Button("Turn off", null, "flat", Off), true)); if (VirtualCamera.Old) { _camera.Add(Ui.Dim("This PhoneLink brings a newer one.", true), 6); _camera.Add(on, 6); } }
        else { _camera.Children.Add(Ui.Alert($"Only the preview window gets the picture for now. Turn on the virtual camera to pick “{VirtualCamera.Name}” in Zoom, Teams and other apps. You do this once.")); _camera.Add(on, 10); _camera.Add(Ui.Dim("Windows asks for your approval. Works in 64-bit desktop apps and browsers; the Windows Camera app doesn't show it.", true), 6); }
        var all = PhoneMic.Outputs(); var to = PhoneMic.Target(Set.Camera.Speaker); if (to != null && PhoneMic.IsCable(to.Name)) _sound.Children.Add(Ui.ListRow(PhoneMic.OtherEnd(to.Name), "Pick it as the microphone in the other app", "audio-input-microphone", "good", null, true));
        else { _sound.Children.Add(Ui.Alert("Windows needs a virtual audio cable for this, a free driver such as VB-CABLE. Once it's installed PhoneLink uses it by itself.")); _sound.Add(Ui.Button("Get VB-CABLE", "window-new", "soft", () => AppHost.Open("https://vb-audio.com/Cable/")).Left(), 8); }
        if (all.Count > 0) { var ids = all.Select(s => s.Id).Prepend("").ToList(); _sound.Add(Ui.Dim("Play the phone's sound on", true), 8); _sound.Add(Ui.Choice(all.Select(s => s.Name).Prepend("A virtual cable, if there is one"), Math.Max(0, ids.IndexOf(Set.Camera.Speaker)), i => { Set.Camera.Speaker = ids[i]; Set.Save(); Live?.SoundMoved(); Dispatcher.BeginInvoke(Devices); }), 6); }
    }
    public override void Tick()
    {
        var live = Hub.Camera; bool on = Hub.Phone != null; var n = live?.Window.Now; var now = $"{on}{live?.Name}{live?.Window.Mode}{n}{live?.Window.ToApps}{Set.Camera.Mode}"; if (now == _shown) return; _shown = now; _start.IsEnabled = on && live == null; _stop.Show(live != null);
        if (live is { } l)
        {
            if (l.Window.Mode == "mic") { _title.Text = $"Microphone on · {l.Name}"; _text.Text = "The phone's camera is off."; return; }
            _title.Text = $"Webcam on · {l.Name}"; var p = new List<string>(); if (l.Window.Mode == "camera") p.Add("no microphone"); if (n is { W: > 0 } m) { p.Add($"{m.W}×{m.H}"); p.Add($"{m.Fps:0.#} fps"); if (m.Ms is { } ms) p.Add($"~{ms} ms"); } if (l.Window.Facing.Length > 0) p.Add($"{l.Window.Facing} camera"); p.Add(l.Window.ToApps ? $"to “{VirtualCamera.Name}”" : "preview only"); _text.Text = string.Join(" · ", p);
        }
        else if (!on) { _title.Text = "No phone connected"; _text.Text = "Connect a phone to use its camera."; }
        else if (Set.Camera.Mode == "mic") { _title.Text = "Microphone off"; _text.Text = "Starting asks once on the phone. The phone's camera stays off."; }
        else { _title.Text = "Camera off"; _text.Text = "Starting asks once on the phone. The picture goes to the virtual camera and a preview window; switch camera, resolution and rotation there or here."; }
    }
}

/// <summary>A computer and a phone side by side.</summary>
static class Pair
{
    public static UIElement Computer(double w, double h) => new Round { Max = 16, Width = w, Height = h, Padding = new Thickness(6), Child = new Round { Max = 11, Child = Ui.Overline("THIS COMPUTER").Centre().Also(t => t.VerticalAlignment = VerticalAlignment.Center) }.Fill("surface_sunken") }.Fill("phone_shell");
}

/// <summary>The phone as another display of this computer.</summary>
public sealed class ExtensionPage : Page
{
    static readonly (string Name, int W, int H)[] Sizes = [("Fit the phone", 0, 0), ("1920 × 1080", 1920, 1080), ("1600 × 900", 1600, 900), ("1280 × 720", 1280, 720), ("2400 × 1080 (wide)", 2400, 1080)]; const string Driver = "https://github.com/VirtualDrivers/Virtual-Display-Driver/releases";
    readonly TextBlock _title = Ui.Text("", 20, true).Centre(), _text = Ui.Dim("", true).Wrap(true); readonly Button _start, _stop; readonly StackPanel _display = Ui.Col(8); readonly Ui.PhoneArt _art = new(150, 92, "+"); string _shown = "?", _had = "?";
    public ExtensionPage(MainWindow w) : base(w)
    {
        var e = Set.Extension; _text.MaxWidth = 480; _start = Ui.Button("Extend to the phone", "video-display", "primary", Start); _stop = Ui.Button("Disconnect display", "media-playback-stop", "flat", () => { Hub.Send(new() { ["type"] = "extension_stop" }); Hub.Remote.StopExtension(); Win.Toast("Extended display disconnected"); });
        var stage = Ui.Panel("Second screen", null, Ui.Col(14, Ui.Row(14, Pair.Computer(220, 136), _art).Centre(), _title, _text, Ui.Row(8, _start, _stop, Ui.Button("Arrange displays", "preferences-desktop-display", "flat", () => AppHost.Open("ms-settings:display"))).Centre()).At(22, 50, 22, 60));
        var form = Ui.Group("", "", true, Ui.SettingRow("Resolution", "", Ui.Choice(Sizes.Select(s => s.Name), Math.Max(0, Array.FindIndex(Sizes, s => s.W == e.Width)), i => { (_, e.Width, e.Height) = Sizes[i]; Set.Save(); }, 170)), Ui.SettingRow("Orientation", "", Ui.Choice(["Landscape", "Portrait"], e.Portrait ? 1 : 0, i => { e.Portrait = i == 1; Set.Save(); }, 170)), Ui.SettingRow("Refresh rate", "", Ui.Choice(["30 Hz", "60 Hz"], e.Fps >= 60 ? 1 : 0, i => { e.Fps = i == 1 ? 60 : 30; Set.Save(); }, 170)));
        Put(Ui.Col(18, Header("extension", "Extend this desktop onto the phone: drag windows to it like a second display."), Ui.Columns(16, ("*", stage), ("360", Ui.Col(14, Ui.Panel("Display", null, form.At(12, 0, 12, 12)), Ui.Panel("Virtual display", null, _display.At(14, 0, 14, 16)), Ui.Dim("Touch the phone to click, drag and scroll on the extended display; a long press is a right click.", true))))));
    }
    void Start()
    {
        if (Displays.Pick(Set.Extension.Monitor) == null) { Win.Toast("This needs a virtual display first: see the panel on the right"); return; }
        var e = Set.Extension; var (w, h) = e.Portrait && e.Width > 0 ? (e.Height, e.Width) : (e.Width, e.Height); Win.Toast(Hub.Send(new() { ["type"] = "extension_start", ["width"] = w, ["height"] = h, ["portrait"] = e.Portrait, ["fps"] = e.Fps }) ? "Confirm on the phone to use it as a second screen" : "The phone isn't connected");
    }
    void Show(List<Display> others)
    {
        _display.Children.Clear(); var at = Displays.Pick(Set.Extension.Monitor);
        if (at != null) _display.Children.Add(Ui.ListRow(at.Label, at.Virtual ? "A virtual display: takes the phone's size" : "A real monitor: the phone shows a copy of it", "video-display", "good", null, true));
        else { _display.Children.Add(Ui.Alert("Windows can't add a display by itself. It needs a virtual display driver, for example the free Virtual Display Driver. Install it once and it shows up here.")); _display.Add(Ui.Button("Get the driver", "window-new", "soft", () => AppHost.Open(Driver)).Left(), 8); }
        if (others.Count > 0) { var names = others.Select(d => d.Name).Prepend("").ToList(); _display.Add(Ui.Choice(others.Select(d => d.Label).Prepend("The first virtual display"), Math.Max(0, names.IndexOf(Set.Extension.Monitor)), i => { Set.Extension.Monitor = names[i]; Set.Save(); _had = "?"; Dispatcher.BeginInvoke(Tick); }), 8); }
    }
    public override void Tick()
    {
        var others = Displays.All().Where(d => !d.Main).ToList(); var had = string.Join("|", others.Select(d => d.Label)); if (had != _had) { _had = had; Show(others); }
        bool on = Hub.Phone != null; var x = Hub.Remote.Extension; var now = $"{on}{x}{had}{Set.Extension.Monitor}"; if (now == _shown) return; _shown = now; _start.IsEnabled = on && x == null; _stop.Show(x != null); _art.Online = x != null;
        if (x is { } r) { _title.Text = $"Extended · {r.Width} × {r.Height}"; _text.Text = "The phone is a second display. Move windows onto it, or arrange its position in Windows' display settings."; }
        else if (on) { _title.Text = "Not extended"; _text.Text = "Starting asks once on the phone (or opens directly when “Control from computer” is on)."; } else { _title.Text = "No phone connected"; _text.Text = "Connect a phone to extend the desktop onto it."; }
    }
}

/// <summary>One mouse and keyboard for the computer and the phone.</summary>
public sealed class InfinitePage : Page
{
    readonly StackPanel _both = new() { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center }; readonly TextBlock _title = Ui.Text("", 20, true).Centre(), _text = Ui.Dim("", true).Wrap(true); readonly Button _go; string _shown = "?";
    public InfinitePage(MainWindow w) : base(w)
    {
        _text.MaxWidth = 460; _go = Ui.Button("Control the phone now", "input-mouse", "primary", () => Hub.Collab.Switch()).Centre(); Draw();
        var side = Ui.Segments([("Phone on the left", null), ("Phone on the right", null)], Set.CollabRight ? 1 : 0, i => { Set.CollabRight = i == 1; Set.Save(); Draw(); _shown = "?"; Tick(); }).Centre();
        var stage = Ui.Panel("Arrangement", null, Ui.Col(16, _both, side, _title, _text, _go).At(22, 40, 22, 50));
        var how = Ui.Panel("How to switch", null, Ui.Group("", "", true, Ui.SwitchRow("Switch at the screen edge", "Push the pointer against the phone's side for a moment", Set.CollabEdge, v => { Set.CollabEdge = v; Set.Save(); Hub.Collab.Follow(); _shown = "?"; Tick(); }), Ui.SettingRow("Keyboard shortcut", Hub.Collab.Shortcut ? "Win + Alt + P switches either way" : "Win + Alt + P is used by another program", null)).At(12, 0, 12, 12));
        var rows = new StackPanel { Margin = new Thickness(6, 0, 6, 8) }; foreach (var (icon, title, text) in new[] { ("input-mouse", "Pointer", "The whole screen maps onto the phone; a cursor shows on the phone"), ("input-keyboard", "Keyboard", "Typing goes to the focused text field; Esc is Back, Ctrl+V pastes this clipboard"), ("document-send", "Drag and drop", "Drop files on the screen to send them to the phone"), ("go-previous", "Coming back", "Push past the other edge, or Ctrl+Alt+Esc") }) rows.Children.Add(Ui.ListRow(title, text, icon, wrap: true));
        Put(Ui.Col(18, Header("infinite", "Move the pointer off the screen edge to control the phone with this mouse and keyboard."), Ui.Columns(16, ("*", stage), ("360", Ui.Col(14, how, Ui.Panel("While controlling the phone", null, rows), Ui.Alert("The phone needs “Control from computer” turned on (PhoneLink → Computer access) so clicks and typing reach it.", "info"))))));
    }
    void Draw() { _both.Children.Clear(); UIElement pc = Pair.Computer(230, 144), arrow = new Icon(Set.CollabRight ? "go-next" : "go-previous", 26) { Margin = new Thickness(18), Opacity = .6 }, phone = new Ui.PhoneArt(92, 160, "PhoneLink"); foreach (var x in Set.CollabRight ? new[] { pc, arrow, phone } : [phone, arrow, pc]) _both.Children.Add(x); }
    public override void Tick()
    {
        bool on = Hub.Phone != null, live = Hub.Collab.Running; var now = $"{on}{live}"; if (now == _shown) return; _shown = now; _go.IsEnabled = on; _go.Set(live ? "Back to the computer" : "Control the phone now", "input-mouse");
        (_title.Text, _text.Text) = live ? ("Controlling the phone", "Mouse and keyboard are on the phone now.") : on ? ("Ready", Set.CollabEdge ? $"Push the pointer past the {(Set.CollabRight ? "right" : "left")} edge" : "Use the button or Win + Alt + P") : ("No phone connected", "Connect a phone to share this mouse and keyboard with it.");
    }
}
