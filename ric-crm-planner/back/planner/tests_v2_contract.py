"""Контрактные эталоны v2: примеры из `doc/PLANNER_V2_API.md`, раздел 10, воспроизведены на данных теста.

Сверяются состав и значения полей целиком (а не «есть ключ»): если ответ изменит форму, тест упадёт.
Идентификаторы и имена пользователей в примерах условные, поэтому подставляются из данных теста.
"""

from datetime import date

from planner.backlog.serializers import user_ref
from planner.backlog_test_utils import TEAM_ID
from planner.models import BacklogSubtask
from planner.tests_v2_idempotency import IdempotencyTestBase
from planner.tests_v2_read_api import BASE

TASK_KEYS = [
    "id", "team_id", "block_id", "version", "position", "title", "description", "executor", "start_date",
    "end_date", "on_kanban", "status", "work_items_done", "work_items_total", "permissions",
]
BLOCK_KEYS = [
    "id", "team_id", "stage_id", "version", "position", "title", "description", "responsible", "start_date",
    "end_date", "status", "status_title", "permissions", "tasks",
]
STAGE_KEYS = [
    "id", "team_id", "version", "position", "title", "description", "start_date", "end_date", "status",
    "status_title", "permissions", "blocks",
]


class ContractExamplesTests(IdempotencyTestBase):
    def setUp(self):
        super().setUp()
        # Дерево из примера: этап и блок «в работе», в блоке завершённая задача (3 из 3) и ещё одна новая.
        self.task.title, self.task.description = "Форма регистрации", ""
        self.task.start_date, self.task.end_date = date(2026, 10, 26), date(2026, 10, 30)
        self.task.on_kanban, self.task.status = True, "done"
        self.task.save()
        for position in range(3):
            self.make_work(self.task, title=f"Работа {position}", is_done=True, position=position)
        self.second = self.make_subtask(
            self.block, title="Вторая", start=date(2026, 10, 30), end=date(2026, 11, 1), position=1
        )

    def test_get_tree_example(self):
        response = self.get(f"/teams/{TEAM_ID}/tree/", user=self.curator)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.data), ["role", "permissions", "stages"])
        self.assertEqual((response.data["role"], response.data["permissions"]), ("curator", {"can_create_stage": True}))

        stage = response.data["stages"][0]
        self.assertEqual(list(stage), STAGE_KEYS)
        self.assertEqual(
            {key: stage[key] for key in STAGE_KEYS if key != "blocks"},
            {
                "id": self.stage.id, "team_id": TEAM_ID, "version": 1, "position": 0, "title": "Этап 1",
                "description": "", "start_date": "2026-10-26", "end_date": "2026-11-01",
                "status": "in_progress", "status_title": "В работе",
                "permissions": {"can_edit": True, "can_delete": False},
            },
        )

        block = stage["blocks"][0]
        self.assertEqual(list(block), BLOCK_KEYS)
        self.assertEqual(block["responsible"], user_ref(self.curator))
        self.assertEqual(
            (block["start_date"], block["end_date"], block["status"], block["status_title"]),
            ("2026-10-26", "2026-11-01", "in_progress", "В работе"),
        )
        self.assertEqual(block["permissions"], {"can_edit": True, "can_delete": False})

        task = block["tasks"][0]
        self.assertEqual(list(task), TASK_KEYS)
        self.assertEqual(
            task,
            {
                "id": self.task.id, "team_id": TEAM_ID, "block_id": self.block.id, "version": 1, "position": 0,
                "title": "Форма регистрации", "description": "", "executor": user_ref(self.member2),
                "start_date": "2026-10-26", "end_date": "2026-10-30", "on_kanban": True,
                "status": {"type": "completed", "column_id": None, "title": "Завершена"},
                "work_items_done": 3, "work_items_total": 3,
                "permissions": {"can_edit": True, "can_delete": False, "can_complete": False},
            },
        )

    def test_post_task_example(self):
        body = {
            "title": "Восстановление пароля", "executor_id": self.member2.id,
            "start_date": "2026-10-29", "end_date": "2026-11-01",
        }

        response = self.post(
            f"/blocks/{self.block.id}/tasks/", body, key="6f1c1d7e-0a52-4a7e-9d55-0d3c3a7a7d11"
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(list(response.data), TASK_KEYS)
        self.assertEqual(response.data["status"], {"type": "new", "column_id": None, "title": "Новая задача"})
        self.assertEqual((response.data["on_kanban"], response.data["version"]), (False, 1))
        self.assertEqual(response.data["executor"], user_ref(self.member2))
        self.assertEqual((response.data["start_date"], response.data["end_date"]), ("2026-10-29", "2026-11-01"))

    def test_patch_task_example(self):
        body = {"title": "Форма регистрации (v2)", "on_kanban": True, "version": 1}

        response = self.patch(f"/tasks/{self.second.id}/", body)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(list(response.data), TASK_KEYS)
        self.assertEqual((response.data["title"], response.data["on_kanban"]), ("Форма регистрации (v2)", True))
        self.assertEqual(response.data["version"], 2)
        # В этапе В флаг только хранится: статус остаётся «Новая задача».
        self.assertEqual(response.data["status"], {"type": "new", "column_id": None, "title": "Новая задача"})

    def test_move_example(self):
        target = self.make_task(self.stage, title="Блок 2", position=1)
        neighbour = self.make_subtask(target, title="Соседняя", position=0)
        BacklogSubtask.objects.filter(pk=self.second.pk).update(version=3)

        response = self.post(
            f"/tasks/{self.second.id}/move/", {"parent_id": target.id, "position": 0, "version": 3}
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(list(response.data), ["item", "siblings"])
        self.assertEqual(list(response.data["item"]), TASK_KEYS)
        item = response.data["item"]
        self.assertEqual((item["id"], item["block_id"], item["position"], item["version"]), (self.second.id, target.id, 0, 4))
        self.assertEqual(
            response.data["siblings"],
            [
                {"id": self.second.id, "position": 0, "version": 4},
                {"id": neighbour.id, "position": 1, "version": 2},
            ],
        )

    def test_version_conflict_example(self):
        BacklogSubtask.objects.filter(pk=self.second.pk).update(version=3)

        response = self.patch(f"/tasks/{self.second.id}/", {"title": "Х", "version": 1})

        self.assertEqual(response.status_code, 409)
        self.assertEqual(list(response.data), ["code", "message", "fields", "current"])
        self.assertEqual(response.data["code"], "version_conflict")
        self.assertEqual(response.data["message"], "Объект уже изменён другим пользователем")
        self.assertIsNone(response.data["fields"])
        self.assertEqual(list(response.data["current"]), TASK_KEYS)
        self.assertEqual((response.data["current"]["id"], response.data["current"]["version"]), (self.second.id, 3))

    def test_not_empty_example(self):
        response = self.delete(f"/blocks/{self.block.id}/?version=1", user=self.leader)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.data,
            {"code": "not_empty", "message": "Сначала удалите все задачи блока", "fields": None},
        )

    def test_validation_error_format(self):
        response = self.post(f"/blocks/{self.block.id}/tasks/", {})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data,
            {
                "code": "validation_error",
                "message": "Проверьте заполнение полей",
                "fields": {"title": ["Обязательное поле"]},
            },
        )

    def test_other_error_bodies(self):
        cases = [
            (self.get("/tasks/999999/"), 404, "not_found", "Не найдено"),
            (self.post(f"/blocks/{self.block.id}/tasks/", {"title": "Х"}, user=self.outsider), 404, "not_found", "Не найдено"),
            (self.delete(f"/tasks/{self.second.id}/?version=1", user=self.curator), 403, "forbidden",
             "Недостаточно прав для этого действия"),
        ]
        for response, status, code, message in cases:
            with self.subTest(code=code, status=status):
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.data, {"code": code, "message": message, "fields": None})

    def test_json_content_type_and_prefix(self):
        response = self.get(f"/teams/{TEAM_ID}/tree/")

        self.assertTrue(response["Content-Type"].startswith("application/json"))
        self.assertTrue(BASE.endswith("/api/planner/v2"))


class SwaggerTests(IdempotencyTestBase):
    """Swagger строится (имена схем v2 не конфликтуют со старым API) и описывает контракт."""

    def operations(self):
        response = self.client.get("/swagger.json")
        self.assertEqual(response.status_code, 200)
        paths = response.json()["paths"]
        return {(method, path.split("/planner/v2")[1]): op for path, ops in paths.items() if "/planner/v2/" in path
                for method, op in ops.items() if method != "parameters"}

    def test_every_contract_route_is_documented(self):
        expected = {
            ("get", "/teams/{team_id}/tree/"), ("post", "/teams/{team_id}/stages/"),
            ("post", "/stages/{parent_id}/blocks/"), ("post", "/blocks/{parent_id}/tasks/"),
            ("post", "/tasks/{parent_id}/work-items/"), ("post", "/tasks/{id}/complete/"),
            ("post", "/tasks/{id}/move/"), ("post", "/blocks/{id}/move/"),
            ("patch", "/work-items/{id}/"), ("delete", "/work-items/{id}/"),
            *((method, f"/{kind}/{{id}}/") for kind in ("stages", "blocks", "tasks") for method in ("patch", "delete")),
            ("get", "/blocks/{id}/"), ("get", "/tasks/{id}/"),
        }

        self.assertEqual(set(self.operations()), expected)

    def test_status_codes_and_parameters_match_contract(self):
        ops = self.operations()

        self.assertIn("200", ops[("post", "/tasks/{id}/move/")]["responses"])
        self.assertIn("200", ops[("post", "/tasks/{id}/complete/")]["responses"])
        self.assertIn("204", ops[("delete", "/tasks/{id}/")]["responses"])
        self.assertIn("version", [p["name"] for p in ops[("delete", "/stages/{id}/")]["parameters"]])
        for key in (("post", "/teams/{team_id}/stages/"), ("post", "/stages/{parent_id}/blocks/"),
                    ("post", "/blocks/{parent_id}/tasks/"), ("post", "/tasks/{parent_id}/work-items/"),
                    ("post", "/tasks/{id}/complete/")):
            self.assertIn("Idempotency-Key", [p["name"] for p in ops[key]["parameters"]])
        self.assertNotIn("Idempotency-Key", [p["name"] for p in ops[("post", "/tasks/{id}/move/")]["parameters"]])
        filters = [p["name"] for p in ops[("get", "/teams/{team_id}/tree/")]["parameters"]]
        self.assertEqual(filters, ["status", "executor", "date_from", "date_to", "on_kanban"])
