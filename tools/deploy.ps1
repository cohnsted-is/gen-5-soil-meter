<#
.SYNOPSIS
  Copy project files to the board with mpremote, optionally run something.

.EXAMPLE
  tools\deploy.ps1                          # deploy only
  tools\deploy.ps1 -Run main.py             # deploy, then run main.py (not saved)
  tools\deploy.ps1 -Run tools\lcd_debug.py  # deploy, then run a local script
  tools\deploy.ps1 -Exec "from drivers import sdi12; sdi12.test()"
  tools\deploy.ps1 -Port COM5 -NoDeploy -Run main.py
#>
param(
    [string]$Port = "auto",
    [string]$Run,
    [string]$Exec,
    [switch]$NoDeploy
)

$ErrorActionPreference = "Stop"

# A terminal opened before Python was installed may not have it on PATH
if (-not (Get-Command mpremote -ErrorAction SilentlyContinue)) {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}
if (-not (Get-Command mpremote -ErrorAction SilentlyContinue)) {
    throw "mpremote not found. Install with: python -m pip install mpremote"
}

Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Mp {
    mpremote connect $Port @args
    if ($LASTEXITCODE -ne 0) { throw "mpremote failed (exit $LASTEXITCODE): $args" }
}

if (-not $NoDeploy) {
    # mkdir fails if the directory already exists; that is fine
    $ErrorActionPreference = "Continue"
    mpremote connect $Port fs mkdir :drivers 2>$null | Out-Null
    $ErrorActionPreference = "Stop"
    Invoke-Mp fs cp pinmap.py :pinmap.py
    Invoke-Mp fs cp settings.py :settings.py
    Invoke-Mp fs cp version.py :version.py
    Invoke-Mp fs cp power.py :power.py
    Invoke-Mp fs cp datalog.py :datalog.py
    Invoke-Mp fs cp ota.py :ota.py
    foreach ($f in Get-ChildItem drivers -Filter *.py) {
        Invoke-Mp fs cp $f.FullName ":drivers/$($f.Name)"
    }
    Invoke-Mp fs cp main.py :main.py
    Invoke-Mp fs cp selftest.py :selftest.py
    Write-Host "Deployed."
}

if ($Run)  { Invoke-Mp run $Run }
if ($Exec) { Invoke-Mp exec $Exec }
