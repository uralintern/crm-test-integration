"""Планировщик v2: перенос задач между блоками команды и блоков внутри этапа (контракт, раздел 5)."""

from planner.backlog_test_utils import OTHER_TEAM_ID
from planner.models import BacklogSubtask
from planner.tests_v2_read_api import BASE
from planner.tests_v2_write_api import TASK_KEYS, V2WriteTestBase


class V2MoveTestBase(V2WriteTestBase):
    def setUp(self):
        super().setUp()
        self.stage2 = self.make_stage(title="Этап 2", position=1)
        self.block2 = self.make_task(self.stage2, title="Блок 2", position=0)
        self.block3 = self.make_task(self.stage2, title="Блок 3", position=1)
        self.t2 = self.make_subtask(self.block, title="Задача 2", position=1)
        self.t3 = self.make_subtask(self.block, title="Задача 3", position=2)

    def mark_done(self, *subtasks):
        BacklogSubtask.objects.filter(pk__in=[subtask.pk for subtask in subtasks]).update(status="done")


class MoveTaskTests(V2MoveTestBase):
    def path(self, task=None):
        return f"/tasks/{(task or self.task).id}/move/"

    def test_moves_task_to_other_block_and_reports_siblings(self):
        response = self.post(self.path(), {"parent_id": self.block2.id, "position": 99, "version": 1})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(set(response.data), {"item", "siblings"})
        self.assertEqual(set(response.data["item"]), TASK_KEYS)
        item = response.data["item"]
        self.assertEqual((item["block_id"], item["position"], item["version"]), (self.block2.id, 0, 2))
        self.assertEqual(response.data["siblings"], [{"id": self.task.id, "position": 0, "version": 2}])
        self.task.refresh_from_db()
        self.assertEqual(self.task.task_id, self.block2.id)
        # Блок-источник перенумерован без дыр; версии сдвинутых задач выросли.
        self.t2.refresh_from_db()
        self.t3.refresh_from_db()
        self.assertEqual((self.t2.position, self.t2.version), (0, 2))
        self.assertEqual((self.t3.position, self.t3.version), (1, 2))

    def test_reorders_task_inside_block(self):
        response = self.post(self.path(), {"parent_id": self.block.id, "position": 2, "version": 1})

        self.assertEqual(response.status_code, 200, response.data)
        siblings = response.data["siblings"]
        self.assertEqual([sibling["id"] for sibling in siblings], [self.t2.id, self.t3.id, self.task.id])
        self.assertEqual([sibling["position"] for sibling in siblings], [0, 1, 2])
        self.assertEqual([sibling["version"] for sibling in siblings], [2, 2, 2])
        self.assertEqual(response.data["item"]["block_id"], self.block.id)

    def test_moves_task_to_first_position(self):
        response = self.post(self.path(), {"parent_id": self.block.id, "position": 0, "version": 1})

        siblings = response.data["siblings"]
        self.assertEqual([sibling["id"] for sibling in siblings], [self.task.id, self.t2.id, self.t3.id])
        self.assertEqual([sibling["position"] for sibling in siblings], [0, 1, 2])

    def test_version_conflict_returns_current_and_changes_nothing(self):
        response = self.post(self.path(), {"parent_id": self.block2.id, "position": 0, "version": 5})

        self.assertError(response, 409, "version_conflict")
        self.assertEqual(response.data["current"]["id"], self.task.id)
        self.task.refresh_from_db()
        self.assertEqual(self.task.task_id, self.block.id)
        self.t2.refresh_from_db()
        self.assertEqual(self.t2.position, 1)

    def test_validation(self):
        path = self.path()
        full = {"parent_id": self.block.id, "position": 0, "version": 1}

        self.assertFieldError(self.post(path, {**full, "version": None}), "version")
        self.assertFieldError(self.post(path, {"parent_id": self.block.id, "position": 0}), "version")
        self.assertFieldError(self.post(path, {"parent_id": self.block.id, "version": 1}), "position")
        self.assertFieldError(self.post(path, {"position": 0, "version": 1}), "parent_id")
        self.assertFieldError(self.post(path, {"parent_id": self.block.id, "position": -1, "version": 1}), "position")

    def test_completed_target_block_is_rejected(self):
        done = self.make_subtask(self.block2, title="Готовая", position=0)
        self.mark_done(done)

        response = self.post(self.path(), {"parent_id": self.block2.id, "position": 0, "version": 1})

        self.assertError(response, 409, "parent_completed")
        self.task.refresh_from_db()
        self.assertEqual(self.task.task_id, self.block.id)

    def test_move_out_of_completed_block_is_allowed(self):
        self.mark_done(self.task, self.t2, self.t3)

        response = self.post(self.path(), {"parent_id": self.block3.id, "position": 0, "version": 1})

        self.assertEqual(response.status_code, 200, response.data)
        self.task.refresh_from_db()
        self.assertEqual(self.task.task_id, self.block3.id)

    def test_foreign_or_unknown_parent_is_404(self):
        other_stage = self.make_stage(team_id=OTHER_TEAM_ID)
        other_block = self.make_task(other_stage, position=0)
        body = {"parent_id": other_block.id, "position": 0, "version": 1}

        self.assertError(self.post(self.path(), body), 404, "not_found")
        self.assertError(self.post(self.path(), {"parent_id": 999, "position": 0, "version": 1}), 404, "not_found")

    def test_access_matrix(self):
        body = {"parent_id": self.block2.id, "position": 0, "version": 1}

        self.assertEqual(self.post(self.path(), body, user=self.curator).status_code, 200)
        self.assertError(self.post(self.path(), body, user=self.outsider), 404, "not_found")

        self.client.force_authenticate(None)
        response = self.client.post(f"{BASE}{self.path()}", body, format="json")
        self.assertError(response, 401, "unauthenticated")


class MoveBlockTests(V2MoveTestBase):
    def setUp(self):
        super().setUp()
        self.sibling_block = self.make_task(self.stage, title="Блок 1б", position=1)

    def path(self, block=None):
        return f"/blocks/{(block or self.block).id}/move/"

    def test_reorders_block_inside_stage_and_clamps_position(self):
        response = self.post(self.path(), {"parent_id": self.stage.id, "position": 99, "version": 1})

        self.assertEqual(response.status_code, 200, response.data)
        item = response.data["item"]
        self.assertEqual((item["stage_id"], item["position"], item["version"]), (self.stage.id, 1, 2))
        siblings = response.data["siblings"]
        self.assertEqual([sibling["id"] for sibling in siblings], [self.sibling_block.id, self.block.id])
        self.assertEqual([sibling["position"] for sibling in siblings], [0, 1])
        self.block.refresh_from_db()
        self.assertEqual(self.block.stage_id, self.stage.id)

    def test_block_stays_first_when_position_is_zero(self):
        response = self.post(self.path(), {"parent_id": self.stage.id, "position": 0, "version": 1})

        siblings = response.data["siblings"]
        self.assertEqual([sibling["id"] for sibling in siblings], [self.block.id, self.sibling_block.id])
        self.assertEqual(response.data["item"]["version"], 2)

    def test_parent_must_be_own_stage(self):
        path = self.path()

        self.assertFieldError(
            self.post(path, {"parent_id": self.stage2.id, "position": 0, "version": 1}), "parent_id"
        )
        self.assertFieldError(self.post(path, {"parent_id": 999, "position": 0, "version": 1}), "parent_id")

    def test_version_conflict_returns_current(self):
        response = self.post(self.path(), {"parent_id": self.stage.id, "position": 0, "version": 4})

        self.assertError(response, 409, "version_conflict")
        self.assertEqual(response.data["current"]["id"], self.block.id)

    def test_completed_stage_is_rejected(self):
        self.make_subtask(self.sibling_block, title="Готовая", position=0)
        BacklogSubtask.objects.update(status="done")

        response = self.post(self.path(), {"parent_id": self.stage.id, "position": 0, "version": 1})

        self.assertError(response, 409, "parent_completed")
        self.block.refresh_from_db()
        self.assertEqual(self.block.position, 0)

    def test_validation(self):
        path = self.path()
        full = {"parent_id": self.stage.id, "position": 0, "version": 1}

        self.assertFieldError(self.post(path, {"parent_id": self.stage.id, "position": 0}), "version")
        self.assertFieldError(self.post(path, {"parent_id": self.stage.id, "version": 1}), "position")
        self.assertFieldError(self.post(path, {"position": 0, "version": 1}), "parent_id")
