$ErrorActionPreference = 'Stop'
$folder = Join-Path $PSScriptRoot '本地模型/qwen35'
$model = Join-Path $folder 'Qwen3.5-9B-Q4_K_M.gguf'
$digest = '02d45dc1cf451ba2475ac33b301c2dd8f985abe4c182ce04a1f2f5bf0260278d'
$url = "https://registry.ollama.ai/v2/library/qwen3.5/blobs/sha256:$digest"
New-Item -ItemType Directory -Force -Path $folder | Out-Null
if (Test-Path -LiteralPath $model) {
    if ((Get-FileHash -LiteralPath $model).Hash -eq $digest) {
        Write-Output 'Qwen3.5-9B is ready.'
        return
    }
    throw "Existing model failed SHA-256 verification: $model"
}
$partial = "$model.download"
& curl.exe --fail --location --retry 4 --continue-at - --output $partial $url
if ($LASTEXITCODE -ne 0) { throw 'Download interrupted. Run the script again to resume.' }
if ((Get-FileHash -LiteralPath $partial).Hash -ne $digest) { throw "SHA-256 mismatch: $partial" }
Move-Item -LiteralPath $partial -Destination $model
Write-Output 'Qwen3.5-9B is ready.'
