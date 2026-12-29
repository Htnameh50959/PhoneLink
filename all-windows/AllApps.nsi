; AllApps-Setup.exe: installs PhoneLink, Island and Laptop Gestures in one go, for the current user.
; It carries each app's own setup program and runs them one after another without questions, so every app
; updates and uninstalls (Settings > Apps) as if it had been installed by itself.
; Built by .github/workflows/all-windows.yml from the installers in apps.txt. /S installs all three silently; the exit code is 1 if one of them failed.
Unicode true
!include MUI2.nsh
!include x64.nsh
!include WinVer.nsh
!include LogicLib.nsh
!include Sections.nsh

!ifndef APPS
  !define APPS "apps"
!endif
!ifndef OUT
  !define OUT "dist\AllApps-Setup.exe"
!endif

Name "All Apps"
OutFile "${OUT}"
RequestExecutionLevel user      ; the apps belong to the user, not to an administrator
SetCompress off                 ; the setup programs are compressed already
ShowInstDetails show
BrandingText "PhoneLink, Island, Laptop Gestures"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "All Apps"
VIAddVersionKey "FileDescription" "PhoneLink, Island and Laptop Gestures Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "GPL"

Var Done        ; names of the installed apps
Var Failed      ; names of those that failed
!define DONE "$Done"
!define FAILED "$Failed"

!define MUI_ICON "${ICON}"
!define MUI_WELCOMEPAGE_TITLE "Install all three apps"
!define MUI_WELCOMEPAGE_TEXT "This installs PhoneLink, Island and Laptop Gestures for you on this PC, one after another.$\r$\n$\r$\nOlder versions are replaced; your settings stay. If one of the apps is open, it is closed first."
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_COMPONENTSPAGE_TEXT_TOP "Untick what you don't want. PhoneLink, Island and Laptop Gestures start with Windows; you can change that in each app."
!define MUI_FINISHPAGE_TITLE "Finished"
!define MUI_FINISHPAGE_TEXT "$Done$Failed"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Open the installed apps now"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenApps
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "English"

; Section for one app: ID, name, setup program, installed program (below LocalAppData\Programs)
!macro App ID NAME SETUP EXE
Section "${NAME}" ${ID}
  DetailPrint "Installing ${NAME}..."
  SetOutPath "$PLUGINSDIR"
  SetDetailsPrint none
  File "${APPS}\${SETUP}"
  SetDetailsPrint both
  StrCpy $0 "not started"
  ClearErrors
  ExecWait '"$PLUGINSDIR\${SETUP}" /S' $0
  Delete "$PLUGINSDIR\${SETUP}"
  ${If} $0 == "0"
  ${AndIf} ${FileExists} "$LOCALAPPDATA\Programs\${EXE}"
    DetailPrint "${NAME}: installed"
    StrCpy $Done "${DONE}Installed: ${NAME}$\r$\n"
  ${Else}
    DetailPrint "${NAME}: FAILED (code $0)"
    StrCpy $Failed "${FAILED}NOT installed: ${NAME}. Please run this setup again.$\r$\n"
    !insertmacro UnselectSection ${${ID}}       ; so it isn't opened at the end
    SetErrorLevel 1
  ${EndIf}
SectionEnd
!macroend
!insertmacro App PHONELINK "PhoneLink" "PhoneLink-Setup.exe" "PhoneLink\PhoneLink.exe"
!insertmacro App ISLAND "Island" "Island-Setup.exe" "Island\Island.exe"
!insertmacro App GESTURES "Laptop Gestures" "LaptopGestures-Setup.exe" "LaptopGestures\LaptopGestures.exe"

; PhoneLink's setup leaves this out when it runs without questions.
Section "Let the phone through Windows Firewall (asks for an administrator)" WALL
  ${If} ${SectionIsSelected} ${PHONELINK}
  ${AndIfNot} ${Silent}
    DetailPrint "PhoneLink: checking Windows Firewall..."
    ExecWait '"$LOCALAPPDATA\Programs\PhoneLink\PhoneLink.exe" --firewall check' $0
    ${If} $0 != 0
      ExecShellWait "runas" "$LOCALAPPDATA\Programs\PhoneLink\PhoneLink.exe" "--firewall on"
    ${EndIf}
  ${EndIf}
SectionEnd

Function OpenApps
  !macro Open ID EXE
    ${If} ${SectionIsSelected} ${${ID}}
      Exec '"$LOCALAPPDATA\Programs\${EXE}"'
    ${EndIf}
  !macroend
  SetOutPath "$LOCALAPPDATA\Programs"
  !insertmacro Open PHONELINK "PhoneLink\PhoneLink.exe"
  !insertmacro Open ISLAND "Island\Island.exe"
  !insertmacro Open GESTURES "LaptopGestures\LaptopGestures.exe"
FunctionEnd

Function .onInit
  InitPluginsDir
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastBuild} 19041
    MessageBox MB_OK|MB_ICONSTOP "These apps need 64-bit Windows 11, or Windows 10 version 2004 or newer." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd
