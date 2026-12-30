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
  Set-Clipboard 'Copied on the laptop'; Check ((Hear 'clipboard').text -eq 'Copied on the laptop') 'text copied on this computer goes to the phone'
  $pic = New-Object System.Drawing.Bitmap 60, 40; [System.Windows.Forms.Clipboard]::SetImage($pic); Check ((Hear 'clipboard_image').mime -eq 'image/png') 'so do pictures'
  Set-Clipboard 'Tr0ub4dor&3x'; Start-Sleep 1; Set-Clipboard 'After it'; Check ((Hear 'clipboard').text -eq 'After it') 'but nothing that looks like a password'
  # This program offers a copy and then answers nobody (Thread.Sleep and reading $in, unlike Start-Sleep): the phone still gets its answers.
  [System.Windows.Forms.Clipboard]::SetDataObject('From a busy program', $false); [Threading.Thread]::Sleep(1500)
  $out.Write('{"type":"clip_history"}' + "`n"); Check ($null -ne (Hear 'clip_history_reply')) 'a copy from a program that hangs does not hold up PhoneLink'; Set-Clipboard 'Later on'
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
