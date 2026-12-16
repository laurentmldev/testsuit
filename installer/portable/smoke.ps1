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

# The check of a portable edition of testsuit, run by .github/workflows/portable.yml once it is built: unzips it in a
# folder of the runner (not where it was built), runs the commands of tsdata (and, for the full edition, the app) on the
# sample files of the repository.
param([Parameter(Mandatory = $true)][string[]]$Zip)
$ErrorActionPreference = "Stop"
$Out = Join-Path $env:RUNNER_TEMP "portable"
$Work = Join-Path $env:RUNNER_TEMP "portable-work"
Remove-Item -Recurse -Force $Out, $Work -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $Work | Out-Null

function Run([string]$What, [scriptblock]$Command, [int]$Expect = 0) {
    Write-Host "::group::$What"
    & $Command
    $code = $LASTEXITCODE
    Write-Host "::endgroup::"
    if ($code -ne $Expect) { throw "$What : exit status $code, $Expect expected" }
}

# the zips (three: the libraries, then the app) are unzipped in the same folder, the app last
foreach ($z in ($Zip | Sort-Object { if ($_ -like "*-app.zip") { 1 } else { 0 } })) { Expand-Archive -Path $z -DestinationPath $Out -Force }
# the zips hold testsuit\install, so that unzipped in %APPDATA% they give %APPDATA%\testsuit\install
$Dir = Join-Path $Out "testsuit\install"
if (-not (Test-Path $Dir)) { throw "the zips do not hold the folder testsuit\install" }
if (@(Get-ChildItem $Out).Count -ne 1 -or @(Get-ChildItem (Join-Path $Out "testsuit")).Count -ne 1) { throw "the zips hold more than testsuit\install" }
if (-not (Test-Path "$Dir\tsdata.cmd")) { throw "tsdata.cmd is not in the zip" }
$ts = "$Dir\tsdata.cmd"
$py = "$Dir\python.exe"
$csv = Join-Path $PSScriptRoot "..\..\tests\etc\data\csv\National_Instruments.csv"

Run "version" { & $ts --version }
Run "the version is known (testsuit.dist-info)" {
    if (-not (Test-Path "$Dir\app\testsuit.dist-info\METADATA")) { throw "app\testsuit.dist-info is missing" }
    & $py -c "import testsuit, sys; print(testsuit.__version__); sys.exit(1 if testsuit.__version__.startswith('0+unknown') else 0)"
}
Run "pip reads the version of testsuit (plugins install beside it)" {
    if (-not (& $py -m pip show testsuit | Select-String -Quiet "^Version: \d")) { throw "pip finds no valid version of testsuit" }
}
Run "help" { & $ts --help | Select-String "influxdbV3.yml", "clickhouse.yml" | Out-Null }
Run "fields" { & $ts fields $csv }
Run "inspect" { & $ts inspect $csv --no-progress }
Run "extract to HDF5" { & $ts extract $csv -o "$Work\out.h5" --overwrite }
Run "extract to CSV, with steps" { & $ts extract $csv -o "$Work\out.csv" --overwrite --step "scale:2" --step "downsample:method=bucket,period=10ms,aggregate=mean" }
Run "inspect the HDF5 written" { & $ts inspect "$Work\out.h5" --json | Out-Null }
Run "inspect the CSV written" { & $ts inspect "$Work\out.csv" --csv "$Work\stats.csv" -q }
Run "sample config, then a job from it" {
    & $ts sample-config "$Work\job.yml"
    "inputs: [$($csv -replace '\\','/')]`noutput: $($Work -replace '\\','/')/job.csv`noverwrite: true`n" | Set-Content "$Work\job2.yml"
    & $ts extract -c "$Work\job2.yml" --no-progress
}
Run "the libraries of every format import" { & $py -c "import h5py, pyarrow, yaml, psutil, requests, nptdms, asammdf, dwdatareader, influxdb_client_3, clickhouse_driver, unidecode; print('ok')" }
Run "pip is there, for plugins" { & $py -m pip --version }

Run "filter needing scipy works" { & $ts extract $csv -o "$Work\x.h5" --overwrite --step "lowpass:method=butterworth,cutoff=5" }
Run "the launchers refuse libraries that are not the ones needed" {
    # app\deps-needed.txt: the id of part 1, then of part 2; tsdata needs part 1 only, the app both
    $need1, $need2 = (Get-Content "$Dir\app\deps-needed.txt").Trim() -split "\s+"
    foreach ($case in @(@("deps-part1-$need1", 3, 3), @("deps-part2-$need2", 0, 3))) {
        $mark, $want1, $want2 = $case
        if (-not (Test-Path "$Dir\$mark.txt")) { throw "$mark.txt is not in the folder" }
        Rename-Item "$Dir\$mark.txt" "$mark.off"
        try { & $ts --version; $c = $LASTEXITCODE; & "$Dir\testsuit.cmd" status; $d = $LASTEXITCODE } finally { Rename-Item "$Dir\$mark.off" "$mark.txt" }
        if ($c -ne $want1 -or $d -ne $want2) { throw "without $mark.txt: exit status $c and $d, $want1 and $want2 expected" }
    }
    $global:LASTEXITCODE = 0
}
Run "create-shortcut makes a shortcut to testsuit.cmd" {
    if (-not (Test-Path "$Dir\testsuit_legacy.ico") -or -not (Test-Path "$Dir\create-shortcut_legacy.ps1")) { throw "the legacy icon or script is not in the zip" }
    if ((Test-Path "$Dir\testsuit.ico") -or (Test-Path "$Dir\create-shortcut.ps1")) { throw "testsuit.ico and create-shortcut.ps1 must not be in the zip (the user may customize them)" }
    & "$Dir\create-shortcut.cmd" "$Work\links"
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut("$Work\links\testsuit.lnk")
    if ($link.Arguments -notlike "*$Dir\testsuit.cmd*") { throw "the shortcut runs '$($link.Arguments)'" }
    if (-not (Test-Path "$Dir\testsuit.ico") -or -not (Test-Path "$Dir\create-shortcut.ps1")) { throw "create-shortcut.cmd did not create testsuit.ico and create-shortcut.ps1 from the legacy ones" }
    $global:LASTEXITCODE = 0
}
Run "the count of modules of a start is shipped (the progress bar of a first start)" {
    if (-not (Select-String -Quiet -Path "$Dir\app\testsuit\app\startup-modules.txt" -Pattern "^exploit \d+$")) { throw "no app\testsuit\app\startup-modules.txt" }
    $global:LASTEXITCODE = 0
}
Run "the app imports, with its web UI" { & $py -c "import fastapi, uvicorn, scipy, matplotlib, plotly, boto3, testsuit.app.server as s; assert (s.UI_DIR / 'index.html').is_file(), 'no web UI'; print('ok')" }
Run "the app starts and answers" {
    $env:APPDATA = Join-Path $Work "appdata"
    $proc = Start-Process -FilePath "$Dir\testsuit.cmd" -ArgumentList "--no-browser" -PassThru -WindowStyle Hidden -RedirectStandardOutput "$Work\app.out" -RedirectStandardError "$Work\app.err"
    $ok = $false
    foreach ($i in 1..60) {
        Start-Sleep -Seconds 2
        try { Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8650/" -TimeoutSec 5 | Out-Null; $ok = $true; break } catch { }
    }
    & "$Dir\testsuit.cmd" stop | Out-Null
    if (-not $ok) { Get-Content "$Work\app.out", "$Work\app.err" -ErrorAction SilentlyContinue; throw "the app does not answer on 127.0.0.1:8650" }
    if (-not (Test-Path "$Dir\testsuit.toml")) { throw "testsuit.toml of the local use not created in the install folder" }
    if (Test-Path "$env:APPDATA\testsuit\testsuit.toml") { throw "testsuit.toml was written to the user's configuration folder" }
    $global:LASTEXITCODE = 0
}
Run "with no argument, the app starts in the background, and a second launch finds it" {
    $env:APPDATA = Join-Path $Work "appdata"
    $env:TESTSUIT_NOPAUSE = "1"
    try {
        # what testsuit.cmd runs with no argument (the shortcut), the browser off: none on the runner
        $env:TESTSUIT_CONFIG = "$Dir\testsuit.toml"
        & "$Dir\python.exe" -m testsuit.app --background --no-browser
        if ($LASTEXITCODE -ne 0) { throw "--background: exit status $LASTEXITCODE" }
        Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8650/app/info" -TimeoutSec 5 | Out-Null
        & "$Dir\python.exe" -m testsuit.app --background --no-browser
        if ($LASTEXITCODE -ne 0) { throw "second --background launch: exit status $LASTEXITCODE" }
    } finally { & "$Dir\testsuit.cmd" stop | Out-Null; Remove-Item Env:TESTSUIT_CONFIG, Env:TESTSUIT_NOPAUSE -ErrorAction SilentlyContinue }
    if (-not (Test-Path "$env:APPDATA\testsuit\testsuit-console.log")) { throw "no testsuit-console.log" }
    # the count of modules of that start, the progress bar of the next one
    if (-not (Select-String -Quiet -Path "$env:APPDATA\testsuit\testsuit-startup.txt" -Pattern "^exploit \d+$")) { throw "no testsuit-startup.txt" }
    $global:LASTEXITCODE = 0
}

$size = (Get-ChildItem -Recurse -File $Dir | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("unzipped size: {0:N0} MB, zips: {1:N0} MB in {2}" -f $size, (($Zip | ForEach-Object { (Get-Item $_).Length } | Measure-Object -Sum).Sum / 1MB), $Zip.Count)
exit 0
