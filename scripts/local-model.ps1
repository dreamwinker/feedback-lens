# Optional local CPU model. Only downloads public release artifacts.
$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Path work -Force | Out-Null
function Get-LensArtifact([string]$Url,[string]$Path,[string]$Sha) {
    if (!(Test-Path $Path)) {
        curl.exe -fLSs --retry 3 --output "$Path.part" $Url
        if ($LASTEXITCODE) { throw "Download failed: $Path" }
        Move-Item -LiteralPath "$Path.part" -Destination $Path
    }
    $hash = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead((Resolve-Path $Path).Path)
    try { $actual = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace("-","") }
    finally { $stream.Dispose(); $hash.Dispose() }
    if ($actual -ne $Sha) { throw "Checksum mismatch: $Path" }
}
Get-LensArtifact 'https://github.com/ggml-org/llama.cpp/releases/download/b13368/llama-b13368-bin-win-cpu-x64.zip' 'work/llama.zip' '6ddc1b22f4d41c191097cb1474e6ccc64d76f006c2b178cb04c61e64cddc103f'
Get-LensArtifact 'https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q5_k_m.gguf' 'work/qwen-ready.gguf' '041474553fcabfc2a2d67903f9d2c2e50bd92528e670da4f33b5d0ce6e59fd55'
if (!(Test-Path 'work/llama/llama-server.exe')) { Expand-Archive work/llama.zip work/llama }
& .\work\llama\llama-server.exe -m work/qwen-ready.gguf --alias qwen2.5-0.5b-instruct-q5_k_m --host 127.0.0.1 --port 18765 -c 2048 -np 1 -t 4
