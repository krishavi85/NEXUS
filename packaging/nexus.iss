; NEXUS Windows installer (Inno Setup 6). Built by packaging/build.ps1:
;   ISCC.exe /DAppVersion=<from nexus_version.py> /DSourceDir=<dist\NEXUS> nexus.iss
#ifndef AppVersion
  #error AppVersion must be supplied (/DAppVersion=x.y.z) from nexus_version.py
#endif
#ifndef SourceDir
  #define SourceDir "..\build\dist\NEXUS"
#endif
#define AppName "NEXUS"
#define AppId "{{9D4B2C6E-6B1A-4C7E-8E43-5A1F0B7A2C11}"
#define AppIdCode "{9D4B2C6E-6B1A-4C7E-8E43-5A1F0B7A2C11}"
#define AppExe "NEXUS.exe"
#define RunMutex "NEXUS_APP_RUNNING_v1"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=NEXUS
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription=NEXUS Setup
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=NEXUS-Setup-v{#AppVersion}-x64
OutputDir=..\build\installer
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=nexus.ico
WizardImageFile=wizard-large.bmp
WizardSmallImageFile=wizard-small.bmp
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} {#AppVersion}
AppMutex={#RunMutex}
CloseApplications=no
SetupLogging=yes
UsePreviousAppDir=yes
#ifdef SIGN
SignTool=nexussign
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked
Name: "startup"; Description: "Start NEXUS when I sign in to Windows"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\third_party_licenses\*"; DestDir: "{app}\third_party_licenses"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "NEXUS"; ValueData: """{app}\{#AppExe}"""; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch NEXUS"; Flags: nowait postinstall skipifsilent

; NOTE: there is deliberately NO [UninstallDelete] entry for the data directory
; (%USERPROFILE%\.claude-chatgpt-bridge). Projects, databases, reports and
; worktrees are never removed by upgrade or uninstall.

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#AppIdCode}_is1';

var
  PrevVersion, PrevDir: String;
  PrevMoved, InstallFailed: Boolean;
  FailReason: String;
  CheckPage: TOutputMsgMemoWizardPage;

function DataDir(): String;
begin
  Result := GetEnv('NEXUS_HOME');
  if Result = '' then Result := ExpandConstant('{%USERPROFILE}\.claude-chatgpt-bridge');
end;

procedure LogLine(Msg: String);
var Dir: String;
begin
  Log(Msg);
  Dir := DataDir() + '\logs';
  ForceDirectories(Dir);
  SaveStringToFile(Dir + '\installer.log',
    GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':') + ' [setup {#AppVersion}] ' + Msg + #13#10, True);
end;

function FindInstalled(var Version, Dir: String): Boolean;
var Root: Integer;
begin
  Result := False;
  for Root := 0 to 1 do
  begin
    if Root = 0 then
    begin
      Result := RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', Version) and
                RegQueryStringValue(HKCU, UninstallKey, 'InstallLocation', Dir);
    end else
    begin
      Result := RegQueryStringValue(HKLM, UninstallKey, 'DisplayVersion', Version) and
                RegQueryStringValue(HKLM, UninstallKey, 'InstallLocation', Dir);
    end;
    if Result then
    begin
      Dir := RemoveBackslashUnlessRoot(Dir);
      Exit;
    end;
  end;
end;

function WebView2Version(): String;
var K: String;
begin
  Result := '';
#ifdef FORCE_NO_WEBVIEW2
  Exit;  // test-only build: behave as if the runtime were absent
#endif
  K := 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  if RegQueryStringValue(HKLM, K, 'pv', Result) and (Result <> '') and (Result <> '0.0.0.0') then Exit;
  K := 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  if RegQueryStringValue(HKLM, K, 'pv', Result) and (Result <> '') and (Result <> '0.0.0.0') then Exit;
  K := 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  if RegQueryStringValue(HKCU, K, 'pv', Result) and (Result <> '') and (Result <> '0.0.0.0') then Exit;
  Result := '';
end;

function FindOnPath(Names: array of String): String;
var I: Integer; Hit: String;
begin
  Result := '';
  for I := 0 to GetArrayLength(Names) - 1 do
  begin
    Hit := FileSearch(Names[I], GetEnv('PATH'));
    if Hit <> '' then begin Result := Hit; Exit; end;
  end;
end;

function InitializeSetup(): Boolean;
var Cmp: Integer; A, B: Int64;
begin
  Result := True;
  PrevVersion := ''; PrevDir := '';
  if FindInstalled(PrevVersion, PrevDir) then
  begin
    if StrToVersion(PrevVersion, A) and StrToVersion('{#AppVersion}', B) then
    begin
      Cmp := ComparePackedVersion(A, B);
      if Cmp > 0 then
      begin
        LogLine('Downgrade blocked: installed ' + PrevVersion + ' is newer than {#AppVersion}');
        SuppressibleMsgBox('NEXUS ' + PrevVersion + ' is already installed and is newer than this installer ({#AppVersion}).' + #13#10 +
          'Downgrades are blocked to protect your data. Uninstall NEXUS first if you really need an older version (your data is kept).',
          mbError, MB_OK, IDOK);
        Result := False;
      end;
    end;
  end;
  // NEXUS cannot open its window without the WebView2 runtime: refuse (fail closed, nothing installed)
  // unless the operator explicitly passes /SKIPWEBVIEW2CHECK=1. Setup never installs the runtime itself.
  if Result and (WebView2Version() = '') and (ExpandConstant('{param:SKIPWEBVIEW2CHECK|0}') <> '1') then
  begin
    LogLine('Blocked: Microsoft Edge WebView2 Runtime not found');
    SuppressibleMsgBox('NEXUS requires the Microsoft Edge WebView2 Evergreen Runtime, which was not found.' + #13#10#13#10 +
      'Install it from https://developer.microsoft.com/microsoft-edge/webview2/ and run Setup again. Nothing was installed.' + #13#10 +
      '(Advanced: pass /SKIPWEBVIEW2CHECK=1 to install anyway.)', mbError, MB_OK, IDOK);
    Result := False;
  end;
end;

procedure InitializeWizard();
var WV, Git, Claude, T: String;
begin
  CheckPage := CreateOutputMsgMemoPage(wpWelcome, 'System check',
    'Required and optional components on this computer',
    'NEXUS does not install or modify any of these. Items marked MISSING can be added later.', '');
  WV := WebView2Version();
  Git := FindOnPath(['git.exe']);
  Claude := FindOnPath(['claude.exe', 'claude.cmd', 'claude.ps1', 'claude']);
  T := '';
  if PrevVersion <> '' then
    T := T + 'Existing installation: NEXUS ' + PrevVersion + ' at ' + PrevDir + #13#10 +
         '  -> this setup will UPGRADE it. A verified backup of your data is made first.' + #13#10#13#10
  else
    T := T + 'No existing NEXUS installation found (fresh install).' + #13#10#13#10;
  if WV <> '' then T := T + 'Microsoft Edge WebView2 Runtime: OK (' + WV + ')' + #13#10
  else T := T + 'Microsoft Edge WebView2 Runtime: MISSING - REQUIRED for the NEXUS window.' + #13#10 +
       '  Install the Evergreen runtime from Microsoft (setup will not install it for you).' + #13#10;
  if Git <> '' then T := T + 'Git: found (' + Git + ')' + #13#10
  else T := T + 'Git: MISSING - required for isolated task worktrees.' + #13#10;
  if Claude <> '' then T := T + 'Claude Code: found (' + Claude + ')' + #13#10
  else T := T + 'Claude Code: MISSING on PATH - required to run engineering tasks (sign-in status is shown inside NEXUS).' + #13#10;
  T := T + 'Python: not required (a private runtime is bundled).' + #13#10#13#10 +
       'Your data folder (' + DataDir() + ') is never deleted by install, upgrade or uninstall.';
  CheckPage.RichEditViewer.Text := T;
  LogLine('System check: WebView2=' + WV + ' Git=' + Git + ' Claude=' + Claude + ' Prev=' + PrevVersion);
end;

function RunHidden(Exe, Params: String; var Code: Integer): Boolean;
begin
  Result := Exec(Exe, Params, '', SW_HIDE, ewWaitUntilTerminated, Code);
  LogLine('Exec ' + Exe + ' ' + Params + ' -> ok=' + IntToStr(Ord(Result)) + ' code=' + IntToStr(Code));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer; App: String;
begin
  Result := '';
  App := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  PrevMoved := False;
  if FileExists(App + '\{#AppExe}') then
  begin
    DelTree(App + '.previous', True, True, True);
    if RunHidden(ExpandConstant('{cmd}'), '/C move /Y "' + App + '" "' + App + '.previous"', Code) and (Code = 0) then
      PrevMoved := True
    else
      Result := 'Could not stage the existing installation for safe upgrade (is NEXUS or a file in ' + App + ' still open?).';
  end;
end;

procedure RollbackUpgrade(Reason: String);
var App: String; Code: Integer; A: Int64;
begin
  App := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  LogLine('UPGRADE FAILED: ' + Reason);
  if PrevMoved then
  begin
    DelTree(App, True, True, True);
    if RunHidden(ExpandConstant('{cmd}'), '/C move /Y "' + App + '.previous" "' + App + '"', Code) and (Code = 0) then
    begin
      if IsAdminInstallMode then RegWriteStringValue(HKLM, UninstallKey, 'DisplayVersion', PrevVersion)
      else RegWriteStringValue(HKCU, UninstallKey, 'DisplayVersion', PrevVersion);
      LogLine('Previous version ' + PrevVersion + ' restored.');
      FailReason := 'The upgrade failed verification and your previous version (' + PrevVersion + ') was restored. ' + Reason;
    end else
      FailReason := 'The upgrade failed and the previous version could not be restored automatically. It is kept in ' + App + '.previous. ' + Reason;
  end else
    FailReason := 'Installation verification failed: ' + Reason;
  PrevMoved := False;
  InstallFailed := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var Code: Integer; App, Test, BackupTag: String;
begin
  if CurStep <> ssPostInstall then Exit;
  App := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  // 1. Verified backup of user data with the NEW build before anything touches it.
  if DirExists(DataDir()) then
  begin
    BackupTag := PrevVersion;
    if BackupTag = '' then BackupTag := 'none';
    if not RunHidden(App + '\{#AppExe}', '--backup --label pre-upgrade-from-' + BackupTag, Code) or (Code <> 0) then
    begin
      RollbackUpgrade('The pre-upgrade backup of your data could not be created and verified (exit ' + IntToStr(Code) + ').');
      Exit;
    end;
  end;
  // 2. Post-install self-test in a throw-away data folder.
  Test := ExpandConstant('{tmp}\selftest-data');
  if not RunHidden(App + '\{#AppExe}', '--self-test --data-dir "' + Test + '"', Code) or (Code <> 0) then
  begin
    RollbackUpgrade('The new NEXUS did not pass its start-up self-test (exit ' + IntToStr(Code) + ').');
    Exit;
  end;
#ifdef FORCE_SELFTEST_FAIL
  RollbackUpgrade('Forced failure (test build).');
  Exit;
#endif
  if PrevMoved then
  begin
    DelTree(App + '.previous', True, True, True);
    PrevMoved := False;
  end;
  LogLine('Install verified OK.');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and InstallFailed then
  begin
    WizardForm.FinishedLabel.Caption := FailReason + #13#10#13#10 + 'Your data was not modified. Details: ' + DataDir() + '\logs\installer.log';
  end;
end;

procedure DeinitializeSetup();
var App: String; RC: Integer;
begin
  // Cancelled/aborted mid-way: never leave the user without their old install.
  App := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if PrevMoved and DirExists(App + '.previous') and not FileExists(App + '\{#AppExe}') then
  begin
    DelTree(App, True, True, True);
    Exec(ExpandConstant('{cmd}'), '/C move /Y "' + App + '.previous" "' + App + '"', '', SW_HIDE, ewWaitUntilTerminated, RC);
    LogLine('Setup aborted; previous installation restored.');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    SaveStringToFile(DataDir() + '\logs\installer.log',
      GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':') + ' [uninstall] NEXUS removed; data folder kept.' + #13#10, True);
    if not UninstallSilent then
      MsgBox('NEXUS was uninstalled.' + #13#10#13#10 + 'Your projects, databases, reports and worktrees were kept in:' + #13#10 + DataDir(), mbInformation, MB_OK);
  end;
end;
