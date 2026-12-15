"""Статусы и даты v2 (контракт, раздел 3). Чистые функции без обращения к БД."""

from collections.abc import Iterable, Sequence
from datetime import date
from enum import Enum

from planner.backlog.statuses import BacklogStatus

NEW = "new"
IN_PROGRESS = "in_progress"
COMPLETED = "completed"

TASK_TITLES = {NEW: "Новая задача", COMPLETED: "Завершена"}
GROUP_TITLES = {NEW: "Новый", IN_PROGRESS: "В работе", COMPLETED: "Завершён"}


class Progress(Enum):
    NOT_STARTED = "not_started"
    STARTED = "started"  # в столбце Канбана, кроме «Новая задача» и «Запланировано» (этап Г)
    COMPLETED = "completed"


def task_progress(db_status: str) -> Progress:
    """Старые статусы: `done` → завершена, остальные → не начата (контракт: в БД до Канбана другого нет)."""
    return Progress.COMPLETED if db_status == BacklogStatus.DONE else Progress.NOT_STARTED


def task_status(db_status: str) -> dict:
    kind = COMPLETED if task_progress(db_status) is Progress.COMPLETED else NEW
    return {"type": kind, "column_id": None, "title": TASK_TITLES[kind]}


def _group(kind: str) -> tuple[str, str]:
    return kind, GROUP_TITLES[kind]


def block_status(progress: Sequence[Progress]) -> tuple[str, str]:
    """Пустой блок — `new`; завершён, только если задачи есть и все завершены."""
    if progress and all(item is Progress.COMPLETED for item in progress):
        return _group(COMPLETED)
    if any(item is not Progress.NOT_STARTED for item in progress):
        return _group(IN_PROGRESS)
    return _group(NEW)


def stage_status(block_statuses: Sequence[str]) -> tuple[str, str]:
    """По кодам статусов блоков; этап без блоков — `new`."""
    if block_statuses and all(item == COMPLETED for item in block_statuses):
        return _group(COMPLETED)
    if any(item in (IN_PROGRESS, COMPLETED) for item in block_statuses):
        return _group(IN_PROGRESS)
    return _group(NEW)


def combine_dates(pairs: Iterable[tuple[date | None, date | None]]) -> tuple[date | None, date | None]:
    """Наименьшая дата начала и наибольшая дата окончания среди вложенных задач (раздел 3.3)."""
    pairs = list(pairs)
    starts = [start for start, _ in pairs if start is not None]
    ends = [end for _, end in pairs if end is not None]
    return (min(starts) if starts else None, max(ends) if ends else None)
