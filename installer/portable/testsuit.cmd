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

rem Started with no argument (a double-click, the shortcut), the server runs in the background (--background: a process of
rem its own, with no console window), this window closing once it answers and the browser is open; started again, the
rem browser opens on the running one. 'testsuit.cmd stop', or Stop testsuit on the Configuration tab, stops it.
rem When it fails and was started with no argument by a double-click or a shortcut (cmd /c), the window stays open on its
rem error message (:fail), instead of closing at once. With arguments, in a terminal or a script, or with TESTSUIT_NOPAUSE
rem set, it just exits with the status.
set "TS_ARGS=%*"

rem The version record of earlier versions of testsuit (app\testsuit-app.dist-info, now app\testsuit.dist-info: pip
rem refused its name), left by a new app zip unzipped over an old folder.
if exist "%~dp0app\testsuit.dist-info" if exist "%~dp0app\testsuit-app.dist-info" rmdir /s /q "%~dp0app\testsuit-app.dist-info"

rem The full edition is in layers: the libraries (python.exe, Lib\) come in two zips, each with an id of its own, app\ holds
rem testsuit. app\deps-needed.txt says which ones this testsuit needs (the id of part 1, then of part 2), and the zip of each
rem part has the file deps-partN-ID.txt: refuse a mismatch with a clear message naming the zips to unzip.
if not exist "%~dp0app\deps-needed.txt" goto start
for /f "usebackq tokens=1,2" %%a in ("%~dp0app\deps-needed.txt") do (set "DEPS1=%%a" & set "DEPS2=%%b")
set "DEPS_MISSING="
if not exist "%~dp0deps-part1-%DEPS1%.txt" set "DEPS_MISSING=testsuit-deps-%DEPS1%-Windows-x86_64-part1-of-2.zip"
if exist "%~dp0deps-part2-%DEPS2%.txt" goto checked
if defined DEPS_MISSING set "DEPS_MISSING=%DEPS_MISSING% and "
set "DEPS_MISSING=%DEPS_MISSING%testsuit-deps-%DEPS2%-Windows-x86_64-part2-of-2.zip"
:checked
if not defined DEPS_MISSING goto start
echo This testsuit needs other libraries than the ones of this folder: 1>&2
echo unzip %DEPS_MISSING% in this folder (or in a new one, with the app zip and the other part of the libraries). 1>&2
set "TS_CODE=3"
goto fail
:start

rem testsuit, the app (its server and web UI), from the folder it was unzipped in. Its settings are the testsuit.toml of
rem THIS folder (not the one of the user's configuration folder, nor one of the folder it is started from), unless
rem --config or TESTSUIT_CONFIG says otherwise. When there is none yet: a copy of the one an earlier version put in
rem %APPDATA%\testsuit when there is one, else testsuit-local.toml beside this file (a personal local use). The logs
rem (testsuit.log, tsqd.log) stay in %APPDATA%\testsuit. An update (the app zip) never touches this testsuit.toml.
if defined TESTSUIT_CONFIG goto run
echo %* | find /i "--config" >nul && goto run
if exist "%~dp0testsuit.toml" goto setconfig
if not defined APPDATA goto copylocal
if exist "%APPDATA%\testsuit\testsuit.toml" goto copyold
:copylocal
copy /y "%~dp0testsuit-local.toml" "%~dp0testsuit.toml" >nul
goto setconfig
:copyold
copy /y "%APPDATA%\testsuit\testsuit.toml" "%~dp0testsuit.toml" >nul
:setconfig
set "TESTSUIT_CONFIG=%~dp0testsuit.toml"
:run
if not defined TS_ARGS goto background
"%~dp0python.exe" -m testsuit.app %*
goto ran
:background
"%~dp0python.exe" -m testsuit.app --background
:ran
set "TS_CODE=%ERRORLEVEL%"
if not "%TS_CODE%"=="0" goto fail
exit /b 0

:fail
if defined TESTSUIT_NOPAUSE exit /b %TS_CODE%
if defined TS_ARGS exit /b %TS_CODE%
echo %cmdcmdline% | find /i "/c" >nul || exit /b %TS_CODE%
echo.
echo testsuit stopped with an error (status %TS_CODE%): see the message above, and testsuit.log and testsuit-console.log in %APPDATA%\testsuit.
pause
exit /b %TS_CODE%
