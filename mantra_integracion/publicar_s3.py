"""Publica en S3 un lote de contactos generado por el SP."""

import argparse
import hashlib
import json
import os
import re
from datetime import date
from pathlib import Path

from exportar_contactos import FECHA_MINIMA, build_contact, load_config, load_manual_export


def preparar_lote(rows, config):
    contacts = []
    for row in rows:
        if date.fromisoformat(row["fecha"]) < FECHA_MINIMA:
            raise ValueError("El archivo contiene cotizaciones anteriores al corte")
        phone, data = build_contact(row, config)
        if phone != row["_telefono_normalizado"]:
            raise ValueError("El teléfono del contacto no coincide con su identificador")
        identity = json.dumps([row["_codidtcot"].strip(), data["countryCode"], phone])
        contacts.append({"id": hashlib.sha256(identity.encode()).hexdigest(), "data": data})
    contacts.sort(key=lambda contact: contact["id"])
    body = json.dumps({"format": "mantra-s3-v1", "contacts": contacts},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return body


def publicar(settings, key, body):
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError

    config_file = Path(settings["config_file"])
    if not config_file.is_absolute() or not config_file.is_file():
        raise ValueError("s3.config_file debe apuntar a un archivo de perfil AWS existente")
    os.environ["AWS_CONFIG_FILE"] = str(config_file)
    session = boto3.Session(profile_name=settings["profile"], region_name=settings["region"])
    credentials = session.get_credentials()
    if credentials is None or not credentials.get_frozen_credentials().token:
        raise ValueError("El perfil AWS debe proporcionar credenciales temporales")
    s3 = session.client("s3", config=Config(ignore_configured_endpoint_urls=True))
    try:
        s3.put_object(Bucket=settings["bucket"], Key=key, ExpectedBucketOwner=settings["account_id"],
                      Body=body, ContentType="application/json", ServerSideEncryption="AES256",
                      IfNoneMatch="*")
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "PreconditionFailed":
            return "YA_PUBLICADO"
        raise
    return "PUBLICADO"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--json-file", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    config = load_config(args.config)
    settings = config.get("s3", {})
    required = ("bucket", "prefix", "account_id", "region", "profile", "config_file")
    if any(not isinstance(settings.get(key), str) or not settings[key].strip() for key in required):
        raise ValueError("Completa s3.bucket, prefix, account_id, region, profile y config_file")
    if not re.fullmatch(r"[0-9]{12}", settings["account_id"]):
        raise ValueError("s3.account_id debe ser el ID de 12 dígitos del dueño del bucket")

    rows, is_export = load_manual_export(args.json_file)
    if not is_export:
        raise ValueError("Usa un archivo completo generado por el SP")
    status = "SIN_CONTACTOS"
    key = None
    if rows:
        body = preparar_lote(rows, config)
        key = f"{settings['prefix'].rstrip('/')}/{hashlib.sha256(body).hexdigest()}.json"
        status = "DRY_RUN" if args.dry_run else publicar(settings, key, body)
    print(json.dumps({"estado": status, "contactos": len(rows), "objeto": key}))


if __name__ == "__main__":
    main()
