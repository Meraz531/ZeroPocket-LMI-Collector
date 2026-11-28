; Inno Setup script - builds the click-to-install Windows installer.
#ifndef AppVersion
  #define AppVersion "2.0.0"
#endif

[Setup]
AppId={{7DFAE1F5-91BA-4F6C-BA90-0C5AAB8C927A}
AppName=Zero Pocket LMI Internet Collector
AppVersion={#AppVersion}
AppPublisher=Zero Pocket
DefaultDirName={autopf}\Zero Pocket LMI Collector
DefaultGroupName=Zero Pocket LMI Collector
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=installer_output
OutputBaseFilename=ZeroPocket_LMI_Collector_Installer
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=assets\zeropocket.ico
UninstallDisplayIcon={app}\ZeroPocketLMICollector.exe
UninstallDisplayName=Zero Pocket LMI Internet Collector

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\ZeroPocketLMICollector\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Zero Pocket LMI Collector"; Filename: "{app}\ZeroPocketLMICollector.exe"
Name: "{autoprograms}\Uninstall Zero Pocket LMI Collector"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Zero Pocket LMI Collector"; Filename: "{app}\ZeroPocketLMICollector.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ZeroPocketLMICollector.exe"; Description: "Launch Zero Pocket LMI Internet Collector"; Flags: nowait postinstall skipifsilent
