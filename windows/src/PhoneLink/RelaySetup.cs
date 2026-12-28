using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using WinCommon;

namespace PhoneLinkApp;

/// <summary>Puts the relay (cloudflare/relay-worker) into the person's own Cloudflare account, with Cloudflare's own tool.
/// Each computer gets a relay of its own: one relay holds one computer.</summary>
public static class RelaySetup
{
    const string Tool = "npx --yes wrangler@4.176.2";
    /// <returns>What went wrong, or empty. The address and token are then in the settings.</returns>
    public static async Task<string> Run(Settings s, Action<string> say)
    {
        var dir = Path.Combine(AppHost.DataDir, "relay"); Directory.CreateDirectory(dir); var name = "phonelink-relay-" + Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(s.Fingerprint)))[..8];
        File.WriteAllText(Path.Combine(dir, "worker.js"), Resource("worker.js")); File.WriteAllText(Path.Combine(dir, "wrangler.toml"), Resource("wrangler.toml").Replace("name = \"phonelink-relay\"", $"name = \"{name}\""));
        if ((await Do(dir, "npx --version")).Code != 0) return "Cloudflare's tool needs Node.js. Install it from nodejs.org, then try again.";
        say("Asking Cloudflare… (the first time takes a minute)"); var who = await Do(dir, Tool + " whoami");
        if (who.Code != 0 || who.Text.Contains("not authenticated", StringComparison.OrdinalIgnoreCase)) { say("Log in to Cloudflare in your browser and allow access"); var login = await Do(dir, Tool + " login"); if (login.Code != 0) return Last(login.Text); }
        say("Setting up the relay…"); var up = await Do(dir, Tool + " deploy"); if (up.Code != 0) return Last(up.Text);
        var url = Regex.Match(up.Text, $@"https://{name}\.[a-z0-9-]+\.workers\.dev").Value; if (url.Length == 0) return "Cloudflare gave no address. Open your Cloudflare dashboard once under Workers, choose a workers.dev name, then try again.";
        var token = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(32)); var put = await Do(dir, Tool + " secret put PC_TOKEN", token); if (put.Code != 0) return Last(put.Text);      // through a pipe: never in a command line
        (s.RelayUrl, s.RelayToken) = (url, token); s.Save(); return "";
    }
    static string Resource(string n) { using var r = new StreamReader(typeof(RelaySetup).Assembly.GetManifestResourceStream(n)!); return r.ReadToEnd(); }
    static string Last(string text) { AppHost.Log("relay setup: " + text); return Regex.Replace(text, @"\x1b\[[0-9;]*m", "").Split('\n').Select(l => l.Trim()).LastOrDefault(l => l.Contains("ERROR", StringComparison.OrdinalIgnoreCase)) ?? "Cloudflare's tool stopped. The log says why."; }
    static async Task<(int Code, string Text)> Do(string dir, string command, string? type = null)
    {
        try
        {
            var i = new ProcessStartInfo("cmd.exe", "/d /c " + command) { WorkingDirectory = dir, UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8 };
            i.Environment["WRANGLER_HIDE_BANNER"] = "true"; i.Environment["WRANGLER_SEND_METRICS"] = "false"; using var p = Process.Start(i)!; using var late = new CancellationTokenSource(TimeSpan.FromMinutes(5));
            if (type != null) await p.StandardInput.WriteAsync(type); p.StandardInput.Close(); var o = p.StandardOutput.ReadToEndAsync(late.Token); var e = p.StandardError.ReadToEndAsync(late.Token);
            try { await p.WaitForExitAsync(late.Token); return (p.ExitCode, await o + await e); } catch (OperationCanceledException) { p.Kill(true); return (1, "ERROR It took too long. Try again."); }
        }
        catch (Exception e) when (e is System.ComponentModel.Win32Exception or IOException) { return (1, "ERROR " + e.Message); }
    }
}
