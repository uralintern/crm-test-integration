"""Идемпотентность POST-создания и `complete` (контракт, раздел 8, НФТ-19).

Ключ вставляется первым и в той же транзакции, что и действие. Поэтому второй запрос с тем же ключом на вставке
упирается в уникальный индекс и ждёт: если первый зафиксировался — отдаём его ответ, если откатился (любая ошибка)
— ключ исчез, и второй запрос выполняет действие сам. Сохраняются только успешные ответы; ошибки ключ не занимают.
"""

import hashlib
import json
import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.utils.encoders import JSONEncoder

from .errors import V2Error
from .models import V2IdempotencyKey

KEY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotency-Replayed"
TTL = timedelta(hours=24)


def _parse_key(request) -> uuid.UUID | None:
    raw = request.headers.get(KEY_HEADER)
    if raw is None:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise ValidationError({KEY_HEADER: ["Ожидается UUID"]}) from None


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, cls=JSONEncoder)


def _fingerprint(request) -> str:
    """Метод, путь и тело в канонической записи: порядок полей JSON значения не имеет."""
    return hashlib.sha256(f"{request.method} {request.path}\n{_json(request.data)}".encode()).hexdigest()


def _claim(user, key, fingerprint) -> V2IdempotencyKey | None:
    """Вставляет ключ; `None`, если такой уже есть. Savepoint оставляет внешнюю транзакцию пригодной."""
    try:
        with transaction.atomic():
            return V2IdempotencyKey.objects.create(user=user, key=key, request_hash=fingerprint)
    except IntegrityError:
        return None


def _replay(user, key, fingerprint) -> Response:
    record = V2IdempotencyKey.objects.filter(user=user, key=key).first()
    if record is None:  # строку успела убрать очистка или откат конкурента — клиент повторит запрос
        raise V2Error("idempotency_conflict", "Ключ освободился, повторите запрос")
    if record.request_hash != fingerprint:
        raise V2Error("idempotency_conflict", "Ключ уже использован в другом запросе")
    if record.response_status is None:
        raise V2Error("idempotency_conflict", "Запрос с этим ключом ещё выполняется")
    response = Response(record.response_body, status=record.response_status)
    response[REPLAYED_HEADER] = "true"
    return response


def run_idempotent(request, action) -> Response:
    """Выполняет `action()` один раз на пару (пользователь, `Idempotency-Key`); без заголовка — как есть.

    Устаревшие ключи удаляются при каждом обращении с заголовком (фоновая очистка — этап Е).
    """
    key = _parse_key(request)
    if key is None:
        return action()

    fingerprint = _fingerprint(request)
    V2IdempotencyKey.objects.filter(created_at__lt=timezone.now() - TTL).delete()
    with transaction.atomic():
        record = _claim(request.user, key, fingerprint)
        if record is None:
            return _replay(request.user, key, fingerprint)
        response = action()
        record.response_status = response.status_code
        # Через тот же кодировщик, что и при выдаче: повтор отдаёт побайтно тот же JSON.
        record.response_body = json.loads(_json(response.data))
        record.save(update_fields=["response_status", "response_body"])
        return response
