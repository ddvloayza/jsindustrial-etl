param(
    [string]$PythonExe = 'C:\Mantra\venv\Scripts\python.exe',
    [string]$OutDir = 'C:\Mantra\outbox',
    [int]$Limit = 0,
    [ValidateLength(1, 10)][string]$Codidtcot,
    [switch]$DryRun,
    [switch]$PublicarS3
)

$ErrorActionPreference = 'Stop'
if ($Limit -lt 0) { throw 'Limit debe ser mayor o igual a cero' }
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw "Falta Python: $PythonExe" }
$config = Join-Path $PSScriptRoot 'config.local.json'
if (-not (Test-Path -LiteralPath $config -PathType Leaf)) { throw "Falta $config" }
$exporter = Join-Path $PSScriptRoot 'run_exportar_json.ps1'
$sender = Join-Path $PSScriptRoot 'exportar_contactos.py'
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss_fff'
$jsonFile = Join-Path $OutDir "cotizaciones_$stamp.local.json"

$exportArgs = @{ OutDir = $OutDir; OutputPath = $jsonFile; Limit = $Limit }
if ($Codidtcot) { $exportArgs.Codidtcot = $Codidtcot }
if ($PublicarS3) {
    $exportArgs.FechaProceso = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(-5)).Date
}
& $exporter @exportArgs
if (-not (Test-Path -LiteralPath $jsonFile -PathType Leaf)) { throw "No se genero $jsonFile" }

# ZKBioTime puede definir rutas de Python 3.7 ajenas al entorno virtual.
Remove-Item -Path 'Env:PYTHONHOME', 'Env:PYTHONPATH' -ErrorAction SilentlyContinue
if ($PublicarS3) {
    $publisher = Join-Path $PSScriptRoot 'publicar_s3.py'
    $arguments = @($publisher, '--config', $config, '--json-file', $jsonFile)
    if ($DryRun) { $arguments += '--dry-run' }
    $summaryLog = Join-Path 'C:\Mantra\logs' "publicar_s3_$stamp.txt"
    $previousPreference = $ErrorActionPreference
    try {
        # Windows PowerShell 5.1 trata stderr de Python como registros de error.
        $ErrorActionPreference = 'Continue'
        & $PythonExe @arguments 2>&1 | Tee-Object -FilePath $summaryLog
        $publisherExit = $LASTEXITCODE
    }
    finally { $ErrorActionPreference = $previousPreference }
    if ($publisherExit -ne 0) { throw "Fallo la publicacion de $jsonFile. Revisa $summaryLog" }
    return
}
$arguments = @($sender, '--config', $config, '--json-file', $jsonFile)
if (-not $DryRun) { $arguments += '--apply' }
& $PythonExe @arguments
if ($LASTEXITCODE -ne 0) { throw "Fallo el procesamiento de $jsonFile" }
Write-Output "Lote procesado: $jsonFile"
