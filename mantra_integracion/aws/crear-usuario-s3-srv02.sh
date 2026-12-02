#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 1 || ! $1 =~ ^[0-9]{12}$ ]]; then
  echo 'Uso: bash crear-usuario-s3-srv02.sh ID_CUENTA' >&2
  exit 2
fi

cuenta=$1
usuario=jsindustrial-srv02-s3
region=${MANTRA_AWS_REGION:-us-east-2}
actual=$(aws sts get-caller-identity --region "$region" --query Account --output text)
[[ $actual == "$cuenta" ]] || { echo "La sesion esta en la cuenta $actual." >&2; exit 1; }

if etiqueta=$(aws iam get-user --user-name "$usuario" \
    --query 'User.Tags[?Key==`MantraPublisher`].Value | [0]' --output text 2>&1); then
  [[ $etiqueta == SRV02 ]] || { echo 'Ya existe un usuario con ese nombre. Revisa su identidad.' >&2; exit 1; }
elif [[ $etiqueta == *NoSuchEntity* ]]; then
  aws iam create-user --user-name "$usuario" --tags Key=MantraPublisher,Value=SRV02 >/dev/null
else
  printf '%s\n' "$etiqueta" >&2
  exit 1
fi

printf 'Usuario publicador: arn:aws:iam::%s:user/%s\n' "$cuenta" "$usuario"
claves=$(aws iam list-access-keys --user-name "$usuario" --query 'length(AccessKeyMetadata)' --output text)
if [[ $claves != 0 ]]; then
  echo 'El usuario ya tiene una clave. Usa su archivo original o coordina la rotacion.' >&2
  exit 1
fi

out=$(mktemp -d "$HOME/mantra-srv02-s3.XXXXXXXX")
printf 'Archivos del publicador: %s\n' "$out"
printf '[profile mantra-s3]\nregion = %s\n' "$region" > "$out/aws-config"
aws iam create-access-key --user-name "$usuario" --output json > "$out/access-key.tmp.json"
python3 - "$out" <<'PY'
import json
import sys
from pathlib import Path

out = Path(sys.argv[1])
key = json.loads((out / "access-key.tmp.json").read_text())["AccessKey"]
(out / "aws-credentials").write_text(
    "[mantra-s3]\n"
    f"aws_access_key_id = {key['AccessKeyId']}\n"
    f"aws_secret_access_key = {key['SecretAccessKey']}\n",
    encoding="utf-8",
)
PY
rm -- "$out/access-key.tmp.json"
printf 'Descarga %s/aws-config y %s/aws-credentials desde CloudShell.\n' "$out" "$out"
