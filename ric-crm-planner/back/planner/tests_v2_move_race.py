"""Гонки при переносе v2: конкурентные POST `tasks/{id}/move/` и `blocks/{id}/move/` (контракт, раздел 5).

Только PostgreSQL: нужны независимые соединения и реальные блокировки строк. Транзакции и блокировки настоящие;
подменяется лишь функция-«ворота» (`Gate`, `rendezvous`), чтобы остановить запрос в нужной точке и не полагаться
на случайные задержки. Ожидание везде ограничено `JOIN_TIMEOUT`, потоки демонизированы и закрывают соединения.

Окно `BLOCKED_WINDOW` — единственная пауза: сколько ждём, прежде чем признать, что второй запрос стоит на
блокировке первого. Оно только подтверждает удержание блокировки и не влияет на итоговые проверки.
"""

import threading
from unittest import skipIf
from unittest.mock import patch

from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from planner.backlog_test_utils import BacklogTestBase
from planner.models import BacklogSubtask, BacklogTask
from planner.v2 import selectors, services

BASE = "/api/planner/v2"
JOIN_TIMEOUT = 20  # секунд: зависший тест не должен вешать прогон
BLOCKED_WINDOW = 1.0  # секунд: столько ждём завершения запроса, который обязан стоять на блокировке


class Job:
    """Запрос в отдельном потоке со своим соединением с БД; результат или исключение доступны через `wait()`."""

    def __init__(self, call, name):
        self.name = name
        self.result = None
        self.done = threading.Event()
        self._call = call
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def _run(self):
        try:
            self.result = self._call()
        except BaseException as error:  # noqa: BLE001 — ошибку потока отдаём тесту
            self.result = error
        finally:
            connections.close_all()
            self.done.set()

    def start(self):
        self._thread.start()
        return self

    def wait(self):
        if not self.done.wait(JOIN_TIMEOUT):
            raise AssertionError(f"запрос {self.name} завис")
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class Gate:
    """Останавливает первый вызов обёрнутой функции в потоке `name` до `open()`; выход из `with` открывает всегда."""

    def __init__(self, name):
        self.name = name
        self.reached = threading.Event()
        self._open = threading.Event()

    def wrap(self, real):
        def gated(*args, **kwargs):
            if threading.current_thread().name == self.name and not self.reached.is_set():
                self.reached.set()
                if not self._open.wait(JOIN_TIMEOUT):
                    raise AssertionError("ворота так и не открыли")
            return real(*args, **kwargs)

        return gated

    def open(self):
        self._open.set()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.open()


def rendezvous(parties, real):
    """Все `parties` потоков доходят до вызова и только потом вместе входят в него."""
    barrier = threading.Barrier(parties)

    def met(*args, **kwargs):
        barrier.wait(JOIN_TIMEOUT)
        return real(*args, **kwargs)

    return met


class MoveRaceBase(TransactionTestCase):
    # serialized_rollback — по той же причине, что в tests_v2_race: иначе ломается django_content_type.
    serialized_rollback = True

    make_user = BacklogTestBase.make_user
    make_event = BacklogTestBase.make_event
    make_stage = BacklogTestBase.make_stage
    make_task = BacklogTestBase.make_task
    make_subtask = BacklogTestBase.make_subtask

    def setUp(self):
        BacklogTestBase.setUp(self)
        self.stage = self.make_stage(title="Этап 1", position=0)
        self.block_a = self.make_task(self.stage, title="Блок A", position=0)
        self.block_b = self.make_task(self.stage, title="Блок B", position=1)
        self.block_c = self.make_task(self.stage, title="Блок C", position=2)

    # --- запросы ---------------------------------------------------------------

    def call(self, user, method, path, body=None):
        client = APIClient()  # свой клиент на каждый запрос: общий клиент не потокобезопасен
        client.force_authenticate(user)
        return getattr(client, method)(f"{BASE}{path}", body, format="json")

    def move(self, kind, obj, parent, position, version, user=None):
        body = {"parent_id": parent.id, "position": position, "version": version}
        return self.call(user or self.member, "post", f"/{kind}/{obj.id}/move/", body)

    def job(self, name, *args, **kwargs):
        return Job(lambda: self.move(*args, **kwargs), name).start()

    # --- проверки --------------------------------------------------------------

    def assertError(self, response, status, code):
        self.assertEqual(response.status_code, status, response.data)
        self.assertEqual(response.data["code"], code)

    def assertConsistent(self, response):
        """Перенесённая сущность есть среди `siblings`, и её позиция и версия там те же, что в `item`."""
        self.assertEqual(response.status_code, 200, response.data)
        item, siblings = response.data["item"], response.data["siblings"]
        mine = [sibling for sibling in siblings if sibling["id"] == item["id"]]
        self.assertEqual(len(mine), 1, response.data)
        self.assertEqual(
            (mine[0]["position"], mine[0]["version"]), (item["position"], item["version"]), response.data
        )

    def rows(self, model, **filters):
        """[(id, position, version)] по порядку позиций: сравниваем состояние БД до и после."""
        queryset = model.objects.filter(**filters).order_by("position", "id")
        return list(queryset.values_list("id", "position", "version"))


@skipIf(connection.vendor != "postgresql", "нужны блокировки PostgreSQL")
class ItemMatchesSiblingsTests(MoveRaceBase):
    """Запрос читает `item` для ответа в той же транзакции, что и `siblings`, пока держит блокировки.

    Первый запрос останавливается на чтении `item`. Если к этому моменту блокировки уже отпущены, второй запрос
    успевает переставить ту же сущность, и `item` расходится с `siblings`.
    """

    def check(self, kind, items, parent, selector):
        gate = Gate("first")
        with gate, patch.object(selectors, selector, gate.wrap(getattr(selectors, selector))):
            first = self.job("first", kind, items[0], parent, 2, 1)
            self.assertTrue(gate.reached.wait(JOIN_TIMEOUT), "первый запрос не дошёл до чтения item")
            # Версия 2 — та, что первый запрос выдаст сущности; второй запрос обязан увидеть её после первого.
            second = self.job("second", kind, items[0], parent, 0, 2, user=self.member2)
            second_finished_early = second.done.wait(BLOCKED_WINDOW)
            gate.open()
            first_response, second_response = first.wait(), second.wait()

        self.assertConsistent(first_response)
        self.assertEqual(first_response.data["item"]["position"], 2, first_response.data)
        self.assertConsistent(second_response)
        self.assertFalse(second_finished_early, "второй запрос не должен обгонять первый, пока тот держит блокировки")
        # Допустимый последовательный порядок: сначала первый запрос, потом второй.
        model = type(items[0])
        self.assertEqual(
            self.rows(model, **{"task" if kind == "tasks" else "stage": parent}),
            [(items[0].id, 0, 3), (items[1].id, 1, 3), (items[2].id, 2, 3)],
        )

    def test_tasks_in_one_block(self):
        items = [self.make_subtask(self.block_a, title=f"З{i}", position=i) for i in range(3)]

        self.check("tasks", items, self.block_a, "load_task")

    def test_blocks_in_one_stage(self):
        self.check("blocks", [self.block_a, self.block_b, self.block_c], self.stage, "load_block")


@skipIf(connection.vendor != "postgresql", "нужны блокировки PostgreSQL")
class MoveTaskRaceTests(MoveRaceBase):
    def setUp(self):
        super().setUp()
        self.task = self.make_subtask(self.block_a, title="Задача", position=0)
        self.neighbor = self.make_subtask(self.block_a, title="Соседка", position=1)

    def test_target_block_deleted_before_lock_gives_404_and_changes_nothing(self):
        """Блок-цель удалён после первичного чтения, до блокировок: 404 not_found, а не 500."""
        before = self.rows(BacklogSubtask, task=self.block_a)
        gate = Gate("first")
        with gate, patch.object(services, "_lock_blocks", gate.wrap(services._lock_blocks)):
            first = self.job("first", "tasks", self.task, self.block_b, 0, 1)
            self.assertTrue(gate.reached.wait(JOIN_TIMEOUT), "первый запрос не дошёл до блокировки")
            deleted = self.call(self.leader, "delete", f"/blocks/{self.block_b.id}/?version=1")
            gate.open()
            response = first.wait()

        self.assertEqual(deleted.status_code, 204, getattr(deleted, "data", None))
        self.assertError(response, 404, "not_found")
        self.assertFalse(BacklogTask.objects.filter(pk=self.block_b.id).exists())
        self.assertEqual(self.rows(BacklogSubtask, task=self.block_a), before)
        self.assertEqual(BacklogSubtask.objects.get(pk=self.task.id).task_id, self.block_a.id)

    def test_move_first_then_delete_of_now_filled_block_gives_not_empty(self):
        """Перенос завершился первым: удаление блока, куда пришла задача, отклоняется обычным `not_empty`."""
        gate = Gate("first")
        with gate, patch.object(selectors, "load_task", gate.wrap(selectors.load_task)):
            first = self.job("first", "tasks", self.task, self.block_b, 0, 1)
            self.assertTrue(gate.reached.wait(JOIN_TIMEOUT), "первый запрос не дошёл до чтения item")
            deleter = Job(
                lambda: self.call(self.leader, "delete", f"/blocks/{self.block_b.id}/?version=1"), "deleter"
            ).start()
            deleter.done.wait(BLOCKED_WINDOW)
            gate.open()
            moved, deleted = first.wait(), deleter.wait()

        self.assertConsistent(moved)
        self.assertError(deleted, 409, "not_empty")
        self.assertEqual(BacklogSubtask.objects.get(pk=self.task.id).task_id, self.block_b.id)

    def test_opposite_moves_between_two_blocks_do_not_deadlock(self):
        """A→B и B→A одновременно: оба успешны, дедлока нет (иначе PostgreSQL оборвёт один запрос)."""
        in_b = self.make_subtask(self.block_b, title="В Б", position=0)
        self.neighbor.delete()
        gated = rendezvous(2, services._lock_blocks)
        with patch.object(services, "_lock_blocks", gated):
            # Позиция 99 — в конец: соседей никто не сдвигает, версии 1 у обоих остаются верными при любом порядке.
            first = self.job("first", "tasks", self.task, self.block_b, 99, 1)
            second = self.job("second", "tasks", in_b, self.block_a, 99, 1, user=self.member2)
            first_response, second_response = first.wait(), second.wait()

        self.assertConsistent(first_response)
        self.assertConsistent(second_response)
        self.assertEqual(BacklogSubtask.objects.get(pk=self.task.id).task_id, self.block_b.id)
        self.assertEqual(BacklogSubtask.objects.get(pk=in_b.id).task_id, self.block_a.id)
        for block in (self.block_a, self.block_b):
            self.assertEqual([row[1] for row in self.rows(BacklogSubtask, task=block)], [0])
        # Кто пришёл вторым, тот закрыл дыру у уходящего: версии (2, 3) в любом из двух порядков.
        versions = sorted(row[2] for row in self.rows(BacklogSubtask, task__in=[self.block_a, self.block_b]))
        self.assertEqual(versions, [2, 3])

    def test_same_task_moved_twice_with_same_version_conflicts_once(self):
        """Два пользователя переносят одну задачу с версии 1: один успех, второй — 409 `version_conflict`."""
        with patch.object(services, "_lock_blocks", rendezvous(2, services._lock_blocks)):
            first = self.job("first", "tasks", self.task, self.block_b, 0, 1)
            second = self.job("second", "tasks", self.task, self.block_c, 0, 1, user=self.member2)
            responses = [first.wait(), second.wait()]

        winners = [r for r in responses if r.status_code == 200]
        losers = [r for r in responses if r.status_code == 409]
        self.assertEqual((len(winners), len(losers)), (1, 1), [r.data for r in responses])
        self.assertConsistent(winners[0])
        self.assertEqual(losers[0].data["code"], "version_conflict")
        self.assertEqual((losers[0].data["current"]["id"], losers[0].data["current"]["version"]), (self.task.id, 2))
        task = BacklogSubtask.objects.get(pk=self.task.id)
        self.assertEqual((task.version, task.task_id), (2, winners[0].data["item"]["block_id"]))

    def test_different_tasks_into_one_block_get_a_serial_order(self):
        """Две задачи из разных блоков встают на позицию 0 целевого: итог равен одному из последовательных порядков."""
        existing = self.make_subtask(self.block_b, title="Была в Б", position=0)
        lone_a = BacklogSubtask.objects.get(pk=self.task.id)
        lone_c = self.make_subtask(self.block_c, title="Одна в C", position=0)
        self.neighbor.delete()

        with patch.object(services, "_lock_blocks", rendezvous(2, services._lock_blocks)):
            first = self.job("first", "tasks", lone_a, self.block_b, 0, 1)
            second = self.job("second", "tasks", lone_c, self.block_b, 0, 1, user=self.member2)
            first_response, second_response = first.wait(), second.wait()

        self.assertConsistent(first_response)
        self.assertConsistent(second_response)
        rows = self.rows(BacklogSubtask, task=self.block_b)
        self.assertEqual([row[1] for row in rows], [0, 1, 2])
        # Поздний перенос встал первым и версия у него 2; ранний сдвинут им и стал 3; прежняя задача сдвинута дважды.
        self.assertEqual([row[2] for row in rows], [2, 3, 3])
        self.assertEqual(rows[2][0], existing.id)
        self.assertEqual({rows[0][0], rows[1][0]}, {lone_a.id, lone_c.id})
        self.assertEqual(self.rows(BacklogSubtask, task__in=[self.block_a, self.block_c]), [])

