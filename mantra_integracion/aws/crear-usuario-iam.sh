#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 3 || $# -gt 4 || ( $# -eq 4 && $4 != --crear-clave ) ]]; then
  echo 'Uso: bash aws/crear-usuario-iam.sh ID_CUENTA USUARIO GRUPO_O_ARN_DE_POLITICA [--crear-clave]' >&2
  exit 2
fi

cuenta=$1
usuario=$2
acceso=$3
modo=${4:-}

if [[ ! $cuenta =~ ^[0-9]{12}$ || ! $usuario =~ ^[A-Za-z0-9+=,.@_-]{1,64}$ ]]; then
  echo 'Revisa el ID de cuenta y el nombre de usuario.' >&2
  exit 2
fi

actual=$(aws sts get-caller-identity --query Account --output text)
if [[ $actual != "$cuenta" ]]; then
  echo 'La sesión de AWS pertenece a otra cuenta. Revisa el perfil antes de continuar.' >&2
  exit 1
fi

if [[ $acceso == "arn:aws:iam::$cuenta:policy/"* ]]; then
  aws iam get-policy --policy-arn "$acceso" >/dev/null
  assign=(attach-user-policy --policy-arn "$acceso")
else
  if [[ ! $acceso =~ ^[A-Za-z0-9+=,.@_-]{1,128}$ ]]; then
    echo 'Indica un grupo IAM o una política de la cuenta.' >&2
    exit 2
  fi
  aws iam get-group --group-name "$acceso" >/dev/null
  assign=(add-user-to-group --group-name "$acceso")
fi

aws iam create-user --user-name "$usuario" --query User.Arn --output text
aws iam "${assign[@]}" --user-name "$usuario"

if [[ $modo == --crear-clave ]]; then
  umask 077
  archivo=$(mktemp "${HOME}/${usuario}-keys.XXXXXXXX")
  trap 'rm -f -- "$archivo"' EXIT
  aws iam create-access-key --user-name "$usuario" --output json \
    | python3 -c 'import csv,json,sys; k=json.load(sys.stdin)["AccessKey"]; w=csv.writer(sys.stdout); w.writerow(["User name","Access key ID","Secret access key"]); w.writerow([k["UserName"],k["AccessKeyId"],k["SecretAccessKey"]])' > "$archivo"
  trap - EXIT
  printf 'Descarga el archivo desde CloudShell → Actions → Download file\n%s\n' "$archivo"
  exit 0
fi

aws iam attach-user-policy --user-name "$usuario" \
  --policy-arn arn:aws:iam::aws:policy/SignInLocalDevelopmentAccess

echo 'Usuario creado. El administrador debe habilitar su acceso a consola y configurar MFA.'
echo "Inicio de sesión IAM: https://$cuenta.signin.aws.amazon.com/console"
