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

# The check of the small Windows installer, run by .github/workflows/lite-installer.yml once it is built: installs it
# silently, runs every command of tsdata on the sample files of the repository, uninstalls it.
param([Parameter(Mandatory = $true)][string]$Installer)
$ErrorActionPreference = "Stop"
$Dir = Join-Path $env:RUNNER_TEMP "tsdata-installed"
$Work = Join-Path $env:RUNNER_TEMP "tsdata-work"
New-Item -ItemType Directory -Force -Path $Work | Out-Null

function Run([string]$What, [scriptblock]$Command, [int]$Expect = 0) {
    Write-Host "::group::$What"
    & $Command
    $code = $LASTEXITCODE
    Write-Host "::endgroup::"
    if ($code -ne $Expect) { throw "$What : exit status $code, $Expect expected" }
}

Run "install" { Start-Process -FilePath $Installer -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$Dir", "/TASKS=" -Wait; if (-not (Test-Path "$Dir\tsdata.cmd")) { throw "not installed" }; $global:LASTEXITCODE = 0 }
$ts = "$Dir\tsdata.cmd"
$csv = Join-Path $PSScriptRoot "..\..\tests\etc\data\csv\National_Instruments.csv"

Run "version" { & $ts --version }
Run "help" { & $ts --help | Select-String "influxdbV3.yml", "clickhouse.yml" | Out-Null }
Run "fields" { & $ts fields $csv }
Run "inspect" { & $ts inspect $csv --no-progress }
Run "extract to HDF5" { & $ts extract $csv -o "$Work\out.h5" --overwrite }
Run "extract to CSV, with steps" { & $ts extract $csv -o "$Work\out.csv" --overwrite --step "scale:2" --step "downsample:method=bucket,period=10ms,aggregate=mean" }
Run "inspect the HDF5 written" { & $ts inspect "$Work\out.h5" --json | Out-Null }
Run "inspect the CSV written" { & $ts inspect "$Work\out.csv" --csv "$Work\stats.csv" -q }
Run "filter needing scipy is refused" { & $ts extract $csv -o "$Work\x.h5" --step "lowpass:method=butterworth,cutoff=5" } 2
Run "the libraries of every format import" { & "$Dir\python.exe" -c "import h5py, pyarrow, yaml, psutil, requests, nptdms, asammdf, dwdatareader, influxdb_client_3, clickhouse_driver, unidecode; print('ok')" }
Run "pip is there, for plugins" { & "$Dir\python.exe" -m pip --version }

$size = (Get-ChildItem -Recurse -File $Dir | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("installed size: {0:N0} MB, installer: {1:N0} MB" -f $size, ((Get-Item $Installer).Length / 1MB))

Run "uninstall" { $u = Get-ChildItem "$Dir\unins*.exe" | Select-Object -First 1; Start-Process -FilePath $u.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait; Start-Sleep -Seconds 3; $global:LASTEXITCODE = 0 }
