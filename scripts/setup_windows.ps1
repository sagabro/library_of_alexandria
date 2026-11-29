# Prepare this project on a Windows computer with an NVIDIA GPU (made for an RTX 50-series laptop).
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
#
# Needs Python 3.12-3.14 from python.org (with the "py" launcher) and a current NVIDIA driver.
# -Cuda cu128 uses an older PyTorch build that works with older drivers (570 or newer).
param(
    [string]$Cuda = "cu130",
    [string]$Python = "3.13"
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Run {
    & $args[0] $args[1..($args.Count - 1)]
    if ($LASTEXITCODE -ne 0) { throw "Failed: $($args -join ' ')" }
}

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "Install Python $Python from https://www.python.org/downloads/ (keep the 'py launcher' option), then run this again."
}
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
} else {
    Write-Warning "nvidia-smi was not found: install the NVIDIA driver first, or training will use the processor."
}
if (-not (Test-Path .venv)) { Run py "-$Python" -m venv .venv }
$py = Join-Path $PWD ".venv\Scripts\python.exe"
Run $py -m pip install --upgrade pip
# PyTorch first, from NVIDIA's build, so requirements.txt does not pull in a CPU-only one.
Run $py -m pip install torch --index-url "https://download.pytorch.org/whl/$Cuda"
Run $py -m pip install -r requirements.txt

# The data is in a private repository; the GitHub CLI (gh, logged in) can fetch it.
if (-not (Test-Path data\datasets) -and -not (Test-Path bundles\datasets-*.zip) -and (Get-Command gh -ErrorAction SilentlyContinue)) {
    Run gh release download --repo sagabro/library_of_alexandria-data --pattern "datasets-*.zip" --dir bundles
}
$bundle = Get-ChildItem bundles\datasets-*.zip -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not (Test-Path data\datasets) -and $bundle) { Run $py -m library unbundle $bundle.FullName }

$env:PYTHONUTF8 = "1"
& $py -m library check
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Not ready yet: see the PROBLEM lines above."
    exit 1
}
Write-Host "`nSet up. Next: powershell -ExecutionPolicy Bypass -File scripts\train_windows.ps1"
