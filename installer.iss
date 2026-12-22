#define MyAppName "Markdown Viewer"
#define MyAppVersion "1.42.1"
#define MyAppPublisher "BRAND_COMPANY_NAME"
#define MyAppURL "https://example.invalid"
#define MyAppSupportURL "https://example.invalid/support"
#define MyAppCopyright "Copyright (C) BRAND_COMPANY_NAME"
#define MyAppExeName "MarkdownViewer.exe"
#ifndef MySourceDir
#define MySourceDir "dist\MarkdownViewer"
#endif

[Setup]
AppId={{B7A3C2D4-8F1E-4A5B-9C6D-2E0F3A7B8D1C}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppSupportURL}
AppCopyright={#MyAppCopyright}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=EULA.txt
OutputDir=installer_output
OutputBaseFilename=MarkdownViewer_Setup_v{#MyAppVersion}
SetupIconFile=ICON\icon.ico
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
ShowLanguageDialog=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
; Bundled so ISCC does not depend on whether this Inno Setup 6 install
; includes ChineseTraditional.isl under compiler:Languages. Official since
; Inno Setup 6.5.0; Chocolatey currently ships 6.7.x, which includes it.
Name: "chinesetraditional"; MessagesFile: "ChineseTraditional.isl"

[CustomMessages]
english.AdditionalIcons=Additional shortcuts:
english.CreateDesktopIcon=Create a &desktop shortcut
english.UninstallApp=Uninstall %1
english.LaunchApp=Launch %1
english.MarkdownDocument=Markdown document
chinesetraditional.AdditionalIcons=額外圖示：
chinesetraditional.CreateDesktopIcon=建立桌面捷徑
chinesetraditional.UninstallApp=解除安裝 %1
chinesetraditional.LaunchApp=立即啟動 %1
chinesetraditional.MarkdownDocument=Markdown 文件

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#MySourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "ICON\icon.ico"; DestDir: "{app}\ICON"; Flags: ignoreversion
Source: "EULA.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD_PARTY_LICENSES.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "licenses\LGPL-3.0.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion
Source: "licenses\GPL-3.0.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\ICON\icon.ico"
Name: "{group}\{cm:UninstallApp,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{commondesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\ICON\icon.ico"; Tasks: desktopicon

[Registry]
; Register an Open With choice without replacing the user's default handler.
Root: HKCR; Subkey: ".md\OpenWithProgids"; ValueType: none; ValueName: "MarkdownViewer.mdfile"; Flags: uninsdeletevalue
Root: HKCR; Subkey: "MarkdownViewer.mdfile"; ValueType: string; ValueName: ""; ValueData: "{cm:MarkdownDocument}"; Flags: uninsdeletekey
Root: HKCR; Subkey: "MarkdownViewer.mdfile\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\ICON\icon.ico"
Root: HKCR; Subkey: "MarkdownViewer.mdfile\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""

Root: HKCR; Subkey: ".markdown\OpenWithProgids"; ValueType: none; ValueName: "MarkdownViewer.mdfile"; Flags: uninsdeletevalue

; markdownviewer://open?path=<percent-encoded absolute path> (lets other apps open a document).
Root: HKA; Subkey: "Software\Classes\markdownviewer"; ValueType: string; ValueName: ""; ValueData: "URL:Markdown Viewer Protocol"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\markdownviewer"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\markdownviewer\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#MyAppExeName}"
Root: HKA; Subkey: "Software\Classes\markdownviewer\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""

; App Paths lets other programs locate the executable by name.
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\{#MyAppExeName}"; ValueType: string; ValueName: ""; ValueData: "{app}\{#MyAppExeName}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\{#MyAppExeName}"; ValueType: string; ValueName: "Path"; ValueData: "{app}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchApp,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
