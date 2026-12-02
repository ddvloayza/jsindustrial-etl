# Instalar Mantra en CloudShell y revisar la Lambda en consola

## 1. Confirmar acceso a Ohio

Entra a la cuenta que JS Industrial autorizó y abre CloudShell con el icono de terminal. Usa **Ohio (`us-east-2`)**, la región del proyecto. CloudShell incluye AWS CLI y SAM CLI. [Regiones de proyectos](https://docs.aws.amazon.com/accounts/latest/reference/project-regions.html) · [Guía de CloudShell](https://docs.aws.amazon.com/cloudshell/latest/userguide/working-with-aws-cli.html)

```bash
aws sts get-caller-identity --output table
sam --version
export MANTRA_AWS_REGION=us-east-2
aws cloudformation list-stacks --region "$MANTRA_AWS_REGION" --max-items 1 --output table
```

Compara `Account` con el ID que te dio JS Industrial antes de desplegar. Si el proyecto se creó con la experiencia simplificada de AWS, existen restricciones adicionales al plan y a la región. La lista de servicios y políticas administradas de AWS no incluye Roles Anywhere en el proyecto simplificado. Si el publicador necesita esa identidad, usa una cuenta con funciones avanzadas aprobada por el cliente. Un error que indique una denegación explícita por SCP debe revisarlo el titular de la cuenta. [Políticas administradas por AWS](https://docs.aws.amazon.com/accounts/latest/reference/scps-and-rcps-for-projects.html)

## 2. Cargar el paquete en CloudShell

En CloudShell elige **Actions → Upload file** y selecciona `Instalacion_Mantra_AWS_JS_Industrial.zip`. Luego ejecuta:

```bash
cd ~
unzip -o Instalacion_Mantra_AWS_JS_Industrial.zip -d jsindustrial-mantra
cd ~/jsindustrial-mantra/mantra_integracion
ls aws
```

## 3. Preparar la identidad del publicador

Si el cliente ya tiene un rol IAM dedicado con credenciales temporales para el servidor, pide su ARN. Si se va a usar IAM Roles Anywhere, sube a CloudShell solo el certificado **público PEM** de la CA, con el nombre `ca-publica.pem`. La llave privada y el certificado de cliente se instalan en el servidor publicador.

Si el cliente aprobó usar una CA privada dedicada y todavía no tiene certificados, en el Mac ejecuta `bash aws/crear-certificados-srv02.sh` desde `mantra_integracion`. El script usa OpenSSL y guarda el material en `~/mantra-srv02-pki`. Cifra la llave de la CA con la frase de paso que ingreses. El certificado del servidor dura 90 días. Guarda la CA privada en un lugar protegido para poder renovarlo. Transfiere `publicador.crt` y `publicador.key` a `C:\Mantra\secrets` por un canal privado autorizado y da acceso a la cuenta que ejecuta la tarea.

Si estás ejecutando desde el directorio inicial `~` de CloudShell, carga también `aws/roles-anywhere.yml` desde tu Mac. CloudShell lo guarda como `~/roles-anywhere.yml`. Usa las siguientes rutas para comprobar ambos archivos antes de intentar el despliegue.

```bash
(
  set -e
  for archivo in "$HOME/roles-anywhere.yml" "$HOME/ca-publica.pem"; do
    test -s "$archivo" || { printf 'Falta %s\n' "$archivo" >&2; exit 1; }
  done
  test "$(aws sts get-caller-identity --query Account --output text)" = 919927636893
  aws cloudformation deploy \
    --template-file "$HOME/roles-anywhere.yml" \
    --stack-name jsindustrial-mantra-identidad \
    --region us-east-2 \
    --capabilities CAPABILITY_IAM \
    --parameter-overrides "CaCertificatePem=$(cat "$HOME/ca-publica.pem")" 'PublisherCertificateCN=srv-02-mantra'
  aws cloudformation describe-stacks \
    --stack-name jsindustrial-mantra-identidad \
    --region us-east-2 \
    --query 'Stacks[0].Outputs[*].[OutputKey,OutputValue]' --output table
)
```

Si usas un certificado de cliente ya emitido, cambia `srv-02-mantra` por su CN exacto. Guarda los tres ARN que aparecen en las salidas. El publicador los necesita para el perfil de Roles Anywhere.

## 4. Instalar en modo de prueba

Si vas a preparar AWS antes de configurar SRV-02, ejecuta desde la carpeta `mantra_integracion`:

```bash
AWS_PROFILE=diego-deploy-mantra MANTRA_AWS_REGION=us-east-2 MANTRA_DEPLOY_RESTRINGIDO=1 \
  bash aws/instalar-cloudshell.sh 919927636893 base
```

El modo `base` crea los recursos en AWS sin pedir el rol ni la IP del publicador. El bucket deniega todas las subidas, la Lambda queda en `DRY_RUN` y el Scheduler desactivado. Cuando esté lista la identidad del servidor, usa `prueba` con su rol y su IP para habilitar la publicación en el mismo bucket.

Usa la IPv4 pública fija de salida del servidor que sube el JSON, con sufijo `/32`.

```bash
read -r -p 'ID de la cuenta aprobada: ' CUENTA
read -r -p 'ARN del rol de publicación: ' ROL_PUBLICADOR
read -r -p 'IPv4 pública del servidor en formato /32: ' IP_PUBLICADOR
bash aws/instalar-cloudshell.sh "$CUENTA" "$ROL_PUBLICADOR" "$IP_PUBLICADOR" prueba
```

El comando devuelve `Bucket`, `WorkerName` y `StateTable`. El Scheduler queda desactivado. Para guardar los valores de Mantra en las variables de entorno de Lambda y enviar a tres números autorizados, usa la [prueba manual con JSON](runbook-prueba-json.md).

Si ya importaste en tu Mac el perfil `diego-deploy-mantra` generado por `aws/crear-credenciales-mac.sh`, ejecuta el instalador desde la carpeta `mantra_integracion` del paquete local. En este modo se usa AWS CLI para empaquetar y desplegar, sin instalar SAM CLI.

```bash
export AWS_PROFILE=diego-deploy-mantra
export MANTRA_AWS_REGION=us-east-2
export MANTRA_DEPLOY_RESTRINGIDO=1
bash aws/instalar-cloudshell.sh "$CUENTA" "$ROL_PUBLICADOR" "$IP_PUBLICADOR" prueba
```

Define `CUENTA`, `ROL_PUBLICADOR` e `IP_PUBLICADOR` en la terminal del Mac usando los datos del paso 4. Conserva las tres variables exportadas para las etapas `piloto` y `produccion`.

## 5. Revisar o copiar el código en Lambda

El despliegue anterior ya crea la función **y sube `worker.py`**. En **Lambda → Functions**, abre la función que salió como `WorkerName` y comprueba que estás en `us-east-2`.

1. En **Code → Code source**, abre `worker.py`. Si vas a pegar el código manualmente, copia el contenido completo de [`aws/worker/worker.py`](aws/worker/worker.py) en ese archivo de la función y pulsa **Deploy**. También puedes abrir el archivo en CloudShell con `cat aws/worker/worker.py`. [Editor de Lambda](https://docs.aws.amazon.com/lambda/latest/dg/python-package.html)
2. En **Code → Runtime settings**, comprueba **Python 3.12** y el handler **`worker.handler`**. Conserva el nombre del archivo `worker.py`. [Handler de Python](https://docs.aws.amazon.com/lambda/latest/dg/python-handler.html)
3. En **Configuration → Environment variables**, confirma `EXPORT_BUCKET`, `STATE_TABLE` y `SEND_MODE=DRY_RUN`. El instalador guarda `MANTRA_GROUP_ID`, `MANTRA_API_KEY` y `MANTRA_TEMPLATE_ID` en esa misma configuración cuando ingresas sus valores en el modo `prueba-json`.

Para cambios permanentes, edita también `aws/worker/worker.py` en el paquete fuente. Un despliegue posterior de código puede reemplazar lo que pegaste en la consola.

## 6. Subir un lote de prueba e invocar la Lambda

Sigue el paso 4 del [runbook de S3](runbook-s3.md) para instalar el publicador en Windows y subir una cotización de prueba.

Después de subir el caso de prueba desde SRV-02, en la consola de Lambda abre **Test → Create new event**, déjalo privado y pega este JSON. Reemplaza la clave por el nombre exacto del objeto de prueba en S3.

```json
{"limit":1,"object_key":"cotizaciones/REEMPLAZAR_CON_HASH.json"}
```

También puedes ejecutar la misma prueba en CloudShell:

```bash
read -r -p 'Nombre de WorkerName: ' FUNCION
read -r -p 'Clave cotizaciones/<hash>.json: ' OBJETO
PAYLOAD=$(python3 -c 'import json,sys; print(json.dumps({"limit":1,"object_key":sys.argv[1]}))' "$OBJETO")
aws lambda invoke --function-name "$FUNCION" --region "$MANTRA_AWS_REGION" \
  --cli-binary-format raw-in-base64-out --payload "$PAYLOAD" /tmp/jsindustrial-mantra-resultado.json \
  && cat /tmp/jsindustrial-mantra-resultado.json
```

La primera invocación debe mostrar `modo: DRY_RUN`, `revisados: 1`, `sin_consentimiento: 0` y `enviados: 0`. Antes del piloto, ingresa los tres valores de Mantra según la [prueba con JSON](runbook-prueba-json.md). Después de verificar que el contacto está autorizado, cambia a piloto con el comando siguiente y repite la prueba con ese mismo evento para solicitar una sola plantilla. El Scheduler sigue desactivado en piloto.

```bash
bash aws/instalar-cloudshell.sh "$CUENTA" "$ROL_PUBLICADOR" "$IP_PUBLICADOR" piloto
```

## 7. Activar la producción

Cuando el piloto muestre `enviados: 1` y Mantra confirme la aceptación de la solicitud, habilita el Scheduler para revisar hasta 70 registros cada 15 minutos. La Lambda solicita la plantilla individualmente, omite las bajas registradas y guarda el avance en DynamoDB.

```bash
bash aws/instalar-cloudshell.sh "$CUENTA" "$ROL_PUBLICADOR" "$IP_PUBLICADOR" produccion
```

Mantén abierto el proyecto correcto de AWS. Si vuelves a abrir CloudShell, define otra vez las variables del procedimiento y entra a la carpeta `mantra_integracion`.
