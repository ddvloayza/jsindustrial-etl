# Configurar el usuario IAM de SRV-02

Boto3 usa directamente el usuario `jsindustrial-srv02-s3`. La política del bucket le permite `s3:PutObject` por HTTPS en `cotizaciones/` del bucket `jsindustrial-mantra-919927636893-datos-us-east-2`. El bucket bloquea el acceso público. SRV-02 requiere salida HTTPS a S3.

## 1. Crear el usuario desde CloudShell

Con la sesión de administrador de la cuenta `919927636893`, sube `aws/crear-usuario-s3-srv02.sh` al directorio inicial de CloudShell. Luego ejecuta:

```bash
bash "$HOME/crear-usuario-s3-srv02.sh" 919927636893
```

Usa **Actions → Download file** para descargar `aws-config` y `aws-credentials` desde el directorio indicado. La clave del usuario IAM se guarda en `aws-credentials`. Si el usuario ya tiene una clave, el script se detiene. Coordina la recuperación o rotación con el administrador.

## 2. Autorizar el usuario en el bucket

Desde el Mac, ejecuta en `mantra_integracion`:

```bash
AWS_PROFILE=diego-deploy-mantra MANTRA_AWS_REGION=us-east-2 \
MANTRA_DEPLOY_RESTRINGIDO=1 MANTRA_CONFIGURAR=0 \
  bash aws/instalar-cloudshell.sh 919927636893 \
  'arn:aws:iam::919927636893:user/jsindustrial-srv02-s3' --sin-ip prueba
```

La etapa `prueba` habilita la subida privada y desactiva el Scheduler de AWS. La opción `--sin-ip` autoriza por identidad IAM. Si en otro entorno hay una IP pública fija, puedes pasar esa IPv4 con `/32` para exigirla también.

## 3. Instalar en SRV-02 y verificar

Actualiza los scripts con el paquete de SRV-02. Transfiere por un canal privado `aws-config` y `aws-credentials` a `C:\Mantra\secrets`. Revisa que solo los administradores y `SYSTEM`, que ejecuta la tarea, tengan acceso a `aws-credentials`. En `config.local.json`, usa esta sección junto a tus opciones existentes:

```json
"s3": {
  "bucket": "jsindustrial-mantra-919927636893-datos-us-east-2",
  "prefix": "cotizaciones",
  "account_id": "919927636893",
  "region": "us-east-2",
  "profile": "mantra-s3",
  "authentication": "iam-user",
  "config_file": "C:\\Mantra\\secrets\\aws-config",
  "credentials_file": "C:\\Mantra\\secrets\\aws-credentials"
}
```

Desde PowerShell en SRV-02, verifica la identidad:

```powershell
$env:AWS_CONFIG_FILE = 'C:\Mantra\secrets\aws-config'
$env:AWS_SHARED_CREDENTIALS_FILE = 'C:\Mantra\secrets\aws-credentials'
& 'C:\Mantra\venv\Scripts\python.exe' -c "import boto3; print(boto3.Session(profile_name='mantra-s3', region_name='us-east-2').client('sts').get_caller_identity()['Arn'])"
```

Debe devolver `arn:aws:iam::919927636893:user/jsindustrial-srv02-s3`. Retira las copias de transferencia de `aws-credentials` después de comprobar la instalación. Sigue desde el paso 5 del [runbook de SRV-02](runbook-srv02-s3.md) para subir una cotización y registrar la tarea de las 05:00.
