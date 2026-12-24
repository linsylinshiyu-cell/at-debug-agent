import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from tool.__main__ import assist
from tool.model_api import complete


class TestAssist(unittest.TestCase):
    def setUp(self):
        self.report = {
            "status": "identified", "log": "local-only.jsonl", "port": "COM19",
            "reported_firmware": "private-version", "probes": {},
            "profile": {"model": "EC800M-CN"},
            "queries": {"AT+CEREG?": {"status": "ok", "response": ["+CEREG: 2,5,[已隐藏]"],
                                      "urc": ["private-location"]}},
        }

    def test_default_previews_selected_fields_without_api_config(self):
        with patch("tool.__main__.network_report", return_value=self.report), \
                patch("tool.__main__.model_config") as config, \
                patch("tool.__main__.complete") as api:
            result = assist("检查注册", False, 600, port="COM19", baud=115200)
        config.assert_not_called()
        api.assert_not_called()
        prompt = result["preview"][1]["content"]
        self.assertIn("+CEREG: 2,5", prompt)
        for value in ("local-only", "COM19", "private-version", "private-location"):
            self.assertNotIn(value, prompt)

    def test_cancel_does_not_call_api(self):
        with patch("tool.__main__.network_report", return_value=self.report), \
                patch("tool.__main__.model_config", return_value=("https://example.test/chat", "test", "fake-key")), \
                patch("tool.__main__.complete") as api, patch("builtins.input", return_value=""), \
                redirect_stdout(io.StringIO()) as console:
            result = assist("检查注册", True, 600, port="COM19", baud=115200)
        self.assertEqual(result["submission"], "cancelled")
        self.assertNotIn("fake-key", console.getvalue())
        api.assert_not_called()

    def test_confirmed_request_once_and_token_usage(self):
        response = b'{"choices":[{"message":{"content":"result"}}],"usage":{"total_tokens":123}}'
        opener = Mock()
        opener.open.return_value = io.BytesIO(response)
        with patch("tool.model_api.build_opener", return_value=opener), \
                patch("tool.__main__.network_report", return_value=self.report), \
                patch("tool.__main__.model_config", return_value=("https://example.test/chat", "test", "fake-key")), \
                patch("builtins.input", return_value="SEND"), redirect_stdout(io.StringIO()) as console:
            result = assist("检查注册", True, 600, port="COM19", baud=115200)
        self.assertEqual(result["analysis"]["usage"], {"total_tokens": 123})
        self.assertTrue(result["api_called"])
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer fake-key")
        payload = json.loads(request.data)
        self.assertEqual(payload["max_tokens"], 600)
        self.assertIn("+CEREG: 2,5", payload["messages"][1]["content"])
        self.assertNotIn("fake-key", console.getvalue())

    def test_incompatible_response(self):
        opener = Mock()
        opener.open.return_value = io.BytesIO(b'{"choices":[]}')
        with patch("tool.model_api.build_opener", return_value=opener):
            with self.assertRaisesRegex(ValueError, "Chat Completions"):
                complete("https://example.test/chat", "test", "fake-key", [], 600)
