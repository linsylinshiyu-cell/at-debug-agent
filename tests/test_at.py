import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tool.catalog import COMMANDS, lookup
from tool import serial_at as at


class Device(io.BytesIO):
    def write(self, data):
        self.sent = data
        return len(data)


class TestAT(unittest.TestCase):
    def simulate(self, cmd, data):
        self.events = []
        device = Device(data)
        result = at.exchange(device, cmd, .05, lambda *args: self.events.append(args))
        self.assertEqual(device.sent, (cmd + "\r").encode())
        return result

    def test_info(self):
        result = self.simulate("ATI", b"ATI\r\r\nQuectel\r\nEC800MCN\r\nRevision: EC800MCNA01\r\nOK\r\n")
        self.assertEqual(result["response"], ["Quectel", "EC800MCN", "Revision: EC800MCNA01"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.events[1], ("echo", "ATI\r\r\n"))

    def test_registration(self):
        result = self.simulate("AT+CEREG?", b'+CEREG: 1\r\n+CEREG: 2,5,"1234","5678",7\r\nOK\r\n')
        self.assertEqual(result["urc"], ["+CEREG: 1"])
        self.assertEqual(len(result["response"]), 1)
        self.assertNotIn("5678", str(self.events))
        self.assertEqual(result["interpretation"], "已注册漫游网络")

    def test_signal(self):
        result = self.simulate("AT+CSQ", b'\r\n+CMTI: "SM",1\r\n+CSQ: 19,99\r\nOK\r\n')
        self.assertEqual(result["response"], ["+CSQ: 19,99"])
        self.assertEqual(result["interpretation"], "RSSI -75 dBm")
        self.assertEqual(len(result["urc"]), 1)

    def test_error(self):
        for line in (b"ERROR", b"+CME ERROR: 10", b"+CMS ERROR: 300"):
            self.assertEqual(self.simulate("AT", line+b"\r\n")["status"], "error")

    def test_unknown_signal(self):
        self.assertEqual(at.interpret("AT+CSQ", ["+CSQ: 99,99"]), "RSSI 未知或不可测")
        self.assertIsNone(at.interpret("AT+CSQ", ["+CSQ: 120,99"]))

    def test_registration_urc_only(self):
        result = self.simulate("AT+CEREG?", b'+CEREG: 1,"1234","5678",7\r\nOK\r\n')
        self.assertIsNone(result["interpretation"])
        self.assertEqual(result["urc"], ["+CEREG: 1,[已隐藏]"])

    def test_timeout(self):
        self.assertEqual(self.simulate("AT", b"OKAY\r\nO")["status"], "timeout")
        self.assertEqual(self.events[-1][0], "timeout")

    def test_redaction(self):
        result = self.simulate("ATI", b"123456789012345\r\n+X: password=abc\r\nOK\r\n")
        for item in ["123456", "abc"]:
            self.assertNotIn(item, str((result, self.events)))

    def test_reject(self):
        for cmd in ["AT;ATZ", "AT\rATZ", "AT+CPIN=1234", "AT+CGSN", "AT+CGATT=0"]:
            with self.assertRaises(ValueError):
                at.run("COM1", 9600, cmd)

    def test_scope(self):
        self.assertEqual(set(COMMANDS) - {"AT+QICSGP=<contextID>"}, at.ALLOWED)
        with self.assertRaises(ValueError):
            lookup("AT", "EC200A")
        with self.assertRaises(ValueError):
            lookup("AT", platform="移芯")

    @patch.object(at, "ports", return_value=[{"port":"COM1"}])
    @patch.object(at.serial, "Serial")
    def test_release_and_log(self, serial, ports):
        with tempfile.TemporaryDirectory() as tmp, patch.object(at, "ROOT", Path(tmp)):
            device = Device(b"\r\nOK\r\n")
            serial.return_value = device
            result = at.run("COM1", 9600, "at")
            self.assertTrue(device.closed)
            lines = (Path(tmp)/"logs"/result["log"]).read_text("utf-8").splitlines()
            self.assertEqual([json.loads(line)["kind"] for line in lines], ["start","tx","blank","final"])
            serial.side_effect = OSError("busy")
            with self.assertRaisesRegex(OSError, "busy"):
                at.run("COM1", 9600, "AT")
