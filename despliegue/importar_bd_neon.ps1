param(
    [Parameter(Mandatory = $true)]
    [string]$NeonUrl,
    [string]$DumpPath = ""
)

$ErrorActionPreference = "Stop"
if (-not $DumpPath) {
    $DumpPath = Join-Path $PSScriptRoot "merc_neon.dump"
}

function Resolve-PgBin {
    param([string]$ExeName)
    $cmd = Get-Command $ExeName -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $fallback = Join-Path "C:\Program Files\PostgreSQL\18\bin" $ExeName
    if (Test-Path $fallback) { return $fallback }
    throw "No se encontro $ExeName en PATH ni en C:\Program Files\PostgreSQL\18\bin"
}

if (-not (Test-Path $DumpPath)) {
    throw "No existe el archivo dump en: $DumpPath. Ejecuta primero .\despliegue\exportar_bd_neon.ps1"
}

$psql = Resolve-PgBin "psql.exe"
$pgRestore = Resolve-PgBin "pg_restore.exe"
$initSql = Join-Path $PSScriptRoot "00_init_neon_extensions.sql"

Write-Host "[1/3] Habilitando extensiones PostGIS, pgRouting y H3 en Neon..."
& $psql $NeonUrl -v ON_ERROR_STOP=1 -f $initSql
if ($LASTEXITCODE -ne 0) {
    throw "Fallo la instalacion de extensiones en Neon (codigo $LASTEXITCODE)"
}

Write-Host "[2/3] Restaurando dump '$DumpPath' en Neon (puede tardar unos minutos)..."
# Nota: pg_restore con --clean --if-exists puede devolver advertencias menores en una BD nueva.
$prevPref = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $pgRestore --no-owner --no-privileges --clean --if-exists -d $NeonUrl $DumpPath
$restoreCode = $LASTEXITCODE
$ErrorActionPreference = $prevPref
if ($restoreCode -ne 0) {
    Write-Warning "pg_restore termino con codigo $restoreCode (algunas advertencias en objetos inexistentes al usar --clean son normales). Ejecutando verificacion..."
}

Write-Host "[3/3] Verificando tablas, vistas y extensiones en Neon..."
$verifySql = @"
SELECT
    (SELECT COUNT(*) FROM public.territorio_municipios) AS municipios,
    (SELECT COUNT(*) FROM public.rsh_hogares) AS rsh_hogares,
    (SELECT COUNT(*) FROM public.rsh_personas) AS rsh_personas,
    (SELECT COUNT(*) FROM public.v_caminos_ruteo_pilotos) AS aristas_ruteo,
    postgis_version() AS postgis,
    pgr_version() AS pgrouting,
    h3_get_extension_version() AS h3;
"@
& $psql $NeonUrl -v ON_ERROR_STOP=1 -c $verifySql
if ($LASTEXITCODE -ne 0) {
    throw "La verificacion de datos/extensiones en Neon fallo."
}

Write-Host "Migracion a Neon verificada exitosamente."
