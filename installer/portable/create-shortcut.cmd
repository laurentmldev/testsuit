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

rem create-shortcut.cmd [folder]: a testsuit shortcut to the testsuit.cmd beside this file, on the Desktop and in the Start
rem menu (or in the folder given), which can then be pinned to the taskbar. See create-shortcut.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create-shortcut.ps1" %*
exit /b %ERRORLEVEL%
