using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using QRCoder;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>Shows a code that gives the phone its key, and says when the phone has used it.</summary>
public sealed class PairingDialog : Dialog
{
    readonly Hub _hub; readonly Border _say = new(); readonly Image _qr = new() { Width = 220, Height = 220 }; readonly TextBox _code = new() { FontFamily = Ui.Mono, FontSize = 10.5, TextAlignment = TextAlignment.Center }; readonly TextBlock _left = Ui.Dim("", true).Wrap(true); readonly StackPanel _show; readonly Button _copy;
    readonly DispatcherTimer _tick = new() { Interval = TimeSpan.FromSeconds(1) }; string _said = "";
    public PairingDialog(MainWindow w) : base(w, 460)
    {
        _hub = w.Hub; _code.SetResourceReference(StyleProperty, "plainText"); RenderOptions.SetBitmapScalingMode(_qr, BitmapScalingMode.NearestNeighbor);
        Body.Add(Ui.HueIcon("phone", "blue", 52, 24).Centre()); Body.Add(Ui.Text("Pair with PhoneLink", 23, true).Centre(), 10); Body.Add(Ui.Dim("One scan gives the phone its key", size: 14).Centre(), 2); Body.Add(_say, 14);
        _show = Ui.Col(12, new Round { Max = 18, Padding = new Thickness(12), Background = Brushes.White, Child = _qr }.Centre(),
            Ui.Dim("Turn on Bluetooth on both. In PhoneLink on the phone choose “Add a computer → Scan a computer QR code”, or type the code below, and accept the Bluetooth pairing on both. If Windows asks about the firewall, allow private networks, or files and screens can't get through.", true),
            new Round { Max = 14, Padding = new Thickness(10), Child = _code }.Fill("surface_sunken"), _left); Body.Add(_show, 14);
        _copy = Ui.Button("Copy code", "edit-copy", "soft", () => _hub.CopyHere(_code.Text, "Pairing code copied")); Body.Add(Ui.Row(8, _copy, Ui.Button("New code", "view-refresh", "soft", New)).Centre(), 14);
        Body.Add(Ui.Row(8, Ui.Button("Bluetooth settings", null, "", () => AppHost.Open("ms-settings:bluetooth")), Ui.Button("Done", null, "primary", Close)).Centre(), 8);
        _tick.Tick += (_, _) => Tick(); Closed += (_, _) => { _tick.Stop(); }; New();        // the code goes on working: the phone may still be busy with the Bluetooth pairing
    }
    void Say(string text, string tone) { if (text == _said) return; _said = text; _say.Child = Ui.Alert(text, tone); }
    void New()
    {
        try
        {
            _hub.Refused = ""; var text = _hub.Trust.NewCode(Environment.MachineName, TimeSpan.FromMinutes(15)); _code.Text = text;
            using var g = new QRCodeGenerator(); using var d = g.CreateQrCode(text, QRCodeGenerator.ECCLevel.M); var b = new BitmapImage(); b.BeginInit(); b.CacheOption = BitmapCacheOption.OnLoad; b.StreamSource = new MemoryStream(new PngByteQRCode(d).GetGraphic(8)); b.EndInit(); _qr.Source = b;
            _show.Show(true); _copy.IsEnabled = true; _tick.Start(); Tick();
        }
        catch (InvalidOperationException e) { _show.Show(false); _copy.IsEnabled = false; Say(e.Message, "error"); }
    }
    void Tick()
    {
        var left = _hub.Trust.CodeLeft;        // first: a phone may use the code between these two lines
        if (_hub.Trust.CodeUsedBy is { } a) { var name = (_hub.Phones.FirstOrDefault(p => p.Address == a)?.Name ?? _hub.Trust.Phones.FirstOrDefault(p => p.Address == a)?.Name) is { Length: > 0 } n ? n : "The phone"; _tick.Stop(); _show.Show(false); _copy.IsEnabled = false; Say($"{name} is paired. From now on it connects by itself.", "info"); return; }
        if (left <= TimeSpan.Zero) { _tick.Stop(); _show.Show(false); _copy.IsEnabled = false; Say("This code expired before a phone used it. Press New code to start again.", "warn"); return; }
        if (_hub.BluetoothProblem.Length > 0) Say($"The phone can't reach this PC yet. {_hub.BluetoothProblem}", "error");
        else if (_hub.Refused.Length > 0) Say($"{_hub.Refused} tried to connect with an old key. On the phone, choose “Add a computer” and scan this code.", "warn");
        else Say("Waiting for the phone to scan this code.", "info");
        _left.Text = $"Waiting for the phone · {left:m\\:ss} until this code expires";
    }
}
