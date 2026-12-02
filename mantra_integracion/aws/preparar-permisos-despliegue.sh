#!/usr/bin/env bash
set -euo pipefail
umask 077

cuenta=${1:?Indica el ID de cuenta AWS aprobado}
region=${MANTRA_AWS_REGION:-us-east-2}
[[ $region == us-east-1 || $region == us-east-2 ]] || { echo 'Usa us-east-1 o us-east-2.' >&2; exit 2; }
[[ $cuenta =~ ^[0-9]{12}$ ]] || { echo 'ID de cuenta inválido.' >&2; exit 2; }
actual=$(aws sts get-caller-identity --query Account --output text)
[[ $actual == "$cuenta" ]] || { echo "La sesión está en la cuenta $actual." >&2; exit 1; }
modo=${2:-}
[[ $# -le 2 && ( -z $modo || $modo == --actualizar-reintentos ) ]] || {
  echo 'Uso: bash aws/preparar-permisos-despliegue.sh ID_CUENTA [--actualizar-reintentos]' >&2
  exit 2
}
# Comprueba acceso regional antes de crear permisos.
aws cloudformation list-stacks --region "$region" --max-items 1 >/dev/null

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
python3 - "$cuenta" "$work" "$region" <<'PY'
import json
import sys
from pathlib import Path

account, out, region = sys.argv[1:]
prefix = "jsindustrial-mantra"
base = f"{region}:{account}"
bucket = f"arn:aws:s3:::{prefix}-{account}-datos-{region}"
artifacts = f"arn:aws:s3:::{prefix}-{account}-codigo-{region}"
table = f"arn:aws:dynamodb:{base}:table/{prefix}-estado"
function = f"arn:aws:lambda:{base}:function:{prefix}-worker"
log = f"arn:aws:logs:{base}:log-group:/aws/lambda/{prefix}-worker"
roles = f"arn:aws:iam::{account}:role/{prefix}/*"
boundary = f"arn:aws:iam::{account}:policy/JSIndustrialMantraRuntimeBoundary"
stack = f"arn:aws:cloudformation:{base}:stack/{prefix}/*"
schedule = f"arn:aws:scheduler:{base}:schedule/{prefix}/{prefix}-envios"
schedule_group = f"arn:aws:scheduler:{base}:schedule-group/{prefix}"

def allow(actions, resources, condition=None):
    entry = {"Effect": "Allow", "Action": actions, "Resource": resources}
    if condition:
        entry["Condition"] = condition
    return entry

def save(name, statements):
    policy = {"Version": "2012-10-17", "Statement": statements}
    text = json.dumps(policy, separators=(",", ":"))
    assert len(text) <= 6144
    (Path(out) / f"{name}.json").write_text(text)

# El límite no concede permisos por sí solo. Solo limita los dos roles del stack.
save("JSIndustrialMantraRuntimeBoundary", [
    allow("s3:ListBucket", bucket),
    allow("s3:GetObject", f"{bucket}/cotizaciones/*"),
    allow(["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"], table),
    allow("dynamodb:Query", f"{table}/index/PendingRetries"),
    allow(["logs:CreateLogStream", "logs:PutLogEvents"], f"{log}:log-stream:*"),
    allow("lambda:InvokeFunction", function),
])

save("JSIndustrialMantraDeployPolicy", [
    allow(["cloudformation:CreateChangeSet", "cloudformation:DescribeChangeSet",
           "cloudformation:ExecuteChangeSet", "cloudformation:DeleteChangeSet", "cloudformation:DeleteStack",
           "cloudformation:DescribeStacks", "cloudformation:DescribeStackEvents",
           "cloudformation:ListStackResources", "cloudformation:GetTemplate",
           "cloudformation:GetTemplateSummary"], stack),
    allow("cloudformation:CreateChangeSet",
          f"arn:aws:cloudformation:{region}:aws:transform/Serverless-2016-10-31"),
    allow(["cloudformation:ValidateTemplate", "cloudformation:GetTemplateSummary"], "*",
          {"StringEquals": {"aws:RequestedRegion": region}}),
    allow("s3:*", [bucket, f"{bucket}/*"],
          {"StringEquals": {"aws:RequestedRegion": region}}),
    allow(["s3:ListBucket", "s3:GetBucketLocation"], artifacts),
    allow(["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"], f"{artifacts}/deploy/*"),
    allow("lambda:*", [function, f"{function}:*"]),
    allow("dynamodb:*", table),
    allow("logs:*", [log, f"{log}:*"]),
    allow("logs:DescribeLogGroups", "*",
          {"StringEquals": {"aws:RequestedRegion": region}}),
    allow("scheduler:*", [schedule, schedule_group]),
    allow("scheduler:DeleteSchedule", f"arn:aws:scheduler:{base}:schedule/{prefix}/*"),
    allow(["iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies",
           "iam:ListAttachedRolePolicies", "iam:DeleteRole", "iam:DeleteRolePolicy",
           "iam:PutRolePolicy", "iam:UpdateAssumeRolePolicy", "iam:UpdateRole",
           "iam:TagRole", "iam:UntagRole"], roles),
    allow("iam:CreateRole", roles,
          {"StringEquals": {"iam:PermissionsBoundary": boundary}}),
    allow("iam:PassRole", roles,
          {"StringEquals": {"iam:PassedToService": ["lambda.amazonaws.com", "scheduler.amazonaws.com"]}}),
    allow(["iam:GetPolicy", "iam:GetPolicyVersion"], boundary),
])
PY

if [[ $modo == --actualizar-reintentos ]]; then
  arn="arn:aws:iam::${cuenta}:policy/JSIndustrialMantraRuntimeBoundary"
  version=$(aws iam get-policy --policy-arn "$arn" --query Policy.DefaultVersionId --output text)
  aws iam get-policy-version --policy-arn "$arn" --version-id "$version" \
    --query PolicyVersion.Document --output json > "$work/existente.json"
  python3 - "$work" <<'PY'
import json
import sys
from pathlib import Path

work = Path(sys.argv[1])
previous = json.loads((work / "existente.json").read_text())
target = json.loads((work / "JSIndustrialMantraRuntimeBoundary.json").read_text())
permission = next(item for item in target["Statement"] if item["Action"] == "dynamodb:Query")
if permission not in previous["Statement"]:
    previous["Statement"].append(permission)
    (work / "actualizada.json").write_text(json.dumps(previous, separators=(",", ":")))
PY
  if [[ -f "$work/actualizada.json" ]]; then
    aws iam create-policy-version --policy-arn "$arn" --policy-document "file://$work/actualizada.json" \
      --set-as-default --query PolicyVersion.VersionId --output text
  fi
  echo 'Permiso de lectura del índice de reintentos configurado.'
  exit 0
fi

codigo="jsindustrial-mantra-${cuenta}-codigo-${region}"
if ! aws s3api head-bucket --bucket "$codigo" --expected-bucket-owner "$cuenta" --region "$region" >/dev/null 2>&1; then
  create_args=(--bucket "$codigo" --region "$region")
  if [[ $region != us-east-1 ]]; then
    create_args+=(--create-bucket-configuration "LocationConstraint=$region")
  fi
  aws s3api create-bucket "${create_args[@]}" >/dev/null
fi
aws s3api put-public-access-block --bucket "$codigo" --region "$region" \
  --expected-bucket-owner "$cuenta" \
  --public-access-block-configuration 'BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true'

for nombre in JSIndustrialMantraRuntimeBoundary JSIndustrialMantraDeployPolicy; do
  arn="arn:aws:iam::${cuenta}:policy/${nombre}"
  if respuesta=$(aws iam get-policy --policy-arn "$arn" --query Policy.DefaultVersionId --output text 2>&1); then
    aws iam get-policy-version --policy-arn "$arn" --version-id "$respuesta" \
      --query PolicyVersion.Document --output json > "$work/existente.json"
    python3 - "$work/${nombre}.json" "$work/existente.json" <<'PY'
import json
import sys
from pathlib import Path

def normalized(node):
    if isinstance(node, dict):
        return {k: normalized(v) for k, v in node.items()}
    if isinstance(node, list):
        return sorted((normalized(v) for v in node), key=lambda v: json.dumps(v, sort_keys=True))
    return node

expected, existing = (normalized(json.loads(Path(p).read_text())) for p in sys.argv[1:])
if expected != existing:
    sys.exit("La política ya existe con otro contenido. Revísala antes de adjuntarla.")
PY
  elif [[ "$respuesta" == *NoSuchEntity* ]]; then
    aws iam create-policy --policy-name "$nombre" --policy-document "file://$work/${nombre}.json" \
      --query Policy.Arn --output text
  else
    printf '%s\n' "$respuesta" >&2
    exit 1
  fi
done
printf 'Listo. Política para el usuario: arn:aws:iam::%s:policy/JSIndustrialMantraDeployPolicy\n' "$cuenta"
