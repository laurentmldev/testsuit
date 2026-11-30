; Copyright (C) 2026 Laurent Millet-Lacombe
; SPDX-License-Identifier: AGPL-3.0-or-later
;
; This file is part of testsuit.
; testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
; General Public License as published by the Free Software Foundation, either version 3 of the License,
; or (at your option) any later version.
; testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
; implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
; Public License for more details.
; You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
; see <https://www.gnu.org/licenses/>.

; The small Windows installer of testsuit: the tsdata command (Inspect and Extract of the testsuit app, from the
; command line) with its own Python, and nothing else. Built by build.sh from the files it leaves in build/lite.
; Installed per user (no admin rights) in %LOCALAPPDATA%\Programs\testsuit-data, and removed from Windows' "Installed
; apps". It does not touch the full testsuit installer (conda/installer) nor any Python on the machine.

#define Version GetEnv("TSDATA_VERSION")
#if Version == ""
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6B0F7D43-5E1B-4C0A-9B83-2F51C4A9D7E1}
AppName=testsuit data tools (tsdata)
AppVersion={#Version}
AppPublisher=testsuit
AppPublisherURL=https://github.com/laurentmldev/testsuit
DefaultDirName={localappdata}\Programs\testsuit-data
DefaultGroupName=testsuit
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
UsePreviousPrivileges=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\..\build\lite\LICENSE.txt
OutputDir=..\..\installer-out
OutputBaseFilename=testsuit-data-{#Version}-Windows-x86_64
Compression=lzma2/ultra64
SolidCompression=yes
ChangesEnvironment=yes
UninstallDisplayName=testsuit data tools (tsdata)
WizardStyle=modern

[Tasks]
Name: "addtopath"; Description: "Add tsdata to my PATH (this user only), to run it from any terminal"; Flags: checkedonce

[Files]
Source: "..\..\build\lite\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
; a terminal where tsdata is on the PATH, whatever the task above
Name: "{autoprograms}\testsuit tsdata (terminal)"; Filename: "{cmd}"; Parameters: "/k set ""PATH={app};%PATH%"" && tsdata --help"; WorkingDir: "{userdocs}"

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Tasks: addtopath; Check: NotInPath(ExpandConstant('{app}'))

[Code]
function NotInPath(Dir: string): Boolean;
var
  Path: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path) then
    Path := '';
  Result := Pos(';' + Lowercase(Dir) + ';', ';' + Lowercase(Path) + ';') = 0;
end;

// removes the folder from the user's PATH when uninstalling
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Path, Dir: string;
  P: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Dir := ExpandConstant('{app}');
    if RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path) then
    begin
      Path := ';' + Path + ';';
      P := Pos(';' + Lowercase(Dir) + ';', Lowercase(Path));
      if P > 0 then
      begin
        Delete(Path, P, Length(Dir) + 1);
        Path := Copy(Path, 2, Length(Path) - 2);
        RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path);
      end;
    end;
  end;
end;
