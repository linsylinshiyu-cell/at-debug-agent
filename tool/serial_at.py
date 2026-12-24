import csv
import ipaddress
import json
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import serial
from serial.tools import list_ports

from .catalog import PROFILES, ROOT, find_profile

# 发送权限独立于可扩充的资料库。
ALLOWED = frozenset(("AT", "ATI", "AT+CGMM", "AT+CGMR", "AT+CPIN?",
                     "AT+CSQ", "AT+CEREG?", "AT+CGATT?", "AT+CFUN?", "AT+QIACT?", "AT+CGDCONT?"))
LOCK = threading.Lock()


def ports():
    return [{"port": p.device, "description": p.description} for p in sorted(list_ports.comports())]


def classify(cmd, line):
    if line == cmd:
        return "echo"
    if line in ("OK", "ERROR") or line.startswith(("+CME ERROR:", "+CMS ERROR:")):
        return "final"
    if line.startswith("+CEREG:"):
        if cmd == "AT+CEREG?" and re.match(r"^\+CEREG:\s*\d,\s*\d(?:,|$)", line):
            return "response"
        return "urc"
    if line.startswith(("+CREG:", "+CGREG:", "+CMTI:", "+QIURC:", "+QIND:", "+CGEV:")) or line in (
            "RING", "RDY", "SMS DONE", "PB DONE"):
        return "urc"
    if line.startswith("+"):
        return "response" if line.partition(":")[0] == cmd[2:].split("=")[0].rstrip("?") else "unknown"
    return "response" if cmd in ("ATI", "AT+CGMM", "AT+CGMR") else "unknown"


def safe_text(line, kind, cmd):
    # 未识别数据和潜在敏感字段不写入磁盘，也不返回给模型。
    if line.startswith("+CEREG:"):
        fields = r"[0-2], *[0-5]" if kind == "response" else r"[0-5]"
        match = re.fullmatch(r"(\+CEREG: *" + fields + r"),.*", line)
        if match:
            return match[1] + ",[已隐藏]"
    if kind == "response" and (cmd in ("AT+QIACT?", "AT+CGDCONT?") or cmd.startswith("AT+QICSGP=")):
        return safe_data_fields(line, cmd)
    if kind == "unknown" or re.search(r"\d{10,}|password|secret|token|key|account|user", line, re.I):
        return "[已隐藏]"
    if kind == "echo" or line in ("OK", "ERROR", "Quectel", "RING", "RDY", "SMS DONE", "PB DONE"):
        return line
    if re.fullmatch(r"\+(?:CSQ: *\d{1,3}, *\d{1,3}|CGATT: *[01]|CFUN: *\d{1,3}|CEREG: *\d(?:, *\d)?|"
                    r"CPIN: *(?:READY|SIM PIN2?|SIM PUK2?)|CM[ES] ERROR: *\d{1,4})", line):
        return line
    if kind == "response" and cmd == "ATI":
        if find_profile(line):
            return line
        revision = re.fullmatch(r"Revision: *([A-Za-z0-9._-]{2,80})", line, re.I)
        if revision and any(
            revision[1].upper().startswith(name.upper())
            for profile in PROFILES
            for name in [profile["model"], *profile.get("model_aliases", [])]
        ):
            return line
    if kind == "response" and cmd in ("AT+CGMM", "AT+CGMR"):
        # 允许常见的单词式型号及固件标识，仍沿用前面的敏感字段过滤。
        if re.fullmatch(r"(?=[A-Za-z0-9_.-]*\d)[A-Za-z][A-Za-z0-9._-]{1,79}", line):
            return line
    if re.match(r"^\+(?:CEREG|CREG|CGREG|QIURC|CMTI|CGEV|QIND|CPIN|CME ERROR|CMS ERROR):", line):
        return line.partition(":")[0] + ": [已隐藏]"
    return "[已隐藏]"


def safe_data_fields(line, cmd):
    """只保留场景编号、类型、状态和地址是否有效。"""
    prefix, _, tail = line.partition(":")
    try:
        fields = next(csv.reader([tail.strip()], strict=True, skipinitialspace=True))
        if cmd == "AT+QIACT?" and re.fullmatch(r"\d{1,2},[01],[1-3]", ",".join(fields[:3])) and len(fields) >= 3:
            addresses = []
            for field in fields[3:]:
                for value in field.split():
                    address = ipaddress.ip_address(value)
                    if not address.is_unspecified:
                        addresses.append(f"IPv{address.version}")
            return prefix + ": " + ",".join(fields[:3] + ["/".join(sorted(set(addresses))) or "无有效地址"])
        if cmd == "AT+CGDCONT?" and len(fields) >= 3 and re.fullmatch(r"\d{1,2}", fields[0]):
            if fields[1] in ("IP", "IPV6", "IPV4V6", "PPP", "NONIP"):
                return prefix + ": " + ",".join(fields[:2] + ["APN已填写" if fields[2] else "APN为空"])
        if cmd.startswith("AT+QICSGP=") and len(fields) == 5 and fields[0] in ("1", "2", "3"):
            if fields[4] in ("0", "1", "2", "3"):
                return prefix + ": " + ",".join([fields[0], "APN已填写" if fields[1] else "APN为空",
                                                "凭据已填写" if fields[2] or fields[3] else "凭据为空",
                                                fields[4]])
    except (csv.Error, ValueError):
        pass
    return "[已隐藏]"


def interpret(cmd, responses):
    if len(responses) != 1:
        return None
    line = responses[0]
    if cmd == "AT+CEREG?":
        match = re.match(r"^\+CEREG: *[0-2], *([0-5])(?:,|$)", line)
        if match:
            return ["未注册，当前未搜索", "已注册归属网络", "正在尝试附着或搜索",
                    "注册被拒绝", "状态未知", "已注册漫游网络"][int(match[1])]
    if cmd == "AT+CSQ":
        match = re.fullmatch(r"\+CSQ: *(\d+), *\d+", line)
        if match:
            rssi = int(match[1])
            if 1 <= rssi <= 30:
                return f"RSSI {2*rssi-113} dBm"
            return {0:"RSSI ≤ -113 dBm", 31:"RSSI ≥ -51 dBm", 99:"RSSI 未知或不可测"}.get(rssi)
    return None


def exchange(device, cmd, timeout, emit):
    if cmd not in ALLOWED and not re.fullmatch(r"AT\+QICSGP=(?:[1-9]|1[0-5])", cmd):
        raise ValueError("仅允许已审核的只读命令")
    wire = (cmd + "\r").encode("ascii")
    if device.write(wire) != len(wire):
        raise OSError("串口写入不完整")
    emit("tx", wire.decode("ascii"))
    deadline = time.monotonic() + timeout
    buf = bytearray()
    result = {"command": cmd, "status": "timeout", "response": [], "urc": [], "unknown": []}
    while time.monotonic() < deadline:
        byte = device.read(1)
        if not byte:
            continue
        buf.extend(byte)
        if len(buf) > 4096:
            raise OSError("单行超过 4096 字节，请核对串口参数")
        if byte != b"\n":
            continue
        raw = buf.decode("ascii", "replace")
        buf.clear()
        line = raw.strip("\r\n ")
        if not line:
            emit("blank", raw)
            continue
        kind = classify(cmd, line)
        value = safe_text(line, kind, cmd)
        emit(kind, raw if value == line else value)
        if kind == "final":
            result.update(status="ok" if line == "OK" else "error", final=value)
            if line == "OK":
                result["interpretation"] = interpret(cmd, result["response"])
            return result
        if kind != "echo":
            result[kind].append(value)
    emit("timeout", f"未完成行 {len(buf)} 字节")
    return result


def run(port, baud, command, timeout=6.0, *, parity="N", bits=8, stop=1, flow="none"):
    cmd = command.upper()
    if cmd not in ALLOWED:
        raise ValueError("只允许单条已审核的只读命令")
    with session(port, baud, timeout, parity=parity, bits=bits, stop=stop,
                 flow=flow, command=cmd) as (device, emit, log):
        return dict(exchange(device, cmd, timeout, emit), log=log)


@contextmanager
def session(port, baud, timeout, *, parity="N", bits=8, stop=1, flow="none", command=None):
    if not 0.05 <= timeout <= 180 or baud <= 0:
        raise ValueError("波特率必须为正，超时范围为 0.05 到 180 秒")
    with LOCK:
        if port.upper() not in {p["port"].upper() for p in ports()}:
            raise ValueError("未发现指定串口，请重新枚举")
        folder = ROOT / "logs"
        folder.mkdir(exist_ok=True)
        path = folder / (uuid4().hex + ".jsonl")
        with path.open("x", encoding="utf-8") as log:
            def emit(kind, data):
                event = dict(time=datetime.now(timezone.utc).isoformat(), kind=kind, data=data)
                print(json.dumps(event, ensure_ascii=False), file=log, flush=True)

            emit("start", dict(port=port, baud=baud, bits=bits, parity=parity, stop=stop,
                               flow=flow, timeout=timeout, command=command))
            try:
                with serial.Serial(port, baud, bits, parity, stop, timeout=0.05,
                                   write_timeout=timeout, rtscts=flow == "rtscts",
                                   xonxoff=flow == "xonxoff") as device:
                    yield device, emit, path.name
            except OSError as exc:
                emit("exception", type(exc).__name__)
                raise OSError(f"串口操作失败，请检查占用、驱动及参数。日志 {path.name}，{exc}") from exc
