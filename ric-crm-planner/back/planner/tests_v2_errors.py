"""Планировщик v2: каркас и единый формат ошибок {code, message, fields} (контракт, раздел 9)."""

from django.contrib.auth import get_user_model
from django.http import Http404
from django.test import TestCase, override_settings
from django.urls import path
from rest_framework.exceptions import MethodNotAllowed, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.test import APIClient

from planner.v2.base import V2APIView
from planner.v2.errors import V2Error


class RaiseView(V2APIView):
    """Тестовый view: бросает исключение, имя которого пришло в `?raise=`."""

    def get(self, request, kind):
        raise {
            "validation": lambda: ValidationError({"title": ["Обязательное поле"], "meta": {"a": "плохо"}}),
            "validation_list": lambda: ValidationError(["Общая ошибка"]),
            "not_found": lambda: Http404("секрет"),
            "forbidden": lambda: PermissionDenied("секрет"),
            "not_empty": lambda: V2Error("not_empty", "В блоке есть задачи", status_code=409),
            "version": lambda: V2Error(
                "version_conflict", "Объект уже изменён другим пользователем", status_code=409, current={"id": 1}
            ),
            "method": lambda: MethodNotAllowed("PUT"),
            "crash": lambda: RuntimeError("внутренняя тайна"),
        }[kind]()

    def post(self, request, kind):
        request.data  # noqa: B018 — разбор тела запускает ParseError на битом JSON
        return Response({"ok": True}, status=201)


urlpatterns = [path("raise/<str:kind>/", RaiseView.as_view())]


@override_settings(ROOT_URLCONF="planner.tests_v2_errors")
class V2ErrorFormatTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email="v2errors@example.test", username="v2errors@example.test", password="StrongPass123"
        )
        self.client.force_authenticate(self.user)

    def get(self, kind):
        return self.client.get(f"/raise/{kind}/")

    def assert_error(self, response, status, code, fields=None):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.data["code"], code)
        self.assertIsInstance(response.data["message"], str)
        self.assertEqual(response.data["fields"], fields)

    def test_validation_error_has_fields_as_lists(self):
        response = self.get("validation")

        self.assert_error(
            response, 400, "validation_error", {"title": ["Обязательное поле"], "meta": {"a": ["плохо"]}}
        )

    def test_validation_error_without_field_goes_to_non_field_errors(self):
        self.assert_error(self.get("validation_list"), 400, "validation_error", {"non_field_errors": ["Общая ошибка"]})

    def test_not_found_does_not_leak_detail(self):
        response = self.get("not_found")

        self.assert_error(response, 404, "not_found")
        self.assertNotIn("секрет", response.content.decode())

    def test_forbidden_does_not_leak_detail(self):
        response = self.get("forbidden")

        self.assert_error(response, 403, "forbidden")
        self.assertNotIn("секрет", response.content.decode())

    def test_anonymous_gets_401(self):
        response = APIClient().get("/raise/validation/")

        self.assert_error(response, 401, "unauthenticated")

    def test_domain_error_keeps_code_and_extra_keys(self):
        self.assert_error(self.get("not_empty"), 409, "not_empty")

        response = self.get("version")
        self.assert_error(response, 409, "version_conflict")
        self.assertEqual(response.data["current"], {"id": 1})

    def test_malformed_json_is_validation_error(self):
        response = self.client.post("/raise/x/", data="{oops", content_type="application/json")

        self.assert_error(response, 400, "validation_error")

    def test_method_not_allowed(self):
        self.assert_error(self.get("method"), 405, "method_not_allowed")

    def test_unexpected_exception_is_hidden_and_logged(self):
        with self.assertLogs("planner.v2", level="ERROR"):
            response = self.get("crash")

        self.assert_error(response, 500, "server_error")
        self.assertNotIn("тайна", response.content.decode())
