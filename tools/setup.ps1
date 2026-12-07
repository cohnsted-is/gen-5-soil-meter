<#
.SYNOPSIS
  One-time setup on Windows: install mpremote with pip.
#>
$ErrorActionPreference = "Stop"
python -m pip install --upgrade mpremote
if ($LASTEXITCODE -ne 0) { throw "pip failed. Is Python installed and on PATH?" }
mpremote version
Write-Host "Setup OK. Close Thonny (it holds the port), then try: tools\deploy.ps1 -Run selftest.py"
