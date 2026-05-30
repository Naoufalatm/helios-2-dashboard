param(
  [int]$Port = 8000,
  [switch]$NoReload,
  [switch]$SkipPreflight
)

$ErrorActionPreference = "Stop"
$reloadFlag = @()

if (-not $NoReload) {
  $reloadFlag = @("--reload")
}

if (-not $SkipPreflight) {
  conda run -n eumetsat-grib python scripts/check_runtime.py
  if ($LASTEXITCODE -ne 0) {
    throw "Backend runtime preflight failed."
  }
}

#conda run -n eumetsat-grib python -m uvicorn app.main:app --port $Port $reloadFlag
conda run --no-capture-output -n eumetsat-grib python -m uvicorn app.main:app --port $Port $reloadFlag