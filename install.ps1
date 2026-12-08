param([switch]$Uninstall, [string]$GameDir = "C:\Program Files (x86)\Warcraft III")
# Installs WC3 Access into the BlizzardBrowser folder. No game file is changed; files are only added.
$ErrorActionPreference = 'Stop'
$dest = Join-Path $GameDir "_retail_\x86_64\BlizzardBrowser"
$sources = [ordered]@{
    'winmm.dll'                  = 'build\winmm.dll'
    'Tolk.dll'                   = 'build\Tolk.dll'
    'nvdaControllerClient64.dll' = 'nvda\nvdaControllerClient64.dll'
    'SAAPI64.dll'                = 'nvda\SAAPI64.dll'
    'wc3access.js'               = 'src\wc3access.js'
}
if (Get-Process 'Warcraft III' -ErrorAction SilentlyContinue) { throw "Close Warcraft III first." }
if ($Uninstall) {
    foreach ($f in $sources.Keys) { $p = Join-Path $dest $f; if (Test-Path $p) { Remove-Item $p; "Removed $p" } }
    return
}
foreach ($f in $sources.Keys) {
    Copy-Item (Join-Path $PSScriptRoot $sources[$f]) (Join-Path $dest $f) -Force
    "Installed $f"
}
