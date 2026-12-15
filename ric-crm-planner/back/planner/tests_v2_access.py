"""Планировщик v2: права «роль × действие» (ФТ-07…ФТ-10, ФТ-78.1, НФТ-08, НФТ-09)."""

from django.contrib.auth.models import AnonymousUser

from planner.backlog_test_utils import OTHER_TEAM_ID, TEAM_ID, BacklogTestBase
from planner.v2.access import V2Role, get_v2_access


class V2RoleResolutionTests(BacklogTestBase):
    def role(self, user, team_id=TEAM_ID):
        access = get_v2_access(user, team_id)
        return access.role if access else None

    def test_member_and_curator_roles(self):
        self.assertEqual(self.role(self.member), V2Role.MEMBER)
        self.assertEqual(self.role(self.curator), V2Role.CURATOR)

    def test_admin_sees_every_team(self):
        crm_admin = self.make_admin()
        staff = self.make_user("staff", is_staff=True)
        superuser = self.make_user("super", is_superuser=True)

        for user in (crm_admin, staff, superuser):
            for team_id in (TEAM_ID, OTHER_TEAM_ID):
                with self.subTest(user=user.email, team_id=team_id):
                    self.assertEqual(self.role(user, team_id), V2Role.ADMIN)

    def test_event_leader_and_organizer_are_admins_of_their_event_team(self):
        organizer = self.make_user("organizer")
        self.event.organizers.add(organizer)

        for user in (self.leader, organizer):
            with self.subTest(user=user.email):
                self.assertEqual(self.role(user), V2Role.ADMIN)
                self.assertIsNone(self.role(user, OTHER_TEAM_ID))

    def test_admin_who_is_also_team_curator_stays_admin(self):
        self.give_crm_role(self.curator, "admin")

        self.assertEqual(self.role(self.curator), V2Role.ADMIN)

    def test_no_access_for_outsider_foreign_member_and_anonymous(self):
        for user in (self.outsider, self.other_member, AnonymousUser()):
            with self.subTest(user=str(user)):
                self.assertIsNone(self.role(user))

    def test_curator_has_no_access_to_foreign_team(self):
        self.assertIsNone(self.role(self.curator, OTHER_TEAM_ID))

    def test_global_crm_curator_does_not_open_foreign_team(self):
        self.assertIsNone(self.role(self.make_global_curator()))

    def test_unknown_team_gives_no_access_object(self):
        self.assertIsNone(get_v2_access(self.make_admin(), 999999))


class V2PermissionMatrixTests(BacklogTestBase):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()
        self.stage_by_member = self.make_stage(created_by=self.member)
        self.stage_by_curator = self.make_stage(title="Этап куратора", created_by=self.curator)
        self.block_by_member = self.make_task(self.stage_by_member, created_by=self.member)
        self.block_by_curator = self.make_task(self.stage_by_member, created_by=self.curator)
        self.task_by_member = self.make_subtask(self.block_by_member, executor=self.member2, created_by=self.member)
        self.task_by_curator = self.make_subtask(self.block_by_member, executor=self.member, created_by=self.curator)
        self.work = self.make_work(self.task_by_member, created_by=self.curator)

    def access(self, user):
        return get_v2_access(user, TEAM_ID)

    def test_everyone_with_access_views_creates_and_edits(self):
        for user in (self.member, self.curator, self.admin):
            access = self.access(user)
            with self.subTest(role=access.role):
                self.assertTrue(access.can_view)
                self.assertTrue(access.can_create)
                self.assertTrue(access.can_edit)

    def test_no_access_means_no_actions(self):
        access = get_v2_access(self.outsider, TEAM_ID)

        self.assertFalse(access.can_view)
        self.assertFalse(access.can_create)
        self.assertFalse(access.can_edit)
        for obj in (self.stage_by_member, self.block_by_member, self.task_by_member, self.work):
            self.assertFalse(access.can_delete(self.outsider, obj))
        self.assertFalse(access.can_complete_task(self.outsider, self.task_by_member))

    def test_curator_never_deletes_stages_blocks_and_tasks(self):
        # ФТ-09: куратор не удаляет, даже созданное им самим.
        access = self.access(self.curator)

        for obj in (
            self.stage_by_member,
            self.stage_by_curator,
            self.block_by_member,
            self.block_by_curator,
            self.task_by_member,
            self.task_by_curator,
        ):
            with self.subTest(obj=str(obj)):
                self.assertFalse(access.can_delete(self.curator, obj))

    def test_admin_deletes_everything(self):
        access = self.access(self.admin)

        for obj in (
            self.stage_by_member,
            self.stage_by_curator,
            self.block_by_curator,
            self.task_by_curator,
            self.work,
            self.make_stage(title="Без автора"),
        ):
            with self.subTest(obj=str(obj)):
                self.assertTrue(access.can_delete(self.admin, obj))

    def test_member_deletes_only_what_they_created(self):
        # [врем.] ТЗ не определяет права участника на удаление (раздел 8 ТЗ, вопрос 5);
        # пока действует правило старого бэклога.
        access = self.access(self.member)

        for obj in (self.stage_by_member, self.block_by_member, self.task_by_member):
            with self.subTest(own=str(obj)):
                self.assertTrue(access.can_delete(self.member, obj))
        for obj in (self.stage_by_curator, self.block_by_curator, self.task_by_curator):
            with self.subTest(foreign=str(obj)):
                self.assertFalse(access.can_delete(self.member, obj))

    def test_object_without_author_is_not_deletable_by_member(self):
        stage = self.make_stage(title="Без автора")

        self.assertFalse(self.access(self.member).can_delete(self.member, stage))

    def test_work_item_follows_the_same_delete_rule(self):
        # [врем.] ТЗ не выделяет работы в отдельное право удаления; правило общее.
        # self.work создал куратор.
        self.assertTrue(self.access(self.admin).can_delete(self.admin, self.work))
        self.assertFalse(self.access(self.curator).can_delete(self.curator, self.work))
        self.assertFalse(self.access(self.member).can_delete(self.member, self.work))
        own = self.make_work(self.task_by_member, title="Своя работа", created_by=self.member)
        self.assertTrue(self.access(self.member).can_delete(self.member, own))

    def test_task_is_completed_by_executor_curator_and_admin(self):
        # task_by_member: исполнитель member2.
        self.assertTrue(self.access(self.member2).can_complete_task(self.member2, self.task_by_member))
        self.assertTrue(self.access(self.curator).can_complete_task(self.curator, self.task_by_member))
        self.assertTrue(self.access(self.admin).can_complete_task(self.admin, self.task_by_member))

    def test_member_who_is_not_executor_cannot_complete_task(self):
        self.assertFalse(self.access(self.member).can_complete_task(self.member, self.task_by_member))

    def test_task_without_executor_is_completed_only_by_managers(self):
        task = self.make_subtask(self.block_by_member, title="Без исполнителя")
        task.executor = None
        task.save()

        self.assertFalse(self.access(self.member).can_complete_task(self.member, task))
        self.assertTrue(self.access(self.curator).can_complete_task(self.curator, task))
