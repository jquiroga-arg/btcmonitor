<#
.SYNOPSIS
    Construye la imagen Docker de btc-monitor y la exporta a un .tar.gz para
    importarla en el servidor Linux con `docker load`.

.DESCRIPTION
    Genera en .\dist\:
      - btc-monitor_<version>.tar.gz   imagen con los tags <version> y latest
      - docker-compose.yml             apunta a btc-monitor:latest
      - .env.example                   plantilla de configuración
      - btc-monitor_<version>.sha256   checksum para verificar la copia

.PARAMETER Version
    Tag de versión. Por defecto: fecha y hora (yyyyMMdd-HHmm).

.PARAMETER Platform
    Plataforma destino. linux/amd64 (por defecto) o linux/arm64 para ARM.

.EXAMPLE
    .\build-image.ps1
    .\build-image.ps1 -Version 1.0.0
    .\build-image.ps1 -Platform linux/arm64
#>
[CmdletBinding()]
param(
    [string]$Version = (Get-Date -Format 'yyyyMMdd-HHmm'),
    [string]$Platform = 'linux/amd64',
    [string]$ImageName = 'btc-monitor',
    [string]$OutDir = 'dist'
)

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

# En PS 5.1 la salida de stderr de un ejecutable (docker escribe progreso y
# warnings ahí) se vuelve error con ErrorActionPreference=Stop: usar Continue
# solo durante la llamada y validar por código de salida.
function Invoke-Docker {
    param([string[]]$DockerArgs, [switch]$Quiet)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($Quiet) { & docker @DockerArgs 2>&1 | Out-Null } else { & docker @DockerArgs }
    } finally {
        $ErrorActionPreference = $prev
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Fallo: docker $($DockerArgs -join ' ') (código $LASTEXITCODE)"
    }
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'No se encontró docker en el PATH.'
}
try {
    Invoke-Docker @('info') -Quiet
} catch {
    throw 'Docker no responde. ¿Está iniciado Docker Desktop?'
}

$versionTag = "${ImageName}:${Version}"
$latestTag = "${ImageName}:latest"

Write-Host "==> Construyendo $versionTag ($Platform)" -ForegroundColor Cyan
Invoke-Docker @(
    'build', '--platform', $Platform,
    '--label', "org.opencontainers.image.version=$Version",
    '-t', $versionTag, '-t', $latestTag, '.'
)

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$outPath = (Resolve-Path $OutDir).Path
$tarPath = Join-Path $outPath "${ImageName}_${Version}.tar"
$gzPath = "$tarPath.gz"

Write-Host "==> Exportando imagen" -ForegroundColor Cyan
Invoke-Docker @('save', '-o', $tarPath, $versionTag, $latestTag)

Write-Host "==> Comprimiendo" -ForegroundColor Cyan
$inStream = [System.IO.File]::OpenRead($tarPath)
try {
    $outStream = [System.IO.File]::Create($gzPath)
    try {
        $gzip = New-Object System.IO.Compression.GZipStream($outStream, [System.IO.Compression.CompressionLevel]::Optimal)
        try { $inStream.CopyTo($gzip) } finally { $gzip.Dispose() }
    } finally { $outStream.Dispose() }
} finally { $inStream.Dispose() }
Remove-Item $tarPath

Copy-Item docker-compose.yml, .env.example -Destination $outPath -Force

$hash = (Get-FileHash $gzPath -Algorithm SHA256).Hash.ToLower()
$gzName = Split-Path $gzPath -Leaf
# Formato compatible con `sha256sum -c` (LF, sin BOM)
[System.IO.File]::WriteAllText((Join-Path $outPath "${ImageName}_${Version}.sha256"), "$hash  $gzName`n")

$sizeMb = [math]::Round((Get-Item $gzPath).Length / 1MB, 1)
Write-Host ""
Write-Host "Listo: $gzPath ($sizeMb MB)" -ForegroundColor Green
Write-Host ""
Write-Host "Copiar al servidor (ejemplo):"
Write-Host "  scp $OutDir\$gzName $OutDir\${ImageName}_${Version}.sha256 $OutDir\docker-compose.yml $OutDir\.env.example usuario@servidor:~/btc-monitor/"
Write-Host ""
Write-Host "En el servidor Linux:"
Write-Host "  cd ~/btc-monitor"
Write-Host "  sha256sum -c ${ImageName}_${Version}.sha256"
Write-Host "  docker load -i $gzName"
Write-Host "  cp -n .env.example .env   # la primera vez: completar token y chat ID"
Write-Host "  mkdir -p logs"
Write-Host "  docker compose up -d"
