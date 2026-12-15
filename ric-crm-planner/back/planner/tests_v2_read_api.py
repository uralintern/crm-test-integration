"""Планировщик v2: чтение — tree, blocks/{id}, tasks/{id}, фильтры (контракт, разделы 3–5, 7)."""

from datetime import date

from django.db import connection
from django.test.utils import CaptureQueriesContext

from planner.backlog_test_utils import OTHER_TEAM_ID, TEAM_ID, BacklogTestBase

BASE = "/api/planner/v2"


class V2ReadTestBase(BacklogTestBase):
    def setUp(self):
        super().setUp()
        self.stage = self.make_stage(title="Этап 1", position=0)
        self.block = self.make_task(self.stage, title="Блок 1", responsible=self.curator, start=None, end=None)
        self.task = self.make_subtask(
            self.block,
            title="Задача 1",
            executor=self.member2,
            start=date(2026, 11, 3),
            end=date(2026, 11, 10),
        )

    def get(self, path, user=None, **params):
        self.client.force_authenticate(user or self.member)
        return self.client.get(f"{BASE}{path}", params)

    def tree(self, user=None, team_id=TEAM_ID, **params):
        return self.get(f"/teams/{team_id}/tree/", user, **params)


class TreeShapeTests(V2ReadTestBase):
    def test_tree_returns_object_with_role_and_stages(self):
        response = self.tree()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["role"], "member")
        self.assertEqual(response.data["permissions"], {"can_create_stage": True})
        self.assertEqual(len(response.data["stages"]), 1)

    def test_tree_nesting_and_fields(self):
        data = self.tree().data
        stage = data["stages"][0]
        block = stage["blocks"][0]
        task = block["tasks"][0]

        self.assertEqual(
            set(stage),
            {"id", "team_id", "version", "position", "title", "description", "start_date", "end_date",
             "status", "status_title", "permissions", "blocks"},
        )
        self.assertEqual(
            set(block),
            {"id", "team_id", "stage_id", "version", "position", "title", "description", "responsible",
             "start_date", "end_date", "status", "status_title", "permissions", "tasks"},
        )
        self.assertEqual(
            set(task),
            {"id", "team_id", "block_id", "version", "position", "title", "description", "executor",
             "start_date", "end_date", "on_kanban", "status", "work_items_done", "work_items_total",
             "permissions"},
        )
        self.assertEqual((stage["id"], block["id"], task["id"]), (self.stage.id, self.block.id, self.task.id))
        self.assertEqual(block["stage_id"], self.stage.id)
        self.assertEqual(task["block_id"], self.block.id)
        self.assertEqual(task["team_id"], TEAM_ID)

    def test_users_are_refs_and_missing_user_is_null(self):
        block = self.tree().data["stages"][0]["blocks"][0]

        self.assertEqual(block["responsible"], {"id": self.curator.id, "name": "Кураторова Кира"})
        self.assertEqual(block["tasks"][0]["executor"], {"id": self.member2.id, "name": "Второв Павел"})

        type(self.task).objects.filter(pk=self.task.pk).update(executor=None)
        self.assertIsNone(self.tree().data["stages"][0]["blocks"][0]["tasks"][0]["executor"])

    def test_order_follows_position(self):
        self.make_stage(title="Этап 2", position=1)
        self.make_task(self.stage, title="Блок 0", position=1)
        self.make_subtask(self.block, title="Задача 2", position=1)

        data = self.tree().data

        self.assertEqual([s["title"] for s in data["stages"]], ["Этап 1", "Этап 2"])
        self.assertEqual([b["title"] for b in data["stages"][0]["blocks"]], ["Блок 1", "Блок 0"])
        self.assertEqual([t["title"] for t in data["stages"][0]["blocks"][0]["tasks"]], ["Задача 1", "Задача 2"])

    def test_tree_contains_only_this_team(self):
        other_stage = self.make_stage(team_id=OTHER_TEAM_ID, title="Чужой этап")
        self.make_task(other_stage, responsible=self.other_member)

        titles = [s["title"] for s in self.tree().data["stages"]]

        self.assertEqual(titles, ["Этап 1"])

    def test_empty_team_gives_empty_stages(self):
        self.stage.delete()

        self.assertEqual(self.tree().data["stages"], [])


class StatusAndDatesTests(V2ReadTestBase):
    def test_new_task_status_and_group_status(self):
        stage = self.tree().data["stages"][0]
        block = stage["blocks"][0]

        self.assertEqual(block["tasks"][0]["status"], {"type": "new", "column_id": None, "title": "Новая задача"})
        self.assertEqual((block["status"], block["status_title"]), ("new", "Новый"))
        self.assertEqual((stage["status"], stage["status_title"]), ("new", "Новый"))

    def test_done_task_is_completed_and_group_becomes_completed(self):
        self.task.status = "done"
        self.task.save()

        stage = self.tree().data["stages"][0]
        block = stage["blocks"][0]

        self.assertEqual(block["tasks"][0]["status"]["type"], "completed")
        self.assertEqual((block["status"], block["status_title"]), ("completed", "Завершён"))
        self.assertEqual((stage["status"], stage["status_title"]), ("completed", "Завершён"))

    def test_partly_completed_block_and_stage_are_in_progress(self):
        self.task.status = "done"
        self.task.save()
        self.make_subtask(self.block, title="Ещё одна")

        stage = self.tree().data["stages"][0]

        self.assertEqual(stage["blocks"][0]["status"], "in_progress")
        self.assertEqual(stage["status"], "in_progress")

    def test_old_in_sprint_and_review_statuses_read_as_new(self):
        self.task.status = "review"
        self.task.save()

        task = self.tree().data["stages"][0]["blocks"][0]["tasks"][0]

        self.assertEqual(task["status"]["type"], "new")

    def test_empty_block_is_new_and_empty_stage_is_new(self):
        empty_stage = self.make_stage(title="Пустой", position=1)
        empty_block = self.make_task(empty_stage, title="Пустой блок")

        stages = {s["id"]: s for s in self.tree().data["stages"]}

        self.assertEqual(stages[empty_stage.id]["status"], "new")
        self.assertEqual(stages[empty_stage.id]["blocks"][0]["id"], empty_block.id)
        self.assertEqual(stages[empty_stage.id]["blocks"][0]["status"], "new")

    def test_dates_are_computed_from_tasks_not_stored_block_dates(self):
        # Сохранённые даты блока в v2 игнорируются.
        self.block.start_date, self.block.end_date = date(2020, 1, 1), date(2030, 1, 1)
        self.block.save()
        self.make_subtask(self.block, title="Раньше", start=date(2026, 11, 1), end=date(2026, 11, 4))
        self.make_subtask(self.block, title="Позже", start=date(2026, 11, 5), end=date(2026, 11, 20))

        stage = self.tree().data["stages"][0]
        block = stage["blocks"][0]

        self.assertEqual((block["start_date"], block["end_date"]), ("2026-11-01", "2026-11-20"))
        self.assertEqual((stage["start_date"], stage["end_date"]), ("2026-11-01", "2026-11-20"))

    def test_dates_are_null_without_task_dates(self):
        self.task.start_date = self.task.end_date = None
        self.task.save()

        block = self.tree().data["stages"][0]["blocks"][0]

        self.assertIsNone(block["start_date"])
        self.assertIsNone(block["end_date"])
        self.assertIsNone(block["tasks"][0]["start_date"])

    def test_work_item_counters(self):
        self.make_work(self.task, is_done=True)
        self.make_work(self.task, title="Вторая", is_done=False, position=1)
        self.make_work(self.task, title="Третья", is_done=True, position=2)

        task = self.tree().data["stages"][0]["blocks"][0]["tasks"][0]

        self.assertEqual((task["work_items_done"], task["work_items_total"]), (2, 3))
        self.assertNotIn("work_items", task)


class PermissionsInTreeTests(V2ReadTestBase):
    def flags(self, user):
        data = self.tree(user).data
        stage = data["stages"][0]
        block = stage["blocks"][0]
        return data, stage["permissions"], block["permissions"], block["tasks"][0]["permissions"]

    def test_member_flags_for_foreign_objects(self):
        data, stage, block, task = self.flags(self.member)

        self.assertEqual(data["role"], "member")
        self.assertEqual(stage, {"can_edit": True, "can_delete": False})
        self.assertEqual(task, {"can_edit": True, "can_delete": False, "can_complete": False})

    def test_member_can_delete_own_object(self):
        self.stage.created_by = self.member
        self.stage.save()

        self.assertTrue(self.flags(self.member)[1]["can_delete"])

    def test_executor_can_complete_own_task(self):
        self.assertTrue(self.flags(self.member2)[3]["can_complete"])

    def test_curator_cannot_delete_but_can_complete(self):
        data, stage, block, task = self.flags(self.curator)

        self.assertEqual(data["role"], "curator")
        self.assertEqual(stage, {"can_edit": True, "can_delete": False})
        self.assertEqual(task, {"can_edit": True, "can_delete": False, "can_complete": True})

    def test_admin_sees_every_team_and_can_delete(self):
        admin = self.make_admin()

        data, stage, block, task = self.flags(admin)

        self.assertEqual(data["role"], "admin")
        self.assertEqual(stage, {"can_edit": True, "can_delete": True})
        self.assertEqual(self.tree(admin, OTHER_TEAM_ID).status_code, 200)

    def test_completed_task_cannot_be_completed_again(self):
        self.task.status = "done"
        self.task.save()

        self.assertFalse(self.flags(self.curator)[3]["can_complete"])


class AccessErrorTests(V2ReadTestBase):
    def test_anonymous_gets_401(self):
        self.client.force_authenticate(None)

        response = self.client.get(f"{BASE}/teams/{TEAM_ID}/tree/")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["code"], "unauthenticated")

    def test_foreign_and_unknown_team_give_404(self):
        for user, team_id in ((self.outsider, TEAM_ID), (self.member, OTHER_TEAM_ID), (self.member, 999999)):
            with self.subTest(user=user.email, team_id=team_id):
                response = self.tree(user, team_id)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.data["code"], "not_found")

    def test_block_and_task_of_foreign_team_give_404(self):
        for path in (f"/blocks/{self.block.id}/", f"/tasks/{self.task.id}/"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path, self.other_member).status_code, 404)

    def test_unknown_block_and_task_give_404(self):
        self.assertEqual(self.get("/blocks/999999/").status_code, 404)
        self.assertEqual(self.get("/tasks/999999/").status_code, 404)


class DetailEndpointTests(V2ReadTestBase):
    def test_block_detail_has_all_tasks(self):
        self.make_subtask(self.block, title="Задача 2", position=1)

        response = self.get(f"/blocks/{self.block.id}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.block.id)
        self.assertEqual([t["title"] for t in response.data["tasks"]], ["Задача 1", "Задача 2"])
        self.assertEqual(response.data["status"], "new")
        self.assertEqual(response.data["start_date"], "2026-11-03")

    def test_task_detail_has_work_items(self):
        self.make_work(self.task, title="Первая", is_done=True)
        self.make_work(self.task, title="Вторая", position=1)

        response = self.get(f"/tasks/{self.task.id}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.task.id)
        self.assertEqual(
            [(w["title"], w["is_done"], w["position"]) for w in response.data["work_items"]],
            [("Первая", True, 0), ("Вторая", False, 1)],
        )
        self.assertEqual(
            set(response.data["work_items"][0]), {"id", "task_id", "version", "title", "is_done", "position"}
        )
        self.assertEqual((response.data["work_items_done"], response.data["work_items_total"]), (1, 2))
        self.assertEqual(response.data["work_items"][0]["task_id"], self.task.id)


class FilterTests(V2ReadTestBase):
    def setUp(self):
        super().setUp()
        self.block2 = self.make_task(self.stage, title="Блок 2", position=1)
        self.task2 = self.make_subtask(
            self.block2, title="Задача 2", executor=self.member, start=date(2026, 12, 1), end=date(2026, 12, 5)
        )
        self.task2.status = "done"
        self.task2.on_kanban = True
        self.task2.save()

    def titles(self, **params):
        response = self.tree(**params)
        self.assertEqual(response.status_code, 200, response.data)
        return [
            task["title"]
            for stage in response.data["stages"]
            for block in stage["blocks"]
            for task in block["tasks"]
        ]

    def test_status_filter(self):
        self.assertEqual(self.titles(status="completed"), ["Задача 2"])
        self.assertEqual(self.titles(status="new"), ["Задача 1"])
        self.assertEqual(sorted(self.titles(status="new,completed")), ["Задача 1", "Задача 2"])

    def test_executor_filter_accepts_several_ids(self):
        self.assertEqual(self.titles(executor=str(self.member.id)), ["Задача 2"])
        self.assertEqual(
            sorted(self.titles(executor=f"{self.member.id},{self.member2.id}")), ["Задача 1", "Задача 2"]
        )

    def test_on_kanban_filter(self):
        self.assertEqual(self.titles(on_kanban="true"), ["Задача 2"])
        self.assertEqual(self.titles(on_kanban="false"), ["Задача 1"])

    def test_date_range_uses_interval_overlap(self):
        self.assertEqual(self.titles(date_from="2026-11-09", date_to="2026-11-20"), ["Задача 1"])
        self.assertEqual(self.titles(date_from="2026-12-05"), ["Задача 2"])
        self.assertEqual(self.titles(date_to="2026-11-03"), ["Задача 1"])

    def test_filters_combine_with_and(self):
        self.assertEqual(self.titles(status="completed", executor=str(self.member2.id)), [])
        self.assertEqual(self.titles(status="completed", on_kanban="true"), ["Задача 2"])

    def test_containers_without_matches_are_hidden_but_status_uses_all_tasks(self):
        response = self.tree(status="completed")
        stage = response.data["stages"][0]

        self.assertEqual([b["title"] for b in stage["blocks"]], ["Блок 2"])
        # Блок 1 скрыт, но этап считает статус по всем задачам: один блок завершён, другой нет.
        self.assertEqual(stage["status"], "in_progress")
        self.assertEqual(stage["blocks"][0]["status"], "completed")
        self.assertEqual((stage["start_date"], stage["end_date"]), ("2026-11-03", "2026-12-05"))

    def test_empty_blocks_are_shown_only_without_filters(self):
        empty = self.make_task(self.stage, title="Пустой блок", position=2)

        without = [b["id"] for b in self.tree().data["stages"][0]["blocks"]]
        with_filter = [b["id"] for b in self.tree(status="new").data["stages"][0]["blocks"]]

        self.assertIn(empty.id, without)
        self.assertNotIn(empty.id, with_filter)

    def test_invalid_filter_values_give_400(self):
        for params in (
            {"status": "in_progress"},
            {"executor": "abc"},
            {"date_from": "01.11.2026"},
            {"on_kanban": "maybe"},
            {"date_from": "2026-12-01", "date_to": "2026-11-01"},
        ):
            with self.subTest(params=params):
                response = self.tree(**params)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["code"], "validation_error")
                self.assertTrue(response.data["fields"])


class QueryCountTests(V2ReadTestBase):
    def count(self):
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.tree().status_code, 200)
        return len(ctx)

    def test_tree_query_count_does_not_grow_with_data(self):
        small = self.count()

        for index in range(4):
            stage = self.make_stage(title=f"Этап {index + 2}", position=index + 1)
            block = self.make_task(stage, title=f"Блок {index}", responsible=self.member2)
            for number in range(3):
                task = self.make_subtask(block, title=f"З{index}{number}", executor=self.member, position=number)
                self.make_work(task)

        self.assertEqual(self.count(), small)
