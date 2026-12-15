"""Проверка тела запроса записи v2: формы и типы. Правила, зависящие от данных, — в services."""

import re
from collections.abc import Mapping

from rest_framework import serializers
from rest_framework.exceptions import ValidationError

REQUIRED_MESSAGE = "Обязательное поле"
VERSION_MESSAGE = "Укажите версию объекта целым числом"
NOT_OBJECT_MESSAGE = "Тело запроса должно быть JSON-объектом"
QUERY_INTEGER = re.compile(r"[0-9]+")


class VersionField(serializers.IntegerField):
    """Версия объекта: целое не меньше 1 без округления. Единственное место, где это проверяется.

    В JSON-теле принимается только число типа int (`True`, `1.0`, `"1"` — нет: `bool` — подкласс `int`, а DRF
    молча приводит `1.0` и `"1"`). Из query-параметра значение всегда строка, поэтому `allow_string` разрешает
    строку из одних цифр.
    """

    default_error_messages = {"invalid": VERSION_MESSAGE, "min_value": VERSION_MESSAGE}

    def __init__(self, *, allow_string=False, **kwargs):
        self.allow_string = allow_string
        super().__init__(min_value=1, **kwargs)

    def to_internal_value(self, data):
        is_query_digits = self.allow_string and isinstance(data, str) and QUERY_INTEGER.fullmatch(data)
        if not is_query_digits and (isinstance(data, bool) or not isinstance(data, int)):
            self.fail("invalid")
        return super().to_internal_value(data)


def _title(**extra):
    # Текст обязательности — как в примере контракта (раздел 9), а не перевод DRF с точкой на конце.
    return serializers.CharField(max_length=255, error_messages={"required": REQUIRED_MESSAGE}, **extra)


class StageInput(serializers.Serializer):
    title = _title()
    description = serializers.CharField(required=False, allow_blank=True)


class BlockInput(StageInput):
    responsible_id = serializers.IntegerField(required=False, allow_null=True)


class TaskInput(StageInput):
    executor_id = serializers.IntegerField(required=False, allow_null=True)
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)


class TaskUpdateInput(TaskInput):
    on_kanban = serializers.BooleanField(required=False)


class WorkItemInput(serializers.Serializer):
    title = _title()


class WorkItemUpdateInput(serializers.Serializer):
    title = _title(required=False)
    is_done = serializers.BooleanField(required=False)


class VersionInput(serializers.Serializer):
    version = VersionField()


class MoveInput(serializers.Serializer):
    parent_id = serializers.IntegerField()
    position = serializers.IntegerField(min_value=0)
    version = VersionField()


def require_object(data) -> None:
    """Тело запроса — JSON-объект; иначе 400 (раньше любого обращения к его полям)."""
    if not isinstance(data, Mapping):
        raise ValidationError([NOT_OBJECT_MESSAGE])


def parse_input(serializer_class, data, *, update=False, version=True) -> dict:
    """Проверяет тело. При `update` поля необязательны, а `version` обязателен (если `version=True`).
    Явно переданная версия проверяется всегда. Лишние поля (в том числе «только чтение») игнорируются."""
    require_object(data)
    serializer = serializer_class(data=data, partial=update)
    serializer.is_valid()
    errors = dict(serializer.errors)
    cleaned = dict(serializer.validated_data)
    if update and "version" in data:
        try:
            cleaned["version"] = parse_version(data)
        except ValidationError as error:
            errors.update(error.detail)
    elif update and version:
        errors["version"] = [REQUIRED_MESSAGE]
    if errors:
        raise ValidationError(errors)
    return cleaned


def parse_version(params, *, query=False) -> int:
    """Версия из тела (`query=False`) или из query-параметра DELETE (`query=True`)."""
    try:
        return VersionField(allow_string=query).run_validation(params.get("version"))
    except ValidationError:
        raise ValidationError({"version": [VERSION_MESSAGE]}) from None


# Имена этих классов совпадают с классами старого API бэклога; без своего ref_name Swagger не строится.
for _input in (StageInput, BlockInput, TaskInput, TaskUpdateInput, WorkItemInput, WorkItemUpdateInput, VersionInput, MoveInput):
    _input.Meta = type("Meta", (), {"ref_name": f"V2{_input.__name__}"})
