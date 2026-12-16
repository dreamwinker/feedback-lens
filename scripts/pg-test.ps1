# Run from repository root. A temporary local PostgreSQL 16.2 cluster for tests only.
$ErrorActionPreference = "Stop"
$py = ".\.venv\Scripts\python.exe"
$bin = "$PWD\work\pg\pgserver\pginstall\bin"
if (!(Test-Path "$bin\pg_ctl.exe")) {
    & $py -m pip install --target work\pg --only-binary=:all: pgserver==0.1.4
    if ($LASTEXITCODE) { throw "pgserver install failed" }
}
$run = "$PWD\work\pg-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Path $run | Out-Null
$secret = [guid]::NewGuid().ToString("N")
Set-Content "$run\pw" -Value $secret -Encoding ascii
$oldUrl = $env:LENS_DATABASE_URL
$oldTest = $env:LENS_TEST_PG
try {
    & "$bin\initdb.exe" -D "$run\db" -U lens --no-locale -E UTF8 -A scram-sha-256 "--pwfile=$run\pw" | Out-Null
    if ($LASTEXITCODE) { throw "initdb failed" }
    Remove-Item -LiteralPath "$run\pw"
    $proc = Start-Process -WindowStyle Hidden -FilePath "$bin\pg_ctl.exe" -ArgumentList "-D `"$run\db`" -l `"$run\log`" -o `"-h 127.0.0.1 -p 55438`" -w start" -PassThru
    $proc.WaitForExit()
    if ($proc.ExitCode) { throw "pg_ctl failed" }
    $env:LENS_TEST_PG = "postgresql+psycopg://lens:$secret@127.0.0.1:55438/postgres"
    $env:LENS_DATABASE_URL = $env:LENS_TEST_PG
    & "$bin\postgres.exe" --version
    & $py -m alembic upgrade head
    if ($LASTEXITCODE) { throw "migration failed" }
    & $py -m alembic check
    if ($LASTEXITCODE) { throw "schema check failed" }
    & $py -m pytest -v --tb=short @args
    if ($LASTEXITCODE) { throw "pytest failed" }
} finally {
    $env:LENS_DATABASE_URL = $oldUrl
    $env:LENS_TEST_PG = $oldTest
    if (Test-Path "$run\db\postmaster.pid") { & "$bin\pg_ctl.exe" -D "$run\db" -m fast -w stop }
    if (Test-Path "$run\pw") { Remove-Item -LiteralPath "$run\pw" }
}

