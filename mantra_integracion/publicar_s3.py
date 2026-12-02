"""Publica en S3 un lote de contactos generado por el SP."""

import argparse
import hashlib
import json
import os
import re
from datetime import date
from pathlib import Path

from exportar_contactos import FECHA_MINIMA, build_contact, load_config, load_manual_export


MAX_OBJECT_BYTES = 8 * 1024 * 1024
BODY_START = b'{"contacts":['
BODY_END = b'],"format":"mantra-s3-v1"}'


def preparar_lotes(rows, config):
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
    overhead = len(BODY_START) + len(BODY_END)
    parts = []
    size = overhead
    for contact in contacts:
        encoded = json.dumps(contact, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(encoded) + overhead > MAX_OBJECT_BYTES:
            raise ValueError("Un contacto supera el tamano maximo de un objeto para la Lambda")
        if size + len(encoded) + bool(parts) > MAX_OBJECT_BYTES:
            yield BODY_START + b",".join(parts) + BODY_END
            parts = []
            size = overhead
        size += len(encoded) + bool(parts)
        parts.append(encoded)
    if parts:
        yield BODY_START + b",".join(parts) + BODY_END


def publicar(settings, key, body):
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError

    config_file = Path(settings["config_file"])
    if not config_file.is_absolute() or not config_file.is_file():
        raise ValueError("s3.config_file debe apuntar a un archivo de perfil AWS existente")
    os.environ["AWS_CONFIG_FILE"] = str(config_file)
    authentication = settings.get("authentication", "temporary")
    if authentication not in ("temporary", "iam-user"):
        raise ValueError("s3.authentication debe ser temporary o iam-user")
    credentials_file = settings.get("credentials_file")
    if authentication == "iam-user" and not credentials_file:
        raise ValueError("Configura s3.credentials_file para usar el usuario IAM")
    if credentials_file is not None:
        if not isinstance(credentials_file, str):
            raise ValueError("s3.credentials_file debe ser una ruta absoluta")
        credentials_path = Path(credentials_file)
        if not credentials_path.is_absolute() or not credentials_path.is_file():
            raise ValueError("s3.credentials_file debe apuntar a un archivo AWS existente")
        os.environ["AWS_SHARED_CREDENTIALS_FILE"] = str(credentials_path)
    session = boto3.Session(profile_name=settings["profile"], region_name=settings["region"])
    credentials = session.get_credentials()
    if credentials is None:
        raise ValueError("No se encontraron credenciales para el perfil AWS")
    if authentication == "temporary" and not credentials.get_frozen_credentials().token:
        raise ValueError("El perfil AWS debe proporcionar credenciales temporales")
    if authentication == "iam-user" and credentials.method != "shared-credentials-file":
        raise ValueError("El usuario IAM debe cargar su clave desde el archivo de credenciales configurado")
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
    if settings["prefix"].rstrip("/") != "cotizaciones":
        raise ValueError("s3.prefix debe ser cotizaciones, que es el prefijo que lee la Lambda")

    rows, is_export = load_manual_export(args.json_file)
    if not is_export:
        raise ValueError("Usa un archivo completo generado por el SP")
    results = []
    for body in preparar_lotes(rows, config):
        key = f"{settings['prefix'].rstrip('/')}/{hashlib.sha256(body).hexdigest()}.json"
        status = "DRY_RUN" if args.dry_run else publicar(settings, key, body)
        results.append({"objeto": key, "estado": status})
    status = "SIN_CONTACTOS"
    if results:
        status = "PUBLICADO" if any(item["estado"] == "PUBLICADO" for item in results) else results[0]["estado"]
    summary = {"estado": status, "contactos": len(rows), "objeto": results[0]["objeto"] if len(results) == 1 else None}
    if len(results) > 1:
        summary["objetos"] = results
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
