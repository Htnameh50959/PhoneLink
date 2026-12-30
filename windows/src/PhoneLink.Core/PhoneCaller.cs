namespace PhoneLink.Core;

/// <summary>When to call paired phones that aren't here, the way headphones call a phone when switched on.</summary>
/// <remarks>The phone app rests while no computer is near, and starts again when this computer's Bluetooth link comes
/// up. The same rules as desktop/phone_caller.py. Times are in milliseconds.</remarks>
public sealed class PhoneCaller(Func<IEnumerable<string>> phones, Func<IEnumerable<string>> connected, Func<string, Func<bool>, bool> ring)
{
    public const long Soon = 30_000, Later = 120_000, SoonFor = 300_000, NotWanted = 600_000;
    long _soonUntil = long.MinValue;
    readonly Dictionary<string, long> _next = [];
    HashSet<string> _here = [];

    HashSet<string> Here() => [.. connected().Select(a => a.ToUpperInvariant())];

    /// <summary>The computer just started or woke up: call at once, and often for a while.</summary>
    public void Hurry(long now) { _soonUntil = now + SoonFor; _next.Clear(); }

    /// <summary>Calls whoever is due. True when a phone was reached.</summary>
    public bool Tick(long now)
    {
        var here = Here(); bool any = false;
        foreach (var left in _here.Except(here)) { _soonUntil = now + SoonFor; _next[left] = now + Soon; }      // it tries by itself first
        _here = here;
        foreach (var a in phones().Select(a => a.ToUpperInvariant()).Distinct().Except(here).Order().ToList())
        {
            if (_next.TryGetValue(a, out var at) && now < at) continue;
            bool reached = ring(a, () => !Here().Contains(a)); any |= reached;
            // Reached but it didn't come: "Disconnect" was tapped there, or PhoneLink isn't on it
            _next[a] = now + (reached && !Here().Contains(a) ? NotWanted : now < _soonUntil ? Soon : Later);
        }
        return any;
    }
}
