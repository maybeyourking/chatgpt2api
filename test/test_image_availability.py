import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock, patch

from services.account_service import AccountService, ImageAvailabilityError
from services.config import config
from services.log_service import _image_error_response
from services.openai_backend_api import OpenAIBackendAPI
from services.protocol import conversation
from utils.helper import UpstreamHTTPError


class ImageAvailabilityTests(unittest.TestCase):
    def service(self, *rows):
        storage = Mock()
        storage.load_accounts.return_value = [
            {"access_token": f"test-{index}", **row} for index, row in enumerate(rows)
        ]
        service = AccountService(storage)
        service.fetch_remote_info = Mock(side_effect=TimeoutError("private details"))
        return service

    def response(self, service, n=1):
        request = conversation.ConversationRequest(model="gpt-image-2.6", n=n)
        with patch.object(conversation, "account_service", service):
            with self.assertRaises(conversation.ImageGenerationError) as caught:
                list(conversation.stream_image_outputs_with_pool(request))
        return _image_error_response(caught.exception)

    def test_missing_remaining_is_not_zero(self):
        extract = OpenAIBackendAPI._extract_quota_and_restore_at
        self.assertEqual(extract([]), (None, None))
        for value in [None, "invalid", -1, False, 1.5]:
            self.assertEqual(extract([{"feature_name": "image_gen", "remaining": value}]), (None, None))
        self.assertEqual(extract([{"feature_name": "image_gen", "remaining": 0}]), (0, None))

    def test_only_structured_quota_429_is_refreshable(self):
        self.assertFalse(conversation.is_image_quota_error(UpstreamHTTPError("image", 429, "busy")))
        self.assertFalse(conversation.is_image_quota_error(
            UpstreamHTTPError("image", 429, {"error": {"code": "server_overloaded"}}),
        ))
        self.assertTrue(conversation.is_image_quota_error(
            UpstreamHTTPError("image", 429, {"error": {"code": "rate_limit_exceeded"}}),
        ))
        self.assertTrue(conversation.is_image_quota_error(
            UpstreamHTTPError("image", 429, {"detail": {"message": "Image generation limit reached"}}),
        ))

    def test_exhaustion_preserves_error_and_retry_header_for_parallel_requests(self):
        reset = datetime.fromtimestamp(time.time() + 60, timezone.utc).isoformat()
        service = self.service({"status": "限流", "quota": 0, "restore_at": reset})
        with patch.dict(config.data, {"image_parallel_generation": True}):
            response = self.response(service, n=2)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(json.loads(response.body)["error"]["code"], "insufficient_quota")
        self.assertTrue(0 < int(response.headers["Retry-After"]) <= 60)
        service.fetch_remote_info.assert_not_called()

    def test_ambiguous_or_stale_reset_does_not_promise_recovery(self):
        for reset in [None, "3600", "2099-01-01T00:00:00", "2020-01-01T00:00:00Z"]:
            response = self.response(self.service({"quota": 0, "restore_at": reset}))
            self.assertEqual(response.status_code, 429)
            self.assertNotIn("Retry-After", response.headers)

    def test_unavailable_unknown_and_check_failed_are_not_exhaustion(self):
        for rows, code in [
            ([], "image_unavailable"),
            ([{"status": "禁用", "quota": 0}], "image_unavailable"),
            ([{}], "quota_unknown"),
            ([{"quota": 0}, {"quota": 0, "image_quota_unknown": True}], "quota_unknown"),
            ([{"quota": 1}], "quota_check_failed"),
        ]:
            with self.subTest(code=code):
                service = self.service(*rows)
                response = self.response(service)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(json.loads(response.body)["error"]["code"], code)
                self.assertNotIn(b"private details", response.body)
                self.assertFalse(service._image_inflight)

    def test_queue_is_bounded_and_reports_progress_outside_lock(self):
        service = self.service({"quota": 1})
        service._image_inflight["test-0"] = config.image_account_concurrency
        progress = []

        def report(step):
            self.assertFalse(service._lock.locked())
            progress.append(step)

        with patch("services.account_service.time.monotonic", side_effect=[0, 1, 121]):
            with self.assertRaises(ImageAvailabilityError) as caught:
                service.get_available_access_token(progress_callback=report)
        self.assertEqual(caught.exception.code, "image_busy")
        self.assertEqual(progress, ["waiting_capacity"])
        service.fetch_remote_info.assert_not_called()

    def test_exhausted_account_uses_persistent_backoff_and_only_refreshes_when_due(self):
        service = self.service({"status": "正常", "quota": 2})
        with patch.dict(config.data, {"auto_remove_rate_limited_accounts": False}):
            first = service.update_account("test-0", {"status": "限流", "quota": 0})
            self.assertEqual(first["quota_check_backoff_seconds"], 30 * 60)
            self.assertIsNotNone(first["quota_exhausted_at"])
            self.assertNotIn("test-0", service.list_limited_tokens_due())

            second = service.update_account(
                "test-0",
                {"status": "正常", "quota": 0, "image_quota_unknown": True},
            )
            self.assertEqual(second["status"], "限流")
            self.assertEqual(second["quota_check_backoff_seconds"], 2 * 60 * 60)
            self.assertNotIn("test-0", service.list_limited_tokens_due())

            service.update_account("test-0", {"next_quota_check_at": "2020-01-01T00:00:00+00:00"})
            self.assertEqual(service.list_limited_tokens_due(), ["test-0"])

            recovered = service.update_account(
                "test-0", {"status": "正常", "quota": 2},
            )
            self.assertFalse(recovered["image_quota_unknown"])
            self.assertIsNone(recovered["quota_exhausted_at"])
            self.assertIsNone(recovered["next_quota_check_at"])
            self.assertEqual(recovered["quota_check_backoff_seconds"], 0)

        saved = service.storage.save_accounts.call_args[0][0][0]
        self.assertIn("next_quota_check_at", saved)
        self.assertIn("quota_check_backoff_seconds", saved)

    def test_status_only_update_cannot_bypass_quota_cooldown(self):
        service = self.service({"status": "正常", "quota": 2})
        with patch.dict(config.data, {"auto_remove_rate_limited_accounts": False}):
            service.update_account("test-0", {"quota": 0})
            account = service.update_account("test-0", {"status": "正常"})

        self.assertEqual(account["status"], "限流")
        self.assertEqual(account["quota"], 0)
        self.assertIsNotNone(account["next_quota_check_at"])
        self.assertNotIn("test-0", service.list_normal_tokens())

    def test_password_relogin_does_not_clear_quota_cooldown(self):
        service = self.service({"status": "正常", "quota": 2})
        with patch.dict(config.data, {"auto_remove_rate_limited_accounts": False}):
            service.update_account("test-0", {"quota": 0})
            service._login_with_password = Mock(return_value={
                "ok": True,
                "access_token": "new-token",
                "refresh_token": "new-refresh-token",
                "id_token": "new-id-token",
                "source_type": "password",
            })
            service._apply_refreshed_tokens = Mock(return_value="test-0")
            service._password_re_login_thread("test-0", "test@example.com", "password", "test")

        account = service.get_account("test-0")
        self.assertEqual(account["status"], "限流")
        self.assertEqual(account["quota"], 0)
        self.assertIsNotNone(account["next_quota_check_at"])

    def test_loading_known_zero_quota_normalizes_to_limited(self):
        known_zero = self.service({"status": "正常", "quota": 0})
        unknown = self.service({"status": "正常"})

        self.assertEqual(known_zero.get_account("test-0")["status"], "限流")
        self.assertEqual(unknown.get_account("test-0")["status"], "正常")

    def test_restore_time_schedules_one_check_after_restore_with_jitter(self):
        service = self.service({"status": "正常", "quota": 2})
        restore_at = datetime.fromtimestamp(time.time() + 3600, timezone.utc)
        with patch.dict(config.data, {"auto_remove_rate_limited_accounts": False}), \
             patch("services.account_service.secrets.randbelow", return_value=0):
            account = service.update_account(
                "test-0",
                {"status": "限流", "quota": 0, "restore_at": restore_at.isoformat()},
            )

        next_check = datetime.fromisoformat(account["next_quota_check_at"])
        self.assertEqual(next_check, restore_at + timedelta(seconds=60))
        self.assertEqual(account["quota_check_backoff_seconds"], 0)

    def test_expiring_token_refresh_does_not_query_account_info(self):
        service = self.service({"status": "限流", "quota": 0})
        service.refresh_access_token = Mock(return_value="rotated-token")

        result = service.refresh_expiring_access_tokens(["test-0"])

        self.assertEqual(result["refreshed"], 1)
        service.refresh_access_token.assert_called_once_with(
            "test-0", event="account-watcher:expiring_access_token",
        )
        service.fetch_remote_info.assert_not_called()

    def test_selected_account_preflight_preserves_invalid_confirmation(self):
        service = self.service({"status": "正常", "quota": 2})
        progress = []
        service.fetch_remote_info = Mock(side_effect=lambda token, event, defer_invalid_removal: service.get_account(token))

        token = service.get_available_access_token(progress_callback=progress.append)
        self.assertEqual(token, "test-0")
        service.fetch_remote_info.assert_called_once_with(
            "test-0", "get_available_access_token", defer_invalid_removal=True,
        )
        service.release_image_slot(token)

    def test_recent_successful_refresh_skips_duplicate_preflight(self):
        service = self.service({"status": "正常", "quota": 2})
        service._record_image_info_verified("test-0")

        token = service.get_available_access_token()

        self.assertEqual(token, "test-0")
        service.fetch_remote_info.assert_not_called()
        service.release_image_slot(token)

    def test_fetch_remote_info_marks_account_as_recently_verified(self):
        service = self.service({"status": "正常", "quota": 1})
        del service.fetch_remote_info
        backend = Mock()
        backend.get_user_info.return_value = {"status": "正常", "quota": 2, "image_quota_unknown": False}

        with patch("services.openai_backend_api.OpenAIBackendAPI", return_value=backend):
            service.fetch_remote_info("test-0", "on_demand", defer_invalid_removal=False)
        service.fetch_remote_info = Mock(side_effect=AssertionError("duplicate remote refresh"))

        token = service.get_available_access_token()
        self.assertEqual(token, "test-0")
        service.fetch_remote_info.assert_not_called()
        service.release_image_slot(token)

    def test_on_demand_refresh_has_per_account_cooldown(self):
        service = self.service({"status": "限流", "quota": 0})
        service.refresh_accounts = Mock(return_value={"refreshed": 1, "errors": [], "items": [], "relogined": 0})

        first = service.refresh_image_accounts_on_demand(access_tokens=["test-0"])
        second = service.refresh_image_accounts_on_demand(access_tokens=["test-0"])

        self.assertEqual(first["attempted"], 1)
        self.assertEqual(second["attempted"], 0)
        service.refresh_accounts.assert_called_once_with(["test-0"], defer_invalid_removal=False)

    def test_on_demand_refresh_releases_singleflight_when_progress_fails(self):
        service = self.service({"status": "限流", "quota": 0})
        service.refresh_accounts = Mock()

        with self.assertRaisesRegex(RuntimeError, "progress failed"):
            service.refresh_image_accounts_on_demand(
                access_tokens=["test-0"],
                progress_callback=Mock(side_effect=RuntimeError("progress failed")),
            )

        self.assertFalse(service._image_refresh_inflight)
        service.refresh_accounts.assert_not_called()

    def test_concurrent_on_demand_refresh_uses_singleflight(self):
        service = self.service({"status": "限流", "quota": 0})
        started = Event()
        release = Event()

        def refresh_accounts(tokens, progress_id=None, defer_invalid_removal=True):
            started.set()
            self.assertTrue(release.wait(1))
            return {"refreshed": 1, "errors": [], "items": service.list_accounts(), "relogined": 0}

        service.refresh_accounts = Mock(side_effect=refresh_accounts)
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(service.refresh_image_accounts_on_demand, access_tokens=["test-0"])
            self.assertTrue(started.wait(1))
            second = executor.submit(service.refresh_image_accounts_on_demand, access_tokens=["test-0"])
            time.sleep(0.05)
            release.set()
            results = [first.result(), second.result()]

        self.assertEqual(service.refresh_accounts.call_count, 1)
        self.assertEqual(sorted(result["attempted"] for result in results), [0, 1])
        self.assertTrue(any(result["waited"] for result in results))

    def test_generation_429_refreshes_current_account_once_and_retries(self):
        pool = Mock()
        pool.get_available_access_token.return_value = "test-token"
        pool.get_account.return_value = {"email": "test@example.com"}
        pool.refresh_image_accounts_on_demand.return_value = {
            "attempted": 1, "waited": False, "refreshed": 1, "errors": [],
        }
        backend = Mock()
        output = conversation.ImageOutput(
            kind="result", model="gpt-image-2.6", index=1, total=1, data=[{"url": "test"}],
        )
        request = conversation.ConversationRequest(model="gpt-image-2.6")

        with patch.object(conversation, "account_service", pool), \
             patch.object(conversation, "OpenAIBackendAPI", return_value=backend), \
             patch.object(
                 conversation,
                 "stream_image_outputs",
                 side_effect=[UpstreamHTTPError("image", 429, {"code": "rate_limit_exceeded"}), [output]],
             ):
            result = conversation._generate_single_image(request, 1, 1)

        self.assertEqual(result, [output])
        pool.refresh_image_accounts_on_demand.assert_called_once_with(
            access_tokens=["test-token"], progress_callback=None,
        )
        self.assertEqual(pool.get_available_access_token.call_count, 2)

    def test_generic_429_does_not_refresh_account(self):
        pool = Mock()
        pool.get_available_access_token.return_value = "test-token"
        pool.get_account.return_value = {"email": "test@example.com"}
        request = conversation.ConversationRequest(model="gpt-image-2.6")

        with patch.object(conversation, "account_service", pool), \
             patch.object(conversation, "OpenAIBackendAPI", return_value=Mock()), \
             patch.object(conversation, "stream_image_outputs", side_effect=UpstreamHTTPError("image", 429, "busy")), \
             self.assertRaises(conversation.ImageGenerationError):
            conversation._generate_single_image(request, 1, 1)

        pool.refresh_image_accounts_on_demand.assert_not_called()

    def test_final_error_confirms_refresh_was_attempted(self):
        pool = Mock()
        pool.get_available_access_token.side_effect = [
            "test-token",
            ImageAvailabilityError("image_unavailable"),
        ]
        pool.get_account.return_value = {"email": "test@example.com"}
        pool.refresh_image_accounts_on_demand.return_value = {
            "attempted": 1, "waited": False, "refreshed": 1, "errors": [],
        }
        request = conversation.ConversationRequest(model="gpt-image-2.6")

        with patch.object(conversation, "account_service", pool), \
             patch.object(conversation, "OpenAIBackendAPI", return_value=Mock()), \
             patch.object(
                 conversation,
                 "stream_image_outputs",
                 side_effect=UpstreamHTTPError("image", 429, {"code": "rate_limit_exceeded"}),
             ), self.assertRaises(conversation.ImageGenerationError) as caught:
            conversation._generate_single_image(request, 1, 1)

        self.assertIn("已刷新当前账户信息", str(caught.exception))
        pool.refresh_image_accounts_on_demand.assert_called_once()
