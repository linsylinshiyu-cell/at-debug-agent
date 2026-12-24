from .catalog import find_profile
from .network import BASE_QUERIES, needs_function_mode, query_evidence, registration_steps
from .serial_at import ALLOWED, exchange, session


def identity_value(result):
    values = result["response"]
    if result["status"] == "ok" and len(values) == 1 and values[0] != "[已隐藏]":
        return values[0]
    return None


def inspect_module(port, baud, command="", timeout=6.0, *, probe_timeout=6.0,
                   network=False, data_path=None, context_id=None, **settings):
    """在同一次串口连接内识别设备，再按型号资料决定能否执行查询。"""
    command = command.upper()
    if command and command not in ALLOWED:
        raise ValueError("仅允许已审核的只读命令")
    if command and network:
        raise ValueError("请选择单条查询或网络诊断")
    if not 0.05 <= probe_timeout <= 180:
        raise ValueError("识别超时范围为 0.05 到 180 秒")
    with session(port, baud, timeout, command=command or None, **settings) as (device, emit, log):
        result = dict(port=port, baud=baud, status="no_at_response", log=log, probes={})
        probes = result["probes"]
        for probe in ("AT", "AT+CGMM", "AT+CGMR"):
            probes[probe] = exchange(device, probe, probe_timeout, emit)
            if probe == "AT" and probes[probe]["status"] != "ok":
                return result
            if probe == "AT+CGMM":
                result.update(status="model_unidentified", reported_model=identity_value(probes[probe]))
                if not result["reported_model"]:
                    return result
        firmware = identity_value(probes["AT+CGMR"])
        result["reported_firmware"] = firmware
        profile = find_profile(result["reported_model"])
        if profile is None:
            result["status"] = "model_not_in_catalog"
            return result
        commands = {cmd: entry for cmd, entry in profile["commands"].items() if cmd in ALLOWED}
        result.update(status="identified", profile=dict(profile, commands=commands))
        if network or data_path:
            if probes["AT+CGMR"]["status"] == "timeout":
                result["status"] = "probe_timeout"
                return result
            result["queries"] = {}
            for query_command in BASE_QUERIES:
                if query_command not in commands:
                    continue
                query = exchange(device, query_command, timeout, emit)
                result["queries"][query_command] = query
                if query["status"] == "timeout":
                    result["status"] = "query_timeout"
                    break
            if (result["status"] == "identified" and "AT+CFUN?" in commands
                    and needs_function_mode(result["queries"])):
                query = exchange(device, "AT+CFUN?", timeout, emit)
                result["queries"]["AT+CFUN?"] = query
                if query["status"] == "timeout":
                    result["status"] = "query_timeout"
            if data_path and result["status"] == "identified":
                collect_data(device, emit, result, profile, data_path, context_id, timeout)
            return result
        if command:
            if command not in commands:
                result["status"] = "command_not_in_profile"
            elif probes["AT+CGMR"]["status"] == "timeout":
                result["status"] = "probe_timeout"
            else:
                query = probes.get(command) or exchange(device, command, timeout, emit)
                result.update(status=query["status"], query=query)
        return result


def network_registration(port, baud, **settings):
    report = inspect_module(port, baud, network=True, **settings)
    return dict(report, workflow="network-registration", steps=registration_steps(report))


def collect_data(device, emit, result, profile, data_path, context_id, timeout):
    queries = result["queries"]
    result["profile"]["data_entries"] = {
        command: profile["commands"][command] for command in ("AT+QICSGP=<contextID>",)
        if command in profile["commands"]
    }
    registration = query_evidence("AT+CEREG?", queries.get("AT+CEREG?", {"status": "missing"}))
    attachment = query_evidence("AT+CGATT?", queries.get("AT+CGATT?", {"status": "missing"}))
    registered = registration.get("response", "").rsplit(",", 1)[-1].strip() in ("1", "5")
    attached = attachment.get("response", "").partition(":")[2].strip() == "1"
    if not (registered and attached):
        return
    command = "AT+QIACT?" if data_path == "modem" else "AT+CGDCONT?"
    if command not in profile["commands"]:
        return
    result["data_queries"] = {command: exchange(device, command, timeout, emit)}
    query = result["data_queries"][command]
    if query["status"] == "timeout":
        result["status"] = "query_timeout"
        return
    if (data_path == "modem" and context_id is not None and query["status"] == "ok"
            and all(line.startswith("+QIACT: ") for line in query["response"])
            and not any(line.startswith(f"+QIACT: {context_id},1,") and "IPv" in line
                        for line in query["response"])
            and "AT+QICSGP=<contextID>" in profile["commands"]):
        command = f"AT+QICSGP={context_id}"
        result["data_queries"][command] = exchange(device, command, timeout, emit)
        if result["data_queries"][command]["status"] == "timeout":
            result["status"] = "query_timeout"
