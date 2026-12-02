# Probar una plantilla de Mantra con hasta tres contactos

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

Si los tres valores ya están configurados en el stack de CloudFormation, ejecuta `MANTRA_CONFIGURAR=0 bash aws/instalar-cloudshell.sh 919927636893 prueba-json` para desplegar el código y conservarlos. Para reemplazarlos, usa `MANTRA_CONFIGURAR=1` con el mismo comando. Las ediciones manuales en la consola de Lambda pueden quedar reemplazadas en una actualización del stack.

Para cambiar solo la plantilla y usar el grupo y la API key guardados:

```bash
MANTRA_CONFIGURAR=0 MANTRA_TEMPLATE_ID_NUEVO='ID_DE_LA_NUEVA_PLANTILLA' \
  bash aws/instalar-cloudshell.sh 919927636893 prueba-json
```

### Plantillas con variables

Si la plantilla usa variables, configura `MANTRA_TEMPLATE_PARAM_FIELDS` en la Lambda o `MANTRA_TEMPLATE_PARAM_FIELDS_NUEVO` en el instalador. Indica el campo de cada variable en orden, separado por `|`. Para una plantilla con nombre, número de cotización y fecha, el valor sería `name|custom_1|custom_2`. Si hay un botón con URL dinámica, agrega su campo al final. El JSON debe incluir texto para cada posición configurada.

El worker usa `/contacts/send-template-params` con los valores en `templateParams`. El identificador del intento viaja en `externalId` y los campos personalizados también se envían para correlacionar los webhooks de Mantra. La cabecera `X-Idempotency-Key` es estable entre reintentos del mismo envío. Una respuesta con `status: "failed"` se registra como fallo aunque llegue con HTTP 201.

Para usar ese endpoint con una plantilla sin variables, configura `none`. Si el campo de configuración está vacío, se usa el endpoint anterior `/contacts/send`.

## 2. Preparar los tres contactos

```bash
cp aws/prueba-3-contactos.json /tmp/mantra-prueba-3.json
nano /tmp/mantra-prueba-3.json
```

Cambia los tres nombres y teléfonos de ejemplo por contactos que hayan autorizado recibir esa plantilla. Usa los nueve dígitos del móvil peruano en `phone` y deja `countryCode` en `"51"`. Adapta los campos personalizados de prueba si la plantilla los usa.

## 3. Solicitar el envío

Ejecuta el comando con el JSON de prueba. Si un contacto tiene una baja registrada en DynamoDB, la Lambda lo omite y lo cuenta en `sin_consentimiento`.

```bash
bash aws/probar-json-mantra.sh 919927636893 /tmp/mantra-prueba-3.json
```

Si el resumen muestra `"modo": "TEST"` y `"enviados": 3`, Mantra aceptó las tres solicitudes. Confirma la entrega en los chats de WhatsApp o en el historial de Mantra. DynamoDB guarda estas pruebas con identificadores propios y evita repetir las solicitudes aceptadas con los mismos teléfonos, grupo y plantilla.

Si el resumen muestra `fallidos`, corrige el problema y usa el `id` de 64 caracteres que aparece en la línea del error en CloudWatch. La prueba toma solo el contacto que corresponde a ese ID dentro del JSON. Esto también sirve para rechazos HTTP 400 de pruebas antiguas que quedaron como `REVIEW`. Ante una respuesta ambigua, verifica primero el historial de Mantra.

```bash
bash aws/probar-json-mantra.sh 919927636893 /tmp/mantra-prueba-3.json ID_DEL_ENVIO_FALLIDO
```

Si ves `pendientes_reintento`, vuelve a invocar el mismo JSON después del periodo de espera. La prueba manual conserva el Scheduler desactivado.

Para hacer solo una comprobación sin enviar, usa la Lambda en `DRY_RUN`. Puedes volver a ese modo desplegando `base` mientras el publicador siga sin configurar, o `prueba` con su rol e IP si ya lo configuraste. Ninguna de estas etapas habilita el Scheduler.
