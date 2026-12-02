#!/usr/bin/env bash
set -euo pipefail
umask 077

if (( $# > 1 )); then
  echo 'Uso: bash aws/crear-certificados-srv02.sh [DIRECTORIO_NUEVO]' >&2
  exit 2
fi

destino=${1:-"$HOME/mantra-srv02-pki"}
if [[ -e "$destino" || -L "$destino" ]]; then
  echo "Ya existe $destino. Usa el material existente o indica otro directorio." >&2
  exit 2
fi

command -v openssl >/dev/null
mkdir -m 700 -- "$destino"
cd -- "$destino"

cat > ca.cnf <<'EOF'
[req]
prompt = no
distinguished_name = dn
x509_extensions = ca

[dn]
CN = JSIndustrial Mantra SRV02 CA

[ca]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
EOF

cat > cliente.cnf <<'EOF'
[cliente]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature
extendedKeyUsage = clientAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid,issuer
EOF

echo 'Elige una frase de paso para cifrar la llave de la CA.'
openssl req -new -x509 -newkey rsa:3072 -sha256 -days 730 -config ca.cnf \
  -keyout ca-privada.key -out ca-publica.pem
openssl req -new -newkey rsa:2048 -nodes -sha256 -subj '/CN=srv-02-mantra' \
  -keyout publicador.key -out publicador.csr
openssl x509 -req -in publicador.csr -CA ca-publica.pem -CAkey ca-privada.key \
  -CAcreateserial -days 90 -sha256 -extfile cliente.cnf -extensions cliente -out publicador.crt
openssl verify -purpose sslclient -CAfile ca-publica.pem publicador.crt

printf 'Archivos generados en %s\n' "$PWD"
printf '%s\n' 'CloudShell: ca-publica.pem.' 'SRV-02: publicador.crt y publicador.key.'
