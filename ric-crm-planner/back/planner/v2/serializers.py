"""Представление сущностей v2 словарями (контракт, раздел 4). Только чтение."""

from planner.backlog.serializers import user_ref

from .access import V2Access
from .selectors import BlockNode, StageNode, TaskNode
from .statuses import COMPLETED


def _date(value):
    return value.isoformat() if value else None


def stage_payload(node: StageNode, access: V2Access, user, with_blocks: bool = True) -> dict:
    stage = node.obj
    payload = {
        "id": stage.id,
        "team_id": stage.team_id,
        "version": stage.version,
        "position": stage.position,
        "title": stage.title,
        "description": stage.description,
        "start_date": _date(node.start_date),
        "end_date": _date(node.end_date),
        "status": node.status,
        "status_title": node.status_title,
        "permissions": {"can_edit": access.can_edit, "can_delete": access.can_delete(user, stage)},
    }
    if with_blocks:
        payload["blocks"] = [block_payload(block, access, user) for block in node.blocks]
    return payload


def block_payload(node: BlockNode, access: V2Access, user) -> dict:
    block = node.obj
    return {
        "id": block.id,
        "team_id": block.team_id,
        "stage_id": block.stage_id,
        "version": block.version,
        "position": block.position,
        "title": block.title,
        "description": block.description,
        "responsible": user_ref(block.responsible),
        "start_date": _date(node.start_date),
        "end_date": _date(node.end_date),
        "status": node.status,
        "status_title": node.status_title,
        "permissions": {"can_edit": access.can_edit, "can_delete": access.can_delete(user, block)},
        "tasks": [task_payload(task, access, user) for task in node.tasks],
    }


def task_payload(node: TaskNode, access: V2Access, user) -> dict:
    task = node.obj
    return {
        "id": task.id,
        "team_id": task.team_id,
        "block_id": task.task_id,
        "version": task.version,
        "position": task.position,
        "title": task.title,
        "description": task.description,
        "executor": user_ref(task.executor),
        "start_date": _date(task.start_date),
        "end_date": _date(task.end_date),
        "on_kanban": task.on_kanban,
        "status": node.status,
        "work_items_done": node.work_items_done,
        "work_items_total": node.work_items_total,
        "permissions": {
            "can_edit": access.can_edit,
            "can_delete": access.can_delete(user, task),
            "can_complete": node.status["type"] != COMPLETED and access.can_complete_task(user, task),
        },
    }


def work_item_payload(work) -> dict:
    return {
        "id": work.id,
        "task_id": work.subtask_id,
        "version": work.version,
        "title": work.title,
        "is_done": work.is_done,
        "position": work.position,
    }


def tree_payload(stages: list[StageNode], access: V2Access, user) -> dict:
    return {
        "role": access.role.value,
        "permissions": {"can_create_stage": access.can_create},
        "stages": [stage_payload(stage, access, user) for stage in stages],
    }


def task_detail_payload(node: TaskNode, work_items: list, access: V2Access, user) -> dict:
    return {**task_payload(node, access, user), "work_items": [work_item_payload(work) for work in work_items]}
