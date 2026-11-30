param(
    [string]$Hora = '05:00',
    [string]$TaskName = 'JS Industrial - Exportar y enviar Mantra',
    [string]$PythonExe = 'C:\Mantra\venv\Scripts\python.exe',
    [switch]$PublicarS3,
    [switch]$Actualizar
)

$ErrorActionPreference = 'Stop'
$launcher = Join-Path $PSScriptRoot 'run_mantra_local.ps1'
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw "Falta $launcher" }
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw "Falta Python: $PythonExe" }
$configPath = Join-Path $PSScriptRoot 'config.local.json'
if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
    throw 'Falta config.local.json'
}
if ($PublicarS3) {
    $s3Config = (Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json).s3
    if (-not $s3Config.config_file -or -not (Test-Path -LiteralPath $s3Config.config_file -PathType Leaf)) {
        throw 'Configura s3.config_file antes de activar la tarea S3.'
    }
}
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.env') -PathType Leaf)) {
    throw 'Falta .env con SQL y Mantra'
}
$existingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existingTask -and -not $Actualizar) {
    throw "La tarea ya existe: $TaskName. Usa -Actualizar para sustituir su configuracion."
}
if ($existingTask.State -eq 'Running') { throw 'Espera a que termine la tarea antes de actualizarla.' }

$horaLocal = [DateTime]::ParseExact($Hora, 'HH:mm', [Globalization.CultureInfo]::InvariantCulture)
$arguments = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -PythonExe "{1}"' -f $launcher, $PythonExe
$description = 'Genera JSON y envia contactos a Mantra; registra exitos en SQL.'
if ($PublicarS3) {
    $arguments += ' -PublicarS3'
    $description = 'Genera JSON y publica las cotizaciones en S3.'
}
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments
$trigger = New-ScheduledTaskTrigger -Daily -At $horaLocal
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description $description -Force:$Actualizar | Out-Null
$oldTask = Get-ScheduledTask -TaskName 'JS Industrial - Generar JSON Mantra' -ErrorAction SilentlyContinue
if ($oldTask) { Disable-ScheduledTask -InputObject $oldTask | Out-Null }
Write-Output "Tarea diaria creada: $TaskName; hora local del servidor: $Hora"
