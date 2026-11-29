# Train the models on this computer, then bundle them to take back.
#
#   powershell -ExecutionPolicy Bypass -File scripts\train_windows.ps1
#
# By default: for Greek and Latin, the quick baseline and a transformer trained on train_plus
# (saved as models\<language>-plus and judged on validation data). Options:
#   -Main            also retrain the main models (models\<language>), judged on the test files too
#   -Languages greek only one language
#   -BatchSize 32    bigger batches are faster on a 16 GB GPU, but change results slightly
# Safe to stop with Ctrl+C and run again: training continues from its last checkpoint.
param(
    [string[]]$Languages = @("greek", "latin"),
    [switch]$Main,
    [int]$BatchSize = 16
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONUTF8 = "1"
$py = Join-Path $PWD ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Run scripts\setup_windows.ps1 first." }

function Run {
    & $py -m library @args
    if ($LASTEXITCODE -ne 0) { throw "Failed: python -m library $($args -join ' ')" }
}

Run check
foreach ($lang in $Languages) {
    Run train --lang $lang --baseline-only --train-data train_plus
    Run train --lang $lang --variant plus --train-data train_plus --batch-size $BatchSize
    if ($Main) { Run train --lang $lang --batch-size $BatchSize }
}
Run bundle models
Write-Host "`nDone. Copy the newest bundles\models-*.zip to the Mac and run: python -m library unbundle <that file>"
