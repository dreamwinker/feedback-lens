# Start from any working directory. Keep dependencies and data in this checkout.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$py = ".\.venv\Scripts\python.exe"
if (!(Test-Path $py)) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE) { throw "Python 3.12 venv failed" }
}
$stamp = ".venv\lens-requirements.sha256"
$hash = & $py -c "import hashlib, pathlib; print(hashlib.sha256(pathlib.Path('requirements-dev.txt').read_bytes()).hexdigest())"
if (!(Test-Path $stamp) -or (Get-Content $stamp) -ne $hash) {
    & $py -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE) { throw "Dependency installation failed" }
    Set-Content $stamp $hash
}
$env:PYTHONPATH = "src"
$env:PYTHONUTF8 = "1"
& $py -m alembic upgrade head
if ($LASTEXITCODE) { throw "Migration failed" }
& $py -m feedback_lens.seed
if ($LASTEXITCODE) { throw "Seed failed" }
& $py -m uvicorn feedback_lens.api:create_app --factory --host 127.0.0.1 --port 8765
