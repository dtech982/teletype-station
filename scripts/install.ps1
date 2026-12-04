# Teletype Station installer for Windows.
#
#   powershell -ExecutionPolicy ByPass -c "irm https://teletype-station.vercel.app/install.ps1 | iex"
#
# Installs uv (which brings its own Python; no admin rights needed), then the
# station itself, then offers to run the guided setup. Run the same line again
# to update to the latest version.

$ErrorActionPreference = "Stop"
$Source = "ttystation[web] @ https://github.com/dtech982/teletype-station/archive/refs/heads/main.zip"
$StationHome = if ($env:TTYSTATION_HOME) { $env:TTYSTATION_HOME } else { Join-Path $env:USERPROFILE "TeletypeStation" }

Write-Host "Installing Teletype Station..."

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    $LocalBin = Join-Path $env:USERPROFILE ".local\bin"
    if (-not (Test-Path (Join-Path $LocalBin "uv.exe"))) {
        Write-Host "Installing uv, which manages Python for this program..."
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    }
    $env:Path = "$LocalBin;$env:Path"
}

uv tool install --force --python 3.12 $Source
if ($LASTEXITCODE -ne 0) { throw "Installation failed. See the messages above." }
uv tool update-shell *> $null   # puts ttystation on the PATH of new windows
New-Item -ItemType Directory -Force -Path $StationHome | Out-Null

Write-Host ""
Write-Host "Installed. Settings, logs and saved news go in $StationHome."
$answer = Read-Host "Start the guided setup now? [Y/n]"
if ($answer -notmatch '^(n|no)$') {
    Set-Location $StationHome
    ttystation setup
} else {
    Write-Host "When ready, open a new PowerShell window and run:"
    Write-Host "    ttystation setup"
}
