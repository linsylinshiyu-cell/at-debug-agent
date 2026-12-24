"""网络注册排查规则，供本地终端和模型共用。"""
import re

from .serial_at import interpret

BASE_QUERIES = ("AT+CPIN?", "AT+CSQ", "AT+CEREG?", "AT+CGATT?")
RESPONSE_FORMS = {
    "AT+CPIN?": r"\+CPIN: *(READY|SIM (?:PIN|PUK)2?)",
    "AT+CSQ": r"\+CSQ: *(\d{1,3}), *(\d{1,3})",
    "AT+CEREG?": r"\+CEREG: *([0-2]), *([0-5])",
    "AT+CGATT?": r"\+CGATT: *([01])",
    "AT+CFUN?": r"\+CFUN: *(\d{1,3})",
}
EPS = {
    "0": ("当前未注册，且未搜索待注册运营商", "结合 AT+CFUN? 确认功能模式。全功能模式下再检查天线与覆盖，复查信号和注册状态。"),
    "1": ("已注册归属网络", "结合分组域附着状态。若业务仍不通，再转查数据连接。"),
    "2": ("当前未注册，正在尝试附着或搜索网络", "等待片刻后复查 AT+CEREG?，持续搜索时检查天线、覆盖和 SIM 的网络支持情况。"),
    "3": ("注册被拒绝，原因尚未确定", "核对 SIM 的业务权限、运营商和漫游条件，再按该固件文档查询拒绝原因。"),
    "4": ("模组报告注册状态未知", "结合 AT+CFUN? 确认功能模式，再复查信号及注册状态。"),
    "5": ("已注册漫游网络", "核对漫游业务权限，再结合分组域附着状态检查数据业务。"),
}
FUNCTION_MODE = {
    "0": ("最小功能模式", "核对设备当前工作模式及应用配置，记录预期模式后再决定是否调整。"),
    "1": ("全功能模式", "如果信号仍不可测或未注册，检查天线连接和覆盖，再复查 AT+CSQ 与 AT+CEREG?。"),
    "3": ("射频接收被禁用", "核对应用为何关闭接收，记录当前模式。"),
    "4": ("射频收发被禁用", "核对应用为何关闭射频，记录当前模式。"),
    "5": ("SIM 被禁用", "核对设备配置，再复查 SIM 状态。"),
}
STOPPED = {
    "no_at_response": ("AT 探测未收到 OK", "串口通信尚未确认", "核对 AT 口、波特率和设备供电。"),
    "model_unidentified": ("没有可识别的型号回包", "型号当前无法确定", "核对铭牌和固件手册，确认该固件的型号查询格式。"),
    "model_not_in_catalog": ("型号回包未匹配本地资料", "当前没有已审核的诊断命令配置", "根据该型号与固件的手册补充资料。"),
    "probe_timeout": ("固件查询超时", "前一条命令可能仍在执行", "核对串口和固件，重新建立连接再查。"),
}


def query_evidence(command, result):
    """只提取手册定义、适合展示的回包字段。"""
    evidence = {"status": result["status"]}
    responses = result.get("response", [])
    if result["status"] == "ok" and len(responses) == 1:
        line = responses[0]
        if command == "AT+CEREG?":
            line = line.removesuffix(",[已隐藏]")
        if re.fullmatch(RESPONSE_FORMS[command], line):
            evidence["response"] = line
    final = result.get("final", "")
    if re.fullmatch(r"ERROR|\+CM[ES] ERROR: *\d{1,4}", final):
        evidence["error"] = final
    return evidence


def needs_function_mode(queries):
    sim = query_evidence("AT+CPIN?", queries.get("AT+CPIN?", {"status": "missing"}))
    registration = query_evidence("AT+CEREG?", queries.get("AT+CEREG?", {"status": "missing"}))
    match = re.fullmatch(RESPONSE_FORMS["AT+CEREG?"], registration.get("response", ""))
    return sim.get("response", "").split(":")[-1].strip() == "READY" and bool(match and match[2] in ("0", "4"))


def interpret_query(command, evidence):
    line = evidence.get("response")
    if not line:
        if evidence["status"] == "timeout":
            return "等待终止结果超时", "这次查询无完整结果", "停止后续串口发送。检查端口及设备，重新连接后复测。"
        if evidence["status"] == "error":
            return evidence.get("error", "命令返回错误"), "本次查询失败，设备状态仍未知", "结合型号、固件和手册错误码复核命令支持情况。"
        return "未取得可解释的数据字段", "无法从本次回包判断状态", "查看本地脱敏日志，核对回包格式与固件文档。"

    fields = re.fullmatch(RESPONSE_FORMS[command], line).groups()
    value = fields[0]
    if command == "AT+CPIN?":
        if value == "READY":
            return line, "当前没有等待输入的 SIM 密码", "继续检查信号和 EPS 注册。"
        return line, f"模组正在等待 {value}", "先按 SIM 卡管理流程核对锁定状态，避免尝试未知密码。"
    if command == "AT+CSQ":
        signal = interpret(command, [line])
        if value in ("99", "199"):
            return line, "信号未知或不可测", "结合功能模式和注册状态检查，核对 LTE 天线连接和覆盖。"
        if signal:
            return line, f"{signal}，这是接收信号强度读数", "结合 EPS 注册状态判断是否入网。"
        return line, "当前读数超出流程使用的常规 RSSI 范围", "按手册核对制式及扩展值，再结合注册状态。"
    if command == "AT+CEREG?":
        return line, *EPS[fields[1]]
    if command == "AT+CGATT?":
        if value == "1":
            return line, "已分组域附着", "如果业务仍不通，再按型号资料查 PDP 上下文和 IP。"
        return line, "当前未分组域附着", "先核对 EPS 注册；如果已注册但持续未附着，再查 SIM 数据业务权限和运营商条件。"
    return line, *FUNCTION_MODE.get(value, ("该功能模式暂无对应规则", "按当前型号和固件手册核对模式定义。"))


def registration_steps(report):
    """根据实际执行状态生成有证据的排查步骤。"""
    if report["status"] in STOPPED:
        observed, assessment, next_check = STOPPED[report["status"]]
        return [dict(step="设备识别", observed=observed, assessment=assessment, next_check=next_check)]
    profile = report.get("profile", {})
    commands = profile.get("commands", {})
    queries = report.get("queries", {})
    plan = list(BASE_QUERIES)
    if "AT+CFUN?" in queries or needs_function_mode(queries):
        plan.append("AT+CFUN?")
    steps = []
    for command in plan:
        entry = commands.get(command)
        if command in queries:
            observed, assessment, next_check = interpret_query(command, query_evidence(command, queries[command]))
        elif report["status"] == "query_timeout" and entry:
            observed, assessment, next_check = (
                "前序查询超时，本项未执行", "当前状态未知", "恢复串口通信后重跑排查流程。")
        else:
            observed, assessment, next_check = (
                "当前型号没有可执行的查询条目", "当前状态未知", "按该型号及固件手册核对对应命令。")
        step = dict(step=command, observed=observed, assessment=assessment, next_check=next_check)
        if entry:
            step["reference"] = dict(version=profile["version"], pdf_page=entry["pdf_page"])
            if "status_pdf_page" in entry:
                step["reference"]["status_pdf_page"] = entry["status_pdf_page"]
        steps.append(step)
    return steps
