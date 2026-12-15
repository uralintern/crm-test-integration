"""Представления v2 (контракт, раздел 5). Бизнес-логика — в selectors (чтение) и services (запись)."""

from django.db import transaction
from django.http import Http404
from rest_framework import status
from rest_framework.response import Response

from planner.models import BacklogStage, BacklogSubtask, BacklogTask, BacklogWorkItem

from . import selectors, services
from .access import V2Access, get_v2_access
from .base import V2APIView
from .filters import parse_tree_filters
from .idempotency import run_idempotent
from .inputs import (
    BlockInput,
    MoveInput,
    StageInput,
    TaskInput,
    TaskUpdateInput,
    VersionInput,
    WorkItemInput,
    WorkItemUpdateInput,
    parse_input,
    parse_version,
    require_object,
)
from .schema import TREE_FILTERS, VERSION, document
from .serializers import (
    block_payload,
    stage_payload,
    task_detail_payload,
    task_payload,
    tree_payload,
    work_item_payload,
)


def require_access(user, team_id) -> V2Access:
    """Права в команде; чужая или несуществующая команда — 404 (НФТ-09)."""
    access = get_v2_access(user, team_id)
    if access is None or not access.can_view:
        raise Http404
    return access


def find(model, pk, *, related=()):
    obj = model.objects.select_related(*related).filter(pk=pk).first()
    if obj is None:
        raise Http404
    return obj


# Актуальное состояние сущности после записи и в теле `version_conflict`: (pk, access, user) -> dict.


def represent_stage(pk, access, user):
    return stage_payload(selectors.load_stage(pk), access, user)


def represent_block(pk, access, user):
    return block_payload(selectors.load_block(pk), access, user)


def represent_task(pk, access, user):
    return task_payload(selectors.load_task(pk)[0], access, user)


def represent_work_item(pk, access, user):
    return work_item_payload(BacklogWorkItem.objects.get(pk=pk))


class ConflictAwareView(V2APIView):
    """Находит сущность, проверяет доступ к её команде и добавляет к `version_conflict` поле `current`."""

    access = None
    represent = None

    def handle_exception(self, exc):
        if isinstance(exc, services.VersionConflict) and self.access is not None:
            exc.extra = {"current": self.represent(exc.obj.pk, self.access, self.request.user)}
        return super().handle_exception(exc)

    def resolve(self, pk, model, *, related=(), team=lambda obj: obj.team_id):
        obj = find(model, pk, related=related)
        self.access = require_access(self.request.user, team(obj))
        return obj


# --- чтение дерева ---------------------------------------------------------------


@document("get", summary="Дерево команды: этапы → блоки → задачи", params=TREE_FILTERS)
class TeamTreeView(V2APIView):
    def get(self, request, team_id):
        access = require_access(request.user, team_id)
        filters = parse_tree_filters(request.query_params)
        stages = selectors.apply_filters(selectors.load_team_tree(team_id), filters)
        return Response(tree_payload(stages, access, request.user))


# --- создание --------------------------------------------------------------------


@document("post", summary="Создать этап (последним в команде)", ok=201, body=StageInput, idempotent=True)
class StageCreateView(V2APIView):
    def post(self, request, team_id):
        access = require_access(request.user, team_id)

        def create():
            data = parse_input(StageInput, request.data)
            pk = services.create_stage(access, request.user, data)
            return Response(represent_stage(pk, access, request.user), status=status.HTTP_201_CREATED)

        return run_idempotent(request, create)


class ChildCreateView(V2APIView):
    """Создаёт одну сущность последней в родителе; права — по команде родителя."""

    parent_model = None
    input_class = None
    create = None
    represent = None

    def post(self, request, parent_id):
        parent = find(self.parent_model, parent_id)
        access = require_access(request.user, parent.team_id)

        def create():
            data = parse_input(self.input_class, request.data)
            pk = self.create(access, request.user, parent_id, data)
            return Response(self.represent(pk, access, request.user), status=status.HTTP_201_CREATED)

        return run_idempotent(request, create)


@document("post", summary="Создать блок (последним в этапе)", ok=201, body=BlockInput, idempotent=True)
class BlockCreateView(ChildCreateView):
    parent_model, input_class = BacklogStage, BlockInput
    create, represent = staticmethod(services.create_block), staticmethod(represent_block)


@document("post", summary="Создать задачу (последней в блоке)", ok=201, body=TaskInput, idempotent=True)
class TaskCreateView(ChildCreateView):
    parent_model, input_class = BacklogTask, TaskInput
    create, represent = staticmethod(services.create_task), staticmethod(represent_task)


@document("post", summary="Создать работу (последней в задаче)", ok=201, body=WorkItemInput, idempotent=True)
class WorkItemCreateView(ChildCreateView):
    parent_model, input_class = BacklogSubtask, WorkItemInput
    create, represent = staticmethod(services.create_work_item), staticmethod(represent_work_item)


# --- чтение, изменение и удаление одной сущности ---------------------------------


@document("patch", summary="Изменить этап", body=StageInput)
@document("delete", summary="Удалить этап (только пустой)", ok=204, params=[VERSION])
class StageView(ConflictAwareView):
    represent = staticmethod(represent_stage)

    def patch(self, request, pk):
        self.resolve(pk, BacklogStage)
        data = parse_input(StageInput, request.data, update=True)
        pk = services.update_stage(self.access, pk, data)
        return Response(represent_stage(pk, self.access, request.user))

    def delete(self, request, pk):
        self.resolve(pk, BacklogStage)
        services.delete_stage(self.access, request.user, pk, parse_version(request.query_params, query=True))
        return Response(status=status.HTTP_204_NO_CONTENT)


@document("get", summary="Блок с задачами")
@document("patch", summary="Изменить блок", body=BlockInput)
@document("delete", summary="Удалить блок (только пустой)", ok=204, params=[VERSION])
class BlockView(ConflictAwareView):
    represent = staticmethod(represent_block)

    def get(self, request, pk):
        self.resolve(pk, BacklogTask)
        return Response(represent_block(pk, self.access, request.user))

    def patch(self, request, pk):
        self.resolve(pk, BacklogTask)
        data = parse_input(BlockInput, request.data, update=True)
        pk = services.update_block(self.access, pk, data)
        return Response(represent_block(pk, self.access, request.user))

    def delete(self, request, pk):
        self.resolve(pk, BacklogTask)
        services.delete_block(self.access, request.user, pk, parse_version(request.query_params, query=True))
        return Response(status=status.HTTP_204_NO_CONTENT)


@document("get", summary="Задача с работами")
@document("patch", summary="Изменить задачу (статус не меняется)", body=TaskUpdateInput)
@document("delete", summary="Удалить задачу вместе с работами", ok=204, params=[VERSION])
class TaskView(ConflictAwareView):
    represent = staticmethod(represent_task)

    def get(self, request, pk):
        self.resolve(pk, BacklogSubtask)
        node, work_items = selectors.load_task(pk)
        return Response(task_detail_payload(node, work_items, self.access, request.user))

    def patch(self, request, pk):
        self.resolve(pk, BacklogSubtask)
        data = parse_input(TaskUpdateInput, request.data, update=True)
        pk = services.update_task(self.access, pk, data)
        return Response(represent_task(pk, self.access, request.user))

    def delete(self, request, pk):
        self.resolve(pk, BacklogSubtask)
        services.delete_task(self.access, request.user, pk, parse_version(request.query_params, query=True))
        return Response(status=status.HTTP_204_NO_CONTENT)


@document("post", summary="Завершить задачу", body=VersionInput, idempotent=True)
class TaskCompleteView(ConflictAwareView):
    represent = staticmethod(represent_task)

    def post(self, request, pk):
        self.resolve(pk, BacklogSubtask)

        def complete():
            version = parse_input(VersionInput, request.data)["version"]
            services.complete_task(self.access, request.user, pk, version)
            return Response(represent_task(pk, self.access, request.user))

        return run_idempotent(request, complete)


class MoveView(ConflictAwareView):
    """Перенос: `item` читается в той же транзакции, что и перенос, пока блокировки ещё удерживаются.

    Иначе между коммитом и чтением другой запрос успеет переставить ту же сущность, и `item` разойдётся
    с `siblings`. Вложенный `atomic` сервиса становится savepoint, блокировки снимаются при выходе отсюда.
    """

    model = None
    move = None

    def post(self, request, pk):
        self.resolve(pk, self.model)
        data = parse_input(MoveInput, request.data)
        with transaction.atomic():
            siblings = self.move(self.access, pk, data)
            item = self.represent(pk, self.access, request.user)
        return Response({"item": item, "siblings": siblings})


@document("post", summary="Перенести или переставить задачу", body=MoveInput)
class TaskMoveView(MoveView):
    """Перенос задачи между блоками команды; siblings — итоговый порядок нового блока."""

    model = BacklogSubtask
    move = staticmethod(services.move_task)
    represent = staticmethod(represent_task)


@document("post", summary="Переставить блок внутри этапа", body=MoveInput)
class BlockMoveView(MoveView):
    """Перестановка блока внутри своего этапа; siblings — итоговый порядок этапа."""

    model = BacklogTask
    move = staticmethod(services.move_block)
    represent = staticmethod(represent_block)


@document("patch", summary="Изменить работу (version не нужен, если меняется только is_done)", body=WorkItemUpdateInput)
@document("delete", summary="Удалить работу", ok=204)
class WorkItemView(ConflictAwareView):
    represent = staticmethod(represent_work_item)

    def resolve_work(self, pk):
        return self.resolve(pk, BacklogWorkItem, related=("subtask",), team=lambda work: work.subtask.team_id)

    def patch(self, request, pk):
        self.resolve_work(pk)
        require_object(request.data)  # до `in`: у числа или true нет полей
        # Версия обязательна, кроме запроса, где меняется только is_done (контракт, раздел 5).
        data = parse_input(WorkItemUpdateInput, request.data, update=True, version="title" in request.data)
        pk = services.update_work_item(self.access, pk, data)
        return Response(represent_work_item(pk, self.access, request.user))

    def delete(self, request, pk):
        self.resolve_work(pk)
        services.delete_work_item(self.access, request.user, pk)
        return Response(status=status.HTTP_204_NO_CONTENT)
