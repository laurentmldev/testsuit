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

rem The full edition is in layers: the libraries (python.exe, Lib\) come in their own zips, app\ holds testsuit. app\deps-needed.txt
rem says which libraries this testsuit needs, and the zip of those has the file deps-ID.txt: refuse a mismatch with a clear message.
if not exist "%~dp0app\deps-needed.txt" goto run
set /p DEPS_NEEDED=<"%~dp0app\deps-needed.txt"
if exist "%~dp0deps-%DEPS_NEEDED%.txt" goto run
echo This testsuit needs the libraries set "%DEPS_NEEDED%", and this folder has not got it: 1>&2
echo unzip testsuit-deps-%DEPS_NEEDED%-Windows-x86_64-part1-of-2.zip and part2-of-2.zip in this folder (or a new one, with the app zip). 1>&2
exit /b 3
rem tsdata, from the folder of the installation (the Python of the installer lives beside this file).
:run
"%~dp0python.exe" -m testsuit.cli.tsdata %*
exit /b %ERRORLEVEL%
