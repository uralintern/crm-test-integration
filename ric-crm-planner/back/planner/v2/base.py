"""Базовое представление v2: авторизация и единый формат ошибок."""

from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from .errors import v2_exception_handler


class V2APIView(APIView):
    permission_classes = (IsAuthenticated,)

    def get_exception_handler(self):
        return v2_exception_handler
