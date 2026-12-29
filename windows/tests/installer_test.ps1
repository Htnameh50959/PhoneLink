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

Set-Content "$data\keep.txt" 'x'; if (-not (Test-Path $run)) { New-Item $run | Out-Null }; Set-ItemProperty $run PhoneLink '"C:\old\PhoneLink.exe" --tray'; Remove-Item $desk
$p = Start-Process $Setup '/S' -PassThru -Wait
Check ($p.ExitCode -eq 0 -and $app.HasExited) 'an update closes the running app'
Check (Test-Path "$data\keep.txt") 'and keeps the settings'
Check ((Get-ItemProperty $run).PhoneLink -eq "`"$exe`" --tray") 'starting with Windows leads to the installed app'
Check (-not (Test-Path $desk)) 'a removed desktop shortcut stays away'

Start-Process "$env:LOCALAPPDATA\Programs\PhoneLink\Uninstall.exe" '/S' -Wait
for ($i = 0; $i -lt 20 -and (Test-Path (Split-Path $exe)); $i++) { Start-Sleep 1 }       # it goes on as a copy of itself
Check (-not (Test-Path (Split-Path $exe)) -and -not (Test-Path $start) -and -not (Test-Path $reg)) 'uninstalling removes it'
Check ($null -eq (Get-ItemProperty $run).PhoneLink) 'also from starting with Windows'
Check (Test-Path "$data\keep.txt") 'and leaves the settings unless asked'
Copy-Item "$data\log.txt" $Shots -ErrorAction SilentlyContinue; Get-Content "$data\log.txt" -ErrorAction SilentlyContinue
if ($bad) { Write-Host "installer: $bad FAILED" } else { Write-Host 'installer: all passed' }
exit $bad
