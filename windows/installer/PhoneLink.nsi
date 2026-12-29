; PhoneLink-Setup.exe: installs PhoneLink for the current user, without administrator rights.
; Built by ../build.sh, which passes VERSION and SIZE_KB. /S installs or uninstalls without questions.
Unicode true
!include MUI2.nsh
!include x64.nsh
!include WinVer.nsh
!include LogicLib.nsh
!include Sections.nsh

!define UNINSTALL "Software\Microsoft\Windows\CurrentVersion\Uninstall\PhoneLink"
!define RUN "Software\Microsoft\Windows\CurrentVersion\Run"
!define CAMERA "CLSID\{6E0B5C52-7A0D-4B3B-9C55-3F1C2A8E9D41}\InprocServer32"

Name "PhoneLink"
OutFile "..\dist\PhoneLink-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\PhoneLink"
RequestExecutionLevel user
SetCompress off                 ; PhoneLink.exe is compressed already
ShowInstDetails nevershow
ShowUninstDetails nevershow
BrandingText "PhoneLink ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "PhoneLink"
VIAddVersionKey "FileDescription" "PhoneLink Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "GPL"

!define MUI_ICON "..\src\PhoneLink\app.ico"
!define MUI_UNICON "..\src\PhoneLink\app.ico"
!define MUI_WELCOMEPAGE_TEXT "This installs PhoneLink ${VERSION} for you on this PC. An older version is replaced; your settings and linked phones stay."
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_FINISHPAGE_RUN "$INSTDIR\PhoneLink.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open PhoneLink"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; Ends a running PhoneLink, also one that was started from another folder.
!macro CloseApp un
Function ${un}CloseApp
  System::Call 'kernel32::OpenMutexW(i 0x100000, i 0, w "Local\PhoneLink-running") p .r0'
  ${If} $0 P<> 0
    System::Call 'kernel32::CloseHandle(p r0)'
    MessageBox MB_OKCANCEL|MB_ICONINFORMATION "PhoneLink is running and will be closed now." /SD IDOK IDOK +2
    Abort
    nsExec::Exec '"$SYSDIR\taskkill.exe" /F /IM PhoneLink.exe'
    Pop $0
    Sleep 1500
  ${EndIf}
FunctionEnd
!macroend
!insertmacro CloseApp ""
!insertmacro CloseApp "un."

Section "PhoneLink" Main
  SectionIn RO
  Call CloseApp
  SetOutPath "$INSTDIR"
  File "..\dist\PhoneLink.exe"
  File "..\third_party\ffmpeg-LICENSE.txt"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\PhoneLink.lnk" "$INSTDIR\PhoneLink.exe"
  ; made by the app in its settings; may still lead to a copy in another folder
  ${If} ${FileExists} "$SENDTO\Phone (PhoneLink).lnk"
    CreateShortcut "$SENDTO\Phone (PhoneLink).lnk" "$INSTDIR\PhoneLink.exe" "--send"
  ${EndIf}
  WriteRegStr HKCU "${UNINSTALL}" "DisplayName" "PhoneLink"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayIcon" "$INSTDIR\PhoneLink.exe"
  WriteRegStr HKCU "${UNINSTALL}" "Publisher" "PhoneLink"
  WriteRegStr HKCU "${UNINSTALL}" "URLInfoAbout" "https://github.com/Htnameh50959/PhoneLink"
  WriteRegStr HKCU "${UNINSTALL}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTALL}" "EstimatedSize" ${SIZE_KB}
  WriteRegDWORD HKCU "${UNINSTALL}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL}" "NoRepair" 1
SectionEnd

Section "Shortcut on the desktop" Desktop
SectionEnd
Section "Start with Windows, so files and notifications always arrive" Startup
SectionEnd
Section "Let the phone through Windows Firewall (asks for an administrator)" Wall
SectionEnd

Section "-options"
  ${If} ${SectionIsSelected} ${Desktop}
    CreateShortcut "$DESKTOP\PhoneLink.lnk" "$INSTDIR\PhoneLink.exe"
  ${Else}
    Delete "$DESKTOP\PhoneLink.lnk"
  ${EndIf}
  ${If} ${SectionIsSelected} ${Startup}
    WriteRegStr HKCU "${RUN}" "PhoneLink" '"$INSTDIR\PhoneLink.exe" --tray'      ; as the app's own switch writes it
  ${Else}
    DeleteRegValue HKCU "${RUN}" "PhoneLink"
  ${EndIf}
  WriteRegDWORD HKCU "${UNINSTALL}" "StartupAsked" 1
  ${If} ${SectionIsSelected} ${Wall}
  ${AndIfNot} ${Silent}
    ExecWait '"$INSTDIR\PhoneLink.exe" --firewall check' $0
    ${If} $0 != 0
      ExecShellWait "runas" "$INSTDIR\PhoneLink.exe" "--firewall on"
    ${EndIf}
  ${EndIf}
SectionEnd

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastBuild} 19041
    MessageBox MB_OK|MB_ICONSTOP "PhoneLink needs 64-bit Windows 11, or Windows 10 version 2004 or newer." /SD IDOK
    Abort
  ${EndIf}
  ; an update keeps what was chosen before
  ; (up to 1.2.1 starting with Windows was off without being asked about, so it is offered once more)
  ReadRegStr $0 HKCU "${RUN}" "PhoneLink"
  ReadRegDWORD $1 HKCU "${UNINSTALL}" "StartupAsked"
  ${If} $0 == ""
  ${AndIf} $1 = 1
    !insertmacro UnselectSection ${Startup}
  ${EndIf}
  ReadRegStr $0 HKCU "${UNINSTALL}" "InstallLocation"
  ${If} $0 != ""
  ${AndIfNot} ${FileExists} "$DESKTOP\PhoneLink.lnk"
    !insertmacro UnselectSection ${Desktop}
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Call un.CloseApp
  ; The webcam part is in Program Files, and only an administrator can take it out.
  SetRegView 64
  ReadRegStr $0 HKCR "${CAMERA}" ""
  ${If} $0 != ""
  ${AndIfNot} ${Silent}
    ExecShellWait "runas" "$INSTDIR\PhoneLink.exe" "--camera off"
  ${EndIf}
  SetRegView lastused
  ${IfNot} ${Silent}
    ExecWait '"$INSTDIR\PhoneLink.exe" --firewall check' $0
    ${If} $0 = 0
      ExecShellWait "runas" "$INSTDIR\PhoneLink.exe" "--firewall off"
    ${EndIf}
  ${EndIf}
  Delete "$INSTDIR\PhoneLink.exe"
  Delete "$INSTDIR\ffmpeg-LICENSE.txt"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\PhoneLink.lnk"
  Delete "$DESKTOP\PhoneLink.lnk"
  Delete "$SENDTO\Phone (PhoneLink).lnk"
  DeleteRegValue HKCU "${RUN}" "PhoneLink"
  DeleteRegKey HKCU "${UNINSTALL}"
  DeleteRegKey HKCU "Software\Classes\AppUserModelId\PhoneLink"      ; its name and icon in Windows notifications
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Also delete PhoneLink's settings, history and linked phones?$\r$\n$\r$\nFiles you received are kept either way." /SD IDNO IDNO keep
    RMDir /r "$LOCALAPPDATA\PhoneLink"
  keep:
SectionEnd
