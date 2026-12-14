@echo off
setlocal
rem Copyright (C) 2026 Laurent Millet-Lacombe
rem SPDX-License-Identifier: AGPL-3.0-or-later
rem
rem This file is part of testsuit.
rem testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
rem General Public License as published by the Free Software Foundation, either version 3 of the License,
rem or (at your option) any later version.
rem testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
rem implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
rem Public License for more details.
rem You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
rem see <https://www.gnu.org/licenses/>.

rem The version record of earlier versions of testsuit (app\testsuit-app.dist-info, now app\testsuit.dist-info: pip
rem refused its name), left by a new app zip unzipped over an old folder.
if exist "%~dp0app\testsuit.dist-info" if exist "%~dp0app\testsuit-app.dist-info" rmdir /s /q "%~dp0app\testsuit-app.dist-info"

rem The full edition is in layers: the libraries (python.exe, Lib\) come in two zips, each with an id of its own, app\ holds
rem testsuit. app\deps-needed.txt says which ones this testsuit needs (the id of part 1, then of part 2), and the zip of each
rem part has the file deps-partN-ID.txt: refuse a mismatch with a clear message naming the zips to unzip.
if not exist "%~dp0app\deps-needed.txt" goto run
for /f "usebackq tokens=1,2" %%a in ("%~dp0app\deps-needed.txt") do (set "DEPS1=%%a" & set "DEPS2=%%b")
set "DEPS_MISSING="
if not exist "%~dp0deps-part1-%DEPS1%.txt" set "DEPS_MISSING=testsuit-deps-%DEPS1%-Windows-x86_64-part1-of-2.zip"
if not defined DEPS_MISSING goto run
echo This testsuit needs other libraries than the ones of this folder: 1>&2
echo unzip %DEPS_MISSING% in this folder (or in a new one, with the app zip and the other part of the libraries). 1>&2
exit /b 3
rem tsdata, from the folder of the installation (the Python of the installer lives beside this file).
:run
"%~dp0python.exe" -m testsuit.cli.tsdata %*
exit /b %ERRORLEVEL%
