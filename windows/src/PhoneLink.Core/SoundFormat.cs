using System.Buffers.Binary;
using System.Runtime.InteropServices;

namespace PhoneLink.Core;

public static class SoundFormat
{
    /// <summary>Whatever Windows mixes in, as 16-bit stereo: the first two channels, or one twice.</summary>
    public static byte[] Stereo16(ReadOnlySpan<byte> from, int channels, int bits, bool real)
    {
        int one = bits / 8, frame = one * channels; if (frame == 0) return []; int n = from.Length / frame; var to = new byte[n * 4];
        for (int i = 0; i < n; i++) for (int side = 0; side < 2; side++)
            {
                var x = from.Slice(i * frame + Math.Min(side, channels - 1) * one, one);
                short v = real && bits == 32 ? (short)(Math.Clamp(MemoryMarshal.Read<float>(x), -1f, 1f) * short.MaxValue) : bits >= 16 ? BinaryPrimitives.ReadInt16LittleEndian(x[(one - 2)..]) : (short)((x[0] - 128) << 8);
                BinaryPrimitives.WriteInt16LittleEndian(to.AsSpan(i * 4 + side * 2), v);
            }
        return to;
    }
}
