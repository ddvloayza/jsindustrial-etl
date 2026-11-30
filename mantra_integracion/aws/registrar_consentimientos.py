"""Carga autorizaciones y bajas desde un CSV validado por el cliente."""

import argparse
import csv
import re
from pathlib import Path


def leer_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != ["telefono", "estado", "referencia"]:
            raise ValueError("Columnas requeridas en orden: telefono,estado,referencia")
        rows = {}
        for row in reader:
            phone = (row["telefono"] or "").strip()
            status = (row["estado"] or "").strip().upper()
            evidence = (row["referencia"] or "").strip()
            if not re.fullmatch(r"9[0-9]{8}", phone) or status not in ("ALTA", "BAJA") or not evidence:
                raise ValueError(f"Registro inválido en la fila {reader.line_num}")
            if phone in rows:
                raise ValueError(f"Teléfono repetido en la fila {reader.line_num}")
            rows[phone] = (status == "ALTA", evidence)
        return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--cuenta", required=True)
    parser.add_argument("--perfil", required=True)
    parser.add_argument("--tabla", required=True)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--aplicar", action="store_true")
    args = parser.parse_args()
    rows = leer_csv(args.csv)
    if not args.aplicar:
        print(f"CSV validado. Registros: {len(rows)}")
        return

    import boto3
    from datetime import datetime, timezone

    session = boto3.Session(profile_name=args.perfil, region_name=args.region)
    if session.client("sts").get_caller_identity()["Account"] != args.cuenta:
        raise ValueError("El perfil no pertenece a la cuenta indicada")
    table = session.resource("dynamodb").Table(args.tabla)
    now = datetime.now(timezone.utc).isoformat()
    with table.batch_writer() as batch:
        for phone, (allowed, evidence) in rows.items():
            batch.put_item(Item={"pk": "consent#51" + phone, "allowed": allowed,
                                 "reference": evidence, "updated_at": now})
    print(f"Registros aplicados: {len(rows)}")


if __name__ == "__main__":
    main()
