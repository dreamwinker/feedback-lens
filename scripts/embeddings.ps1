# Optional local CPU inference. No review is sent over the network.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$base = "https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78"
New-Item -ItemType Directory -Path work/e5 -Force | Out-Null
function Get-LensEncoderFile([string]$File, [string]$Hash) {
    $target = Join-Path "work/e5" (Split-Path -Leaf $File)
    if (Test-Path -LiteralPath $target) {
        if ((Get-FileHash -LiteralPath $target).Hash -eq $Hash) { return }
        throw "Unexpected checksum: $target"
    }
    curl.exe -fsSL --retry 3 --max-time 600 "$base/$File" -o "$target.part"
    if ($LASTEXITCODE -or (Get-FileHash -LiteralPath "$target.part").Hash -ne $Hash) {
        throw "Download or SHA-256 failed: $File"
    }
    Move-Item -LiteralPath "$target.part" -Destination $target
}
Get-LensEncoderFile 'tokenizer.json' '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'
Get-LensEncoderFile 'onnx/model_quantized.onnx' 'f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193'
& .\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-embeddings.txt
if ($LASTEXITCODE) { throw "Embedding dependency installation failed" }
Write-Output "E5 files verified."
