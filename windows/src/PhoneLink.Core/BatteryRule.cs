namespace PhoneLink.Core;

/// <summary>When a battery is worth a message: once when it gets low, once when it is full. The same rule as BatteryRule.java and battery_rule.py.</summary>
public sealed class BatteryRule
{
    public const int Low = 20, Full = 100;
    bool _saidLow, _saidFull;
    /// <summary>"low", "full", or null for nothing new.</summary>
    public string? Next(int percent, bool charging)
    {
        if (percent is < 0 or > 100) return null;
        if (charging || percent > Low + 5) _saidLow = false;
        if (!charging || percent < Full - 5) _saidFull = false;
        if (!charging && percent <= Low && !_saidLow) { _saidLow = true; return "low"; }
        if (charging && percent >= Full && !_saidFull) { _saidFull = true; return "full"; }
        return null;
    }
}
