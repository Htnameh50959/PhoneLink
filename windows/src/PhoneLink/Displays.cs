using System.Runtime.InteropServices;
using WinCommon;
using Forms = System.Windows.Forms;

namespace PhoneLinkApp;

public sealed record Display(string Name, string Card, bool Virtual, bool Main) { public string Label => $"{Name.TrimStart('\\', '.')} · {Card}"; }

/// <summary>This computer's displays. Windows can't make up a display by itself: a second screen on the phone needs a virtual one, from a driver.</summary>
public static class Displays
{
    static readonly string[] Drivers = ["virtual", "indirect", "idd", "parsec", "usbmmidd", "spacedesk", "superdisplay"];
    public static List<Display> All()
    {
        var all = new List<Display>(); var d = new DEVICE { cb = Marshal.SizeOf<DEVICE>() };
        for (uint i = 0; EnumDisplayDevices(null, i, ref d, 0); i++) if ((d.Flags & 1) != 0) all.Add(new(d.Name, d.Text, Drivers.Any(x => d.Text.Contains(x, StringComparison.OrdinalIgnoreCase)), (d.Flags & 4) != 0));
        return all;
    }
    /// <param name="chosen">A display's name, or empty for the first virtual one. Never the main display: that is what Remote control shows.</param>
    public static Display? Pick(string chosen) { var all = All().Where(d => !d.Main).ToList(); return chosen.Length > 0 ? all.Find(d => d.Name == chosen) : all.Find(d => d.Virtual); }
    public static System.Drawing.Rectangle Bounds(Display d) { var m = new MODE { Size = (ushort)Marshal.SizeOf<MODE>() }; return EnumDisplaySettings(d.Name, -1, ref m) ? new(m.X, m.Y, (int)m.Width, (int)m.Height) : Forms.Screen.AllScreens.FirstOrDefault(s => s.DeviceName == d.Name)?.Bounds ?? default; }
    /// <summary>Gives a virtual display the phone's size, or the nearest one it has. A real monitor is left as it is.</summary>
    public static void Shape(Display d, int w, int h)
    {
        if (!d.Virtual || Bounds(d) is var now && now.Width == w && now.Height == h) return; var modes = new List<MODE>(); var m = new MODE { Size = (ushort)Marshal.SizeOf<MODE>() }; for (int i = 0; EnumDisplaySettings(d.Name, i, ref m); i++) modes.Add(m);
        if (modes.Count == 0) return; double Off(MODE x) => Math.Abs(Math.Log((double)x.Width / x.Height / ((double)w / h))) * 4 + Math.Abs(Math.Log((double)x.Width / w)); var best = modes.MinBy(Off); best.Fields = 0x180000;      // only the size
        int r = ChangeDisplaySettingsEx(d.Name, ref best, 0, 0, 0); AppHost.Log($"second screen: {best.Width}x{best.Height} for {w}x{h}{(r == 0 ? "" : $", refused ({r})")}");
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct DEVICE { public int cb; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string Name; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Text; public uint Flags; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Id; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Key; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct MODE
    {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string Device; public ushort Spec, Driver, Size, Extra; public uint Fields; public int X, Y; public uint Orientation, FixedOutput; public short Color, Duplex, YRes, TT, Collate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string Form; public ushort LogPixels; public uint Bits, Width, Height, Flags, Hz, I1, I2, I3, I4, I5, I6, I7, I8;
    }
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern bool EnumDisplayDevices(string? dev, uint i, ref DEVICE d, uint flags);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern bool EnumDisplaySettings(string dev, int mode, ref MODE m);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern int ChangeDisplaySettingsEx(string dev, ref MODE m, nint h, uint flags, nint p);
}
