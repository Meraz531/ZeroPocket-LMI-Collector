
[Setup]
AppId={{7DFAE1F5-91BA-4F6C-BA90-0C5AAB8C927A}
AppName=Zero Pocket LMI Internet Collector
AppVersion=1.0.0
DefaultDirName={autopf}\Zero Pocket LMI Internet Collector
DefaultGroupName=Zero Pocket LMI Internet Collector
OutputDir=installer_output
OutputBaseFilename=ZeroPocket_LMI_Collector_Installer
Compression=lzma
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "dist\ZeroPocketLMICollector.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Zero Pocket LMI Internet Collector"; Filename: "{app}\ZeroPocketLMICollector.exe"
Name: "{commondesktop}\Zero Pocket LMI Internet Collector"; Filename: "{app}\ZeroPocketLMICollector.exe"

[Run]
Filename: "{app}\ZeroPocketLMICollector.exe"; Description: "Launch Zero Pocket LMI Internet Collector"; Flags: postinstall nowait
