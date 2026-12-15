"""Планировщик v2: заголовок `Idempotency-Key` на POST-создании и `complete` (контракт, раздел 8, НФТ-19)."""

from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APIClient

from planner.backlog_test_utils import TEAM_ID
from planner.models import BacklogStage, BacklogSubtask, BacklogTask, BacklogWorkItem
from planner.tests_v2_read_api import BASE
from planner.tests_v2_write_api import V2WriteTestBase
from planner.v2.models import V2IdempotencyKey

KEY = "6f1c1d7e-0a52-4a7e-9d55-0d3c3a7a7d11"
OTHER_KEY = "0b9e5f3a-6a43-4c53-8d0c-2f4f6b1f9c22"
REPLAYED = "Idempotency-Replayed"


class IdempotencyTestBase(V2WriteTestBase):
    def send(self, method, path, user=None, body=None, key=None):
        self.client.force_authenticate(user or self.member)
        extra = {"HTTP_IDEMPOTENCY_KEY": key} if key is not None else {}
        return getattr(self.client, method)(f"{BASE}{path}", body, format="json", **extra)

    def post(self, path, body=None, user=None, key=None):
        return self.send("post", path, user, body if body is not None else {}, key)

    def expire(self, hours=25):
        V2IdempotencyKey.objects.update(created_at=timezone.now() - timedelta(hours=hours))


class ReplayTests(IdempotencyTestBase):
    def test_repeat_returns_same_response_and_creates_nothing(self):
        path, body = f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}

        first = self.post(path, body, key=KEY)
        second = self.post(path, body, key=KEY)

        self.assertEqual(first.status_code, 201, first.data)
        self.assertNotIn(REPLAYED, first)
        self.assertEqual((second.status_code, second[REPLAYED]), (201, "true"))
        self.assertEqual(second.json(), first.json())
        self.assertEqual(BacklogTask.objects.filter(title="Блок 2").count(), 1)

    def test_every_creating_level_is_covered(self):
        cases = [
            ("stage", f"/teams/{TEAM_ID}/stages/", {"title": "Э"}, BacklogStage),
            ("block", f"/stages/{self.stage.id}/blocks/", {"title": "Б"}, BacklogTask),
            ("task", f"/blocks/{self.block.id}/tasks/", {"title": "З"}, BacklogSubtask),
            ("work item", f"/tasks/{self.task.id}/work-items/", {"title": "Р"}, BacklogWorkItem),
        ]
        for index, (name, path, body, model) in enumerate(cases):
            with self.subTest(name):
                key = f"00000000-0000-4000-8000-00000000000{index}"
                before = model.objects.count()

                first = self.post(path, body, key=key)
                second = self.post(path, body, key=key)

                self.assertEqual((first.status_code, second.status_code), (201, 201), second.data)
                self.assertEqual(second[REPLAYED], "true")
                self.assertEqual(second.json(), first.json())
                self.assertEqual(model.objects.count(), before + 1)

    def test_repeated_complete_replays_instead_of_version_conflict(self):
        path, body = f"/tasks/{self.task.id}/complete/", {"version": 1}

        first = self.post(path, body, user=self.member2, key=KEY)
        second = self.post(path, body, user=self.member2, key=KEY)
        without_key = self.post(path, body, user=self.member2)

        self.assertEqual((first.status_code, first.data["version"]), (200, 2))
        self.assertEqual((second.status_code, second[REPLAYED]), (200, "true"))
        self.assertEqual(second.json(), first.json())
        self.assertError(without_key, 409, "version_conflict")
        self.assertEqual(BacklogSubtask.objects.get(pk=self.task.pk).version, 2)

    def test_without_key_every_request_creates(self):
        path, body = f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}

        first, second = self.post(path, body), self.post(path, body)

        self.assertNotIn(REPLAYED, second)
        self.assertNotEqual(first.data["id"], second.data["id"])
        self.assertEqual(V2IdempotencyKey.objects.count(), 0)

    def test_key_is_scoped_to_user(self):
        path, body = f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}

        first = self.post(path, body, user=self.member, key=KEY)
        second = self.post(path, body, user=self.member2, key=KEY)

        self.assertNotIn(REPLAYED, second)
        self.assertNotEqual(first.data["id"], second.data["id"])

    def test_json_key_order_does_not_matter(self):
        path = f"/blocks/{self.block.id}/tasks/"

        first = self.post(path, {"title": "З", "description": "О"}, key=KEY)
        second = self.post(path, {"description": "О", "title": "З"}, key=KEY)

        self.assertEqual(second[REPLAYED], "true")
        self.assertEqual(second.json(), first.json())


class ConflictTests(IdempotencyTestBase):
    def test_same_key_with_other_body_is_conflict(self):
        path = f"/stages/{self.stage.id}/blocks/"
        self.post(path, {"title": "Блок 2"}, key=KEY)

        response = self.post(path, {"title": "Другой"}, key=KEY)

        self.assertError(response, 409, "idempotency_conflict")
        self.assertIsNone(response.data["fields"])
        self.assertNotIn(REPLAYED, response)
        self.assertFalse(BacklogTask.objects.filter(title="Другой").exists())

    def test_same_key_with_other_path_is_conflict(self):
        other = self.make_task(self.stage, title="Блок 2", position=1)
        body = {"title": "Задача"}
        self.post(f"/blocks/{self.block.id}/tasks/", body, key=KEY)

        response = self.post(f"/blocks/{other.id}/tasks/", body, key=KEY)

        self.assertError(response, 409, "idempotency_conflict")
        self.assertEqual(BacklogSubtask.objects.filter(title="Задача").count(), 1)


class InvalidKeyTests(IdempotencyTestBase):
    def test_not_uuid_is_validation_error_and_nothing_is_created(self):
        for bad in ("abc", "", "6f1c1d7e"):
            with self.subTest(bad):
                response = self.post(f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}, key=bad)

                self.assertFieldError(response, "Idempotency-Key")
        self.assertEqual(BacklogTask.objects.count(), 1)
        self.assertEqual(V2IdempotencyKey.objects.count(), 0)


class FailedRequestTests(IdempotencyTestBase):
    def test_validation_error_does_not_consume_key(self):
        path = f"/stages/{self.stage.id}/blocks/"

        bad = self.post(path, {"title": "  "}, key=KEY)
        good = self.post(path, {"title": "Блок 2"}, key=KEY)

        self.assertFieldError(bad, "title")
        self.assertEqual(good.status_code, 201, good.data)
        self.assertNotIn(REPLAYED, good)

    def test_version_conflict_is_not_stored_and_keeps_current(self):
        path, body = f"/tasks/{self.task.id}/complete/", {"version": 5}

        first = self.post(path, body, user=self.member2, key=KEY)
        second = self.post(path, body, user=self.member2, key=KEY)

        for response in (first, second):
            self.assertError(response, 409, "version_conflict")
            self.assertEqual(response.data["current"]["id"], self.task.id)
            self.assertNotIn(REPLAYED, response)
        self.assertEqual(V2IdempotencyKey.objects.count(), 0)

    def test_forbidden_request_does_not_consume_key(self):
        path = f"/stages/{self.stage.id}/blocks/"

        denied = self.post(path, {"title": "Блок 2"}, user=self.outsider, key=KEY)

        self.assertError(denied, 404, "not_found")
        self.assertEqual(V2IdempotencyKey.objects.count(), 0)

    def test_anonymous_gets_401(self):
        response = APIClient().post(
            f"{BASE}/stages/{self.stage.id}/blocks/", {"title": "Б"}, format="json", HTTP_IDEMPOTENCY_KEY=KEY
        )

        self.assertError(response, 401, "unauthenticated")


class ExpiryTests(IdempotencyTestBase):
    def test_key_older_than_24_hours_is_not_replayed(self):
        path, body = f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}
        first = self.post(path, body, key=KEY)
        self.expire(hours=25)

        second = self.post(path, body, key=KEY)

        self.assertEqual(second.status_code, 201, second.data)
        self.assertNotIn(REPLAYED, second)
        self.assertNotEqual(first.data["id"], second.data["id"])

    def test_key_younger_than_24_hours_is_still_replayed(self):
        path, body = f"/stages/{self.stage.id}/blocks/", {"title": "Блок 2"}
        self.post(path, body, key=KEY)
        self.expire(hours=23)

        self.assertEqual(self.post(path, body, key=KEY)[REPLAYED], "true")

    def test_expired_keys_are_purged_on_use(self):
        path = f"/stages/{self.stage.id}/blocks/"
        self.post(path, {"title": "Старый"}, key=OTHER_KEY)
        self.expire(hours=25)

        self.post(path, {"title": "Новый"}, key=KEY)

        self.assertEqual([str(key) for key in V2IdempotencyKey.objects.values_list("key", flat=True)], [KEY])
        self.assertEqual(V2IdempotencyKey.objects.get().response_status, 201)
