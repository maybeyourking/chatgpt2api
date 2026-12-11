from __future__ import annotations

import base64
import json
import unittest
from unittest import mock

from services.config import config
from services.openai_backend_api import ChatRequirements, OpenAIBackendAPI
from services.protocol import conversation
from utils.helper import image_generation_settings, is_codex_image_model, split_image_model


class Image26Tests(unittest.TestCase):
    def setUp(self):
        self.config_patch = mock.patch.dict(config.data, {
            "default_upstream_model_name": "gpt-5-5",
            "image_codex_model": "gpt-6-luna",
            "image_codex_image_model": "gpt-image-2.6",
        })
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.backend = OpenAIBackendAPI.__new__(OpenAIBackendAPI)
        self.backend.access_token = "test-token"
        self.backend.base_url = "https://chatgpt.com"
        self.backend.session = mock.Mock()
        self.backend.session.post.return_value.status_code = 200
        self.backend._headers = lambda path, headers: headers

    def test_old_and_new_model_routes(self):
        for version in ("2", "2.6"):
            self.assertEqual(split_image_model(f"gpt-image-{version}"), (None, f"gpt-image-{version}"))
            self.assertEqual(self.backend._image_model_settings(f"gpt-image-{version}")[0], "gpt-5-5")
            for prefix in ("", "plus-", "team-", "pro-"):
                model = f"{prefix}codex-gpt-image-{version}"
                self.assertTrue(is_codex_image_model(model))
                self.assertEqual(split_image_model(model)[0], prefix.rstrip("-") or None)
        self.assertEqual(split_image_model("gpt-image-unknown"), (None, None))

    def test_aspect_ratios_and_invalid_sizes(self):
        for size, ratio in (("1536x1024", "4:3"), ("1920x1080", "16:9"), ("1080x1920", "9:16"), ("1024x1024", "1:1")):
            self.assertEqual(image_generation_settings(size), {"aspect_ratio": ratio, "image_count": 1})
        for size in (None, "auto", "0x100", "-1x100", "wrong"):
            self.assertIsNone(image_generation_settings(size))

    def test_prepare_handles_null_conduit_and_reference_limits(self):
        for count in (0, 1, 2, 3):
            refs = [{"file_id": f"file-{i}", "mime_type": "image/png"} for i in range(count)]
            self.backend.session.post.return_value.json.return_value = {"conduit_token": None}
            self.assertEqual(self.backend._prepare_image_conversation(
                "edit", ChatRequirements("requirements"), "gpt-image-2.6", refs, "trace-1",
            ), "")
            request = self.backend.session.post.call_args.kwargs
            payload = request["json"]
            self.assertNotIn("partial_query", payload)
            self.assertNotIn("messages", payload)
            self.assertEqual(payload["parent_message_id"], "client-created-root")
            self.assertEqual(request["headers"]["X-Oai-Turn-Trace-Id"], "trace-1")
            self.assertEqual("prepare_image_upload_ids" in payload, 0 < count <= 2)

    def test_generation_keeps_all_edit_references_and_settings(self):
        refs = [{"file_id": f"file-{i}", "file_name": f"{i}.png", "mime_type": "image/png",
                 "file_size": 10, "width": 64, "height": 48} for i in range(3)]
        settings = image_generation_settings("1920x1080")
        self.backend._start_image_generation(
            "edit", ChatRequirements("requirements"), "", "gpt-image-2.6", refs, settings, "trace-1",
        )
        request = self.backend.session.post.call_args.kwargs
        payload = request["json"]
        message = payload["messages"][0]
        self.assertEqual(len(message["metadata"]["attachments"]), 3)
        self.assertEqual(message["metadata"]["image_generation_settings"], settings)
        self.assertEqual(payload["model"], "gpt-5-5")
        self.assertEqual(payload["client_prepare_state"], "success")
        self.assertNotIn("conversation_mode", payload)
        self.assertEqual(request["headers"]["X-Oai-Turn-Trace-Id"], "trace-1")
        self.assertNotIn("X-Conduit-Token", request["headers"])

    def test_codex_request_uses_config_account_and_shared_session(self):
        response = self.backend.session.post.return_value
        response.headers = {"content-type": "text/event-stream"}
        response.iter_lines.return_value = iter([b'data: {"type":"response.completed","response":{"output":[]}}', b''])
        with (
            mock.patch("services.openai_backend_api.account_service.get_account", return_value={"source_type": "codex", "account_id": "account-1"}),
            mock.patch("services.openai_backend_api.account_service._decode_jwt_payload", return_value={}),
        ):
            list(self.backend.iter_codex_image_response_events("edit", ["aW1hZ2U="], "2048x2048", "high"))
        request = self.backend.session.post.call_args.kwargs
        self.assertEqual(request["json"]["model"], "gpt-6-luna")
        self.assertEqual(request["json"]["tools"][0]["model"], "gpt-image-2.6")
        self.assertEqual(request["json"]["tools"][0]["action"], "edit")
        self.assertFalse(request["json"]["parallel_tool_calls"])
        self.assertEqual(request["headers"]["ChatGPT-Account-ID"], "account-1")
        self.assertEqual(request["headers"]["Accept"], "text/event-stream")
        response.close.assert_called_once()

    def test_codex_parser_yields_without_waiting_for_stream_end(self):
        def lines():
            yield b'data: {"type":"response.created"}'
            yield b''
            raise AssertionError("reader consumed the stream before yielding")
        raw = mock.Mock(headers={"content-type": "text/event-stream"})
        raw.iter_lines.return_value = lines()
        self.assertEqual(next(self.backend._iter_codex_response_events(raw))["type"], "response.created")

    def test_codex_errors_are_reported_instead_of_missing_image(self):
        for event in ({"type": "error", "message": "quota exhausted"},
                      {"type": "response.failed", "response": {"error": {"message": "quota exhausted"}}}):
            raw = mock.Mock(headers={"content-type": "text/event-stream"})
            raw.iter_lines.return_value = iter([f"data: {json.dumps(event)}", ""])
            with self.assertRaisesRegex(RuntimeError, "quota exhausted"):
                list(self.backend._iter_codex_response_events(raw))

    def test_codex_completed_snapshot_does_not_duplicate_image(self):
        image = base64.b64encode(b"image-result").decode()
        item = {"type": "image_generation_call", "result": image}
        backend = mock.Mock()
        backend.iter_codex_image_response_events.return_value = iter([
            {"type": "response.output_item.done", "item": item},
            {"type": "response.completed", "response": {"output": [item]}},
        ])
        request = conversation.ConversationRequest(model="codex-gpt-image-2.6", prompt="draw")
        with mock.patch.object(conversation, "format_image_result", return_value={"data": [{"b64_json": image}]}) as formatter:
            output = list(conversation.stream_codex_image_outputs(backend, request))
        self.assertEqual(len(formatter.call_args.args[0]), 1)
        self.assertEqual(len(output[0].data), 1)

    def test_codex_returns_and_closes_when_image_is_ready(self):
        closed = []

        def events():
            try:
                yield {"type": "response.output_item.done", "item": {"type": "image_generation", "result": "aW1hZ2U="}}
                raise AssertionError("must not wait for stream end after the final image")
            finally:
                closed.append(True)

        backend = mock.Mock()
        backend.iter_codex_image_response_events.return_value = events()
        with mock.patch.object(conversation, "format_image_result", return_value={"data": [{"b64_json": "aW1hZ2U="}]}):
            output = list(conversation.stream_codex_image_outputs(backend, conversation.ConversationRequest(prompt="draw")))
        self.assertEqual(len(output), 1)
        self.assertEqual(closed, [True])


if __name__ == "__main__":
    unittest.main()
