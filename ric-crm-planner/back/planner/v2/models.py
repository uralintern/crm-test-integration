"""Модели v2: ключи идемпотентности (НФТ-19)."""

from django.conf import settings
from django.db import models


class V2IdempotencyKey(models.Model):
    """Ключ `Idempotency-Key` пользователя. Строка вставляется первой, в одной транзакции с действием
    (`idempotency.run_idempotent`), поэтому видна другим только вместе с ответом; при ошибке откатывается.
    Хранится 24 часа."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    key = models.UUIDField()
    # SHA-256 от метода, пути и тела запроса: тот же ключ с другим запросом — конфликт.
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(null=True, blank=True)
    response_body = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "CRM_PLANNER_V2_IDEMPOTENCY_KEY"
        constraints = [
            models.UniqueConstraint(fields=("user", "key"), name="planner_v2_idempotency_user_key"),
        ]

    def __str__(self):
        return f"Ключ {self.key} пользователя #{self.user_id}"
