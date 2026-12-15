"""Планировщик v2: изменения схемы миграции 0005 (даты без обязательности, on_kanban, ключи идемпотентности)."""

from django.db import IntegrityError, transaction
from django.utils import timezone

from planner.backlog_test_utils import BacklogTestBase
from planner.models import BacklogSubtask, BacklogTask
from planner.v2.models import V2IdempotencyKey

KEY = "6f1c1d7e-0a52-4a7e-9d55-0d3c3a7a7d11"


class TaskDatesAndKanbanTests(BacklogTestBase):
    def setUp(self):
        super().setUp()
        self.stage = self.make_stage()

    def test_block_can_be_created_without_dates(self):
        block = BacklogTask.objects.create(stage=self.stage, title="Блок без дат")
        block.refresh_from_db()

        self.assertIsNone(block.start_date)
        self.assertIsNone(block.end_date)

    def test_task_can_be_created_without_dates_and_is_off_kanban(self):
        block = self.make_task(self.stage)
        task = BacklogSubtask.objects.create(task=block, title="Задача без дат")
        task.refresh_from_db()

        self.assertIsNone(task.start_date)
        self.assertIsNone(task.end_date)
        self.assertFalse(task.on_kanban)

    def test_date_order_is_still_enforced_when_both_dates_given(self):
        block = self.make_task(self.stage)

        with self.assertRaises(IntegrityError), transaction.atomic():
            BacklogSubtask.objects.create(
                task=block, title="Плохие даты", start_date="2026-11-10", end_date="2026-11-01"
            )

    def test_existing_rows_keep_their_dates(self):
        block = self.make_task(self.stage)
        task = self.make_subtask(block)

        task.refresh_from_db()
        self.assertEqual(str(task.start_date), "2026-11-03")
        self.assertEqual(str(task.end_date), "2026-11-10")


class WorkItemVersionTests(BacklogTestBase):
    def test_work_item_starts_at_version_one(self):
        work = self.make_work(self.make_subtask(self.make_task(self.make_stage())))

        work.refresh_from_db()
        self.assertEqual(work.version, 1)


class IdempotencyKeyTests(BacklogTestBase):
    def make_key(self, user=None, key=KEY, **extra):
        return V2IdempotencyKey.objects.create(
            user=user or self.member, key=key, request_hash="a" * 64, **extra
        )

    def test_new_key_has_no_response_yet(self):
        record = self.make_key()

        self.assertIsNone(record.response_status)
        self.assertIsNone(record.response_body)
        self.assertLessEqual(record.created_at, timezone.now())

    def test_key_is_unique_per_user(self):
        self.make_key()

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_key()

    def test_same_key_is_allowed_for_different_users(self):
        self.make_key(user=self.member)
        self.make_key(user=self.member2)

        self.assertEqual(V2IdempotencyKey.objects.filter(key=KEY).count(), 2)

    def test_deleting_user_removes_their_keys(self):
        self.make_key(user=self.other_member)

        self.other_member.delete()

        self.assertFalse(V2IdempotencyKey.objects.exists())
