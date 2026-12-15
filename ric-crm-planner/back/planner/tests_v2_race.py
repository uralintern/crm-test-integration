"""Гонка при создании этапов v2: два параллельных POST одной команды не должны получать одну позицию.

Тесты работают только на PostgreSQL: нужны два независимых соединения и реальные блокировки.
Окно гонки расширяется паузой после вычисления позиции, поэтому дубль без блокировки воспроизводится
стабильно, а не «иногда».
"""

import threading
import time
from unittest import skipIf
from unittest.mock import patch

from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from planner.backlog_test_utils import OTHER_TEAM_ID, TEAM_ID, BacklogTestBase
from planner.models import BacklogStage
from planner.v2 import services

BASE = "/api/planner/v2"
JOIN_TIMEOUT = 20  # секунд: зависший тест не должен вешать прогон
RACE_PAUSE = 0.5  # пауза между чтением MAX(position) и вставкой

real_next_position = services._next_position


class StageRaceTests(TransactionTestCase):
    # serialized_rollback, как в tests_websocket: иначе после очистки таблиц тесты с serialized_rollback
    # падают на дубле django_content_type.
    serialized_rollback = True

    # Данные и пользователи те же, что в остальных тестах v2; здесь транзакции настоящие, а не откатываемые.
    make_user = BacklogTestBase.make_user
    make_event = BacklogTestBase.make_event
    make_stage = BacklogTestBase.make_stage
    setUp = BacklogTestBase.setUp

    def post_stage(self, user, team_id=TEAM_ID, title="Этап"):
        client = APIClient()
        client.force_authenticate(user)
        return client.post(f"{BASE}/teams/{team_id}/stages/", {"title": title}, format="json")

    def run_parallel(self, *jobs):
        """Запускает задания в отдельных потоках (у каждого своё соединение) одновременным стартом."""
        barrier = threading.Barrier(len(jobs))
        results = [None] * len(jobs)

        def worker(index, job):
            try:
                barrier.wait(JOIN_TIMEOUT)
                results[index] = job()
            except BaseException as error:  # noqa: BLE001 — ошибку потока отдаём тесту
                results[index] = error
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=(i, job)) for i, job in enumerate(jobs)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(JOIN_TIMEOUT)
        self.assertFalse(any(thread.is_alive() for thread in threads), "запрос завис")
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return results

    def positions(self, team_id=TEAM_ID):
        return list(BacklogStage.objects.filter(team_id=team_id).order_by("position", "id").values_list("position", flat=True))


@skipIf(connection.vendor != "postgresql", "нужны блокировки PostgreSQL")
class PostgresStageRaceTests(StageRaceTests):
    def slow_position(self, queryset):
        value = real_next_position(queryset)
        time.sleep(RACE_PAUSE)
        return value

    def create_two(self):
        with patch.object(services, "_next_position", self.slow_position):
            return self.run_parallel(
                lambda: self.post_stage(self.member, title="A"),
                lambda: self.post_stage(self.member2, title="B"),
            )

    def assertBothCreated(self, responses):
        self.assertEqual([r.status_code for r in responses], [201, 201], [r.data for r in responses])
        self.assertEqual(len({r.data["id"] for r in responses}), 2)

    def test_parallel_creates_in_empty_team_get_positions_0_and_1(self):
        responses = self.create_two()

        self.assertBothCreated(responses)
        self.assertEqual(self.positions(), [0, 1])
        self.assertEqual(sorted(r.data["position"] for r in responses), [0, 1])

    def test_parallel_creates_after_last_position_5_get_6_and_7(self):
        self.make_stage(position=5)

        responses = self.create_two()

        self.assertBothCreated(responses)
        self.assertEqual(self.positions(), [5, 6, 7])

    def test_other_team_is_not_blocked_by_a_held_lock(self):
        """Первая команда держит блокировку (пауза внутри транзакции); вторая должна завершиться, не дожидаясь её."""
        release = threading.Event()
        holding = threading.Event()

        def hold_in_first_team(queryset):
            value = real_next_position(queryset)
            if threading.current_thread().name == "holder":
                holding.set()
                release.wait(JOIN_TIMEOUT)
            return value

        holder_result = []

        def holder():
            holder_result.append(self.post_stage(self.member, TEAM_ID, "Держит"))
            connections.close_all()

        with patch.object(services, "_next_position", hold_in_first_team):
            thread = threading.Thread(target=holder, name="holder")
            thread.start()
            self.assertTrue(holding.wait(JOIN_TIMEOUT), "первый запрос не дошёл до блокировки")

            started = time.monotonic()
            other = self.run_parallel(lambda: self.post_stage(self.other_member, OTHER_TEAM_ID, "Чужая"))[0]
            elapsed = time.monotonic() - started

            self.assertEqual(other.status_code, 201, other.data)
            self.assertLess(elapsed, JOIN_TIMEOUT / 2)
            self.assertTrue(thread.is_alive(), "первый запрос должен всё ещё держать блокировку")
            release.set()
            thread.join(JOIN_TIMEOUT)

        self.assertEqual(holder_result[0].status_code, 201)
        self.assertEqual(self.positions(OTHER_TEAM_ID), [0])
