@echo off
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

rem testsuit, the app (its server and web UI), from the folder it was unzipped in. The first time, gives the user a
rem testsuit.toml for a personal local use, %APPDATA%\testsuit\testsuit.toml (where testsuit reads it), from the
rem testsuit-local.toml beside this file; a testsuit.toml already there is left as it is.
if not defined APPDATA goto run
if exist "%APPDATA%\testsuit\testsuit.toml" goto run
if not exist "%APPDATA%\testsuit" mkdir "%APPDATA%\testsuit"
copy /y "%~dp0testsuit-local.toml" "%APPDATA%\testsuit\testsuit.toml" >nul
:run
"%~dp0python.exe" -m testsuit.app %*
exit /b %ERRORLEVEL%
