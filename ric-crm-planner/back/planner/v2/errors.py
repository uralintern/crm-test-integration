"""Единый формат ошибок v2: {code, message, fields} (контракт, раздел 9).

Сообщения не содержат внутренних деталей (НФТ-14); подробности пишутся только в лог.
"""

import logging

from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    MethodNotAllowed,
    NotAuthenticated,
    NotFound,
    ParseError,
    PermissionDenied,
    ValidationError,
)
from rest_framework.response import Response
from rest_framework.views import set_rollback

logger = logging.getLogger(__name__)

MESSAGES = {
    "validation_error": "Проверьте заполнение полей",
    "unauthenticated": "Требуется авторизация",
    "forbidden": "Недостаточно прав для этого действия",
    "not_found": "Не найдено",
    "method_not_allowed": "Метод не поддерживается",
    "server_error": "Внутренняя ошибка сервера",
}


class V2Error(APIException):
    """Доменная ошибка с собственным кодом; `extra` попадает в верхний уровень тела (например, `current`)."""

    def __init__(self, code: str, message: str, status_code: int = status.HTTP_409_CONFLICT, **extra):
        super().__init__(detail=message, code=code)
        self.status_code = status_code
        self.error_code = code
        self.extra = extra


def _as_list(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _as_list(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _as_list(item)]
    return [str(value)]


def _fields(detail) -> dict:
    if isinstance(detail, dict):
        return {
            str(name): _fields(value) if isinstance(value, dict) else _as_list(value)
            for name, value in detail.items()
        }
    return {"non_field_errors": _as_list(detail)}


def _body(code: str, fields=None, **extra) -> dict:
    return {"code": code, "message": MESSAGES[code], "fields": fields, **extra}


def _error_response(status_code: int, body: dict) -> Response:
    return Response(body, status=status_code)


def v2_exception_handler(exc, context):
    """Обработчик исключений только для представлений v2; всегда возвращает ответ."""
    set_rollback()

    if isinstance(exc, V2Error):
        body = {"code": exc.error_code, "message": str(exc.detail), "fields": None, **exc.extra}
        return _error_response(exc.status_code, body)
    if isinstance(exc, ValidationError):
        return _error_response(status.HTTP_400_BAD_REQUEST, _body("validation_error", _fields(exc.detail)))
    if isinstance(exc, ParseError):
        return _error_response(status.HTTP_400_BAD_REQUEST, _body("validation_error"))
    if isinstance(exc, (NotAuthenticated, AuthenticationFailed)):
        return _error_response(status.HTTP_401_UNAUTHORIZED, _body("unauthenticated"))
    if isinstance(exc, PermissionDenied):
        return _error_response(status.HTTP_403_FORBIDDEN, _body("forbidden"))
    if isinstance(exc, (Http404, NotFound)):
        return _error_response(status.HTTP_404_NOT_FOUND, _body("not_found"))
    if isinstance(exc, MethodNotAllowed):
        return _error_response(status.HTTP_405_METHOD_NOT_ALLOWED, _body("method_not_allowed"))

    logger.error("Необработанная ошибка в API v2", exc_info=exc)
    return _error_response(status.HTTP_500_INTERNAL_SERVER_ERROR, _body("server_error"))
