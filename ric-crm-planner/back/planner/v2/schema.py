"""Описание v2 для Swagger (контракт, разделы 5, 8, 9). Только документация, на поведение не влияет."""

from django.utils.decorators import method_decorator
from drf_yasg import openapi
from drf_yasg.utils import swagger_auto_schema

ERRORS = {
    400: "validation_error",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    409: "version_conflict, not_empty, parent_completed, idempotency_conflict",
    500: "server_error",
}

IDEMPOTENCY_KEY = openapi.Parameter(
    "Idempotency-Key",
    openapi.IN_HEADER,
    description="UUID действия пользователя. Повтор с тем же телом вернёт тот же ответ с `Idempotency-Replayed: true`; "
    "с другим телом — 409 `idempotency_conflict`. Хранится 24 часа.",
    type=openapi.TYPE_STRING,
    format=openapi.FORMAT_UUID,
)
VERSION = openapi.Parameter(
    "version", openapi.IN_QUERY, description="Текущая версия сущности", type=openapi.TYPE_INTEGER, required=True
)
TREE_FILTERS = [
    openapi.Parameter("status", openapi.IN_QUERY, description="`new`, `completed`; несколько через запятую", type=openapi.TYPE_STRING),
    openapi.Parameter("executor", openapi.IN_QUERY, description="id исполнителя; несколько через запятую", type=openapi.TYPE_STRING),
    openapi.Parameter("date_from", openapi.IN_QUERY, description="YYYY-MM-DD", type=openapi.TYPE_STRING, format=openapi.FORMAT_DATE),
    openapi.Parameter("date_to", openapi.IN_QUERY, description="YYYY-MM-DD", type=openapi.TYPE_STRING, format=openapi.FORMAT_DATE),
    openapi.Parameter("on_kanban", openapi.IN_QUERY, description="`true` / `false`", type=openapi.TYPE_STRING),
]


def document(name, *, summary, ok=200, body=None, params=(), idempotent=False):
    """Декоратор класса представления: описывает метод `name` (`get`, `post`, `patch`, `delete`)."""
    parameters = [*params, *([IDEMPOTENCY_KEY] if idempotent else [])]
    responses = {ok: "Успех", **{code: f"Ошибка `{codes}`" for code, codes in ERRORS.items()}}
    schema = swagger_auto_schema(
        operation_summary=summary, request_body=body, manual_parameters=parameters, responses=responses
    )
    return method_decorator(schema, name=name)
