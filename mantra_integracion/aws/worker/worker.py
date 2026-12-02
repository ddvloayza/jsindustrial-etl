"""Procesa hasta 70 contactos del buzón de cotizaciones por ejecución."""

import hashlib
import json
import os
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import NAMESPACE_URL, uuid5

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

PREFIX = "cotizaciones/"
MAX_CONTACTS = 70
MAX_TEST_CONTACTS = 3
MAX_BYTES = 8 * 1024 * 1024
BASE_URL = "https://wbpback.mantra.chat"
CONTROL_KEY = "send#control"
LEASE_KEY = "send#execution-lease"
PAUSE_CODES = {403, 406}
REJECTION_CODES = {400, 404, 422}
MAX_ATTEMPTS = 3
RETRY_DELAY = 15 * 60
RETRY_INDEX = "PendingRetries"
TEMPLATE_PATH = "/contacts/send"
PARAMETERIZED_TEMPLATE_PATH = "/contacts/send-template-params"
CUSTOM_FIELDS = {f"custom_{i}" for i in range(1, 21)}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def provider_error_code(body):
    detail = body.get("error")
    nested_code = detail.get("code") if isinstance(detail, dict) else None
    for candidate in (body.get("errorCode"), body.get("code"), nested_code):
        if (type(candidate) is int and 0 <= candidate <= 999_999_999) or candidate == "RATE_LIMITED":
            return candidate
    return None


def mantra_post(path, payload, headers=None):
    request = Request(BASE_URL + path, data=json.dumps(payload).encode("utf-8"),
                      headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
    try:
        with build_opener(NoRedirects()).open(request, timeout=8) as response:
            body = response.read(32_768)
            if path in (TEMPLATE_PATH, PARAMETERIZED_TEMPLATE_PATH):
                try:
                    decoded = json.loads(body)
                except ValueError:
                    decoded = None
                if isinstance(decoded, dict):
                    failed = decoded.get("status") == "failed"
                    return response.status, decoded.get("ok") is True and not failed, failed, provider_error_code(decoded)
            return response.status, False, False, None
    except HTTPError as exc:
        provider_code = None
        with exc:
            try:
                error = json.loads(exc.read(4096))
                if isinstance(error, dict):
                    provider_code = provider_error_code(error)
            except (ValueError, OSError, HTTPException, AttributeError):
                pass
        return exc.code, False, False, provider_code
    except (URLError, OSError, HTTPException):
        return None, False, False, None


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


def reserve(table, job, previous_status):
    condition = {"ConditionExpression": "attribute_not_exists(pk)"}
    if previous_status:
        condition = {
            "ConditionExpression": "#status = :previous",
            "ExpressionAttributeNames": {"#status": "status"},
            "ExpressionAttributeValues": {":previous": previous_status},
        }
    try:
        table.put_item(Item=job, **condition)
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def record_result(table, job, status, stage, http, provider_code=None):
    now = int(time.time())
    result = {**job, "status": status, "stage": stage, "http_status": http or 0, "updated_at": now}
    if provider_code is not None:
        result["provider_code"] = provider_code
    if status == "RETRY":
        result["retry_queue"] = job["scope"]
        result["retry_at"] = now + RETRY_DELAY * 2 ** (job["attempts"] - 1)
    table.put_item(Item=result, ConditionExpression="#status = :reserved AND #attempts = :attempt",
                   ExpressionAttributeNames={"#status": "status", "#attempts": "attempts"},
                   ExpressionAttributeValues={":reserved": "RESERVED", ":attempt": job["attempts"]})


def due_jobs(table, scope, limit):
    if not limit:
        return []
    return table.query(
        IndexName=RETRY_INDEX,
        KeyConditionExpression=Key("retry_queue").eq(scope) & Key("retry_at").lte(int(time.time())),
        ProjectionExpression="pk",
        Limit=limit,
    )["Items"]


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
    allowed = {"name", "phone", "countryCode"} | CUSTOM_FIELDS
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


def template_param_fields():
    raw = os.environ.get("MANTRA_TEMPLATE_PARAM_FIELDS", "").strip()
    if not raw:
        return None
    if raw == "none":
        return []
    fields = [field.strip() for field in raw.split("|")]
    if any(field not in CUSTOM_FIELDS and field != "name" for field in fields):
        raise ValueError("MANTRA_TEMPLATE_PARAM_FIELDS admite name y custom_1 a custom_20, separados por |")
    return fields


def template_request(config, data, fields, job_key):
    payload = {**config, "phone": data["phone"], "countryCode": data["countryCode"]}
    if fields is None:
        return TEMPLATE_PATH, payload, {}
    params = []
    for position, field in enumerate(fields, 1):
        value = data.get(field, "").strip()
        if not value:
            raise ValueError(f"PARAM_{position}_{field}_VACIO")
        params.append(value)
    payload.update(templateParams=params, externalId=job_key.removeprefix("send#"))
    payload.update({key: value[:500] for key, value in data.items() if key in CUSTOM_FIELDS})
    headers = {"X-Idempotency-Key": str(uuid5(NAMESPACE_URL, BASE_URL + "/" + job_key))}
    return PARAMETERIZED_TEMPLATE_PATH, payload, headers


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


def is_opted_out(table, data):
    allowed = get_item(table, "consent#" + data["countryCode"] + data["phone"]).get("allowed")
    return allowed is False


def delivery_scope(mode, config):
    return hashlib.sha256(json.dumps([mode, config["groupId"], config["templateId"]]).encode()).hexdigest()


def delivery_key(config, contact_id):
    identity = [config["groupId"], config["templateId"], contact_id]
    return "send#" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def handler(event, context):
    mode = os.environ["SEND_MODE"]
    is_test = "test_contacts" in event
    key = event.get("object_key")
    retry_id = event.get("retry_job")
    if is_test and (mode == "LIVE" or "object_key" in event):
        raise ValueError("La prueba JSON requiere TEST o DRY_RUN y no se combina con object_key")
    if mode == "TEST" and not is_test:
        raise ValueError("En modo TEST invoca con test_contacts")
    if "retry_job" in event and (
        mode not in ("LIVE", "TEST") or "object_key" in event
        or not isinstance(retry_id, str) or not re.fullmatch(r"[0-9a-f]{64}", retry_id)
    ):
        raise ValueError("retry_job requiere TEST o LIVE y el id de un envío, sin object_key")
    test_payload = prepare_test_contacts(event["test_contacts"]) if is_test else None
    max_limit = MAX_TEST_CONTACTS if is_test else MAX_CONTACTS
    limit = event.get("limit", max_limit)
    if type(limit) is not int or not 1 <= limit <= max_limit or (key is not None and not valid_key(key)):
        raise ValueError(f"limit debe ser 1 a {max_limit} y object_key debe ser un objeto generado por el publicador")
    bucket = os.environ["EXPORT_BUCKET"]
    s3 = boto3.client("s3")
    table = boto3.resource("dynamodb").Table(os.environ["STATE_TABLE"])
    if mode == "DRY_RUN":
        return process_batch(s3, table, bucket, key, limit, mode, context, test_payload)
    if not acquire_lease(table, context):
        result = {"modo": mode, "enviados": 0, "fin": "OTRA_EJECUCION_ACTIVA"}
        print(json.dumps(result))
        return result
    try:
        return process_batch(s3, table, bucket, key, limit, mode, context, test_payload, retry_id)
    finally:
        release_lease(table, context)


def attempt_delivery(table, config, fields, scope, job_key, previous, data, object_key, offset):
    job = {"pk": job_key, "scope": scope, "status": "RESERVED",
           "object_key": object_key, "offset": offset,
           "attempts": int(previous.get("attempts", 0)) + 1, "updated_at": int(time.time())}
    if not reserve(table, job, previous.get("status")):
        return "SKIPPED", False

    try:
        path, payload, headers = template_request(config, data, fields, job_key)
    except ValueError as exc:
        record_result(table, job, "FAILED", "parametros", None, str(exc))
        print(json.dumps({"fase": "parametros", "id": job_key[5:], "estado": "FAILED",
                          "codigo_mantra": str(exc), "intento": job["attempts"]}))
        return "FAILED", False

    credentials = {k: config[k] for k in ("groupId", "apiKey")}
    stage = "contacto"
    code, accepted, failed, provider_code = mantra_post("/contacts/new", {**credentials, "data": data})
    if code in (200, 201):
        if is_opted_out(table, data):
            record_result(table, job, "OPTED_OUT", stage, code)
            return "OPTED_OUT", False
        stage = "plantilla"
        code, accepted, failed, provider_code = mantra_post(path, payload, headers)

    rate_limited = code == 429 or (failed and provider_code == "RATE_LIMITED")
    if stage == "plantilla" and code == 201 and accepted:
        status = "ACCEPTED"
    elif rate_limited or (stage == "contacto" and (code is None or code >= 500)):
        status = "RETRY" if job["attempts"] < MAX_ATTEMPTS else "FAILED"
    elif failed or code in REJECTION_CODES or code in PAUSE_CODES or stage == "contacto":
        status = "FAILED"
    else:
        status = "REVIEW"

    record_result(table, job, status, stage, code, provider_code)
    print(json.dumps({"fase": stage, "id": job_key[5:], "http": code, "codigo_mantra": provider_code,
                      "estado": status, "intento": job["attempts"]}))
    if rate_limited:
        table.put_item(Item={"pk": CONTROL_KEY, "status": "COOLDOWN", "http_status": code,
                             "retry_after": int(time.time()) + RETRY_DELAY})
        return status, True
    if code in PAUSE_CODES:
        table.put_item(Item={"pk": CONTROL_KEY, "status": "PAUSED", "http_status": code,
                             "updated_at": int(time.time())})
        return status, True
    return status, False


def process_batch(s3, table, bucket, key, limit, mode, context, test_payload=None, retry_id=None):
    live = mode in ("LIVE", "TEST")
    summary = {"modo": mode, "revisados": 0, "enviados": 0, "sin_consentimiento": 0,
               "repetidos": 0, "revision": 0, "invalidos": 0, "fallidos": 0,
               "pendientes_reintento": 0, "reintentos": 0, "bloqueados": 0}
    counters = {"ACCEPTED": "enviados", "FAILED": "fallidos", "RETRY": "pendientes_reintento",
                "REVIEW": "revision", "OPTED_OUT": "sin_consentimiento", "SKIPPED": "bloqueados"}

    def finish(reason):
        result = {**summary, "fin": reason}
        print(json.dumps(result))
        return result

    def has_time():
        return context.get_remaining_time_in_millis() >= 30_000

    if live:
        control = get_item(table, CONTROL_KEY)
        if control.get("status") == "PAUSED" or int(control.get("retry_after", 0)) > time.time():
            return finish("PAUSADO")
        config = leer_config_mantra()
        fields = template_param_fields()
        scope = delivery_scope(mode, config)

    contact_cache = {}

    def contact_for_retry(job, job_key):
        if test_payload:
            for i, row in enumerate(test_payload[1]):
                contact_id, data = parse_contact(row)
                if delivery_key(config, contact_id) == job_key:
                    return data, test_payload[0], i
            return None
        object_key, offset = job.get("object_key"), job.get("offset")
        if not valid_key(object_key) or offset is None:
            return None
        if object_key not in contact_cache:
            try:
                contact_cache[object_key] = read_contacts(s3, bucket, object_key)
            except (ValueError, ClientError) as exc:
                if isinstance(exc, ClientError) and exc.response["Error"]["Code"] not in ("NoSuchKey", "404"):
                    raise
                contact_cache[object_key] = []
        rows = contact_cache[object_key]
        if not 0 <= int(offset) < len(rows):
            return None
        try:
            contact_id, data = parse_contact(rows[int(offset)])
        except ValueError:
            return None
        if delivery_key(config, contact_id) != job_key:
            return None
        return data, object_key, int(offset)

    def retry(job_key, manual=False):
        job = get_item(table, job_key)
        status = job.get("status")
        # Los REVIEW de la versión anterior con rechazo explícito se pueden corregir en TEST.
        legacy = (mode == "TEST" and "scope" not in job and status == "REVIEW"
                  and job.get("http_status") in REJECTION_CODES)
        if not (job.get("scope") == scope or (manual and legacy)):
            return "REINTENTO_NO_DISPONIBLE"
        if status == "RETRY":
            if job.get("retry_at", 0) > time.time():
                return "REINTENTO_EN_ESPERA"
        elif not (manual and (status == "FAILED" or legacy)):
            return "REINTENTO_NO_DISPONIBLE"

        contact = contact_for_retry(job, job_key)
        if not contact:
            if manual:
                return "CONTACTO_DE_REINTENTO_NO_DISPONIBLE"
            table.update_item(
                Key={"pk": job_key},
                UpdateExpression="SET #status = :failed, #stage = :source REMOVE retry_queue, retry_at",
                ConditionExpression="#status = :pending",
                ExpressionAttributeNames={"#status": "status", "#stage": "stage"},
                ExpressionAttributeValues={":failed": "FAILED", ":pending": "RETRY", ":source": "archivo"},
            )
            summary["fallidos"] += 1
            return None

        summary["revisados"] += 1
        summary["reintentos"] += 1
        data, object_key, offset = contact
        if is_opted_out(table, data):
            table.update_item(
                Key={"pk": job_key},
                UpdateExpression="SET #status = :out REMOVE retry_queue, retry_at",
                ConditionExpression="#status = :previous",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":out": "OPTED_OUT", ":previous": status},
            )
            summary["sin_consentimiento"] += 1
            return None
        result, paused = attempt_delivery(table, config, fields, scope, job_key, job, data, object_key, offset)
        summary[counters[result]] += 1
        return "PAUSADO" if paused else None

    if retry_id is not None:
        if not has_time():
            return finish("TIEMPO")
        return finish(retry("send#" + retry_id, manual=True) or "REINTENTO_PROCESADO")

    retries = []
    if mode == "LIVE" and key is None:
        retries = [item["pk"] for item in due_jobs(table, scope, min(10, limit - 1))]
    new_limit = limit - len(retries)
    object_keys = (test_payload[0],) if test_payload else files(s3, bucket, key)
    exhausted = True
    for object_key in object_keys:
        if not has_time():
            return finish("TIEMPO")
        cursor_key = "file#" + object_key
        cursor = {} if test_payload else get_item(table, cursor_key)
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
            if not has_time():
                return finish("TIEMPO")
            retry_budget_ms = 18_000 * len(retries)
            if summary["revisados"] >= new_limit or (
                mode == "LIVE" and context.get_remaining_time_in_millis() < 30_000 + retry_budget_ms
            ):
                exhausted = False
                break

            summary["revisados"] += 1
            paused = False
            try:
                contact_id, data = parse_contact(contacts[i])
            except ValueError:
                summary["invalidos"] += 1
            else:
                if not live:
                    summary["sin_consentimiento"] += is_opted_out(table, data)
                else:
                    job_key = delivery_key(config, contact_id)
                    previous = get_item(table, job_key)
                    status = previous.get("status")
                    if not previous:
                        result = "OPTED_OUT"
                        if not is_opted_out(table, data):
                            result, paused = attempt_delivery(table, config, fields, scope, job_key, {}, data, object_key, i)
                        summary[counters[result]] += 1
                    elif status == "ACCEPTED":
                        summary["repetidos"] += 1
                    elif status == "RETRY":
                        summary["pendientes_reintento"] += 1
                        if test_payload and previous.get("retry_at", 0) <= time.time():
                            retries.append(job_key)
                            summary["revisados"] -= 1
                            summary["pendientes_reintento"] -= 1
                    else:
                        summary["bloqueados"] += 1

            if mode == "LIVE":
                table.put_item(Item={"pk": cursor_key, "offset": i + 1, "done": i + 1 == len(contacts)})
            if paused:
                return finish("PAUSADO")
        if not exhausted:
            break

    for job_key in retries:
        if not has_time():
            return finish("TIEMPO")
        if summary["revisados"] >= limit:
            return finish("LIMITE")
        reason = retry(job_key)
        if reason == "PAUSADO":
            return finish(reason)
    return finish("SIN_MAS_ARCHIVOS" if exhausted else "LIMITE")
