namespace PhoneLink.Core;

/// <summary>How good this screen looks over the internet: it starts modest, climbs a step at a time while pictures
/// leave quickly, and steps down at once when they hold each other up (desktop/screen_quality.py).</summary>
public sealed class ScreenQuality(bool fast = false, Func<double>? clock = null)
{
    /// <param name="Width">0: the screen's own.</param>
    /// <param name="Full">Full colour, so coloured text stays sharp.</param>
    public readonly record struct Level(int Width, int Jpeg, bool Full, int Fps);
    static readonly Level[] Hd = [new(960, 45, false, 8), new(1280, 55, false, 8), new(1280, 65, false, 12), new(1600, 75, false, 15), new(0, 82, false, 20), new(0, 92, true, 24)];
    static readonly Level[] Fast = [new(960, 45, false, 8), new(960, 55, false, 15), new(1280, 60, false, 24)];
    const double Climb = 3, Easy = .4, Hard = 1.5, Stuck = 1, Retry = 10, MaxRetry = 120;
    readonly Level[] _levels = fast ? Fast : Hd; readonly Func<double> _clock = clock ?? (() => Environment.TickCount64 / 1000.0);
    readonly List<double> _recent = []; readonly Dictionary<int, (double Until, double Pause)> _wait = []; double _since = double.NaN; int _at = fast ? 0 : 1;
    public Level Now => _levels[_at];

    /// <summary>A picture took this long to send. True when the level changed.</summary>
    public bool Sent(double took)
    {
        double now = _clock(), gap = 1.0 / Now.Fps; if (double.IsNaN(_since)) _since = now; _recent.Add(took); if (_recent.Count > 3) _recent.RemoveAt(0);
        if (took > Stuck || _recent.Count == 3 && _recent.Average() > Hard * gap)
        {
            _since = now; if (_at == 0) return false;
            double pause = _wait.TryGetValue(_at, out var w) ? w.Pause : Retry; _wait[_at] = (now + pause, Math.Min(pause * 2, MaxRetry)); return Go(_at - 1, now);
        }
        if (took > Easy * gap) { _since = now; return false; }
        if (now - _since < Climb || _recent.Count < 3 || _at + 1 >= _levels.Length || _wait.TryGetValue(_at + 1, out var n) && now < n.Until) return false;
        return Go(_at + 1, now);
    }
    bool Go(int level, double now) { _at = level; _recent.Clear(); _since = now; return true; }
}
