"""Procesa hasta 70 contactos del buzón de cotizaciones por ejecución."""

import hashlib
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

import boto3
from botocore.exceptions import ClientError

PREFIX = "cotizaciones/"
MAX_CONTACTS = 70
MAX_TEST_CONTACTS = 3
MAX_BYTES = 8 * 1024 * 1024
BASE_URL = "https://wbpback.mantra.chat"
CONTROL_KEY = "send#control"
LEASE_KEY = "send#execution-lease"
PAUSE_CODES = {403, 406, 429}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def mantra_post(path, payload):
    request = Request(BASE_URL + path, data=json.dumps(payload).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with build_opener(NoRedirects()).open(request, timeout=8) as response:
            body = response.read(32_768)
            if path == "/contacts/send":
                try:
                    decoded = json.loads(body)
                    return response.status, isinstance(decoded, dict) and decoded.get("ok") is True
                except ValueError:
                    return response.status, False
            return response.status, False
    except HTTPError as exc:
        exc.close()
        return exc.code, False
    except (URLError, OSError):
        return None, False


def get_item(table, pk):
    return table.get_item(Key={"pk": pk}, ConsistentRead=True).get("Item", {})


def acquire_lease(table, context):
    now = int(time.time())
    expiration = now + max(1, (context.get_remaining_time_in_millis() + 999) // 1000) + 30
    try:
        table.put_item(
            Item={"pk": LEASE_KEY, "owner": context.aws_request_id, "expires_at": expiration},
            ConditionExpression="attribute_not_exists(pk) OR expires_at <= :now",
            ExpressionAttributeValues={":now": now},
        )
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def release_lease(table, context):
    try:
        table.update_item(
            Key={"pk": LEASE_KEY}, UpdateExpression="SET expires_at = :expired",
            ConditionExpression="#owner = :request_id",
            ExpressionAttributeNames={"#owner": "owner"},
            ExpressionAttributeValues={":request_id": context.aws_request_id, ":expired": 0},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def reserve(table, pk):
    try:
        table.put_item(
            Item={"pk": pk, "status": "RESERVED", "updated_at": int(time.time())},
            ConditionExpression="attribute_not_exists(pk)",
        )
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def set_result(table, pk, status, http):
    table.update_item(
        Key={"pk": pk},
        UpdateExpression="SET #status = :status, updated_at = :now, http_status = :http",
        ConditionExpression="#status = :reserved",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": status, ":reserved": "RESERVED", ":now": int(time.time()), ":http": http or 0
        },
    )


def parse_contact(item):
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        raise ValueError("ID de contacto inválido")
    if not re.fullmatch(r"[0-9a-f]{64}", item["id"]):
        raise ValueError("ID de contacto inválido")
    data = item.get("data")
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("Formato de contacto inválido")
    if not re.fullmatch(r"9[0-9]{8}", data.get("phone", "")) or data.get("countryCode") != "51":
        raise ValueError("Teléfono fuera del formato acordado")
    if not data.get("name", "").strip():
        raise ValueError("Contacto sin nombre")
    allowed = {"name", "phone", "countryCode"} | {f"custom_{i}" for i in range(1, 21)}
    return item["id"], {key: value for key, value in data.items() if key in allowed}


def files(s3, bucket, key):
    if key is not None:
        yield key
        return
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=PREFIX):
        for item in page.get("Contents", []):
            if valid_key(item["Key"]):
                yield item["Key"]


def valid_key(key):
    return isinstance(key, str) and re.fullmatch(r"cotizaciones/[0-9a-f]{64}\.json", key)


def read_contacts(s3, bucket, key):
    response = s3.get_object(Bucket=bucket, Key=key)
    with response["Body"] as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != key[len(PREFIX):-5]:
        raise ValueError("Tamaño o hash del archivo inválido")
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("format") != "mantra-s3-v1":
        raise ValueError("Formato de lote inválido")
    if not isinstance(doc.get("contacts"), list):
        raise ValueError("Lote sin lista de contactos")
    return doc["contacts"]


def leer_config_mantra():
    names = {"groupId": "MANTRA_GROUP_ID", "apiKey": "MANTRA_API_KEY", "templateId": "MANTRA_TEMPLATE_ID"}
    config = {key: os.environ.get(name, "").strip() for key, name in names.items()}
    if not all(config.values()):
        raise ValueError("Completa MANTRA_GROUP_ID, MANTRA_API_KEY y MANTRA_TEMPLATE_ID en la Lambda")
    return config


def prepare_test_contacts(data):
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_TEST_CONTACTS:
        raise ValueError(f"test_contacts debe contener de 1 a {MAX_TEST_CONTACTS} contactos")
    contacts, phones = [], set()
    for row in data:
        _, clean = parse_contact({"id": "0" * 64, "data": row})
        phone = clean["countryCode"] + clean["phone"]
        if phone in phones:
            raise ValueError("Los teléfonos de prueba deben ser distintos")
        phones.add(phone)
        identity = hashlib.sha256(f"prueba#{phone}".encode()).hexdigest()
        contacts.append({"id": identity, "data": clean})
    fingerprint = hashlib.sha256(json.dumps(contacts, sort_keys=True).encode()).hexdigest()
    return f"prueba#{fingerprint}", contacts


def handler(event, context):
    mode = os.environ["SEND_MODE"]
    is_test = "test_contacts" in event
    if is_test and (mode == "LIVE" or "object_key" in event):
        raise ValueError("La prueba JSON requiere TEST o DRY_RUN y no se combina con object_key")
    if mode == "TEST" and not is_test:
        raise ValueError("En modo TEST invoca con test_contacts")
    test_payload = prepare_test_contacts(event["test_contacts"]) if is_test else None
    max_limit = MAX_TEST_CONTACTS if is_test else MAX_CONTACTS
    limit = event.get("limit", max_limit)
    key = event.get("object_key")
    if type(limit) is not int or not 1 <= limit <= max_limit or (key is not None and not valid_key(key)):
        raise ValueError(f"limit debe ser 1 a {max_limit} y object_key debe ser un objeto generado por el publicador")
    live = mode in ("LIVE", "TEST")
    bucket = os.environ["EXPORT_BUCKET"]
    s3 = boto3.client("s3")
    table = boto3.resource("dynamodb").Table(os.environ["STATE_TABLE"])
    if not live:
        return process_batch(s3, table, bucket, key, limit, mode, context, test_payload)
    if not acquire_lease(table, context):
        result = {"modo": mode, "enviados": 0, "fin": "OTRA_EJECUCION_ACTIVA"}
        print(json.dumps(result))
        return result
    try:
        return process_batch(s3, table, bucket, key, limit, mode, context, test_payload)
    finally:
        release_lease(table, context)


def process_batch(s3, table, bucket, key, limit, mode, context, test_payload=None):
    live = mode in ("LIVE", "TEST")
    config = None
    summary = {"modo": mode, "revisados": 0, "enviados": 0,
               "sin_consentimiento": 0, "repetidos": 0, "revision": 0, "invalidos": 0}

    def finish(reason):
        result = {**summary, "fin": reason}
        print(json.dumps(result))
        return result

    if live and get_item(table, CONTROL_KEY).get("status") == "PAUSED":
        return finish("PAUSADO")

    def pause(http):
        table.put_item(Item={"pk": CONTROL_KEY, "status": "PAUSED",
                             "http_status": http, "updated_at": int(time.time())})

    object_keys = (test_payload[0],) if test_payload else files(s3, bucket, key)
    for object_key in object_keys:
        if context.get_remaining_time_in_millis() < 30_000:
            return finish("TIEMPO")
        cursor_key = "file#" + object_key
        cursor = get_item(table, cursor_key)
        if cursor.get("done") and key is None:
            continue
        try:
            contacts = test_payload[1] if test_payload else read_contacts(s3, bucket, object_key)
        except ValueError:
            summary["invalidos"] += 1
            if live:
                table.put_item(Item={"pk": cursor_key, "done": True, "status": "INVALID_FILE"})
            continue
        offset = int(cursor.get("offset", 0))
        for i in range(offset, len(contacts)):
            if context.get_remaining_time_in_millis() < 30_000:
                return finish("TIEMPO")
            if summary["revisados"] >= limit:
                return finish("LIMITE")
            summary["revisados"] += 1
            try:
                contact_id, data = parse_contact(contacts[i])
            except ValueError:
                summary["invalidos"] += 1
            else:
                consent = get_item(table, "consent#" + data["countryCode"] + data["phone"])
                if consent.get("allowed") is not True:
                    summary["sin_consentimiento"] += 1
                elif live:
                    if config is None:
                        config = leer_config_mantra()
                    job_id = hashlib.sha256(json.dumps(
                        [config["groupId"], config["templateId"], contact_id]
                    ).encode()).hexdigest()
                    job_key = "send#" + job_id
                    if get_item(table, job_key):
                        summary["repetidos"] += 1
                    else:
                        credentials = {k: config[k] for k in ("groupId", "apiKey")}
                        code, _ = mantra_post("/contacts/new", {**credentials, "data": data})
                        if code not in (200, 201):
                            print(json.dumps({"fase": "contacto", "id": job_id, "http": code}))
                            if code in PAUSE_CODES:
                                pause(code)
                                return finish("PAUSADO")
                            if code != 400:
                                return finish("ERROR_CONTACTO")
                            summary["invalidos"] += 1
                        # Consultar bajas nuevamente antes de reservar el envío.
                        elif get_item(table, "consent#" + data["countryCode"] + data["phone"]).get("allowed") is not True:
                            summary["sin_consentimiento"] += 1
                        elif reserve(table, job_key):
                            code, accepted = mantra_post("/contacts/send", {
                                **config, "phone": data["phone"], "countryCode": data["countryCode"]
                            })
                            status = "ACCEPTED" if code == 201 and accepted else "REVIEW"
                            set_result(table, job_key, status, code)
                            summary["enviados" if status == "ACCEPTED" else "revision"] += 1
                            print(json.dumps({"fase": "plantilla", "id": job_id, "http": code, "estado": status}))
                            if code in PAUSE_CODES:
                                pause(code)
                                return finish("PAUSADO")
                            if status == "REVIEW":
                                return finish("REVISAR_ENVIO")
                        else:
                            summary["repetidos"] += 1
            if live:
                table.put_item(Item={"pk": cursor_key, "offset": i + 1, "done": i + 1 == len(contacts)})
    return finish("SIN_MAS_ARCHIVOS")
