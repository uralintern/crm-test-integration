"""Планировщик v2: строгая проверка типа тела запроса и поля `version` (B14).

Любой неверный тип — 400 `validation_error` (а не 500), данные при этом не меняются.
"""

from planner.backlog_test_utils import TEAM_ID
from planner.models import BacklogStage, BacklogSubtask, BacklogTask, BacklogWorkItem
from planner.tests_v2_idempotency import KEY, IdempotencyTestBase
from planner.tests_v2_read_api import BASE
from planner.v2.models import V2IdempotencyKey

# Тела, которые не являются JSON-объектом (сырой JSON, чтобы отправить именно его).
NOT_OBJECT_BODIES = ["true", "false", "3", "1.9", '"some string"', "[]", "null"]
# Значения version, которые тело запроса принимать не должно.
BAD_VERSIONS = [True, False, 1.9, 1.0, 0, -1, None, "abc", "1", "", [], {}]
# То же для query-параметра DELETE (там значение всегда строка).
BAD_QUERY_VERSIONS = ["1.9", "1.0", "0", "-1", "abc", "", "true", "1_0", "+1", "%201"]


class V2ValidationTestBase(IdempotencyTestBase):
    def setUp(self):
        super().setUp()
        self.block2 = self.make_task(self.stage, title="Блок 2", position=1)
        self.stage2 = self.make_stage(title="Этап 2", position=1)
        self.work = self.make_work(self.task, title="Работа 1")

    def raw(self, method, path, raw_json, key=None):
        """Отправляет `raw_json` как есть (без сериализации тестовым клиентом)."""
        self.client.force_authenticate(self.leader)
        extra = {"HTTP_IDEMPOTENCY_KEY": key} if key is not None else {}
        return self.client.generic(method.upper(), f"{BASE}{path}", raw_json, content_type="application/json", **extra)

    def snapshot(self):
        """Все сущности бэклога целиком: версии, позиции, названия, связи, даты изменения."""
        return [list(model.objects.order_by("pk").values()) for model in
                (BacklogStage, BacklogTask, BacklogSubtask, BacklogWorkItem)] + [V2IdempotencyKey.objects.count()]

    def assert_rejected(self, response, field=None):
        """Ровно 400 в едином формате (500 исключён) и, если нужно, ошибка по полю."""
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data["code"], "validation_error")
        self.assertEqual(set(response.data), {"code", "message", "fields"})
        if field:
            self.assertTrue(response.data["fields"][field], response.data)

    def assert_rejected_without_changes(self, method, path, body, field=None, key=None):
        before = self.snapshot()
        response = self.send(method, path, self.leader, body, key)
        self.assert_rejected(response, field)
        self.assertEqual(self.snapshot(), before)


def writes(test):
    """Все POST/PATCH v2 с телом: (метод, путь, правильное тело). Пути берутся из теста (self)."""
    return [
        ("post", f"/teams/{TEAM_ID}/stages/", {"title": "Э"}),
        ("post", f"/stages/{test.stage.id}/blocks/", {"title": "Б"}),
        ("post", f"/blocks/{test.block.id}/tasks/", {"title": "З"}),
        ("post", f"/tasks/{test.task.id}/work-items/", {"title": "Р"}),
        ("patch", f"/stages/{test.stage.id}/", {"title": "Э", "version": 1}),
        ("patch", f"/blocks/{test.block.id}/", {"title": "Б", "version": 1}),
        ("patch", f"/tasks/{test.task.id}/", {"title": "З", "version": 1}),
        ("patch", f"/work-items/{test.work.id}/", {"title": "Р", "version": 1}),
        ("post", f"/tasks/{test.task.id}/complete/", {"version": 1}),
        ("post", f"/tasks/{test.task.id}/move/", {"parent_id": test.block2.id, "position": 0, "version": 1}),
        ("post", f"/blocks/{test.block.id}/move/", {"parent_id": test.stage.id, "position": 0, "version": 1}),
    ]


class BodyTypeTests(V2ValidationTestBase):
    def test_work_item_patch_rejects_non_object_body(self):
        for raw in NOT_OBJECT_BODIES:
            with self.subTest(body=raw):
                before = self.snapshot()

                response = self.raw("patch", f"/work-items/{self.work.id}/", raw)

                self.assert_rejected(response)
                self.assertEqual(self.snapshot(), before)

    def test_every_write_operation_rejects_non_object_body(self):
        for method, path, _ in writes(self):
            for raw in NOT_OBJECT_BODIES:
                with self.subTest(method=method, path=path, body=raw):
                    before = self.snapshot()

                    self.assert_rejected(self.raw(method, path, raw))
                    self.assertEqual(self.snapshot(), before)


class BadVersionInBodyTests(V2ValidationTestBase):
    def patches(self):
        return [
            (f"/stages/{self.stage.id}/", {"title": "Э"}),
            (f"/blocks/{self.block.id}/", {"title": "Б"}),
            (f"/tasks/{self.task.id}/", {"title": "З"}),
            (f"/work-items/{self.work.id}/", {"title": "Р"}),
        ]

    def test_patch_rejects_bad_version_on_all_levels(self):
        for path, body in self.patches():
            for version in BAD_VERSIONS:
                with self.subTest(path=path, version=version):
                    self.assert_rejected_without_changes("patch", path, {**body, "version": version}, "version")

    def test_patch_rejects_bool_and_fraction_even_when_equal_to_current_version(self):
        # Регрессия B14: true и 1.9 раньше превращались в 1 и проходили.
        for path, body in self.patches():
            for version in (True, 1.9):
                with self.subTest(path=path, version=version):
                    self.assert_rejected_without_changes("patch", path, {**body, "version": version}, "version")

    def test_patch_accepts_integer_versions(self):
        for path, body in self.patches():
            with self.subTest(path=path):
                response = self.send("patch", path, self.leader, {**body, "version": 1})

                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["version"], 2)

    def test_stale_integer_version_is_still_a_conflict_with_current(self):
        for path, body in self.patches():
            with self.subTest(path=path):
                before = self.snapshot()

                response = self.send("patch", path, self.leader, {**body, "version": 2})

                self.assertError(response, 409, "version_conflict")
                self.assertEqual(response.data["current"]["version"], 1)
                self.assertEqual(self.snapshot(), before)

    def test_complete_rejects_bad_version(self):
        path = f"/tasks/{self.task.id}/complete/"
        for version in BAD_VERSIONS:
            with self.subTest(version=version):
                self.assert_rejected_without_changes("post", path, {"version": version}, "version")

    def test_complete_without_version_is_rejected(self):
        self.assert_rejected_without_changes("post", f"/tasks/{self.task.id}/complete/", {}, "version")

    def test_complete_accepts_integer_and_conflicts_on_stale(self):
        path = f"/tasks/{self.task.id}/complete/"

        self.assertError(self.send("post", path, self.leader, {"version": 7}), 409, "version_conflict")
        response = self.send("post", path, self.leader, {"version": 1})

        self.assertEqual(response.status_code, 200, response.data)

    def test_moves_reject_bad_version(self):
        moves = [
            (f"/tasks/{self.task.id}/move/", {"parent_id": self.block2.id, "position": 0}),
            (f"/blocks/{self.block.id}/move/", {"parent_id": self.stage.id, "position": 0}),
        ]
        for path, body in moves:
            for version in BAD_VERSIONS:
                with self.subTest(path=path, version=version):
                    self.assert_rejected_without_changes("post", path, {**body, "version": version}, "version")

    def test_moves_accept_integer_and_conflict_on_stale(self):
        moves = [
            (f"/tasks/{self.task.id}/move/", {"parent_id": self.block2.id, "position": 0}),
            (f"/blocks/{self.block.id}/move/", {"parent_id": self.stage.id, "position": 0}),
        ]
        for path, body in moves:
            with self.subTest(path=path):
                self.assertError(self.send("post", path, self.leader, {**body, "version": 9}), 409, "version_conflict")
                self.assertEqual(self.send("post", path, self.leader, {**body, "version": 1}).status_code, 200)


class DeleteVersionTests(V2ValidationTestBase):
    def deletions(self):
        return [f"/stages/{self.stage2.id}/", f"/blocks/{self.block2.id}/", f"/tasks/{self.task.id}/"]

    def test_delete_rejects_bad_query_version(self):
        for path in self.deletions():
            for version in BAD_QUERY_VERSIONS:
                with self.subTest(path=path, version=version):
                    self.assert_rejected_without_changes("delete", f"{path}?version={version}", None, "version")

    def test_delete_without_version_is_rejected(self):
        for path in self.deletions():
            with self.subTest(path=path):
                self.assert_rejected_without_changes("delete", path, None, "version")

    def test_delete_accepts_string_integer_query_version(self):
        for path in self.deletions():
            with self.subTest(path=path):
                self.assertEqual(self.send("delete", f"{path}?version=1", self.leader).status_code, 204)

    def test_delete_stale_version_is_a_conflict(self):
        for path in self.deletions():
            with self.subTest(path=path):
                before = self.snapshot()

                response = self.send("delete", f"{path}?version=5", self.leader)

                self.assertError(response, 409, "version_conflict")
                self.assertEqual(self.snapshot(), before)


class WorkItemIsDoneTests(V2ValidationTestBase):
    def setUp(self):
        super().setUp()
        self.path = f"/work-items/{self.work.id}/"

    def test_is_done_alone_needs_no_version(self):
        response = self.send("patch", self.path, self.leader, {"is_done": True})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["is_done"])

    def test_explicit_bad_version_with_is_done_is_rejected(self):
        for version in BAD_VERSIONS:
            with self.subTest(version=version):
                self.assert_rejected_without_changes("patch", self.path, {"is_done": True, "version": version},
                                                     "version")

    def test_explicit_integer_version_with_is_done_is_checked(self):
        self.assertError(self.send("patch", self.path, self.leader, {"is_done": True, "version": 3}), 409,
                         "version_conflict")
        self.assertEqual(self.send("patch", self.path, self.leader, {"is_done": True, "version": 1}).status_code, 200)

    def test_title_with_is_done_still_requires_version(self):
        self.assert_rejected_without_changes("patch", self.path, {"title": "Н", "is_done": True}, "version")


class IdempotencyKeyTests(V2ValidationTestBase):
    def test_validation_error_does_not_occupy_the_key(self):
        cases = [
            ("post", f"/blocks/{self.block.id}/tasks/", "[]", {"title": "Новая"}),
            ("post", f"/tasks/{self.task.id}/complete/", '{"version": true}', {"version": 1}),
            ("post", f"/tasks/{self.task.id}/complete/", '{"version": 1.9}', {"version": 1}),
        ]
        for method, path, raw, good in cases:
            with self.subTest(path=path, body=raw):
                before = self.snapshot()

                self.assert_rejected(self.raw(method, path, raw, key=KEY))

                self.assertEqual(self.snapshot(), before)
                self.assertEqual(V2IdempotencyKey.objects.count(), 0)
                # Тот же ключ после исправления тела выполняет действие, а не отдаёт повтор.
                response = self.send(method, path, self.leader, good, KEY)
                self.assertEqual(response.status_code in (200, 201), True, response.data)
                self.assertNotIn("Idempotency-Replayed", response)
                V2IdempotencyKey.objects.all().delete()
                BacklogSubtask.objects.filter(pk=self.task.pk).update(status="new", version=1)
