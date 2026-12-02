#!/usr/bin/env bash
set -euo pipefail

if [[ $# -eq 2 && ( $2 == base || $2 == prueba-json ) ]]; then
  publicador=''
  ip=''
  etapa=$2
elif (( $# >= 3 && $# <= 4 )); then
  publicador=$2
  ip=$3
  etapa=${4:-prueba}
else
  echo 'Uso para preparar AWS sin SRV-02: bash aws/instalar-cloudshell.sh ID_CUENTA base|prueba-json' >&2
  echo 'Uso: bash aws/instalar-cloudshell.sh ID_CUENTA ARN_PUBLICADOR IP_PUBLICA/32|--sin-ip [prueba|piloto|produccion]' >&2
  exit 2
fi

cuenta=$1
region=${MANTRA_AWS_REGION:-us-east-2}
stack=${MANTRA_AWS_STACK:-jsindustrial-mantra}
template="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/aws-s3-scheduler.yml"

if [[ ! $cuenta =~ ^[0-9]{12}$ ]]; then
  echo 'Indica un ID de cuenta válido.' >&2
  exit 2
fi
if [[ ! $stack =~ ^[A-Za-z][A-Za-z0-9-]{0,47}$ ]]; then
  echo 'El nombre del stack debe comenzar con una letra y tener hasta 48 caracteres.' >&2
  exit 2
fi
if [[ $etapa != base && $etapa != prueba-json ]]; then
  if [[ ! $publicador =~ ^arn:aws:iam::${cuenta}:(role|user)/.+$ ]]; then
    echo 'Indica el ARN de un usuario o rol publicador de esa misma cuenta.' >&2
    exit 2
  fi
  if [[ $ip == --sin-ip ]]; then
    ip=''
  else
    python3 - "$ip" <<'PY'
import ipaddress
import sys
try:
    address = ipaddress.IPv4Interface(sys.argv[1])
    assert sys.argv[1].endswith("/32") and address.ip.is_global
except (ValueError, AssertionError):
    sys.exit("Usa la IPv4 pública real del servidor publicador en formato /32.")
PY
  fi
fi

case "$etapa" in
  base|prueba) modo=DRY_RUN; horario=DISABLED ;;
  prueba-json) modo=TEST; horario=DISABLED ;;
  piloto) modo=LIVE; horario=DISABLED ;;
  produccion) modo=LIVE; horario=ENABLED ;;
  *) echo 'Etapa no reconocida.' >&2; exit 2 ;;
esac

configurar_por_defecto=0
plantilla_nueva=${MANTRA_TEMPLATE_ID_NUEVO:-}
campos_plantilla=${MANTRA_TEMPLATE_PARAM_FIELDS_NUEVO:-}
formato_campos='^(none|(name|custom_([1-9]|1[0-9]|20))([|](name|custom_([1-9]|1[0-9]|20)))*)$'
if [[ -n $campos_plantilla && ! $campos_plantilla =~ $formato_campos ]]; then
  echo 'MANTRA_TEMPLATE_PARAM_FIELDS_NUEVO admite name y custom_1 a custom_20 separados por |. Usa none si no hay variables.' >&2
  exit 2
fi
if [[ $etapa == prueba-json && -z $plantilla_nueva ]]; then configurar_por_defecto=1; fi
pedir_mantra=${MANTRA_CONFIGURAR:-$configurar_por_defecto}
if [[ -n $plantilla_nueva ]] && {
  [[ ! $plantilla_nueva =~ ^[a-zA-Z0-9_-]+$ ]] || [[ $pedir_mantra == 1 ]]
}; then
  echo 'Indica un ID de plantilla válido en MANTRA_TEMPLATE_ID_NUEVO y úsalo sin MANTRA_CONFIGURAR=1.' >&2
  exit 2
fi
if [[ $pedir_mantra == 1 && ( ${MANTRA_DEPLOY_RESTRINGIDO:-0} != 1 || ! -t 0 ) ]]; then
  echo 'Para ingresar las credenciales usa una terminal interactiva con MANTRA_DEPLOY_RESTRINGIDO=1.' >&2
  exit 2
fi

actual=$(aws sts get-caller-identity --region "$region" --query Account --output text)
if [[ $actual != "$cuenta" ]]; then
  echo "CloudShell está en la cuenta $actual. Esperaba $cuenta." >&2
  exit 1
fi

params=("SendMode=$modo" "SchedulerState=$horario")
if [[ -n $plantilla_nueva ]]; then
  params+=("MantraTemplateId=$plantilla_nueva")
fi
if [[ -n $campos_plantilla ]]; then
  params+=("MantraTemplateParamFields=$campos_plantilla")
fi
if [[ $etapa != prueba-json ]]; then
  params+=("PublisherRoleArn=$publicador" "PublisherIPv4Cidr=$ip")
fi
if [[ ${MANTRA_DEPLOY_RESTRINGIDO:-0} == 1 ]]; then
  if [[ ( $region != us-east-1 && $region != us-east-2 ) || $stack != jsindustrial-mantra ]]; then
    echo 'Usa la misma región del script de permisos (us-east-1 o us-east-2) y los nombres predeterminados.' >&2
    exit 2
  fi
  boundary="arn:aws:iam::${cuenta}:policy/JSIndustrialMantraRuntimeBoundary"
  if previous=$(aws cloudformation describe-stacks --stack-name "$stack" --region "$region" \
      --query 'Stacks[0].Parameters[?ParameterKey==`RuntimeRoleBoundaryArn`].ParameterValue | [0]' --output text 2>&1); then
    if [[ $previous != "$boundary" ]]; then
      echo 'El stack existente usa otro modo de despliegue. Revisa el stack antes de cambiar el bucket o la tabla.' >&2
      exit 1
    fi
  elif [[ $previous != *'does not exist'* ]]; then
    printf '%s\n' "$previous" >&2
    exit 1
  fi
  params+=(
    "RuntimeRoleBoundaryArn=$boundary"
    "RestrictedBucketName=jsindustrial-mantra-${cuenta}-datos-${region}"
  )
  umask 077
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  packaged="$work/packaged.yml"
  overrides=("${params[@]}")
  if [[ $pedir_mantra == 1 ]]; then
    values_file="$work/parameters.json"
    python3 - "$values_file" "${params[@]}" <<'PY'
import getpass
import json
import sys
import warnings
from pathlib import Path

warnings.simplefilter("error", getpass.GetPassWarning)
path = Path(sys.argv[1])
parameters = dict(value.split("=", 1) for value in sys.argv[2:])
for name, prompt in [("MantraGroupId", "groupId"), ("MantraApiKey", "apiKey"),
                     ("MantraTemplateId", "templateId")]:
    value = getpass.getpass(f"Mantra {prompt} (oculto): ").strip()
    if not value:
        sys.exit(f"Falta {prompt}.")
    parameters[name] = value
path.write_text(json.dumps([{"ParameterKey": k, "ParameterValue": v} for k, v in parameters.items()]))
PY
    overrides=("file://$values_file")
  fi
  aws cloudformation package --template-file "$template" --region "$region" \
    --s3-bucket "jsindustrial-mantra-${cuenta}-codigo-${region}" --s3-prefix deploy \
    --output-template-file "$packaged"
  aws cloudformation deploy --template-file "$packaged" --stack-name "$stack" --region "$region" \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides "${overrides[@]}"
else
  sam_params=()
  for param in "${params[@]}"; do
    value=${param#*=}
    if [[ -z $value ]]; then value="''"; fi
    sam_params+=("ParameterKey=${param%%=*},ParameterValue=$value")
  done
  sam deploy --template-file "$template" --stack-name "$stack" --region "$region" \
    --resolve-s3 --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
    --parameter-overrides "${sam_params[@]}"
fi

aws cloudformation describe-stacks --stack-name "$stack" --region "$region" \
  --query 'Stacks[0].Outputs[*].[OutputKey,OutputValue]' --output table
