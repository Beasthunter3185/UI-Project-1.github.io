; Built by build.py. Administrator rights are for this setup only: they put the program where the
; worker, and code it runs, cannot change it. The apps themselves run without them.
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6B0E2C1D-5C1B-4E0B-9E55-3E6D3B1C7A42}
AppName=Agent Command Center
AppVersion={#Version}
AppPublisher=Agent Command Center
DefaultDirName={autopf}\AgentCommandCenter
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
OutputDir=..\..\dist
OutputBaseFilename=CommandCenterSetup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\app.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[Types]
Name: "both"; Description: "Worker and dashboard"
Name: "worker"; Description: "Worker only"
Name: "dashboard"; Description: "Dashboard only"
Name: "custom"; Description: "Choose"; Flags: iscustom

[Components]
Name: "worker"; Description: "Worker: this PC does work for the agents"; Types: both worker custom
Name: "dashboard"; Description: "Dashboard: see and control everything"; Types: both dashboard custom

[Tasks]
Name: "desktop"; Description: "Icons on the desktop"

[InstallDelete]
; An update must not leave old modules behind.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\packages"
Type: filesandordirs; Name: "{app}\runtime"

[Files]
Source: "app.ico"; DestDir: "{app}"
Source: "..\..\build\worker\runtime\*"; DestDir: "{app}\runtime"; Flags: recursesubdirs ignoreversion; Components: worker
Source: "..\..\build\worker\packages\*"; DestDir: "{app}\packages"; Flags: recursesubdirs ignoreversion; Components: worker
Source: "..\..\build\worker\app\*"; DestDir: "{app}\app"; Flags: recursesubdirs ignoreversion; Components: worker
Source: "..\..\build\worker\Worker.exe"; DestDir: "{app}"; Flags: ignoreversion; Components: worker
Source: "..\..\dist\CommandCenter.exe"; DestDir: "{app}"; Flags: ignoreversion; Components: dashboard

[Icons]
Name: "{autoprograms}\Agent Worker"; Filename: "{app}\Worker.exe"; IconFilename: "{app}\app.ico"; Components: worker
Name: "{autoprograms}\Agent Command Center"; Filename: "{app}\CommandCenter.exe"; Components: dashboard
Name: "{autodesktop}\Agent Worker"; Filename: "{app}\Worker.exe"; IconFilename: "{app}\app.ico"; Components: worker; Tasks: desktop
Name: "{autodesktop}\Agent Command Center"; Filename: "{app}\CommandCenter.exe"; Components: dashboard; Tasks: desktop

[Run]
Filename: "{app}\Worker.exe"; Description: "Set up the worker now"; Flags: postinstall nowait skipifsilent runasoriginaluser; Components: worker
Filename: "{app}\CommandCenter.exe"; Description: "Open the dashboard"; Flags: postinstall nowait skipifsilent unchecked runasoriginaluser; Components: dashboard

[UninstallRun]
Filename: "{app}\Worker.exe"; Parameters: "--remove"; RunOnceId: "RemoveWorker"; Flags: runhidden skipifdoesntexist; Components: worker

[Code]
{ An update first asks a running worker to stop, so its task goes back in the queue. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Old: String;
begin
  Result := '';
  Old := ExpandConstant('{app}\Worker.exe');
  if FileExists(Old) then
    ExecAsOriginalUser(Old, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;
