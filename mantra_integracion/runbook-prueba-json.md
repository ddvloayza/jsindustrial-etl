# Probar una plantilla de Mantra con tres contactos

La prueba se lanza desde el Mac en la cuenta AWS de JS Industrial y en Ohio. El JSON se pasa directamente a Lambda para verificar la integración con Mantra antes de conectar el servidor. Para probar después la subida desde SRV-02, sigue el [runbook de S3](runbook-s3.md).

## 1. Configurar la Lambda

```bash
cd "$HOME/Diego/jsindustrial/jsindustrial-etl/mantra_integracion"
export AWS_PROFILE=diego-deploy-mantra
export MANTRA_AWS_REGION=us-east-2
export MANTRA_DEPLOY_RESTRINGIDO=1
bash aws/instalar-cloudshell.sh 919927636893 prueba-json
```

El instalador pide por separado `groupId`, `apiKey` y `templateId`, con la entrada oculta. CloudFormation configura `MANTRA_GROUP_ID`, `MANTRA_API_KEY` y `MANTRA_TEMPLATE_ID` como variables de Lambda. La clave queda en un parámetro de CloudFormation con `NoEcho` y en el entorno cifrado de Lambda. El archivo temporal se elimina al terminar. El Scheduler queda desactivado y la función entra en `TEST`, que acepta solo eventos manuales con `test_contacts`.

Si vuelves a desplegar sin indicar nuevas credenciales, CloudFormation conserva los tres valores. Para reemplazarlos, ejecuta de nuevo `prueba-json` o usa `MANTRA_CONFIGURAR=1` con el instalador de permisos limitados. Las ediciones manuales en la consola de Lambda pueden quedar reemplazadas en una actualización del stack. Las credenciales se administran mediante el instalador.

## 2. Preparar los tres contactos

```bash
cp aws/prueba-3-contactos.json /tmp/mantra-prueba-3.json
nano /tmp/mantra-prueba-3.json
```

Cambia los tres nombres y teléfonos de ejemplo por contactos que hayan autorizado recibir esa plantilla. Usa los nueve dígitos del móvil peruano en `phone` y deja `countryCode` en `"51"`. Adapta los campos personalizados de prueba si la plantilla los usa.

## 3. Solicitar el envío

Si las autorizaciones ya están en DynamoDB, ejecuta:

```bash
bash aws/probar-json-mantra.sh 919927636893 /tmp/mantra-prueba-3.json
```

Si falta registrar la autorización verificada de algún contacto de prueba, usa el mismo comando con la referencia real de la evidencia como tercer argumento. Solo se añaden autorizaciones que todavía no existan. Una baja registrada detiene el lote.

```bash
bash aws/probar-json-mantra.sh 919927636893 /tmp/mantra-prueba-3.json 'REFERENCIA_REAL_DE_AUTORIZACION'
```

Si el resumen muestra `"modo": "TEST"` y `"enviados": 3`, Mantra aceptó las tres solicitudes. Confirma la entrega en los chats de WhatsApp o en el historial de Mantra. DynamoDB guarda estas pruebas con identificadores propios y evita repetirlas al invocar otra vez con los mismos teléfonos, grupo y plantilla. Las pruebas no cuentan como envíos de cotizaciones de producción. Si una respuesta queda en revisión, verifica el historial antes de repetir.

Para hacer solo una comprobación sin enviar, usa la Lambda en `DRY_RUN`. Puedes volver a ese modo desplegando `base` mientras el publicador siga sin configurar, o `prueba` con su rol e IP si ya lo configuraste. Ninguna de estas etapas habilita el Scheduler.
