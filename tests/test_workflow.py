import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tool import serial_at
from tool.__main__ import main
from tool.catalog import lookup
from tool.model_analysis import analysis_messages
from tool.network import registration_steps
from tool.workflow import inspect_module


class ReplaySerial(io.BytesIO):
    def __init__(self, *replies):
        super().__init__(b"".join(replies))
        self.commands = []

    def write(self, value):
        self.commands.append(value)
        return len(value)


class TestWorkflow(unittest.TestCase):
    def run_workflow(self, device, command="", **options):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(serial_at, "ROOT", Path(folder)), \
                patch.object(serial_at, "ports", return_value=[{"port": "COM19"}]), \
                patch.object(serial_at.serial, "Serial", return_value=device) as serial:
            result = inspect_module("COM19", 115200, command, probe_timeout=.05, **options)
            serial.assert_called_once()
            self.assertTrue(device.closed)
            return result

    def test_identify_then_query_on_same_port(self):
        device = ReplaySerial(b"OK\r\n", b"EC800MCN\r\nOK\r\n", b"EC800MA01\r\nOK\r\n", b"+CSQ: 19,99\r\nOK\r\n")
        result = self.run_workflow(device, "AT+CSQ")
        self.assertEqual(result["profile"]["model"], "EC800M-CN")
        self.assertEqual(result["reported_firmware"], "EC800MA01")
        self.assertEqual(result["query"]["status"], "ok")
        self.assertEqual(device.commands, [b"AT\r", b"AT+CGMM\r", b"AT+CGMR\r", b"AT+CSQ\r"])

    def test_unknown_model_has_no_profile_query(self):
        device = ReplaySerial(b"OK\r\n", b"EM05-G\r\nOK\r\n", b"EM05A01\r\nOK\r\n")
        result = self.run_workflow(device, "AT+CSQ")
        self.assertEqual(result["status"], "model_not_in_catalog")
        self.assertEqual(result["reported_model"], "EM05-G")
        self.assertEqual(device.commands, [b"AT\r", b"AT+CGMM\r", b"AT+CGMR\r"])

    def test_timeout_stops_next_query(self):
        device = ReplaySerial(b"OK\r\n", b"EC800M-CN\r\nOK\r\n")
        self.assertEqual(self.run_workflow(device, "AT+CSQ")["status"], "probe_timeout")
        self.assertNotIn(b"AT+CSQ\r", device.commands)

    def test_network_queries_stop_after_timeout(self):
        device = ReplaySerial(b"OK\r\n", b"EC800MCN\r\nOK\r\n", b"EC800MA01\r\nOK\r\n",
                              b"+CPIN: READY\r\nOK\r\n")
        result = self.run_workflow(device, network=True, timeout=.05)
        self.assertEqual(result["status"], "query_timeout")
        self.assertEqual(list(result["queries"]), ["AT+CPIN?", "AT+CSQ"])
        self.assertNotIn(b"AT+CEREG?\r", device.commands)

    def test_standalone_cli_from_port_selection_to_model_preview(self):
        device = ReplaySerial(
            b"OK\r\n", b"EC800MCN\r\nOK\r\n", b"EC800MA01\r\nOK\r\n",
            b"+CPIN: READY\r\nOK\r\n", b"+CSQ: 19,99\r\nOK\r\n",
            b'+CEREG: 2,1,"1234","5678",7\r\nOK\r\n', b"+CGATT: 1\r\nOK\r\n",
        )
        available = [{"port": "COM5", "description": "JTAG"}, {"port": "COM19", "description": "AT"}]
        with tempfile.TemporaryDirectory() as folder, \
                patch("tool.__main__.ports", return_value=available), \
                patch.object(serial_at, "ports", return_value=available), \
                patch.object(serial_at, "ROOT", Path(folder)), \
                patch.object(serial_at.serial, "Serial", return_value=device) as serial, \
                patch("sys.argv", ["tool", "assist", "--baud", "115200"]), \
                patch("builtins.input", return_value="2"), \
                patch("tool.__main__.complete") as api, \
                redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(main(), 0)
            result = json.loads(stdout.getvalue())
            self.assertIn("COM19", stderr.getvalue())
            self.assertEqual(serial.call_args.args[0], "COM19")
            self.assertTrue((Path(folder) / "logs" / result["log"]).is_file())
        api.assert_not_called()
        self.assertEqual(device.commands, [
            b"AT\r", b"AT+CGMM\r", b"AT+CGMR\r", b"AT+CPIN?\r",
            b"AT+CSQ\r", b"AT+CEREG?\r", b"AT+CGATT?\r",
        ])
        preview = json.loads(result["preview"][1]["content"])["diagnosis"]
        self.assertEqual(preview["model"], "EC800M-CN")
        self.assertEqual(preview["queries"]["AT+CEREG?"]["response"], "+CEREG: 2,1")
        self.assertNotIn("5678", stdout.getvalue())

    def test_observed_ec600m_model_selects_its_own_profile(self):
        device = ReplaySerial(b"OK\r\n", b"EC600MCN_LE\r\nOK\r\n",
                              b"LTE01R06A19_C_SDK_A\r\nOK\r\n")
        result = self.run_workflow(device)
        self.assertEqual(result["profile"]["model"], "EC600MCN_LE")
        self.assertEqual(result["reported_firmware"], "LTE01R06A19_C_SDK_A")

    def test_replay_unregistered_ec600m_queries_function_mode(self):
        device = ReplaySerial(
            b"OK\r\n", b"EC600MCN_LE\r\nOK\r\n", b"LTE01R06A19_C_SDK_A\r\nOK\r\n",
            b"+CPIN: READY\r\nOK\r\n", b"+CSQ: 99,99\r\nOK\r\n",
            b"+CEREG: 0,0\r\nOK\r\n", b"+CGATT: 0\r\nOK\r\n", b"+CFUN: 1\r\nOK\r\n",
        )
        report = self.run_workflow(device, network=True)
        report["steps"] = registration_steps(report)
        steps = {step["step"]: step for step in report["steps"]}
        self.assertEqual(device.commands[-1], b"AT+CFUN?\r")
        self.assertIn("信号未知", steps["AT+CSQ"]["assessment"])
        self.assertIn("未搜索", steps["AT+CEREG?"]["assessment"])
        self.assertIn("全功能模式", steps["AT+CFUN?"]["assessment"])
        preview = json.loads(analysis_messages(report, "分析注册")[1]["content"])["diagnosis"]
        self.assertEqual(preview["steps"], report["steps"])

    def test_eps_branches_and_timeout(self):
        expected = ["未搜索", "归属网络", "尝试", "拒绝", "未知", "漫游"]
        for state, label in enumerate(expected):
            report = {"status": "identified", "queries": {
                "AT+CEREG?": {"status": "ok", "response": [f"+CEREG: 0,{state}"]}}}
            self.assertIn(label, registration_steps(report)[2]["assessment"])
        report = {"status": "query_timeout", "queries": {"AT+CPIN?": {"status": "timeout"}},
                  "profile": lookup()}
        steps = registration_steps(report)
        self.assertIn("超时", steps[0]["observed"])
        self.assertIn("未执行", steps[1]["observed"])
