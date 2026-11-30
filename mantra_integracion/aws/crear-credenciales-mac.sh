#!/usr/bin/env bash
set -euo pipefail

cuenta=${1:?Indica el ID de cuenta autorizado}
usuario=${2:-diego-deploy-mantra}
base="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

bash "$base/preparar-permisos-despliegue.sh" "$cuenta"
bash "$base/crear-usuario-iam.sh" "$cuenta" "$usuario" \
  "arn:aws:iam::${cuenta}:policy/JSIndustrialMantraDeployPolicy" --crear-clave
