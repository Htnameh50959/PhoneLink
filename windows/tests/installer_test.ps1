# Installs, starts, updates and removes PhoneLink on a Windows machine meant for testing (it changes the account it runs in).
#   powershell -File installer_test.ps1 <PhoneLink-Setup.exe> <folder for screenshots>
param([string]$Setup, [string]$Shots)
$bad = 0
function Check($ok, $what) { if ($ok) { Write-Host "PASS  $what" } else { Write-Host "FAIL  $what"; $script:bad++ } }
function Shot($name) {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  $r = [System.Windows.Forms.SystemInformation]::VirtualScreen; $b = New-Object System.Drawing.Bitmap $r.Width, $r.Height
  $g = [System.Drawing.Graphics]::FromImage($b)
  try { $g.CopyFromScreen($r.Location, [System.Drawing.Point]::Empty, $r.Size); $b.Save((Join-Path $Shots "$name.png")) } catch { Write-Host "no screenshot: $_" }
}
function Text($window) {
  $all = $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
  ($all | ForEach-Object { $_.Current.Name; $p = $null; if ($_.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$p)) { $p.Current.Value } }) -join "`n"
}
function Windows($id) { [System.Windows.Automation.AutomationElement]::RootElement.FindAll([System.Windows.Automation.TreeScope]::Children, (New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::ProcessIdProperty), $id)) }
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
New-Item -ItemType Directory -Force $Shots | Out-Null
$exe = "$env:LOCALAPPDATA\Programs\PhoneLink\PhoneLink.exe"; $data = "$env:LOCALAPPDATA\PhoneLink"
$start = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\PhoneLink.lnk"; $desk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'PhoneLink.lnk'
$reg = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PhoneLink'; $run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'

$p = Start-Process $Setup '/S' -PassThru -Wait
Check ($p.ExitCode -eq 0 -and (Test-Path $exe)) 'installs without questions'
Check ((Test-Path $start) -and (Test-Path $desk)) 'is in the Start menu and on the desktop'
Check ((Get-ItemProperty $run -ErrorAction SilentlyContinue).PhoneLink -eq "`"$exe`" --tray") 'starts with Windows, so files arrive with the window closed'
function Wall($how) { (Start-Process $exe "--firewall $how" -PassThru -Wait).ExitCode }
Check ((Wall 'check') -ne 0) 'has no firewall rule by itself'
netsh advfirewall firewall add rule name="old block" dir=in action=block program="$exe" | Out-Null
Check ((Wall 'on') -eq 0 -and (Wall 'check') -eq 0) 'can be let through the firewall'
netsh advfirewall firewall show rule name="old block" | Out-Null; Check ($LASTEXITCODE -ne 0) 'and a rule that blocked it is gone'
$r = Get-ItemProperty $reg -ErrorAction SilentlyContinue
Check ($r.DisplayName -eq 'PhoneLink' -and (Get-Item $exe).VersionInfo.ProductVersion.StartsWith($r.DisplayVersion)) "is listed under installed apps ($($r.DisplayVersion))"

$env:PHONELINK_TEST_PORT = '54401'       # these machines have no Bluetooth
Start-Process $start
$text = ''; for ($i = 0; $i -lt 40 -and $text -notmatch 'BTPAIR2'; $i++) {
  Start-Sleep 1; $app = Get-Process PhoneLink -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($app) { $text = (Windows $app.Id | ForEach-Object { Text $_ }) -join "`n" }
}
Start-Sleep 2; Shot 'pairing'
Check ($null -ne $app) 'starts from the Start menu'
Check ($text -match 'BTPAIR2\|AA:BB:CC:DD:EE:FF\|[^|]+\|[0-9a-f]{64}(\r|\n|$)') 'shows a pairing code, without an expiry'
Check ($text -match 'Waiting for the phone') 'and waits for the phone'

# A pretend phone, over the test port: pairs with the code on screen, sends a notification at once, then copies on this computer go to it.
if ($text -match 'BTPAIR2\|([^|]+)\|[^|]+\|([0-9a-f]{64})') {
  $pc = $Matches[1]; $key = [byte[]](0..31 | ForEach-Object { [Convert]::ToByte($Matches[2].Substring($_ * 2, 2), 16) })
  $tcp = New-Object System.Net.Sockets.TcpClient '127.0.0.1', 54401; $tcp.ReceiveTimeout = 8000; $s = $tcp.GetStream()
  $in = New-Object System.IO.StreamReader $s; $out = New-Object System.IO.StreamWriter $s; $out.AutoFlush = $true
  function Hear($type) { try { while ($l = $in.ReadLine()) { $m = $l | ConvertFrom-Json; if ($m.type -eq $type) { return $m } } } catch { } }
  $nonce = (Hear 'auth_challenge').nonce
  $out.Write('{"type":"hello","phone":"Test phone","fingerprint":"' + ('f' * 64) + '","capabilities":["ping"]}' + "`n")
  $out.Write('{"type":"notification","key":"early","app":"Chat","title":"Early bird","text":"Sent on reconnecting"}' + "`n")
  $mac = New-Object System.Security.Cryptography.HMACSHA256 (, $key)
  $proof = -join ($mac.ComputeHash([Text.Encoding]::UTF8.GetBytes("phonelink-auth-v1|$nonce|$pc")) | ForEach-Object { $_.ToString('x2') })
  $out.Write('{"type":"auth_response","v":1,"nonce":"' + $nonce + '","mac":"' + $proof + '"}' + "`n")
  Check ($null -ne (Hear 'auth_ok')) 'a phone pairs with the code'; Start-Sleep 3
  # Without the island: a normal Windows notification.
  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
  function Toasts { ([Windows.UI.Notifications.ToastNotificationManager]::History.GetHistory('PhoneLink') | ForEach-Object { $_.Content.GetXml() }) -join "`n" }
  Shot 'connected'; Check ((Toasts) -match 'Sent on reconnecting') 'what it sent before its key was checked is shown, as a Windows notification'
  $out.Write('{"type":"notification_removed","key":"early"}' + "`n"); Start-Sleep 2; Check ((Toasts) -notmatch 'Sent on reconnecting') 'and goes away when it does on the phone'
  $out.Write('{"type":"notification","key":"full","app":"Chat","title":"Asha <3 & co","text":"Lunch?","canReply":true,"canOpen":true}' + "`n"); Start-Sleep 2; Shot 'notification'
  Check ((Toasts) -match 'Asha &lt;3 &amp; co' -and (Toasts) -match 'hint-inputId="reply"' -and (Toasts) -match 'Open on phone') 'with a reply box and buttons'
  # Do Not Disturb is on on these machines: no banner, so a look at the notification centre (Win+N).
  Add-Type 'using System.Runtime.InteropServices; public static class Keys2 { [DllImport("user32")] public static extern void keybd_event(byte k, byte s, uint f, System.IntPtr e); }'
  foreach ($k in (0x5B, 0), (0x4E, 0), (0x4E, 2), (0x5B, 2)) { [Keys2]::keybd_event($k[0], 0, $k[1], [IntPtr]::Zero) }; Start-Sleep 4; Shot 'notification-centre'
  foreach ($k in (0x1B, 0), (0x1B, 2)) { [Keys2]::keybd_event($k[0], 0, $k[1], [IntPtr]::Zero) }; Start-Sleep 1
  # With an island (a pretend one) it goes there instead.
  $isle = New-Object System.IO.Pipes.NamedPipeServerStream 'staad.Island.notes', 'InOut', 1, 'Byte', 'Asynchronous'; $came = $isle.WaitForConnectionAsync()
  $out.Write('{"type":"notification","key":"isle","app":"Chat","title":"For the island","text":"Hi","canReply":true}' + "`n")
  if ($came.Wait(5000)) {
    $ir = New-Object System.IO.StreamReader $isle; $iw = New-Object System.IO.StreamWriter $isle; $iw.AutoFlush = $true
    $note = $ir.ReadLine() | ConvertFrom-Json; $iw.Write("shown`n"); Start-Sleep 1
    Check ($note.title -eq 'For the island' -and $note.reply -and (Toasts) -notmatch 'For the island') 'with an island running it goes there, and only there'
    $iw.Write("dismiss`n"); $did = Hear 'notification_action'; Check ($did.action -eq 'dismiss' -and $did.key -eq 'isle') 'and its buttons reach the phone'
  } else { Check $false 'with an island running it goes there, and only there' }
  $isle.Dispose()
  $isle = New-Object System.IO.Pipes.NamedPipeServerStream 'staad.Island.notes', 'InOut', 1, 'Byte', 'Asynchronous'; $came = $isle.WaitForConnectionAsync()
  $out.Write('{"type":"notification","key":"refused","app":"Chat","title":"Not on the island","text":"Hi"}' + "`n")
  if ($came.Wait(5000)) { $ir = New-Object System.IO.StreamReader $isle; $ir.ReadLine() | Out-Null; $b = [Text.Encoding]::UTF8.GetBytes("no`n"); $isle.Write($b, 0, $b.Length); $isle.Flush() }
  Start-Sleep 2; $isle.Dispose(); Check ((Toasts) -match 'Not on the island') 'an island that shows none leaves it to Windows'
  # The menu of the taskbar button, and the icon next to the clock
  Start-Process $exe '--do screen' -Wait; Check ($null -ne (Hear 'mirror_request')) 'the taskbar menu reaches the PhoneLink that is running'
  $icon = Get-ChildItem 'HKCU:\Control Panel\NotifyIconSettings' -ErrorAction SilentlyContinue | Where-Object { $_.GetValue('ExecutablePath') -eq $exe }
  if ($icon) { for ($i = 0; $i -lt 10 -and $icon.GetValue('IsPromoted') -ne 1; $i++) { Start-Sleep 1; $icon = Get-Item $icon.PSPath }; Check ($icon.GetValue('IsPromoted') -eq 1) 'its icon is next to the clock' } else { Write-Host 'this Windows keeps no list of icons' }
  Shot 'taskbar'
  Start-Process $exe '--do panel' -Wait; Start-Sleep 3; Shot 'panel'
  $panel = Windows $app.Id | Where-Object { $_.Current.Name -eq 'PhoneLink panel' }; $text = if ($panel) { Text $panel } else { '' }
  Check ($text -match 'Test phone' -and $text -match 'Send files' -and $text -match 'Phone media') 'the quick panel shows the phone, the tiles and its media'
  if ($panel) {
    $tile = $panel.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::NameProperty), 'Find phone'))
    $tile.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); Check ($null -ne (Hear 'ring')) 'and its tiles reach the phone'; $out.Write('{"type":"ring_state","on":false}' + "`n")
  }
  Set-Clipboard 'Copied on the laptop'; Check ((Hear 'clipboard').text -eq 'Copied on the laptop') 'text copied on this computer goes to the phone'
  $pic = New-Object System.Drawing.Bitmap 60, 40; [System.Windows.Forms.Clipboard]::SetImage($pic); Check ((Hear 'clipboard_image').mime -eq 'image/png') 'so do pictures'
  Set-Clipboard 'Tr0ub4dor&3x'; Start-Sleep 1; Set-Clipboard 'After it'; Check ((Hear 'clipboard').text -eq 'After it') 'but nothing that looks like a password'
  # This program offers a copy and then answers nobody (Thread.Sleep and reading $in, unlike Start-Sleep): the phone still gets its answers.
  [System.Windows.Forms.Clipboard]::SetDataObject('From a busy program', $false); [Threading.Thread]::Sleep(1500)
  $out.Write('{"type":"clip_history"}' + "`n"); Check ($null -ne (Hear 'clip_history_reply')) 'a copy from a program that hangs does not hold up PhoneLink'; Set-Clipboard 'Later on'
  # The phone as webcam. It sends one whole picture at the start and then only changes, as some phones do.
  $ff = "$env:TEMP\test-ffmpeg.exe"; $zip = New-Object System.IO.Compression.GZipStream ([IO.File]::OpenRead((Resolve-Path "$PSScriptRoot\..\third_party\ffmpeg.exe.gz"))), ([IO.Compression.CompressionMode]::Decompress)
  $file = [IO.File]::Create($ff); $zip.CopyTo($file); $file.Close(); $zip.Close()
  & $ff -y -loglevel error -f lavfi -i 'color=c=red:size=1280x720:rate=30' -t 40 -pix_fmt yuv420p -c:v libx264 -preset ultrafast -bf 0 -g 9999 -keyint_min 9999 -sc_threshold 0 -x264-params 'aud=1:slices=1' -f h264 "$env:TEMP\cam.h264"
  Check ((Start-Process $exe '--camera on' -PassThru -Wait).ExitCode -eq 0) 'the virtual camera can be added'
  Add-Type @"
using System; using System.IO; using System.Net.Sockets; using System.Text; using System.Threading;
public static class PhoneCam {
  static int Find(byte[] d, int from, int nal) { for (int i = from; i + 3 < d.Length; i++) if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1 && (d[i + 3] & 31) == nal) return i > 0 && d[i - 1] == 0 ? i - 1 : i; return -1; }
  static void Packet(Stream s, int kind, byte[] d, int at, int n) { var h = new byte[] { (byte)(n >> 24), (byte)(n >> 16), (byte)(n >> 8), (byte)n, (byte)kind }; s.Write(h, 0, 5); s.Write(d, at, n); s.Flush(); }
  public static string Answer = ""; static TcpClient c;
  public static void Start(string file, string token) {
    var d = File.ReadAllBytes(file); c = new TcpClient("127.0.0.1", 54318); var s = c.GetStream();
    var q = Encoding.ASCII.GetBytes("POST /api/notifybridge/v1/camera?token=" + token + " HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"); s.Write(q, 0, q.Length);
    var b = new byte[512]; Answer = Encoding.ASCII.GetString(b, 0, s.Read(b, 0, b.Length));
    new Thread(() => { try {
      var info = Encoding.UTF8.GetBytes("{\"w\":1280,\"h\":720,\"facing\":\"back\",\"fps\":30,\"camera\":true,\"mode\":\"both\"}"); Packet(s, 0, info, 0, info.Length);
      int key = Find(d, 0, 5), at = 0; Packet(s, 1, d, 0, key); at = key;
      while (at < d.Length) { int next = Find(d, at + 4, 9); if (next < 0) next = d.Length; Packet(s, 2, d, at, next - at); at = next; Thread.Sleep(33); }
    } catch (Exception) { } }) { IsBackground = true }.Start();
  }
  public static void Stop() { c.Close(); }
}
"@
  $token = 'ab' * 32; $out.Write('{"type":"remote","cmd":"screen","token":"' + $token + '"}' + "`n"); Start-Sleep 1
  try { [PhoneCam]::Start("$env:TEMP\cam.h264", $token) } catch { Write-Host "camera: $_" }
  Check ([PhoneCam]::Answer -match ' 200 ') 'the phone can send its camera'; for ($i = 0; $i -lt 12; $i++) { Start-Sleep 1; $text = (Windows $app.Id | ForEach-Object { Text $_ }) -join "`n"; if ($text -match '1280.720 . [1-9]') { break } }; Shot 'camera'
  Check ($text -match '1280.720 . [1-9][0-9.]* fps') 'and the picture shows, although only the first one is whole'
  # Read as another app would, by the camera's name.
  $shot = "$env:TEMP\cam.rgb"; $cam = Start-Process $ff '-y -loglevel error -f dshow -i "video=PhoneLink Camera" -vf select=gte(n\,20),scale=16:16 -frames:v 1 -pix_fmt rgb24 -f rawvideo', "`"$shot`"" -PassThru -NoNewWindow; if (-not $cam.WaitForExit(20000)) { $cam.Kill() }
  $rgb = if (Test-Path $shot) { [IO.File]::ReadAllBytes($shot) } else { @() }; $mid = 3 * (8 * 16 + 8)
  Check ($rgb.Length -eq 768 -and $rgb[$mid] -gt 180 -and $rgb[$mid + 1] -lt 70) "other apps get it from the virtual camera ($($rgb.Length) bytes, $($rgb[$mid]) $($rgb[$mid + 1]) $($rgb[$mid + 2]))"
  [PhoneCam]::Stop(); Start-Sleep 5; Check ((Start-Process $exe '--camera off' -PassThru -Wait).ExitCode -eq 0) 'and the virtual camera can be taken out'
  # this computer's sound on the phone: a 440 Hz tone, after a second of nothing
  Add-Type @"
using System; using System.IO; using System.Net.Sockets; using System.Text; using System.Threading;
public static class PhoneEar {
  public static string Head = "", Body = ""; public static int Rate, Bytes, Loudest, Crossings; public static double Seconds;
  static void Tone(string file) { using (var w = new BinaryWriter(File.Create(file))) { int n = 48000 * 6; w.Write(Encoding.ASCII.GetBytes("RIFF")); w.Write(36 + n * 2); w.Write(Encoding.ASCII.GetBytes("WAVEfmt ")); w.Write(16); w.Write((short)1); w.Write((short)1); w.Write(48000); w.Write(96000); w.Write((short)2); w.Write((short)16); w.Write(Encoding.ASCII.GetBytes("data")); w.Write(n * 2); for (int i = 0; i < n; i++) w.Write((short)(16000 * Math.Sin(2 * Math.PI * 440 * i / 48000))); } }
  public static void Listen(string token, string wav) {
    var c = new TcpClient("127.0.0.1", 54318); c.ReceiveTimeout = 8000; var s = c.GetStream(); var q = Encoding.ASCII.GetBytes("GET /api/notifybridge/v1/sound?token=" + token + " HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"); s.Write(q, 0, q.Length);
    var h = new StringBuilder(); while (!h.ToString().EndsWith("\r\n\r\n")) { int x = s.ReadByte(); if (x < 0) break; h.Append((char)x); } Head = h.ToString(); var b = new byte[65536]; int n;
    if (!Head.Contains(" 200 ")) { while ((n = s.Read(b, 0, b.Length)) > 0) Body += Encoding.UTF8.GetString(b, 0, n); return; }
    Rate = int.Parse(System.Text.RegularExpressions.Regex.Match(Head, @"X-Sound-Rate: (\d+)").Groups[1].Value);
    var all = new MemoryStream(); var t = System.Diagnostics.Stopwatch.StartNew(); bool playing = false; System.Media.SoundPlayer p = null;
    while (all.Length < Rate * 4 * 4) { if (!playing && t.ElapsedMilliseconds > 1000) { playing = true; Tone(wav); p = new System.Media.SoundPlayer(wav); p.Play(); } n = s.Read(b, 0, b.Length); if (n <= 0) break; all.Write(b, 0, n); }
    Seconds = t.Elapsed.TotalSeconds; Bytes = (int)all.Length; if (p != null) p.Stop(); c.Close(); var d = all.ToArray(); int from = Math.Max(0, d.Length - Rate * 4), was = 0;
    for (int i = from / 4 * 4; i + 1 < d.Length; i += 4) { int v = BitConverter.ToInt16(d, i); Loudest = Math.Max(Loudest, v); if (was < 0 && v >= 0) Crossings++; was = v; }
  }
}
"@
  $out.Write('{"type":"remote","cmd":"screen","token":"' + $token + '"}' + "`n"); Start-Sleep 1
  try { [PhoneEar]::Listen($token, "$env:TEMP\tone.wav") } catch { Write-Host "sound: $_" }
  Write-Host "sound: $(([PhoneEar]::Head -split "`n")[0]) $([PhoneEar]::Body) rate $([PhoneEar]::Rate), $([PhoneEar]::Bytes) bytes in $([PhoneEar]::Seconds) s, loudest $([PhoneEar]::Loudest), $([PhoneEar]::Crossings) Hz"
  if ([PhoneEar]::Head -match ' 200 ') {
    Check ([PhoneEar]::Seconds -gt 3 -and [PhoneEar]::Seconds -lt 6) 'the sound comes as it plays, also while nothing does'
    Check ([PhoneEar]::Loudest -gt 3000 -and [Math]::Abs([PhoneEar]::Crossings - 440) -lt 12) 'and it is what this computer plays'
  } else { Check ([PhoneEar]::Body -match 'no speakers or headphones') 'without speakers it says so' }
  # restarting in the other system: a pretend Linux in the firmware's list, chosen but never started
  Check ((Start-Process $exe '--switch on' -PassThru -Wait).ExitCode -eq 3) 'without a Linux nothing is set up'
  $made = [regex]::Match((bcdedit /copy '{bootmgr}' /d debian | Out-String), '\{[0-9a-f-]{36}\}').Value; Write-Host "firmware entry: $made"
  if ($made) { bcdedit /set $made path '\EFI\debian\shimx64.efi' | Out-Null }
  if ($made -and (bcdedit /enum firmware | Out-String) -match 'debian') {
    Check ((Start-Process $exe '--switch on' -PassThru -Wait).ExitCode -eq 0) 'with a Linux it is'
    schtasks /run /tn '\PhoneLink\Start Linux next time' | Out-Null; Start-Sleep 3; $now = bcdedit /enum '{fwbootmgr}' | Out-String; Write-Host $now
    Check ($now -match "bootsequence\s+$([regex]::Escape($made))") 'and it starts next time, once'
    schtasks /run /tn '\PhoneLink\Start Windows as usual' | Out-Null; Start-Sleep 3
    Check ((bcdedit /enum '{fwbootmgr}' | Out-String) -notmatch 'bootsequence') 'which can be taken back'
    Check ((Start-Process $exe '--switch off' -PassThru -Wait).ExitCode -eq 0 -and -not (Get-ScheduledTask -TaskPath '\PhoneLink\' -ErrorAction SilentlyContinue)) 'turning it off leaves nothing'
  } else { Write-Host 'SKIP  this machine has no firmware list to try the other system with' }
  if ($made) { bcdedit /delete $made | Out-Null }
  try { Get-CimInstance -Namespace root/StandardCimv2 MSFT_NetAdapterPowerManagementSettingData | ForEach-Object { Write-Host "wake: $($_.InterfaceDescription) $($_.WakeOnMagicPacket)" } } catch { Write-Host "wake: $_" }
  # its page for the phone: waking and the other system
  function Press($names) { foreach ($name in $names) {
    $hit = Windows $app.Id | ForEach-Object { $_.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.AndCondition (New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::NameProperty), $name), (New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::IsInvokePatternAvailableProperty), $true))) } | Select-Object -First 1
    $go = $null
    if ($hit -and $hit.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$go)) { $go.Invoke(); Start-Sleep 2 } else { Write-Host "no button: $name" }
  } }
  Press 'Done', 'Remote PC'
  Shot 'remote'; $text = (Windows $app.Id | ForEach-Object { Text $_ }) -join "`n"
  Check ($text -match 'Wake from the phone' -and $text -match 'Restart in Linux') 'Remote PC has waking and the other system'
  # the phone's SMS chats, with a pretend phone that answers over the message link
  Press 'Back (Alt+Left)', "All features $([char]0x203A)", 'Messages'; $sent = $null; $listed = $null; $end = (Get-Date).AddSeconds(50); $pressed = $false
  $now = [DateTimeOffset]::Now.ToUnixTimeMilliseconds()
  while ((Get-Date) -lt $end -and -not ($pressed -and $sent)) {
    if (-not $s.DataAvailable -and $in.Peek() -lt 0) {
      if (-not $pressed -and $listed -and (Get-Date) -gt $listed.AddSeconds(2)) {
        Press 'Asha'; $pressed = $true
      } else { Start-Sleep -Milliseconds 100 }
      if ($shown -and -not $typed) {
        Start-Sleep 1; Shot 'messages'; $typed = $true
        $box = Windows $app.Id | ForEach-Object { $_.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::NameProperty), 'Text message')) } | Select-Object -First 1
        if ($box) { $box.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue('On my way'); Press 'Send' } else { Write-Host 'no box' }
      }
      continue
    }
    $m = $in.ReadLine() | ConvertFrom-Json
    if ($m.type -eq 'api_key_request') { $out.Write('{"type":"api_key","key":"' + ('k' * 64) + '","port":1,"ips":[]}' + "`n") }
    if ($m.type -ne 'phone_api_call') { continue }
    $code = '200 OK'
    $json = switch ($m.route) {
      'sms/threads' { if (-not $listed) { $listed = Get-Date }; '{"threads":[{"id":4,"address":"+919800000001","name":"Asha","text":"Bring the laptop please","date":' + $now + ',"mine":false,"unread":1},{"id":5,"address":"AD-BANK","name":"","text":"Rs 500 paid","date":' + ($now - 90000000) + ',"mine":false,"unread":0}]}' }
      'sms/messages' { $shown = $true; '{"messages":[{"id":1,"text":"Are you coming to the meeting tomorrow? We start at 10:30 and it should take about an hour.","date":' + ($now - 90000000) + ',"mine":false,"failed":false},{"id":2,"text":"Yes, I will be there","date":' + ($now - 80000000) + ',"mine":true,"failed":false},{"id":3,"text":"Bring the laptop please","date":' + $now + ',"mine":false,"failed":false}]}' }
      'sms/send' { $sent = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($m.body)); '{"ok":true}' }
      default { $code = '404 Not Found'; '{"message":"Unknown request"}' }
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes($json); $head = [Text.Encoding]::ASCII.GetBytes("HTTP/1.1 $code`r`nContent-Type: application/json`r`nContent-Length: $($bytes.Length)`r`n`r`n")
    $out.Write('{"type":"phone_api_reply","id":' + $m.id + ',"seq":0,"last":true,"data":"' + [Convert]::ToBase64String($head + $bytes) + '"}' + "`n")
  }
  if (-not $sent) { Shot 'messages-failed' }; Write-Host "chats: listed $listed; $sent"; $said = if ($sent) { $sent | ConvertFrom-Json }; Check ($said.address -eq '+919800000001' -and $said.text -eq 'On my way') 'an SMS chat opens and is answered from here'
  $tcp.Close(); Start-Sleep 1
} else { Check $false 'a phone pairs with the code' }

Set-Content "$data\keep.txt" 'x'; if (-not (Test-Path $run)) { New-Item $run | Out-Null }; Set-ItemProperty $run PhoneLink '"C:\old\PhoneLink.exe" --tray'; Remove-Item $desk
$p = Start-Process $Setup '/S' -PassThru -Wait
Check ($p.ExitCode -eq 0 -and $app.HasExited) 'an update closes the running app'
Check (Test-Path "$data\keep.txt") 'and keeps the settings'
Check ((Get-ItemProperty $run).PhoneLink -eq "`"$exe`" --tray") 'starting with Windows leads to the installed app'
Check (-not (Test-Path $desk)) 'a removed desktop shortcut stays away'
Remove-ItemProperty $run PhoneLink; Start-Process $Setup '/S' -Wait
Check ($null -eq (Get-ItemProperty $run).PhoneLink) 'an update leaves starting with Windows off once it was turned off'
Remove-ItemProperty $reg StartupAsked; Start-Process $Setup '/S' -Wait
Check ((Get-ItemProperty $run).PhoneLink -eq "`"$exe`" --tray") 'an update from before it was offered turns it on'
# A question must outlast newer cards, and be there with the window closed.
$env:PHONELINK_TEST_PORT = '54401'; Start-Process $exe '--tray --test-cards'; Start-Sleep 8
$app = Get-Process PhoneLink -ErrorAction SilentlyContinue | Select-Object -First 1
$text = (Windows $app.Id | ForEach-Object { Text $_ }) -join "`n"; Shot 'question'
Check ($text -match 'wants to send you a file' -and $text -match 'Accept') 'the question about a file stays under a burst of notifications'
$accept = Windows $app.Id | ForEach-Object { $_.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (New-Object System.Windows.Automation.PropertyCondition ([System.Windows.Automation.AutomationElement]::NameProperty), 'Accept')) } | Select-Object -First 1
$at = $accept.Current.BoundingRectangle; Check ($at.Top -gt 100 -and $at.Bottom -lt [System.Windows.Forms.SystemInformation]::VirtualScreen.Height) "in full view (Accept at $($at.Top) to $($at.Bottom))"
Check ((Get-Content "$data\log.txt" -Raw) -notmatch 'test question: ') 'and nobody answered it but the person'
Check ($text -match 'Not sent') 'a failed transfer is shown with the window closed'
Wall 'off' | Out-Null; Check ((Wall 'check') -ne 0) 'the firewall rule can be taken out again'
$app | Stop-Process -Force; Start-Sleep 1

Start-Process "$env:LOCALAPPDATA\Programs\PhoneLink\Uninstall.exe" '/S' -Wait
for ($i = 0; $i -lt 20 -and (Test-Path (Split-Path $exe)); $i++) { Start-Sleep 1 }       # it goes on as a copy of itself
Check (-not (Test-Path (Split-Path $exe)) -and -not (Test-Path $start) -and -not (Test-Path $reg)) 'uninstalling removes it'
Check ($null -eq (Get-ItemProperty $run).PhoneLink) 'also from starting with Windows'
Check (Test-Path "$data\keep.txt") 'and leaves the settings unless asked'
Copy-Item "$data\log.txt" $Shots -ErrorAction SilentlyContinue; Get-Content "$data\log.txt" -ErrorAction SilentlyContinue
if ($bad) { Write-Host "installer: $bad FAILED" } else { Write-Host 'installer: all passed' }
exit $bad
