"""Гонка идемпотентности v2: два одновременных запроса с одним `Idempotency-Key` выполняют действие один раз.

Только PostgreSQL: нужны независимые соединения и реальная блокировка уникального индекса. Первый запрос
останавливается внутри действия (`Gate`), второй стартует и обязан встать на вставке ключа, а не выполнить
действие повторно. Паузы — только `BLOCKED_WINDOW`, она подтверждает ожидание и на итоговые проверки не влияет.
"""

import threading
from unittest import skipIf
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from planner.backlog_test_utils import BacklogTestBase
from planner.models import BacklogSubtask, BacklogTask
from planner.tests_v2_move_race import BASE, BLOCKED_WINDOW, JOIN_TIMEOUT, Gate, Job
from planner.v2 import services, views
from planner.v2.models import V2IdempotencyKey

KEY = "6f1c1d7e-0a52-4a7e-9d55-0d3c3a7a7d11"
REPLAYED = "Idempotency-Replayed"


def gated(target, attr, gate):
    """Обёртка с воротами; у класса представления `create` — staticmethod, у модуля services — обычная функция."""
    wrapped = gate.wrap(getattr(target, attr))
    return staticmethod(wrapped) if isinstance(target, type) else wrapped


@skipIf(connection.vendor != "postgresql", "нужны блокировки PostgreSQL")
class IdempotencyRaceTests(TransactionTestCase):
    serialized_rollback = True  # по той же причине, что в tests_v2_race

    make_user = BacklogTestBase.make_user
    make_event = BacklogTestBase.make_event
    make_stage = BacklogTestBase.make_stage
    make_task = BacklogTestBase.make_task
    make_subtask = BacklogTestBase.make_subtask

    def setUp(self):
        BacklogTestBase.setUp(self)
        self.stage = self.make_stage(title="Этап 1", position=0)
        self.block = self.make_task(self.stage, title="Блок 1", position=0)
        self.task = self.make_subtask(self.block, title="Задача 1", executor=self.member2)

    def job(self, name, path, body, user, key=KEY):
        def call():
            client = APIClient()  # свой клиент на поток: общий не потокобезопасен
            client.force_authenticate(user)
            return client.post(f"{BASE}{path}", body, format="json", HTTP_IDEMPOTENCY_KEY=key)

        return Job(call, name).start()

    def race(self, target, attr, path, body, user):
        """Первый запрос стоит внутри `target.attr`, второй с тем же ключом запускается и ждёт вставки ключа."""
        gate = Gate("first")
        with gate, patch.object(target, attr, gated(target, attr, gate)):
            first = self.job("first", path, body, user)
            self.assertTrue(gate.reached.wait(JOIN_TIMEOUT), "первый запрос не дошёл до действия")
            second = self.job("second", path, body, user)
            second_finished_early = second.done.wait(BLOCKED_WINDOW)
            gate.open()
            first_response, second_response = first.wait(), second.wait()
        self.assertFalse(second_finished_early, "второй запрос должен ждать, а не выполняться сам")
        return first_response, second_response

    def test_parallel_create_with_same_key_creates_once(self):
        path, body = f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}

        first, second = self.race(views.BlockCreateView, "create", path, body, self.member)

        self.assertEqual((first.status_code, second.status_code), (201, 201), (first.data, second.data))
        self.assertNotIn(REPLAYED, first)
        self.assertEqual(second[REPLAYED], "true")
        self.assertEqual(second.json(), first.json())
        self.assertEqual(BacklogTask.objects.filter(title="Блок 2").count(), 1)
        self.assertEqual(V2IdempotencyKey.objects.count(), 1)

    def test_parallel_complete_with_same_key_completes_once(self):
        path, body = f"/tasks/{self.task.id}/complete/", {"version": 1}

        first, second = self.race(services, "complete_task", path, body, self.member2)

        self.assertEqual((first.status_code, second.status_code), (200, 200), (first.data, second.data))
        self.assertEqual(second[REPLAYED], "true")
        self.assertEqual(second.json(), first.json())
        self.assertEqual(BacklogSubtask.objects.get(pk=self.task.pk).version, 2)

    def test_second_request_runs_when_first_fails(self):
        """Первый запрос упал и откатил ключ: второй не получает чужой ошибки и выполняет действие сам."""
        path, body = f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}
        gate = Gate("first")
        real = services.create_block

        def fail_in_first(*args, **kwargs):
            if threading.current_thread().name == "first":
                raise RuntimeError("сбой первого запроса")
            return real(*args, **kwargs)

        with gate, patch.object(views.BlockCreateView, "create", staticmethod(gate.wrap(fail_in_first))):
            first = self.job("first", path, body, self.member)
            self.assertTrue(gate.reached.wait(JOIN_TIMEOUT), "первый запрос не дошёл до действия")
            second = self.job("second", path, body, self.member)
            second.done.wait(BLOCKED_WINDOW)
            gate.open()
            first_response, second_response = first.wait(), second.wait()

        self.assertEqual(first_response.status_code, 500)
        self.assertEqual(second_response.status_code, 201, second_response.data)
        self.assertNotIn(REPLAYED, second_response)
        self.assertEqual(BacklogTask.objects.filter(title="Блок 2").count(), 1)
