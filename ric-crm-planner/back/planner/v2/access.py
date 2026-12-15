"""Права планировщика v2: роли admin / curator / member (ФТ-07…ФТ-10, НФТ-08, НФТ-09).

Поверх `planner.backlog.access`: роль «организатор» в v2 отдаётся как `admin`;
администратор, который одновременно куратор команды, остаётся `admin`.
"""

from dataclasses import dataclass
from enum import Enum

from planner.backlog.access import _is_admin, find_team, resolve_role, BacklogRole


class V2Role(str, Enum):
    ADMIN = "admin"
    CURATOR = "curator"
    MEMBER = "member"


@dataclass(frozen=True)
class V2Access:
    team_id: int
    team: dict
    role: V2Role | None

    @property
    def can_view(self) -> bool:
        return self.role is not None

    @property
    def can_create(self) -> bool:
        return self.role is not None

    @property
    def can_edit(self) -> bool:
        return self.role is not None

    def can_delete(self, user, obj) -> bool:
        """Админ удаляет всё; куратор не удаляет (ФТ-09);
        участник — только созданное им [врем.: ТЗ права участника на удаление не определяет]."""
        if self.role is V2Role.ADMIN:
            return True
        if self.role is V2Role.MEMBER:
            return obj.created_by_id is not None and obj.created_by_id == user.id
        return False

    def can_complete_task(self, user, task) -> bool:
        """Завершает исполнитель задачи, куратор или админ."""
        if self.role in (V2Role.ADMIN, V2Role.CURATOR):
            return True
        return self.role is V2Role.MEMBER and task.executor_id is not None and task.executor_id == user.id


def _v2_role(user, team: dict) -> V2Role | None:
    role = resolve_role(user, team)
    if role is None:
        return None
    if role is BacklogRole.MEMBER:
        return V2Role.MEMBER
    if role is BacklogRole.CURATOR and not _is_admin(user):
        return V2Role.CURATOR
    return V2Role.ADMIN


def get_v2_access(user, team_id) -> V2Access | None:
    """Права пользователя в команде; None, если такой команды нет."""
    team = find_team(team_id)
    if team is None:
        return None
    return V2Access(team_id=int(team_id), team=team, role=_v2_role(user, team))
