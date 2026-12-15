"""Чтение дерева v2: фиксированное число запросов, статусы и даты считаются в памяти."""

from collections import defaultdict
from dataclasses import dataclass, replace

from django.db.models import Count, Q

from planner.models import BacklogStage, BacklogSubtask, BacklogTask, BacklogWorkItem

from .filters import TreeFilters
from .statuses import Progress, block_status, combine_dates, stage_status, task_progress, task_status


@dataclass(frozen=True)
class TaskNode:
    obj: BacklogSubtask
    status: dict
    progress: Progress
    work_items_done: int
    work_items_total: int


@dataclass(frozen=True)
class BlockNode:
    obj: BacklogTask
    tasks: tuple[TaskNode, ...]
    status: str
    status_title: str
    start_date: object
    end_date: object


@dataclass(frozen=True)
class StageNode:
    obj: BacklogStage
    blocks: tuple[BlockNode, ...]
    status: str
    status_title: str
    start_date: object
    end_date: object


def task_queryset():
    # order_by явный: при агрегации (GROUP BY) Django не применяет Meta.ordering, и PostgreSQL вернёт любой порядок.
    return (
        BacklogSubtask.objects.select_related("executor__crm_profile")
        .annotate(
            work_items_total=Count("work_items"),
            work_items_done=Count("work_items", filter=Q(work_items__is_done=True)),
        )
        .order_by("position", "id")
    )


def build_task_node(task: BacklogSubtask) -> TaskNode:
    return TaskNode(
        obj=task,
        status=task_status(task.status),
        progress=task_progress(task.status),
        work_items_done=task.work_items_done,
        work_items_total=task.work_items_total,
    )


def build_block_node(block: BacklogTask, tasks: list[TaskNode]) -> BlockNode:
    status, title = block_status([task.progress for task in tasks])
    start, end = combine_dates((task.obj.start_date, task.obj.end_date) for task in tasks)
    return BlockNode(block, tuple(tasks), status, title, start, end)


def build_stage_node(stage: BacklogStage, blocks: list[BlockNode]) -> StageNode:
    status, title = stage_status([block.status for block in blocks])
    start, end = combine_dates((block.start_date, block.end_date) for block in blocks)
    return StageNode(stage, tuple(blocks), status, title, start, end)


def load_team_tree(team_id: int, stage_id: int | None = None) -> list[StageNode]:
    """Этапы команды (или один этап): 3 запроса (этапы, блоки, задачи со счётчиками работ)."""
    tasks = task_queryset().filter(team_id=team_id)
    blocks = BacklogTask.objects.filter(team_id=team_id).select_related("responsible__crm_profile")
    stages = BacklogStage.objects.filter(team_id=team_id)
    if stage_id is not None:
        tasks = tasks.filter(task__stage_id=stage_id)
        blocks = blocks.filter(stage_id=stage_id)
        stages = stages.filter(pk=stage_id)

    tasks_by_block = defaultdict(list)
    for task in tasks:
        tasks_by_block[task.task_id].append(build_task_node(task))

    blocks_by_stage = defaultdict(list)
    for block in blocks:
        blocks_by_stage[block.stage_id].append(build_block_node(block, tasks_by_block[block.pk]))

    return [build_stage_node(stage, blocks_by_stage[stage.pk]) for stage in stages]


def load_stage(stage_id: int) -> StageNode | None:
    stage = BacklogStage.objects.filter(pk=stage_id).first()
    if stage is None:
        return None
    nodes = load_team_tree(stage.team_id, stage_id)
    return nodes[0] if nodes else None


def apply_filters(stages: list[StageNode], filters: TreeFilters) -> list[StageNode]:
    """Оставляет задачи, подходящие под фильтры, и контейнеры, где такие задачи есть.
    Статус и даты блоков и этапов остаются посчитанными по всем задачам."""
    if filters.is_empty:
        return stages

    def keep(node: TaskNode) -> bool:
        task = node.obj
        return filters.matches(node.status["type"], task.executor_id, task.start_date, task.end_date, task.on_kanban)

    result = []
    for stage in stages:
        blocks = []
        for block in stage.blocks:
            tasks = tuple(node for node in block.tasks if keep(node))
            if tasks:
                blocks.append(replace(block, tasks=tasks))
        if blocks:
            result.append(replace(stage, blocks=tuple(blocks)))
    return result


def load_block(block_id: int) -> BlockNode | None:
    block = BacklogTask.objects.select_related("responsible__crm_profile").filter(pk=block_id).first()
    if block is None:
        return None
    tasks = [build_task_node(task) for task in task_queryset().filter(task_id=block.pk)]
    return build_block_node(block, tasks)


def load_task(task_id: int) -> tuple[TaskNode, list[BacklogWorkItem]] | None:
    task = task_queryset().filter(pk=task_id).first()
    if task is None:
        return None
    return build_task_node(task), list(BacklogWorkItem.objects.filter(subtask_id=task.pk))
