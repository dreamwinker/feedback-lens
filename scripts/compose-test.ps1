# Disposable project with a unique volume, using the repository Compose file.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$py = ".\.venv\Scripts\python.exe"
$project = "lens-test-" + [guid]::NewGuid().ToString("N")
$oldPassword = $env:POSTGRES_PASSWORD
$oldUrl = $env:LENS_DATABASE_URL
$oldTest = $env:LENS_TEST_PG
try {
    $env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString("N")
    docker compose -p $project up -d db
    if ($LASTEXITCODE) { throw "Compose start failed" }
    for ($i = 0; $i -lt 30; $i++) {
        docker compose -p $project exec -T db pg_isready -h 127.0.0.1 -U postgres -d feedback_lens
        if (!$LASTEXITCODE) { break }
        Start-Sleep -Seconds 1
    }
    if ($LASTEXITCODE) { throw "PostgreSQL unavailable" }
    docker compose -p $project exec -T db postgres --version
    $env:LENS_TEST_PG = "postgresql+psycopg://postgres:$($env:POSTGRES_PASSWORD)@127.0.0.1:55439/feedback_lens"
    $env:LENS_DATABASE_URL = $env:LENS_TEST_PG
    & $py -m alembic upgrade head
    if ($LASTEXITCODE) { throw "Migration failed" }
    & $py -m alembic check
    if ($LASTEXITCODE) { throw "Schema mismatch" }
    & $py -m pytest -v -s --tb=short @args
    if ($LASTEXITCODE) { throw "Tests failed" }
} finally {
    docker compose -p $project down -v
    $env:LENS_TEST_PG = $oldTest
    $env:LENS_DATABASE_URL = $oldUrl
    $env:POSTGRES_PASSWORD = $oldPassword
}
