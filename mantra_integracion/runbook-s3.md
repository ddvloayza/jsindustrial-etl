# Instalar el flujo de cotizaciones y Mantra en AWS

SRV-02 consulta SQL Server a las 05:00 de Lima y publica el JSON en S3. EventBridge Scheduler invoca la Lambda cada 15 minutos. La función revisa hasta 70 registros pendientes por ejecución. Para cada contacto autorizado, crea o actualiza el contacto en Mantra y solicita la plantilla aprobada. DynamoDB guarda el avance para que la siguiente ejecución continúe con los pendientes y CloudWatch registra el resultado. El JSON puede contener más de 70 contactos. La función usa la red administrada por Lambda, sin NAT Gateway.

## 1. Preparar la cuenta AWS

Instala AWS CLI v2 y AWS SAM CLI en tu estación de trabajo. Autentícate con el perfil asignado por el cliente. Si el acceso es por IAM Identity Center, usa `aws sso login --profile jsindustrial`. Ejecuta los comandos de esta guía desde la carpeta que contiene `aws-s3-scheduler.yml`.

```powershell
$Region = 'us-east-2'
$Perfil = 'jsindustrial'
aws sts get-caller-identity --profile $Perfil --region $Region
```

Confirma el ID de cuenta con el cliente. El operador necesita permisos para CloudFormation, S3, Lambda, Scheduler, DynamoDB, CloudWatch Logs e IAM, y para administrar el parámetro SSM y las bajas. La identidad publicadora del servidor es distinta a la del operador.

## 2. Identidad temporal del servidor publicador

Si el cliente ya tiene un rol dedicado que entrega credenciales temporales al servidor, usa su ARN y pasa al paso 3. En otro caso, pide al administrador del cliente el certificado público PEM de su CA y un certificado de cliente con CN dedicado al servidor. La llave privada del certificado de cliente se conserva en el servidor.

```powershell
$CaPem = (Get-Content 'C:\Mantra\certificados\ca-publica.pem' -Raw).Trim()
aws cloudformation deploy --template-file .\aws\roles-anywhere.yml `
  --stack-name jsindustrial-mantra-identidad --region $Region --profile $Perfil `
  --capabilities CAPABILITY_IAM --parameter-overrides `
  "CaCertificatePem=$CaPem" 'PublisherCertificateCN=srv-02-mantra'

aws cloudformation describe-stacks --stack-name jsindustrial-mantra-identidad `
  --region $Region --profile $Perfil --query 'Stacks[0].Outputs' --output table
```

Cambia `srv-02-mantra` por el CN exacto del certificado emitido. Guarda las salidas `PublisherRoleArn`, `TrustAnchorArn` y `ProfileArn`. Si la CA exige un certificado intermedio, configura la cadena según sus indicaciones. Consulta la [guía oficial de Roles Anywhere](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/credential-helper.html).

## 3. Crear los recursos en modo de prueba

Usa la IPv4 pública fija que vería S3 desde el servidor que realmente sube el archivo. Los valores siguientes son ejemplos y se reemplazan antes de ejecutar.

```powershell
$Cuenta = '123456789012'
$RolPublicador = 'arn:aws:iam::123456789012:role/REEMPLAZAR'
$IpPublicador = '203.0.113.25/32'
$Instalacion = @{
  Cuenta = $Cuenta
  Perfil = $Perfil
  Region = $Region
  PublisherRoleArn = $RolPublicador
  PublisherIPv4Cidr = $IpPublicador
}
.\aws\instalar.ps1 @Instalacion
```

Se crean el bucket privado, la Lambda, la tabla, el grupo de logs y el Scheduler desactivado. SAM usa un bucket administrado aparte para empaquetar el código. El bucket de datos permite `PutObject` únicamente al rol publicador desde la IP autorizada y por HTTPS. Conserva las salidas `Bucket`, `WorkerName` y `StateTable`. Si la cuenta tiene una cuota inicial de concurrencia de Lambda reducida y rechaza la reserva de una ejecución, pide al administrador que habilite esa capacidad antes de continuar.

Guarda el `groupId`, la `apiKey` y el `templateId` en las variables de entorno de la Lambda administradas por CloudFormation. El [runbook de prueba con JSON](runbook-prueba-json.md) muestra cómo ingresarlos desde tu Mac. El despliegue de prueba con S3 reutiliza esos valores al pasar a `LIVE`.

## 4. Configurar el publicador y probar la subida

Para actualizar únicamente SRV-02, sigue el [runbook de publicación del servidor](runbook-srv02-s3.md). Incluye el chequeo del SP existente, los archivos que debes copiar y la prueba de subida con el Scheduler de AWS desactivado.

En SRV-02, instala el helper de Roles Anywhere compatible con Windows y configura el archivo `C:\Mantra\secrets\aws-config` para uso de la cuenta que ejecuta la tarea. Guarda el certificado de cliente y su llave en rutas protegidas y sustituye los ARN del paso 2.

```ini
[profile mantra-s3]
region = us-east-2
credential_process = C:\Mantra\secrets\aws_signing_helper.exe credential-process --certificate C:\Mantra\secrets\publicador.crt --private-key C:\Mantra\secrets\publicador.key --trust-anchor-arn ARN_ANCLA --profile-arn ARN_PERFIL --role-arn ARN_ROL
```

En `config.local.json`, añade la sección siguiente junto a los ajustes de SQL y campos existentes. Mantén las credenciales SQL en su `.env` local.

```json
"s3": {
  "bucket": "NOMBRE_DEVUELTO_EN_Bucket",
  "prefix": "cotizaciones",
  "account_id": "123456789012",
  "region": "us-east-2",
  "profile": "mantra-s3",
  "config_file": "C:\\Mantra\\secrets\\aws-config"
}
```

En SRV-02, copia los archivos de `mantra_integracion` del paquete sobre la carpeta del proyecto actual. Conserva `.env` y `config.local.json`. Usa el `codidtcot` de una cotización elegible para la persona autorizada y reemplaza el código del ejemplo.

```powershell
cd C:\Mantra\jsindustrial-etl
Remove-Item -Path 'Env:PYTHONHOME','Env:PYTHONPATH' -ErrorAction SilentlyContinue
& C:\Mantra\venv\Scripts\python.exe -m pip install -r .\mantra_integracion\requirements.txt
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\mantra_integracion\run_mantra_local.ps1 -PublicarS3 -Codidtcot 'COD_PRUEBA' -Limit 1 -DryRun
```

Repite sin `-DryRun` para subir el lote con el Scheduler desactivado. Apunta la clave `cotizaciones/<hash>.json` que devuelve el script. Verifica que el objeto incluya el contacto de prueba. Puedes comprobar la identidad del servidor mediante `aws sts get-caller-identity` con `AWS_CONFIG_FILE` apuntando al archivo anterior y el perfil `mantra-s3`.

## 5. Probar la Lambda y activar el horario

En **Lambda → Functions → función indicada por WorkerName → Test**, ejecuta este evento sustituyendo la clave del objeto por la que devolvió SRV-02:

```json
{"limit":1,"object_key":"cotizaciones/REEMPLAZAR_CON_HASH.json"}
```

En modo `DRY_RUN` debe mostrar `revisados: 1`, `sin_consentimiento: 0` y `enviados: 0`. Usa solo el objeto que contiene la cotización de prueba antes de habilitar el envío.

Despliega con `-Modo LIVE` y sin `-ActivarHorario`. Ejecuta el mismo evento una vez. Mantra debe aceptar la solicitud de plantilla y DynamoDB debe mostrar un estado `ACCEPTED`. Este estado refleja la aceptación de la solicitud, no la entrega del mensaje a WhatsApp. Después de comprobar el resultado, habilita el Scheduler:

```powershell
.\aws\instalar.ps1 @Instalacion -Modo LIVE -ActivarHorario
```

En SRV-02, desde la raíz del repositorio, registra la tarea a las 05:00 de Lima. Este comando cambia la acción que antes enviaba contactos directamente a Mantra. La tarea usa el desplazamiento UTC-05:00 especificado en el disparador de Windows. [Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/taskschd/trigger-startboundary)

```powershell
Get-TimeZone
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\mantra_integracion\registrar_tarea_local.ps1 -Hora '05:00' -PublicarS3 -Actualizar
```

## 6. Operación

- DynamoDB registra bajas (`consent#` con `allowed=false`), progreso por archivo (`file#`) y envíos por grupo, plantilla y cotización (`send#`). La Lambda omite las bajas y las cuenta en `sin_consentimiento`. El cursor de cada archivo indica desde dónde continúa el procesamiento.
- `ACCEPTED` evita duplicar una solicitud aceptada. `FAILED` guarda los rechazos por contacto (por ejemplo, HTTP 400) y los reintentos agotados. El lote sigue con el próximo contacto. Para el diagnóstico, usa `stage`, `http_status` e `intento` del registro o del log.
- `RETRY` espera 15 minutos para el primer reintento y 30 minutos para el segundo. Se aplica cuando falla temporalmente la creación del contacto o Mantra rechaza por límite de velocidad (HTTP 429). El Scheduler procesa primero los nuevos y reserva hasta 10 de sus 70 cupos para reintentos vencidos. Conserva en S3 los archivos que contienen los contactos pendientes.
- `RESERVED` indica que una solicitud puede haber salido antes de guardar el resultado. `REVIEW` indica que la respuesta de envío fue ambigua. Verifica el historial de Mantra antes de volver a solicitar la plantilla en esos casos.
- HTTP 403 y 406 pausan el worker. Cuando se resuelva el problema, revisa el registro `send#control` y retira la pausa. HTTP 429 deja una pausa temporal de 15 minutos.
- CloudWatch conserva 30 días de resultados. El publicador escribe sus resultados en `C:\Mantra\logs`. Conserva la tabla de estado mientras puedan volver a publicarse las mismas cotizaciones. Acuerda con el cliente cuánto tiempo conservar los JSON y limita el acceso a `outbox`.
- Para pausar la ejecución automática, vuelve a desplegar con `-Modo DRY_RUN` y sin `-ActivarHorario`. Esto desactiva la agenda y deja el modo de prueba para invocaciones manuales futuras.

### Actualizar un stack instalado y recuperar un envío fallido

En una instalación restringida existente, ejecuta primero este comando desde CloudShell con el rol administrador de la cuenta. Crea una versión del límite IAM existente con permiso de lectura acotado al nuevo índice:

```bash
MANTRA_AWS_REGION=us-east-2 bash aws/preparar-permisos-despliegue.sh 919927636893 --actualizar-reintentos
```

Despliega el stack con el instalador y la etapa correspondiente. Para pasar a producción, comprueba que el índice se encuentre en estado `ACTIVE`:

```bash
aws dynamodb describe-table --table-name jsindustrial-mantra-estado --region us-east-2 \
  --query 'Table.GlobalSecondaryIndexes[?IndexName==`PendingRetries`].IndexStatus' --output text
```

Después de corregir la causa de un `FAILED`, en modo `LIVE` invoca el worker desde **Lambda → Test** con el identificador que aparece en el log. Esta invocación recupera solo el contacto original del archivo S3 y conserva el control de bajas y duplicados.

```json
{"retry_job":"ID_DE_64_CARACTERES_DEL_LOG"}
```

### Registrar bajas

Prepara un CSV privado con los teléfonos de quienes solicitaron dejar de recibir mensajes. En `referencia`, indica el identificador de la solicitud en el sistema del cliente.

```csv
telefono,estado,referencia
900000001,BAJA,REFERENCIA_DE_SOLICITUD
```

```powershell
$Tabla = 'NOMBRE_DEVUELTO_EN_StateTable'
python -m pip install 'boto3>=1.36,<2'
python .\aws\registrar_consentimientos.py --csv .\bajas.csv --cuenta $Cuenta --perfil $Perfil --region $Region --tabla $Tabla
# Repite el comando con --aplicar para escribir los registros en la tabla.
```
