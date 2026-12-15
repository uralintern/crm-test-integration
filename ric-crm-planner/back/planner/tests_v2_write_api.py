"""Планировщик v2: запись — создание, PATCH, DELETE, complete (контракт, разделы 5–9)."""

from datetime import date

from planner.backlog_test_utils import OTHER_TEAM_ID, TEAM_ID
from planner.models import BacklogStage, BacklogSubtask, BacklogTask, BacklogWorkItem
from planner.tests_v2_read_api import BASE, V2ReadTestBase

TASK_KEYS = {
    "id", "team_id", "block_id", "version", "position", "title", "description", "executor", "start_date",
    "end_date", "on_kanban", "status", "work_items_done", "work_items_total", "permissions",
}
WORK_KEYS = {"id", "task_id", "version", "title", "is_done", "position"}


class V2WriteTestBase(V2ReadTestBase):
    def send(self, method, path, user=None, body=None):
        self.client.force_authenticate(user or self.member)
        return getattr(self.client, method)(f"{BASE}{path}", body, format="json")

    def post(self, path, body=None, user=None):
        return self.send("post", path, user, body if body is not None else {})

    def patch(self, path, body, user=None):
        return self.send("patch", path, user, body)

    def delete(self, path, user=None):
        return self.send("delete", path, user)

    def assertError(self, response, status, code):
        self.assertEqual(response.status_code, status, response.data)
        self.assertEqual(response.data["code"], code)

    def assertFieldError(self, response, field):
        self.assertError(response, 400, "validation_error")
        self.assertTrue(response.data["fields"][field], response.data)

    def complete_task(self):
        BacklogSubtask.objects.filter(pk=self.task.pk).update(status="done")


class CreateStageTests(V2WriteTestBase):
    def test_creates_stage_last_in_team(self):
        response = self.post(f"/teams/{TEAM_ID}/stages/", {"title": " Новый этап ", "description": "О"})

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["title"], "Новый этап")
        self.assertEqual((response.data["version"], response.data["position"]), (1, 1))
        self.assertEqual((response.data["status"], response.data["blocks"]), ("new", []))
        self.assertEqual(BacklogStage.objects.get(pk=response.data["id"]).created_by, self.member)

    def test_title_is_required(self):
        self.assertFieldError(self.post(f"/teams/{TEAM_ID}/stages/", {}), "title")
        self.assertFieldError(self.post(f"/teams/{TEAM_ID}/stages/", {"title": "   "}), "title")

    def test_foreign_or_unknown_team_is_404(self):
        self.assertError(self.post(f"/teams/{OTHER_TEAM_ID}/stages/", {"title": "Э"}), 404, "not_found")
        self.assertError(self.post("/teams/999/stages/", {"title": "Э"}), 404, "not_found")
        self.assertEqual(BacklogStage.objects.count(), 1)

    def test_anonymous_gets_401(self):
        self.client.force_authenticate(None)

        response = self.client.post(f"{BASE}/teams/{TEAM_ID}/stages/", {"title": "Э"}, format="json")

        self.assertError(response, 401, "unauthenticated")


class CreateBlockTests(V2WriteTestBase):
    def test_creates_block_last_in_stage(self):
        body = {"title": "Блок 2", "responsible_id": self.member2.id}

        response = self.post(f"/stages/{self.stage.id}/blocks/", body)

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data["stage_id"], response.data["position"]), (self.stage.id, 1))
        self.assertEqual(response.data["responsible"]["id"], self.member2.id)
        self.assertEqual((response.data["version"], response.data["tasks"]), (1, []))
        self.assertIsNone(response.data["start_date"])

    def test_responsible_is_optional(self):
        response = self.post(f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"})

        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data["responsible"])

    def test_responsible_must_be_team_member(self):
        response = self.post(
            f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2", "responsible_id": self.outsider.id}
        )

        self.assertFieldError(response, "responsible_id")

    def test_cannot_create_in_completed_stage(self):
        self.complete_task()

        response = self.post(f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"})

        self.assertError(response, 409, "parent_completed")
        self.assertEqual(BacklogTask.objects.count(), 1)

    def test_foreign_stage_is_404(self):
        other = self.make_stage(team_id=OTHER_TEAM_ID)

        self.assertError(self.post(f"/stages/{other.id}/blocks/", {"title": "Б"}), 404, "not_found")
        self.assertError(self.post("/stages/999/blocks/", {"title": "Б"}), 404, "not_found")


class CreateTaskTests(V2WriteTestBase):
    def test_creates_task_with_defaults(self):
        body = {
            "title": "Восстановление пароля",
            "executor_id": self.member.id,
            "start_date": "2026-10-29",
            "end_date": "2026-11-01",
        }

        response = self.post(f"/blocks/{self.block.id}/tasks/", body)

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(set(response.data), TASK_KEYS)
        self.assertEqual(response.data["status"], {"type": "new", "column_id": None, "title": "Новая задача"})
        self.assertEqual((response.data["on_kanban"], response.data["version"]), (False, 1))
        self.assertEqual((response.data["block_id"], response.data["position"]), (self.block.id, 1))
        self.assertEqual(response.data["executor"]["id"], self.member.id)
        self.assertEqual(response.data["start_date"], "2026-10-29")

    def test_only_title_is_required(self):
        response = self.post(f"/blocks/{self.block.id}/tasks/", {"title": "Без сроков"})

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data["start_date"], response.data["end_date"]), (None, None))
        self.assertIsNone(response.data["executor"])

    def test_validation_errors(self):
        path = f"/blocks/{self.block.id}/tasks/"

        self.assertFieldError(self.post(path, {}), "title")
        self.assertFieldError(self.post(path, {"title": "З", "start_date": "не дата"}), "start_date")
        self.assertFieldError(
            self.post(path, {"title": "З", "start_date": "2026-11-05", "end_date": "2026-11-01"}), "end_date"
        )
        self.assertFieldError(self.post(path, {"title": "З", "executor_id": self.outsider.id}), "executor_id")

    def test_cannot_create_in_completed_block(self):
        self.complete_task()

        response = self.post(f"/blocks/{self.block.id}/tasks/", {"title": "Ещё"})

        self.assertError(response, 409, "parent_completed")

    def test_foreign_block_is_404(self):
        other_block = self.make_task(self.make_stage(team_id=OTHER_TEAM_ID), responsible=self.other_member)

        self.assertError(self.post(f"/blocks/{other_block.id}/tasks/", {"title": "З"}), 404, "not_found")


class CreateWorkItemTests(V2WriteTestBase):
    def test_creates_work_item_last_in_task(self):
        self.make_work(self.task, position=0)

        response = self.post(f"/tasks/{self.task.id}/work-items/", {"title": "Сверстать форму"})

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(set(response.data), WORK_KEYS)
        self.assertEqual((response.data["position"], response.data["version"]), (1, 1))
        self.assertFalse(response.data["is_done"])

    def test_title_is_required(self):
        self.assertFieldError(self.post(f"/tasks/{self.task.id}/work-items/", {}), "title")

    def test_foreign_task_is_404(self):
        other = self.make_subtask(self.make_task(self.make_stage(team_id=OTHER_TEAM_ID)))

        self.assertError(self.post(f"/tasks/{other.id}/work-items/", {"title": "Р"}), 404, "not_found")


class UpdateTests(V2WriteTestBase):
    def test_patch_stage_bumps_version(self):
        response = self.patch(f"/stages/{self.stage.id}/", {"title": "Переименован", "version": 1})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data["title"], response.data["version"]), ("Переименован", 2))
        self.assertEqual(len(response.data["blocks"]), 1)

    def test_patch_block_changes_responsible(self):
        path = f"/blocks/{self.block.id}/"

        response = self.patch(path, {"responsible_id": self.member2.id, "version": 1})
        self.assertEqual(response.data["responsible"]["id"], self.member2.id)

        response = self.patch(path, {"responsible_id": None, "version": 2})
        self.assertIsNone(response.data["responsible"])
        self.assertEqual(len(response.data["tasks"]), 1)

    def test_patch_task_fields_and_kanban_flag_only(self):
        body = {"title": "Форма (v2)", "on_kanban": True, "end_date": "2026-11-12", "version": 1}

        response = self.patch(f"/tasks/{self.task.id}/", body)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            (response.data["title"], response.data["on_kanban"], response.data["end_date"]),
            ("Форма (v2)", True, "2026-11-12"),
        )
        self.assertEqual(response.data["status"]["type"], "new")
        self.assertEqual(response.data["start_date"], "2026-11-03")

    def test_status_is_not_changed_by_patch(self):
        response = self.patch(f"/tasks/{self.task.id}/", {"status": "done", "version": 1})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"]["type"], "new")

    def test_date_order_is_checked_against_stored_dates(self):
        response = self.patch(f"/tasks/{self.task.id}/", {"end_date": "2026-11-01", "version": 1})

        self.assertFieldError(response, "end_date")

    def test_executor_must_be_team_member(self):
        response = self.patch(f"/tasks/{self.task.id}/", {"executor_id": self.outsider.id, "version": 1})

        self.assertFieldError(response, "executor_id")

    def test_blank_title_is_rejected(self):
        self.assertFieldError(self.patch(f"/stages/{self.stage.id}/", {"title": "", "version": 1}), "title")

    def test_version_is_required(self):
        for path in (f"/stages/{self.stage.id}/", f"/blocks/{self.block.id}/", f"/tasks/{self.task.id}/"):
            self.assertFieldError(self.patch(path, {"title": "Новое"}), "version")

    def test_stale_version_returns_conflict_with_current(self):
        path = f"/tasks/{self.task.id}/"
        self.patch(path, {"title": "Первый", "version": 1})

        response = self.patch(path, {"title": "Второй", "version": 1})

        self.assertError(response, 409, "version_conflict")
        self.assertEqual(response.data["current"]["version"], 2)
        self.assertEqual(response.data["current"]["title"], "Первый")
        self.assertEqual(BacklogSubtask.objects.get(pk=self.task.pk).title, "Первый")

    def test_stale_version_on_stage_and_block(self):
        for path in (f"/stages/{self.stage.id}/", f"/blocks/{self.block.id}/"):
            response = self.patch(path, {"title": "Х", "version": 7})

            self.assertError(response, 409, "version_conflict")
            self.assertEqual(response.data["current"]["version"], 1)

    def test_foreign_objects_are_404(self):
        other_stage = self.make_stage(team_id=OTHER_TEAM_ID)
        other_block = self.make_task(other_stage, responsible=self.other_member)
        other_task = self.make_subtask(other_block)
        other_work = self.make_work(other_task)

        for path in (
            f"/stages/{other_stage.id}/",
            f"/blocks/{other_block.id}/",
            f"/tasks/{other_task.id}/",
            f"/work-items/{other_work.id}/",
        ):
            self.assertError(self.patch(path, {"title": "Х", "version": 1}), 404, "not_found")


class UpdateWorkItemTests(V2WriteTestBase):
    def setUp(self):
        super().setUp()
        self.work = self.make_work(self.task, title="Работа 1")
        self.path = f"/work-items/{self.work.id}/"

    def test_toggle_done_needs_no_version(self):
        response = self.patch(self.path, {"is_done": True})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["is_done"])
        self.assertEqual(response.data["version"], 2)

    def test_toggle_done_checks_version_when_given(self):
        self.patch(self.path, {"is_done": True})

        response = self.patch(self.path, {"is_done": False, "version": 1})

        self.assertError(response, 409, "version_conflict")
        self.assertEqual(response.data["current"]["version"], 2)

    def test_title_change_requires_version(self):
        self.assertFieldError(self.patch(self.path, {"title": "Новое"}), "version")

        response = self.patch(self.path, {"title": "Новое", "version": 1})

        self.assertEqual((response.status_code, response.data["title"]), (200, "Новое"))

    def test_work_counters_follow_toggle(self):
        self.patch(self.path, {"is_done": True})

        task = self.get(f"/tasks/{self.task.id}/").data

        self.assertEqual((task["work_items_done"], task["work_items_total"]), (1, 1))


class DeleteTests(V2WriteTestBase):
    def test_admin_deletes_task_with_work_items(self):
        work = self.make_work(self.task)

        response = self.delete(f"/tasks/{self.task.id}/?version=1", user=self.leader)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(BacklogSubtask.objects.filter(pk=self.task.pk).exists())
        self.assertFalse(BacklogWorkItem.objects.filter(pk=work.pk).exists())

    def test_version_is_required_and_checked(self):
        path = f"/tasks/{self.task.id}/"

        self.assertFieldError(self.delete(path, user=self.leader), "version")
        self.assertFieldError(self.delete(f"{path}?version=abc", user=self.leader), "version")
        response = self.delete(f"{path}?version=5", user=self.leader)

        self.assertError(response, 409, "version_conflict")
        self.assertEqual(response.data["current"]["version"], 1)
        self.assertTrue(BacklogSubtask.objects.filter(pk=self.task.pk).exists())

    def test_block_with_tasks_is_not_empty(self):
        response = self.delete(f"/blocks/{self.block.id}/?version=1", user=self.leader)

        self.assertError(response, 409, "not_empty")
        self.assertTrue(BacklogTask.objects.filter(pk=self.block.pk).exists())

    def test_stage_with_blocks_is_not_empty(self):
        response = self.delete(f"/stages/{self.stage.id}/?version=1", user=self.leader)

        self.assertError(response, 409, "not_empty")

    def test_empty_block_and_stage_are_deleted(self):
        self.task.delete()
        self.assertEqual(self.delete(f"/blocks/{self.block.id}/?version=1", user=self.leader).status_code, 204)
        self.assertEqual(self.delete(f"/stages/{self.stage.id}/?version=1", user=self.leader).status_code, 204)

    def test_delete_work_item_needs_no_version(self):
        work = self.make_work(self.task)

        response = self.delete(f"/work-items/{work.id}/", user=self.leader)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(BacklogWorkItem.objects.filter(pk=work.pk).exists())

    def test_curator_cannot_delete(self):
        response = self.delete(f"/tasks/{self.task.id}/?version=1", user=self.curator)

        self.assertError(response, 403, "forbidden")
        self.assertTrue(BacklogSubtask.objects.filter(pk=self.task.pk).exists())

    def test_member_deletes_only_own_creation(self):
        response = self.delete(f"/tasks/{self.task.id}/?version=1", user=self.member)
        self.assertError(response, 403, "forbidden")

        BacklogSubtask.objects.filter(pk=self.task.pk).update(created_by=self.member)
        response = self.delete(f"/tasks/{self.task.id}/?version=1", user=self.member)
        self.assertEqual(response.status_code, 204)

    def test_foreign_objects_are_404(self):
        other_task = self.make_subtask(self.make_task(self.make_stage(team_id=OTHER_TEAM_ID)))

        response = self.delete(f"/tasks/{other_task.id}/?version=1", user=self.leader)

        self.assertError(response, 404, "not_found")


class CompleteTaskTests(V2WriteTestBase):
    path = None

    def setUp(self):
        super().setUp()
        self.path = f"/tasks/{self.task.id}/complete/"

    def test_executor_completes_task(self):
        response = self.post(self.path, {"version": 1}, user=self.member2)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], {"type": "completed", "column_id": None, "title": "Завершена"})
        self.assertEqual(response.data["version"], 2)
        self.assertFalse(response.data["permissions"]["can_complete"])

    def test_block_and_stage_complete_automatically(self):
        self.post(self.path, {"version": 1}, user=self.member2)

        stage = self.get("/teams/%d/tree/" % TEAM_ID).data["stages"][0]

        self.assertEqual((stage["status"], stage["blocks"][0]["status"]), ("completed", "completed"))
        self.assertEqual((stage["version"], stage["blocks"][0]["version"]), (1, 1))

    def test_curator_and_admin_complete(self):
        self.assertEqual(self.post(self.path, {"version": 1}, user=self.curator).status_code, 200)
        other = self.make_subtask(self.block, position=1)
        path = f"/tasks/{other.id}/complete/"
        self.assertEqual(self.post(path, {"version": 1}, user=self.leader).status_code, 200)

    def test_non_executor_member_is_forbidden(self):
        response = self.post(self.path, {"version": 1}, user=self.member)

        self.assertError(response, 403, "forbidden")
        self.assertEqual(BacklogSubtask.objects.get(pk=self.task.pk).status, "new")

    def test_version_is_required_and_checked(self):
        self.assertFieldError(self.post(self.path, {}, user=self.member2), "version")

        response = self.post(self.path, {"version": 3}, user=self.member2)

        self.assertError(response, 409, "version_conflict")
        self.assertEqual(response.data["current"]["version"], 1)

    def test_repeated_complete_does_not_bump_version(self):
        self.post(self.path, {"version": 1}, user=self.member2)

        response = self.post(self.path, {"version": 2}, user=self.member2)

        self.assertEqual((response.status_code, response.data["version"]), (200, 2))

    def test_foreign_task_is_404(self):
        other = self.make_subtask(self.make_task(self.make_stage(team_id=OTHER_TEAM_ID)))

        response = self.post(f"/tasks/{other.id}/complete/", {"version": 1}, user=self.leader)

        self.assertError(response, 404, "not_found")


class ReadAfterWriteTests(V2WriteTestBase):
    def test_created_entities_appear_in_tree(self):
        stage = self.post(f"/teams/{TEAM_ID}/stages/", {"title": "Этап 2"}).data
        block = self.post(f"/stages/{stage['id']}/blocks/", {"title": "Блок"}).data
        task = self.post(f"/blocks/{block['id']}/tasks/", {"title": "Задача", "start_date": "2026-12-01"}).data
        self.post(f"/tasks/{task['id']}/work-items/", {"title": "Работа"})

        tree = self.tree().data["stages"][1]

        self.assertEqual(tree["title"], "Этап 2")
        self.assertEqual(tree["start_date"], "2026-12-01")
        self.assertEqual(tree["blocks"][0]["tasks"][0]["work_items_total"], 1)
        self.assertEqual(date.fromisoformat(tree["blocks"][0]["start_date"]), date(2026, 12, 1))
