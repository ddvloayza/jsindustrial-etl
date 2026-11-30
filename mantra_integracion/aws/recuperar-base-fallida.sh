#!/usr/bin/env bash
set -euo pipefail
umask 077

cuenta=${1:?Indica el ID de cuenta autorizado}
region=${MANTRA_AWS_REGION:-us-east-2}
stack=jsindustrial-mantra
actual=$(aws sts get-caller-identity --query Account --output text)
[[ "$actual" == "$cuenta" ]] || { echo 'La sesión apunta a otra cuenta.' >&2; exit 1; }
estado=$(aws cloudformation describe-stacks --stack-name "$stack" --region "$region" \
  --query 'Stacks[0].StackStatus' --output text)
case "$estado" in
  ROLLBACK_FAILED|ROLLBACK_COMPLETE|DELETE_FAILED) ;;
  *) echo "El stack está en $estado. No se limpiará." >&2; exit 1 ;;
esac

politica="arn:aws:iam::${cuenta}:policy/JSIndustrialMantraDeployPolicy"
version=$(aws iam get-policy --policy-arn "$politica" --query Policy.DefaultVersionId --output text)
archivo=$(mktemp)
trap 'rm -f -- "$archivo"' EXIT
aws iam get-policy-version --policy-arn "$politica" --version-id "$version" \
  --query PolicyVersion.Document --output json > "$archivo"

if python3 - "$archivo" "$region" "$cuenta" <<'PY'
import json
import sys
from pathlib import Path

path, region, account = sys.argv[1:]
doc = json.loads(Path(path).read_text())
statements = [
    {"Effect": "Allow", "Action": "cloudformation:DeleteStack",
     "Resource": f"arn:aws:cloudformation:{region}:{account}:stack/jsindustrial-mantra/*"},
    {"Effect": "Allow", "Action": "scheduler:DeleteSchedule",
     "Resource": f"arn:aws:scheduler:{region}:{account}:schedule/jsindustrial-mantra/*"},
]
missing = [s for s in statements if s not in doc["Statement"]]
if not missing:
    sys.exit(3)
doc["Statement"].extend(missing)
Path(path).write_text(json.dumps(doc, separators=(",", ":")))
PY
then
  aws iam create-policy-version --policy-arn "$politica" --set-as-default \
    --policy-document "file://$archivo" --query PolicyVersion.VersionId --output text
else
  status=$?
  [[ $status == 3 ]] || exit "$status"
fi

aws cloudformation delete-stack --stack-name "$stack" --region "$region"
aws cloudformation wait stack-delete-complete --stack-name "$stack" --region "$region"
printf 'Limpieza completada en %s. Ya se puede volver a desplegar la base.\n' "$region"
