<#
.SYNOPSIS
  Installs the Blender <-> Claude MCP bridge and registers it with Claude Desktop.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\setup.ps1
#>
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

Write-Host "==> Checking Python..." -ForegroundColor Cyan
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw "Python 3.10+ not found. Install it from python.org and re-run." }
$ver = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ([version]$ver -lt [version]"3.10") { throw "Python 3.10+ required (found $ver)." }

Write-Host "==> Creating virtual environment..." -ForegroundColor Cyan
$venv = Join-Path $root ".venv"
if (-not (Test-Path $venv)) { & python -m venv $venv }
$venvPy = Join-Path $venv "Scripts\python.exe"
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install "mcp[cli]" --quiet

Write-Host "==> Registering with Claude Desktop..." -ForegroundColor Cyan
$cfgDir  = Join-Path $env:APPDATA "Claude"
$cfgPath = Join-Path $cfgDir "claude_desktop_config.json"
New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null

if (Test-Path $cfgPath) {
    Copy-Item $cfgPath "$cfgPath.bak" -Force
    $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
} else {
    $cfg = [pscustomobject]@{}
}
if (-not $cfg.PSObject.Properties["mcpServers"]) {
    $cfg | Add-Member -NotePropertyName mcpServers -NotePropertyValue ([pscustomobject]@{})
}
$entry = [pscustomobject]@{
    command = $venvPy
    args    = @((Join-Path $root "server.py"))
}
$cfg.mcpServers | Add-Member -NotePropertyName "blender" -NotePropertyValue $entry -Force
$cfg | ConvertTo-Json -Depth 10 | Set-Content -Path $cfgPath -Encoding UTF8

Write-Host ""
Write-Host "Done! Next steps:" -ForegroundColor Green
Write-Host "  1. Blender > Edit > Preferences > Add-ons > Install... > pick blender_addon.py, then enable it"
Write-Host "  2. In the 3D viewport press N > 'Claude' tab > Start Bridge"
Write-Host "  3. Fully restart Claude Desktop, then ask: 'Add a red sphere to my Blender scene'"
