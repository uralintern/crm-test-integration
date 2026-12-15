"""Планировщик v2: статусы и даты блока/этапа — чистые функции (контракт, раздел 3)."""

from datetime import date

from django.test import SimpleTestCase

from planner.v2.statuses import (
    Progress,
    block_status,
    combine_dates,
    stage_status,
    task_progress,
    task_status,
)


class TaskStatusTests(SimpleTestCase):
    def test_done_is_completed(self):
        self.assertEqual(
            task_status("done"), {"type": "completed", "column_id": None, "title": "Завершена"}
        )
        self.assertIs(task_progress("done"), Progress.COMPLETED)

    def test_every_other_old_status_is_new(self):
        for old in ("new", "in_sprint", "review"):
            with self.subTest(old=old):
                self.assertEqual(
                    task_status(old), {"type": "new", "column_id": None, "title": "Новая задача"}
                )
                self.assertIs(task_progress(old), Progress.NOT_STARTED)


class BlockStatusTests(SimpleTestCase):
    def test_empty_block_is_new(self):
        self.assertEqual(block_status([]), ("new", "Новый"))

    def test_block_without_started_tasks_is_new(self):
        self.assertEqual(block_status([Progress.NOT_STARTED] * 2), ("new", "Новый"))

    def test_block_with_some_completed_is_in_progress(self):
        self.assertEqual(
            block_status([Progress.COMPLETED, Progress.NOT_STARTED]), ("in_progress", "В работе")
        )

    def test_block_with_started_task_is_in_progress(self):
        self.assertEqual(block_status([Progress.STARTED, Progress.NOT_STARTED]), ("in_progress", "В работе"))

    def test_block_with_all_completed_is_completed(self):
        self.assertEqual(block_status([Progress.COMPLETED] * 3), ("completed", "Завершён"))


class StageStatusTests(SimpleTestCase):
    def test_stage_without_blocks_is_new(self):
        self.assertEqual(stage_status([]), ("new", "Новый"))

    def test_stage_with_only_new_blocks_is_new(self):
        self.assertEqual(stage_status(["new", "new"]), ("new", "Новый"))

    def test_stage_with_in_progress_block_is_in_progress(self):
        self.assertEqual(stage_status(["new", "in_progress"]), ("in_progress", "В работе"))

    def test_stage_with_completed_and_new_blocks_is_in_progress(self):
        self.assertEqual(stage_status(["completed", "new"]), ("in_progress", "В работе"))

    def test_stage_with_all_blocks_completed_is_completed(self):
        self.assertEqual(stage_status(["completed", "completed"]), ("completed", "Завершён"))


class CombineDatesTests(SimpleTestCase):
    def test_min_start_and_max_end(self):
        self.assertEqual(
            combine_dates(
                [(date(2026, 11, 3), date(2026, 11, 10)), (date(2026, 11, 1), date(2026, 11, 5))]
            ),
            (date(2026, 11, 1), date(2026, 11, 10)),
        )

    def test_no_dates_gives_none(self):
        self.assertEqual(combine_dates([]), (None, None))
        self.assertEqual(combine_dates([(None, None)]), (None, None))

    def test_start_and_end_are_taken_independently(self):
        self.assertEqual(
            combine_dates([(date(2026, 11, 3), None), (None, date(2026, 11, 9))]),
            (date(2026, 11, 3), date(2026, 11, 9)),
        )
