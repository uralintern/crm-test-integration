"""Операции записи v2 (контракт, разделы 5–8). Каждая выполняется в транзакции под блокировкой объекта.

Порядок проверок: права → версия → правила данных. Функции возвращают id изменённой сущности;
представление само загружает актуальное состояние.
"""

from django.db import connection, transaction
from django.db.models import F
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from planner.backlog.services import _apply_simple_fields, _check_date_order, _locked, _next_position, _team_member
from planner.models import BacklogStage, BacklogSubtask, BacklogTask, BacklogWorkItem

from . import selectors
from .access import V2Access
from .errors import V2Error
from .statuses import COMPLETED

DONE = "done"  # BacklogStatus.DONE в БД; v2 отдаёт его как completed


class VersionConflict(V2Error):
    """409 `version_conflict`; актуальную сущность (`current`) добавляет представление."""

    def __init__(self, obj):
        super().__init__("version_conflict", "Объект уже изменён другим пользователем")
        self.obj = obj


# --- общие проверки --------------------------------------------------------------


def _lock(model, pk):
    return _locked(model.objects.select_for_update(), pk)


def _need(allowed: bool):
    if not allowed:
        raise PermissionDenied()


def _check_version(obj, version):
    if version != obj.version:
        raise VersionConflict(obj)


def _bump(obj):
    obj.version += 1
    obj.save()
    return obj.pk


def _member_or_none(access: V2Access, user_id, field):
    return None if user_id is None else _team_member(access, user_id, field)


def _require_open(status: str, message: str):
    if status == COMPLETED:
        raise V2Error("parent_completed", message)


# --- создание --------------------------------------------------------------------


STAGE_LOCK_NAMESPACE = 0x76320001  # первый ключ advisory-блокировки: «создание этапов v2»
INT4_MASK = 0x7FFFFFFF  # второй ключ — int4; редкое совпадение team_id лишь заставит две команды подождать друг друга


def _lock_team_stages(team_id: int):
    """Сериализует создание этапов одной команды: блокировка живёт до конца транзакции.

    Без неё два запроса читают одинаковый MAX(position) и получают одну позицию. На SQLite запись
    и так последовательна, поэтому SQL, специфичный для PostgreSQL, там не выполняется.
    """
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [STAGE_LOCK_NAMESPACE, team_id & INT4_MASK])


@transaction.atomic
def create_stage(access: V2Access, user, data) -> int:
    _need(access.can_create)
    _lock_team_stages(access.team_id)  # позицию считаем только после получения блокировки
    stage = BacklogStage.objects.create(
        team_id=access.team_id,
        title=data["title"],
        description=data.get("description", ""),
        position=_next_position(BacklogStage.objects.filter(team_id=access.team_id)),
        created_by=user,
    )
    return stage.pk


@transaction.atomic
def create_block(access: V2Access, user, stage_id: int, data) -> int:
    _need(access.can_create)
    stage = _lock(BacklogStage, stage_id)
    _require_open(selectors.load_stage(stage.pk).status, "Этап завершён: добавить блок нельзя")
    block = BacklogTask.objects.create(
        stage=stage,
        title=data["title"],
        description=data.get("description", ""),
        responsible=_member_or_none(access, data.get("responsible_id"), "responsible_id"),
        position=_next_position(BacklogTask.objects.filter(stage=stage)),
        created_by=user,
    )
    return block.pk


@transaction.atomic
def create_task(access: V2Access, user, block_id: int, data) -> int:
    _need(access.can_create)
    block = _lock(BacklogTask, block_id)
    _require_open(selectors.load_block(block.pk).status, "Блок завершён: добавить задачу нельзя")
    _check_date_order(data.get("start_date"), data.get("end_date"))
    task = BacklogSubtask.objects.create(
        task=block,
        team_id=block.team_id,
        title=data["title"],
        description=data.get("description", ""),
        executor=_member_or_none(access, data.get("executor_id"), "executor_id"),
        start_date=data.get("start_date"),
        end_date=data.get("end_date"),
        position=_next_position(BacklogSubtask.objects.filter(task=block)),
        created_by=user,
    )
    return task.pk


@transaction.atomic
def create_work_item(access: V2Access, user, task_id: int, data) -> int:
    _need(access.can_create)
    task = _lock(BacklogSubtask, task_id)
    work = BacklogWorkItem.objects.create(
        subtask=task,
        title=data["title"],
        position=_next_position(BacklogWorkItem.objects.filter(subtask=task)),
        created_by=user,
    )
    return work.pk


# --- изменение -------------------------------------------------------------------


@transaction.atomic
def update_stage(access: V2Access, stage_id: int, data) -> int:
    _need(access.can_edit)
    stage = _lock(BacklogStage, stage_id)
    _check_version(stage, data["version"])
    _apply_simple_fields(stage, data, ("title", "description"))
    return _bump(stage)


@transaction.atomic
def update_block(access: V2Access, block_id: int, data) -> int:
    _need(access.can_edit)
    block = _lock(BacklogTask, block_id)
    _check_version(block, data["version"])
    _apply_simple_fields(block, data, ("title", "description"))
    if "responsible_id" in data:
        block.responsible = _member_or_none(access, data["responsible_id"], "responsible_id")
    return _bump(block)


@transaction.atomic
def update_task(access: V2Access, task_id: int, data) -> int:
    _need(access.can_edit)
    task = _lock(BacklogSubtask, task_id)
    _check_version(task, data["version"])
    _apply_simple_fields(task, data, ("title", "description", "start_date", "end_date", "on_kanban"))
    _check_date_order(task.start_date, task.end_date)
    if "executor_id" in data:
        task.executor = _member_or_none(access, data["executor_id"], "executor_id")
    return _bump(task)


@transaction.atomic
def update_work_item(access: V2Access, work_id: int, data) -> int:
    _need(access.can_edit)
    work = _lock(BacklogWorkItem, work_id)
    if "version" in data:
        _check_version(work, data["version"])
    _apply_simple_fields(work, data, ("title", "is_done"))
    return _bump(work)


@transaction.atomic
def complete_task(access: V2Access, user, task_id: int, version: int) -> int:
    task = _lock(BacklogSubtask, task_id)
    _need(access.can_complete_task(user, task))
    _check_version(task, version)
    if task.status == DONE:
        return task.pk  # повторное завершение ничего не меняет
    task.status = DONE
    return _bump(task)


# --- удаление --------------------------------------------------------------------


def _delete(access: V2Access, user, model, pk, version, *, children=None, not_empty=""):
    obj = _lock(model, pk)
    _need(access.can_delete(user, obj))
    if version is not None:
        _check_version(obj, version)
    if children is not None and children(obj).exists():
        raise V2Error("not_empty", not_empty)
    obj.delete()


@transaction.atomic
def delete_stage(access: V2Access, user, stage_id: int, version: int):
    _delete(
        access, user, BacklogStage, stage_id, version,
        children=lambda stage: BacklogTask.objects.filter(stage=stage),
        not_empty="Сначала удалите все блоки этапа",
    )


@transaction.atomic
def delete_block(access: V2Access, user, block_id: int, version: int):
    _delete(
        access, user, BacklogTask, block_id, version,
        children=lambda block: BacklogSubtask.objects.filter(task=block),
        not_empty="Сначала удалите все задачи блока",
    )


@transaction.atomic
def delete_task(access: V2Access, user, task_id: int, version: int):
    _delete(access, user, BacklogSubtask, task_id, version)


@transaction.atomic
def delete_work_item(access: V2Access, user, work_id: int):
    _delete(access, user, BacklogWorkItem, work_id, None)


# --- перенос --------------------------------------------------------------------


def _ordered(model, **filters):
    return list(model.objects.select_for_update().filter(**filters).order_by("position", "id"))


def _store_position(model, item, position):
    """Сдвиг позиции — это изменение сущности: версия растёт, как при PATCH."""
    item.position = position
    item.version += 1
    model.objects.filter(pk=item.pk).update(position=position, version=F("version") + 1, updated_at=timezone.now())


def _compact(model, **filters):
    """Убирает дыры в позициях после ухода элемента; версия растёт только у сдвинутых."""
    for index, item in enumerate(_ordered(model, **filters)):
        if item.position != index:
            _store_position(model, item, index)


def _reorder(model, moving_pk, position, **filters) -> list[dict]:
    """Ставит элемент на `position` среди соседей (слишком большое значение — в конец) и перенумерует всех.

    Версия переносимого растёт всегда, соседей — только при смене позиции.
    Возвращает `[{id, position, version}]` в итоговом порядке.
    """
    items = _ordered(model, **filters)
    mover = next(item for item in items if item.pk == moving_pk)
    peers = [item for item in items if item.pk != moving_pk]
    peers.insert(min(position, len(peers)), mover)
    for index, item in enumerate(peers):
        if item is mover or item.position != index:
            _store_position(model, item, index)
    return [{"id": item.pk, "position": item.position, "version": item.version} for item in peers]


def _lock_blocks(block_ids) -> dict[int, BacklogTask]:
    """Блокирует блоки и возвращает те, что реально получены: удалённые к этому моменту в результат не попадают.

    Порядок — по возрастанию id: встречные переносы A→B и B→A не ждут друг друга.
    """
    blocks = BacklogTask.objects.select_for_update().filter(pk__in=block_ids).order_by("pk")
    return {block.pk: block for block in blocks}


@transaction.atomic
def move_task(access: V2Access, task_id: int, data) -> list[dict]:
    _need(access.can_edit)
    current = BacklogSubtask.objects.filter(pk=task_id).first()
    target = BacklogTask.objects.filter(pk=data["parent_id"], team_id=access.team_id).first()
    if current is None or target is None:
        raise Http404  # чужой блок не отличаем от несуществующего (НФТ-09)
    target = _lock_blocks({current.task_id, target.pk}).get(target.pk)
    if target is None:
        raise Http404  # блок-цель удалили между чтением и блокировкой
    task = _lock(BacklogSubtask, task_id)
    _check_version(task, data["version"])
    if task.task_id != current.task_id:
        raise VersionConflict(task)  # задачу успели перенести между чтением и блокировкой
    _require_open(selectors.load_block(target.pk).status, "Блок завершён: перенести задачу нельзя")

    if task.task_id != target.pk:
        BacklogSubtask.objects.filter(pk=task_id).update(task_id=target.pk)
        _compact(BacklogSubtask, task_id=current.task_id)
    return _reorder(BacklogSubtask, task_id, data["position"], task_id=target.pk)


@transaction.atomic
def move_block(access: V2Access, block_id: int, data) -> list[dict]:
    _need(access.can_edit)
    current = BacklogTask.objects.filter(pk=block_id).first()
    if current is None:
        raise Http404
    if data["parent_id"] != current.stage_id:
        raise ValidationError({"parent_id": ["Блок можно переставить только внутри своего этапа"]})
    stage = _lock(BacklogStage, current.stage_id)  # общая точка сериализации для блоков этапа
    block = _lock(BacklogTask, block_id)
    _check_version(block, data["version"])
    _require_open(selectors.load_stage(stage.pk).status, "Этап завершён: переставить блок нельзя")
    return _reorder(BacklogTask, block_id, data["position"], stage_id=stage.pk)
