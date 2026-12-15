param(
    [string]$HostName = "localhost",
    [int]$Port = 5433,
    [string]$Database = "merc",
    [string]$User = "postgres",
    [string]$Password = "12345",
    [string]$OutputPath = "",
    [switch]$IncludeCaminos
)

$ErrorActionPreference = "Stop"
if (-not $OutputPath) {
    $OutputPath = Join-Path $PSScriptRoot "merc_neon.dump"
}

function Resolve-PgBin {
    param([string]$ExeName)
    $cmd = Get-Command $ExeName -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $fallback = Join-Path "C:\Program Files\PostgreSQL\18\bin" $ExeName
    if (Test-Path $fallback) { return $fallback }
    throw "No se encontro $ExeName en PATH ni en C:\Program Files\PostgreSQL\18\bin"
}

$pgDump = Resolve-PgBin "pg_dump.exe"
$env:PGPASSWORD = $Password

$argsList = @(
    "-h", $HostName,
    "-p", $Port.ToString(),
    "-U", $User,
    "-d", $Database,
    "--format=custom",
    "--compress=6",
    "--no-owner",
    "--no-privileges",
    "--schema=public",
    "--schema=merc",
    "--exclude-table=public.spatial_ref_sys",
    "--exclude-table=public.mobilitydb_opcache",
    "--exclude-table=public.pointcloud_formats",
    "--exclude-table=public.us_gaz",
    "--exclude-table=public.us_lex",
    "--exclude-table=public.us_rules"
)

if (-not $IncludeCaminos) {
    $argsList += "--exclude-table=public.caminos"
}

$argsList += @("-f", $OutputPath)

Write-Host "Exportando base de datos '$Database' ($HostName`:$Port) hacia '$OutputPath'..."
& $pgDump @argsList
if ($LASTEXITCODE -ne 0) {
    throw "pg_dump fallo con codigo $LASTEXITCODE"
}

$sizeMB = [math]::Round((Get-Item $OutputPath).Length / 1MB, 2)
Write-Host "Dump completado correctamente: $OutputPath ($sizeMB MB)"
Write-Host "Siguiente paso: .\despliegue\importar_bd_neon.ps1 -NeonUrl 'postgresql://USER:PASS@HOST/DB?sslmode=require'"
