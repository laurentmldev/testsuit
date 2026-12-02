# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.

# A "testsuit" shortcut (testsuit.lnk) to the testsuit.cmd beside this file, wherever that folder is: on the Desktop and
# in the Start menu, or in the folder given. It runs testsuit.cmd through cmd.exe (a shortcut straight to a .cmd file
# cannot be pinned to the taskbar), minimized, with the icon of testsuit. No administrator right is needed.
param([string]$Folder = "")
$ErrorActionPreference = "Stop"
$dir = $PSScriptRoot
$targets = if ($Folder) { @($Folder) } else { @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs")) }
# testsuit.ico, when the user has put one there (never shipped, so never overwritten by an upgrade), else the bundled testsuit_legacy.ico
$icon = if (Test-Path "$dir\testsuit.ico") { "$dir\testsuit.ico" } else { "$dir\testsuit_legacy.ico" }
$shell = New-Object -ComObject WScript.Shell
foreach ($t in $targets) {
    New-Item -ItemType Directory -Force -Path $t | Out-Null
    $link = $shell.CreateShortcut((Join-Path $t "testsuit.lnk"))
    $link.TargetPath = $env:ComSpec
    $link.Arguments = "/c `"`"$dir\testsuit.cmd`"`""
    $link.WorkingDirectory = $dir
    $link.IconLocation = $icon
    $link.WindowStyle = 7      # minimized: the console of the server stays out of the way
    $link.Description = "testsuit"
    $link.Save()
    Write-Host "shortcut: $($link.FullName)"
}
if (-not $Folder) { Write-Host "To pin it to the taskbar: right-click the shortcut on the Desktop, then Pin to taskbar (Show more options on Windows 11)." }
