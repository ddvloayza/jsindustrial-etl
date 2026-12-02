#!/usr/bin/env bash
set -euo pipefail
umask 077

if (( $# != 2 && $# != 3 )); then
  echo 'Uso: bash aws/probar-json-mantra.sh ID_CUENTA ARCHIVO_JSON [ID_ENVIO_A_REINTENTAR]' >&2
  exit 2
fi

cuenta=$1
entrada=$2
reintento=${3:-}
region=${MANTRA_AWS_REGION:-us-east-2}
stack=${MANTRA_AWS_STACK:-jsindustrial-mantra}
funcion="${stack}-worker"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

python3 - "$entrada" "$work/event.json" "$reintento" <<'PY'
import json
import re
import sys
from pathlib import Path

source, output, retry_id = sys.argv[1:]
data = json.loads(Path(source).read_text(encoding="utf-8"))
if not isinstance(data, dict) or set(data) != {"test_contacts"}:
    sys.exit("El JSON debe tener la propiedad test_contacts.")
rows = data["test_contacts"]
if type(rows) is not list or not 1 <= len(rows) <= 3:
    sys.exit("El JSON debe contener de 1 a 3 contactos.")
seen = set()
for i, row in enumerate(rows, 1):
    if not isinstance(row, dict) or not all(isinstance(v, str) for v in row.values()):
        sys.exit(f"Contacto {i}: usa un objeto con valores de texto.")
    phone = row.get("phone", "")
    if not re.fullmatch(r"9[0-9]{8}", phone) or row.get("countryCode") != "51" or not row.get("name", "").strip():
        sys.exit(f"Contacto {i}: revisa nombre, código de país 51 y teléfono peruano de 9 dígitos.")
    if phone in {"900000001", "900000002", "900000003"} or phone in seen:
        sys.exit(f"Contacto {i}: reemplaza el número de ejemplo y usa números distintos.")
    seen.add(phone)
if retry_id:
    if not re.fullmatch(r"[0-9a-f]{64}", retry_id):
        sys.exit("El ID de envío debe ser el id de 64 caracteres que figura en el log.")
    data["retry_job"] = retry_id
Path(output).write_text(json.dumps(data), encoding="utf-8")
PY

actual=$(aws sts get-caller-identity --region "$region" --query Account --output text)
[[ "$actual" == "$cuenta" ]] || { echo 'El perfil pertenece a otra cuenta.' >&2; exit 1; }
modo=$(aws lambda get-function-configuration --function-name "$funcion" --region "$region" \
  --query Environment.Variables.SEND_MODE --output text)
if [[ $modo != TEST && $modo != DRY_RUN ]]; then
  echo 'La Lambda debe estar en TEST o DRY_RUN para una prueba JSON.' >&2
  exit 1
fi
if [[ -n $reintento && $modo != TEST ]]; then
  echo 'El reintento manual de un contacto requiere el modo TEST.' >&2
  exit 1
fi

error=$(aws lambda invoke --function-name "$funcion" --region "$region" \
  --payload "fileb://$work/event.json" --query FunctionError --output text "$work/result.json")
python3 - "$work/result.json" <<'PY'
import json
import sys
from pathlib import Path
print(json.dumps(json.loads(Path(sys.argv[1]).read_text()), ensure_ascii=False, indent=2))
PY
[[ "$error" == None || "$error" == null || -z "$error" ]]
