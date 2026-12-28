namespace PhoneLink.Core;

/// <summary>How good a phone's link is, from pings every ten seconds and nothing else.
/// An idle Bluetooth link sleeps between packets: 200 to 400 ms is healthy, so only more than that counts against it.</summary>
public sealed class LinkQuality(Func<double> clock)
{
    public const int Every = 10; const int Window = 12;
    readonly double _since = clock(); double _heard = clock(); readonly List<double> _trips = []; readonly Dictionary<long, double> _sent = []; readonly Queue<bool> _last = []; long _seq; int _lost => _last.Count(ok => !ok); int _answered => _last.Count(ok => ok);
    public sealed record Verdict(int? Score, string Label, string Tone, int? Trip, int? Jitter, int Samples, int Lost, int Quiet, List<string> Why);

    public void Heard() => _heard = clock();
    /// <summary>Call for every ping sent; returns its number.</summary>
    public long Sent() { Expire(); _sent[++_seq] = clock(); return _seq; }
    public void Answered(long seq) { if (!_sent.Remove(seq, out var at)) return; _trips.Add(clock() - at); if (_trips.Count > Window) _trips.RemoveAt(0); Count(true); }
    void Count(bool ok) { _last.Enqueue(ok); if (_last.Count > Window) _last.Dequeue(); }
    void Expire() { foreach (var seq in _sent.Where(x => clock() - x.Value > 6).Select(x => x.Key).ToList()) { _sent.Remove(seq); Count(false); } }
    public Verdict Now(int drops)
    {
        Expire(); int quiet = (int)(clock() - _heard); var why = new List<string>();
        if (_trips.Count == 0) return quiet > 90 ? new(10, "Stalled", "error", null, null, 0, _lost, quiet, [$"Nothing heard from the phone for {quiet} s"]) : new(null, "Measuring…", "off", null, null, 0, _lost, quiet, ["Waiting for the first round trip"]);
        var s = _trips.Order().ToList(); int trip = (int)Math.Round((s[(s.Count - 1) / 2] + s[s.Count / 2]) * 500); double mean = _trips.Average(); int? jitter = _trips.Count < 2 ? null : (int)Math.Round(Math.Sqrt(_trips.Average(t => (t - mean) * (t - mean))) * 1000);
        double v = 100;
        if (trip > 400) { v -= Math.Min(40, (trip - 400) / 20.0); if (trip > 800) why.Add($"High latency ({trip} ms)"); }
        if (jitter > 250) { v -= Math.Min(15, (jitter.Value - 250) / 20.0); why.Add($"Unsteady latency (±{jitter} ms)"); }
        if (_lost > 0) { v -= Math.Min(40, 80.0 * _lost / (_lost + _answered)); why.Add($"{_lost} of the last {_lost + _answered} pings went unanswered"); }
        if (quiet > 45) { v -= Math.Min(30, (quiet - 45) / 2.0); why.Add($"Quiet for {quiet} s"); }
        if (drops > 0) { v -= Math.Min(25, drops * 8); why.Add($"{drops} drop{(drops == 1 ? "" : "s")} in the last hour"); }
        int score = (int)Math.Round(Math.Clamp(v, 0, 100)); var (label, tone) = score switch { >= 85 => ("Excellent", "good"), >= 65 => ("Good", "good"), >= 40 => ("Fair", "warn"), _ => ("Poor", "error") };
        if (why.Count == 0) why.Add($"{trip} ms there and back, nothing lost"); return new(score, label, tone, trip, jitter, _trips.Count, _lost, quiet, why);
    }
}
