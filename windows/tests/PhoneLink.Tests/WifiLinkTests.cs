// The Wi-Fi link's handshake and frames, against the file that Linux and the phone are checked against
// too (tests/vectors), and a listener for wifi_test.py to call.
using System.Net;
using System.Text.Json.Nodes;
using PhoneLink.Core;

static class WifiLinkTests
{
    static readonly byte[] Key = Enumerable.Range(0, 32).Select(i => (byte)i).ToArray(), Secret = Enumerable.Repeat((byte)'s', 32).ToArray();

    static string Vectors()
    {
        for (var d = new DirectoryInfo(AppContext.BaseDirectory); d != null; d = d.Parent)
            if (Directory.Exists(Path.Combine(d.FullName, "tests", "vectors"))) return Path.Combine(d.FullName, "tests", "vectors");
        throw new DirectoryNotFoundException("tests/vectors");
    }

    static bool Refuses(Action a) { try { a(); return false; } catch (RelayCrypto.Refused) { return true; } }

    public static void Vectors(Action<bool, string> check)
    {
        foreach (var (file, name, purpose) in new[] { ("relay.json", "relay", RelayCrypto.Purpose.Relay), ("wifi_link.json", "lan", RelayCrypto.Purpose.Lan), ("wifi_link.json", "pair", RelayCrypto.Purpose.Pair) })
        {
            var v = JsonNode.Parse(File.ReadAllText(Path.Combine(Vectors(), file)))![name]!.AsObject(); var key = Convert.FromHexString(v.Str("key"));
            RelayCrypto.Handshake New() => new(k => k == v.Str("kid") ? key : null, purpose, (Convert.FromBase64String(v.Str("pc_private")), v.Str("pc_nonce")));
            string Hello(string nonce) => new JsonObject { ["kid"] = v.Str("kid"), ["nonce"] = nonce, ["pub"] = v.Str("phone_pub") }.ToJsonString();
            string Proof(string mac, string reveal) => new JsonObject { ["mac"] = mac, ["reveal"] = reveal }.ToJsonString();
            check(RelayCrypto.KeyId(key, purpose) == v.Str("kid"), $"{name}: the key's name");
            var h = New(); var answer = JsonNode.Parse(h.Answer(Hello(v.Str("phone_nonce"))))!.AsObject();
            check(answer.Str("nonce") == v.Str("pc_nonce") && answer.Str("pub") == v.Str("pc_pub") && answer.Str("mac") == v.Str("pc_proof"), $"{name}: our answer and proof");
            var box = h.Finish(Proof(v.Str("phone_proof"), v.Str("reveal")));
            check(v["frames_to_pc"]!.AsArray().All(f => Convert.ToHexStringLower(box.Open(Convert.FromHexString((string)f![1]!))) == (string)f[0]!), $"{name}: the phone's frames open");
            check(v["frames_to_phone"]!.AsArray().All(f => Convert.ToHexStringLower(box.Seal(Convert.FromHexString((string)f![0]!))) == (string)f[1]!), $"{name}: our frames");
            check(h.Number == (name == "pair" ? v.Str("number") : ""), $"{name}: the six digits only when pairing");
            check(Refuses(() => { var x = New(); x.Answer(Hello(v.Str("phone_nonce"))); x.Finish(Proof(v.Str("pc_proof"), v.Str("reveal"))); }), $"{name}: our own proof sent back is refused");
            check(Refuses(() => New().Finish(Proof("", ""))), $"{name}: a proof before the hello is refused");
            if (name == "pair") check(Refuses(() => { var x = New(); x.Answer(Hello(v.Str("phone_nonce"))); x.Finish(Proof(v.Str("phone_proof"), Convert.ToBase64String(Key))); }), "pair: another number than promised is refused");
        }
    }

    /// <summary>"lan": lets in the test keys and says every message back.</summary>
    public static void Listen()
    {
        void Say(string t) { lock (Key) Console.WriteLine(t); }
        using var door = new LanDoor(t => Say("log " + t), kid =>
            kid == RelayCrypto.KeyId(Key, RelayCrypto.Purpose.Lan) ? (Key, RelayCrypto.Purpose.Lan, "pixel") :
            kid == RelayCrypto.KeyId(Secret, RelayCrypto.Purpose.Pair) ? (Secret, RelayCrypto.Purpose.Pair, "new") : null,
            async (wire, who, opening, shake) =>
            {
                Say($"in {who} {opening.Str("open")} {shake.Number}");
                while (await wire.ReadMessage() is { } m) await wire.SendMessage(m);
                Say("out");
            }, 1);
        door.Start(IPAddress.Loopback, 0); Say($"port {door.Port}"); Console.ReadLine();
    }

    /// <summary>"near": the app's own link for a phone on the same Wi-Fi, from the door to its messages.</summary>
    public static void Near()
    {
        void Say(string t) { lock (Key) Console.WriteLine(t); }
        var who = new RelayKey(new string('f', 64), "11:22:33:44:55:66", "Pixel", Key); var trust = new Trust(Path.Combine(Directory.CreateTempSubdirectory().FullName, "trust.json"), () => null);
        using var relay = new Relay(t => Say("log " + t), () => 0, () => [who]);
        relay.Opened = (k, stream, lan) => new Thread(() =>
        {
            var p = new PhoneConnection(stream, k.Address, k.Name, trust, t => Say("log " + t), true, lan); p.Message += (_, m) => Say("message " + m.ToJsonString());
            p.Ready += x => { Say($"ready {x.Name} lan={x.Lan} far={x.Far} {x.Fingerprint}"); x.Send(new() { ["type"] = "pc_hello", ["os"] = "windows" }); if (x.Send(new() { ["type"] = "p2p_offer" })) Say("message leaked"); };
            Say("ended " + p.Run()); p.Dispose();
        }) { IsBackground = true }.Start();
        relay.Changed += () => Say($"use {relay.InUse}");
        using var door = new LanDoor(t => Say("log " + t), kid => kid == RelayCrypto.KeyId(Key, RelayCrypto.Purpose.Lan) ? (Key, RelayCrypto.Purpose.Lan, who) : null, (w, k, opening, _) => relay.Near(w, (RelayKey)k, opening));
        door.Start(IPAddress.Loopback, 0); Say($"port {door.Port}");
        while (Console.ReadLine() is { } line) if (line == "forget") relay.HangUp(who.Fingerprint);
    }
}
