# A4 Poster Print for GIMP 3 — installer for Windows.
#
#   Double-click install.bat, or in PowerShell:
#     .\install.ps1              install (or update) for every GIMP 3 profile
#     .\install.ps1 -Uninstall   remove it again

param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$Name = 'a4-poster-print'
$Src  = Join-Path $PSScriptRoot $Name
$Root = Join-Path $env:APPDATA 'GIMP'

$profiles = @()
if (Test-Path $Root) {
    $profiles = Get-ChildItem -Path $Root -Directory |
                Where-Object { $_.Name -match '^3\.\d+$' } |
                ForEach-Object { $_.FullName }
}

if ($Uninstall) {
    $removed = $false
    foreach ($p in $profiles) {
        $dest = Join-Path $p "plug-ins\$Name"
        if (Test-Path $dest) {
            Remove-Item -Recurse -Force $dest
            Write-Host "Removed from $p"
            $removed = $true
        }
    }
    if (-not $removed) { Write-Host "Nothing to remove - the plug-in isn't installed." }
    exit 0
}

if (-not (Test-Path (Join-Path $Src "$Name.py"))) {
    Write-Host "Can't find $Src\$Name.py - run this from the unzipped folder." -ForegroundColor Red
    exit 1
}

if ($profiles.Count -eq 0) {
    # GIMP not started yet: work out its version from the install folder
    $ver = $null
    foreach ($dir in @("$env:ProgramFiles\GIMP 3", "$env:LOCALAPPDATA\Programs\GIMP 3")) {
        $exe = Get-ChildItem -Path "$dir\bin" -Filter 'gimp-3.*.exe' -ErrorAction SilentlyContinue |
               Select-Object -First 1
        if ($exe -and $exe.Name -match 'gimp-(3\.\d+)\.exe') { $ver = $Matches[1]; break }
    }
    if (-not $ver) {
        Write-Host "No GIMP 3 found. Install GIMP 3 from https://www.gimp.org/downloads/," -ForegroundColor Red
        Write-Host "start it once, then run this installer again." -ForegroundColor Red
        exit 1
    }
    $profiles = @(Join-Path $Root $ver)
    Write-Host "GIMP $ver hasn't created its profile yet; creating $($profiles[0])"
}

foreach ($p in $profiles) {
    $dest = Join-Path $p "plug-ins\$Name"
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item -Force (Join-Path $Src "$Name.py") (Join-Path $dest "$Name.py")
    Write-Host "Installed into $dest"
}

Write-Host ""
Write-Host "Done. Restart GIMP, open an image and choose:"
Write-Host "    File > Print as A4 Poster..."
