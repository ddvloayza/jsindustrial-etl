#!/usr/bin/env bash
set -euo pipefail
umask 077

if (( $# != 2 )); then
  echo 'Uso: bash crear-publicador-srv02-iam.sh ID_CUENTA IP_PUBLICA_SRV02/32' >&2
  exit 2
fi

cuenta=$1
ip=$2
region=${MANTRA_AWS_REGION:-us-east-2}
stack=jsindustrial-mantra-srv02-iam
usuario=jsindustrial-srv02-origen
rol="arn:aws:iam::${cuenta}:role/jsindustrial-srv02-publicador"
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
template="$base/iam-publicador-srv02.yml"

[[ $cuenta =~ ^[0-9]{12}$ ]] || { echo 'Indica el ID de cuenta de 12 digitos.' >&2; exit 2; }
[[ -s $template ]] || { echo "Falta $template" >&2; exit 2; }
python3 - "$ip" <<'PY'
import ipaddress
import sys

try:
    address = ipaddress.IPv4Interface(sys.argv[1])
except ValueError:
    sys.exit("Indica la IPv4 publica de SRV-02 con /32.")
if not sys.argv[1].endswith("/32") or not address.ip.is_global or address.ip.is_multicast:
    sys.exit("Indica la IPv4 publica unicast de SRV-02 con /32.")
PY

actual=$(aws sts get-caller-identity --region "$region" --query Account --output text)
[[ $actual == "$cuenta" ]] || { echo "La sesion esta en la cuenta $actual." >&2; exit 1; }

aws cloudformation deploy --template-file "$template" --stack-name "$stack" --region "$region" \
  --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset \
  --parameter-overrides "PublisherIPv4Cidr=$ip"

printf 'PublisherRoleArn: %s\n' "$rol"
claves=$(aws iam list-access-keys --user-name "$usuario" --query 'length(AccessKeyMetadata)' --output text)
if [[ $claves != 0 ]]; then
  echo 'El usuario ya tiene una clave. Usa el archivo existente o coordina su rotacion con el administrador.' >&2
  exit 1
fi

out=$(mktemp -d "$HOME/mantra-srv02-iam.XXXXXXXX")
printf 'Archivos del publicador: %s\n' "$out"
cat > "$out/aws-config" <<EOF
[profile mantra-s3]
region = $region
role_arn = $rol
source_profile = mantra-s3-origen
role_session_name = srv-02-mantra
sts_regional_endpoints = regional
EOF

aws iam create-access-key --user-name "$usuario" --output json > "$out/access-key.tmp.json"
python3 - "$out" <<'PY'
import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
key = json.loads((out / "access-key.tmp.json").read_text())["AccessKey"]
(out / "aws-credentials").write_text(
    "[mantra-s3-origen]\n"
    f"aws_access_key_id = {key['AccessKeyId']}\n"
    f"aws_secret_access_key = {key['SecretAccessKey']}\n",
    encoding="utf-8",
)
PY
rm -- "$out/access-key.tmp.json"
printf 'Descarga %s/aws-config y %s/aws-credentials desde CloudShell.\n' "$out" "$out"
