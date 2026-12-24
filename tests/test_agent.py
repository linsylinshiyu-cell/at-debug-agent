import io
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from tool import serial_at, web_agent
from tool.agent import agent_messages, choose_workflow, investigate, resolve_port


class Device(io.BytesIO):
    def __init__(self, replies):
        super().__init__(replies)
        self.commands = []

    def write(self, data):
        self.commands.append(data)
        return len(data)


READY = (b"OK\r\nEC600MCN_LE\r\nOK\r\nLTE01R06A19_C_SDK_A\r\nOK\r\n"
         b"+CPIN: READY\r\nOK\r\n+CSQ: 12,99\r\nOK\r\n+CEREG: 0,1\r\nOK\r\n+CGATT: 1\r\nOK\r\n")


class TestAgent(unittest.TestCase):
    def test_chat_routing_and_auto_port(self):
        self.assertEqual(choose_workflow("连不上网，帮我看一下"), "registration")
        self.assertIsNone(choose_workflow("为什么会这样？", {"workflow": "registration"}))
        self.assertEqual(choose_workflow("已入网，帮我查 PDP"), "data")
        self.assertEqual(resolve_port([{"port": "COM5", "description": "Debug"},
                                       {"port": "COM6", "description": "Quectel USB AT Port"}]), "COM6")
        with self.assertRaisesRegex(ValueError, "选择已确认"):
            resolve_port([{"port": "COM5", "description": "Debug"}])

    def test_data_target_with_ip(self):
        device = Device(READY + b'+QIACT: 1,1,1,"10.11.12.13"\r\nOK\r\n')
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(serial_at, "ROOT", Path(folder)), \
                patch.object(serial_at, "ports", return_value=[{"port": "COM6"}]), \
                patch.object(serial_at.serial, "Serial", return_value=device):
            report = investigate("COM6", 115200, "data", context_id=1)
            self.assertIn("已激活且取得地址", report["steps"][-1]["assessment"])
            self.assertNotIn("10.11.12.13", (Path(folder) / "logs" / report["log"]).read_text("utf-8"))
        self.assertEqual(device.commands[-1], b"AT+QIACT?\r")
        prompt = json.dumps(agent_messages("能上网吗？", report), ensure_ascii=False)
        for private in ("10.11.12.13", "COM6", "LTE01R06A19_C_SDK_A"):
            self.assertNotIn(private, prompt)

    def test_inactive_target_reads_configuration_without_credentials(self):
        device = Device(READY + b'OK\r\n+QICSGP: 1,"private.apn","my-id","my-secret",1\r\nOK\r\n')
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(serial_at, "ROOT", Path(folder)), \
                patch.object(serial_at, "ports", return_value=[{"port": "COM6"}]), \
                patch.object(serial_at.serial, "Serial", return_value=device):
            report = investigate("COM6", 115200, "data", context_id=2)
            log = (Path(folder) / "logs" / report["log"]).read_text("utf-8")
        self.assertEqual(device.commands[-2:], [b"AT+QIACT?\r", b"AT+QICSGP=2\r"])
        self.assertIn("APN已填写", report["steps"][-1]["observed"])
        self.assertEqual(report["steps"][-1]["reference"]["pdf_page"], 26)
        for value in ("private.apn", "my-id", "my-secret"):
            self.assertNotIn(value, log + str(report))

    def test_web_agent_routes_and_session(self):
        report = {"title": "通信与识别", "steps": [], "status": "identified"}
        with ThreadingHTTPServer(("127.0.0.1", 0), web_agent.Handler) as server, \
                patch.object(web_agent, "investigate", return_value=report) as diagnose, \
                patch.object(web_agent, "answer", return_value={"text": "模拟模型答复", "usage": {}}) as model:
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            self.addCleanup(web_agent.STATE.clear)
            host = f"http://127.0.0.1:{server.server_port}"
            opener = build_opener(ProxyHandler({}))
            try:
                with opener.open(host + "/", timeout=5) as response:
                    self.assertIn("AT 排障 Agent", response.read().decode())
                with opener.open(host + "/api/status", timeout=5) as response:
                    info = json.load(response)

                def post(path, payload, origin=host):
                    req = Request(host + path, data=json.dumps(payload).encode(), headers={
                        "Origin": origin, "X-AT-Session": info["token"], "Content-Type": "application/json"
                    })
                    with opener.open(req, timeout=5) as response:
                        return json.load(response)

                with self.assertRaises(HTTPError) as denied:
                    post("/api/run", {}, "http://example.invalid")
                denied.exception.close()
                self.assertEqual(denied.exception.code, 403)
                result = post("/api/run", {"port": "COM6", "baud": 115200, "workflow": "identify"})
                question = {"session": result["session"], "question": "下一步查什么？"}
                preview = post("/api/preview", question)
                model.assert_not_called()
                self.assertEqual(post("/api/chat", question)["text"], "模拟模型答复")
                self.assertEqual(model.call_args.args[0], preview["messages"])
                diagnose.assert_called_once()
                diagnose.reset_mock()
                web_ports = [{"port": "COM6", "description": "Quectel USB AT Port"}]
                mock_report = dict(report, workflow="registration", steps=[
                    {"step": "AT", "sent": "AT", "replies": ["OK"],
                     "assessment": "AT 正常", "next_check": "继续查注册"}])
                diagnose.return_value = mock_report
                with patch.object(web_agent, "ports", return_value=web_ports):
                    turn = post("/api/ask", {"question": "连不上网，帮我看一下"})
                    self.assertEqual(turn["report"]["steps"][0]["replies"], ["OK"])
                    self.assertIsNone(turn["model"])
                    diagnose.assert_called_once_with("COM6", 115200, "registration", "modem")
                    follow_up = post("/api/ask", {"question": "为什么？", "session": turn["session"]})
                    self.assertIsNone(follow_up["report"])
                    diagnose.assert_called_once()
            finally:
                server.shutdown()
                server_thread.join()
