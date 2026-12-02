# Publicar cotizaciones de SRV-02 en Amazon S3 a las 05:00

A las 05:00 de Lima, el Programador de tareas de Windows consulta `JSIndustrial` y sube el resultado a S3. El procedimiento SQL devuelve los datos. PowerShell escribe el archivo y Python lo publica por HTTPS. La Lambda de AWS procesa los lotes cuando la invoca EventBridge Scheduler.

## 1. Preparar el bucket para recibir archivos

Para usar el usuario IAM directamente desde Boto3, sigue el [runbook del usuario IAM](runbook-srv02-iam.md) en lugar de los pasos de Roles Anywhere de esta guía. Después de configurar el perfil de Windows, retoma aquí desde el paso 5.

Si el stack sigue en `TEST` y todavía no tiene un publicador, las subidas están deshabilitadas. Para configurar un rol con credenciales temporales, sigue los pasos 2 y 3 del [runbook de AWS y S3](runbook-s3.md). El helper de Roles Anywhere usa el certificado del servidor para obtener las credenciales temporales. [Documentación de AWS](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/credential-helper.html)

Desde el Mac, aplica la etapa `prueba` para autorizar el rol. Si tienes una IPv4 pública fija, puedes sustituir `--sin-ip` por esa dirección con `/32`.

```bash
AWS_PROFILE=diego-deploy-mantra MANTRA_AWS_REGION=us-east-2 MANTRA_DEPLOY_RESTRINGIDO=1 \
  bash aws/instalar-cloudshell.sh 919927636893 'ARN_DEL_ROL_PUBLICADOR' --sin-ip prueba
```

Este paso permite las subidas desde SRV-02 y deja el Scheduler de AWS desactivado. Copia el nombre que devuelve la salida `Bucket`.

## 2. Copiar el paquete a SRV-02

Copia `Instalacion_Mantra_SRV02_S3.zip` a `C:\Mantra`. En PowerShell, expándelo sobre el proyecto existente:

```powershell
Expand-Archive -LiteralPath 'C:\Mantra\Instalacion_Mantra_SRV02_S3.zip' -DestinationPath 'C:\Mantra\jsindustrial-etl' -Force
Set-Location 'C:\Mantra\jsindustrial-etl\mantra_integracion'
Remove-Item -Path 'Env:PYTHONHOME','Env:PYTHONPATH' -ErrorAction SilentlyContinue
& 'C:\Mantra\venv\Scripts\python.exe' -m pip install -r .\requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Fallo la instalacion de dependencias.' }
```

El paquete contiene `run_exportar_json.ps1`, `run_mantra_local.ps1`, `registrar_tarea_local.ps1`, `publicar_s3.py`, `exportar_contactos.py`, `vendedores.json`, `requirements.txt`, el ejemplo de configuración y el SQL de referencia. Conserva el `.env` y el `config.local.json` actuales. En el `.env` del servidor, los valores que usa este flujo son `MANTRA_SQL_USER` y `MANTRA_SQL_PASSWORD`. La clave de Mantra la usa la Lambda.

## 3. Verificar el SP en SSMS

Conéctate a `SRV-02` y ejecuta:

```sql
USE [JSIndustrial];
SELECT name
FROM sys.parameters
WHERE object_id = OBJECT_ID(N'dbo.JS_usp_ExportarCotizacionesMantra', N'P')
ORDER BY parameter_id;

EXEC dbo.JS_usp_ExportarCotizacionesMantra
    @ComoJson = 1,
    @MaxContactos = 1;
```

El SP actual debe aceptar `@FechaDesde`, `@FechaProceso`, `@ComoJson`, `@MaxContactos` y `@Codidtcot`. La ejecución debe devolver una fila con `payload_json` e `ids_json`, aunque ambos arreglos estén vacíos. Si la prueba funciona, usa el SP instalado. Si el SP falta o está desactualizado, abre `C:\Mantra\jsindustrial-etl\diagrama-mantra\usp_ExportarCotizacionesMantra.sql` en SSMS y ejecútalo con una cuenta que pueda instalar los objetos en `JSIndustrial`.

El exportador conserva los filtros del SP. Toma la cotización más reciente por teléfono, desde el 1 de octubre de 2026, con más de dos días completos y sin orden de venta generada. La publicación en S3 se registra como publicación. DynamoDB conserva el avance del envío posterior a Mantra.

## 4. Configurar el acceso a S3 en Windows

En `C:\Mantra\secrets\aws-config`, configura el perfil `mantra-s3`. Este ejemplo usa el helper, certificado y llave que entrega el administrador. El perfil y sus archivos deben estar disponibles para la cuenta `SYSTEM`, que ejecuta la tarea.

```ini
[profile mantra-s3]
region = us-east-2
credential_process = C:\Mantra\secrets\aws_signing_helper.exe credential-process --certificate C:\Mantra\secrets\publicador.crt --private-key C:\Mantra\secrets\publicador.key --trust-anchor-arn ARN_ANCLA --profile-arn ARN_PERFIL --role-arn ARN_ROL
```

En el `config.local.json` existente, agrega o actualiza la propiedad `s3` junto a `sql` y `custom_fields`. Cambia solo el nombre del bucket por el que devolvió el stack. Conserva los demás ajustes de la integración:

```json
"s3": {
  "bucket": "NOMBRE_DEVUELTO_EN_Bucket",
  "prefix": "cotizaciones",
  "account_id": "919927636893",
  "region": "us-east-2",
  "profile": "mantra-s3",
  "config_file": "C:\\Mantra\\secrets\\aws-config"
}
```

## 5. Probar con una cotización

Mantén desactivado el Scheduler de AWS. Desde `C:\Mantra\jsindustrial-etl\mantra_integracion`, ingresa el `codidtcot` interno de una cotización elegible:

```powershell
$Codigo = Read-Host 'Codidtcot interno de la cotizacion de prueba'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_mantra_local.ps1 -PublicarS3 -Codidtcot $Codigo -Limit 1 -DryRun
```

El resultado esperado es `DRY_RUN` con un contacto. Si ves `SIN_CONTACTOS`, elige una cotización que cumpla los filtros del SP. Cuando la vista previa salga bien, ejecuta:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_mantra_local.ps1 -PublicarS3 -Codidtcot $Codigo -Limit 1
```

`PUBLICADO` indica que se subió el JSON. `YA_PUBLICADO` indica que S3 ya tiene ese archivo con el mismo contenido. En la consola de S3, verifica la clave `cotizaciones/<hash>.json` que devuelve el script.

## 6. Registrar la publicación diaria

En PowerShell como administrador, ejecuta:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\registrar_tarea_local.ps1 -Hora '05:00' -PublicarS3 -Actualizar
$Tarea = 'JS Industrial - Exportar y enviar Mantra'
(Get-ScheduledTask -TaskName $Tarea).Triggers | Select-Object StartBoundary
Get-ScheduledTaskInfo -TaskName $Tarea | Select-Object NextRunTime,LastRunTime,LastTaskResult
```

`StartBoundary` debe mostrar `05:00:00-05:00`. `NextRunTime` se presenta en la hora local del servidor. La tarea utiliza la acción de publicación a S3 y procesa los elegibles sin el límite de la prueba. Si Windows pierde el horario, intenta ejecutarla cuando el servidor vuelva a estar disponible. [Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/taskschd/trigger-startboundary)

El JSON local queda en `C:\Mantra\outbox`. Si el lote supera 8 MiB, el publicador lo divide en varios objetos compatibles con la Lambda. Los resultados y errores de SQL y S3 se revisan en `C:\Mantra\logs`. Comprueba el primer resultado bajo `SYSTEM`. Cuando ya esté verificada la subida de un solo contacto, sigue el paso 5 del [runbook de AWS y S3](runbook-s3.md) para probar la lectura de la Lambda y activar el envío programado.
