"""AT 排障 Agent 的流程入口，与界面及模型客户端分开。"""
import json
import re

from .catalog import KNOWLEDGE
from .model_api import complete, model_config
from .network import registration_steps
from .workflow import inspect_module


WORKFLOWS = {
    "identify": "AT 通信与模组识别",
    "registration": "SIM、信号与网络注册",
    "data": "已入网但没有数据连接",
}


def choose_workflow(question, previous=None):
    """先识别明确的请求，再判断是否在追问已有证据。"""
    question = question.strip()
    if not question or len(question) > 1500:
        raise ValueError("请输入 1 到 1500 字符的问题")
    refresh = re.search(r"重新|复测|再查|再测|现在.*(查|测)|recheck|retry", question, re.I)
    if previous and not refresh and re.search(r"什么意思|为什么|原因|下一步|怎么处理|怎么解决|怎么理解", question):
        return None
    if re.search(r"\b(APN|PDP|PPP|QIACT|QICSGP)\b|已注册|已入网|已附着|数据连接|拿不到.?IP|拨号|内置.?TCP", question, re.I):
        return "data"
    if re.search(r"型号|固件|串口|模组识别|波特率|\bAT\b.*(没|无).*(回复|回包|响应)", question, re.I):
        return "identify"
    if re.search(r"上网|连网|联网|入网|注册|网络|信号|掉线|没网|SIM|network|signal|internet", question, re.I):
        return "registration"
    if previous:
        return previous["workflow"] if refresh else None
    raise ValueError("可以描述你要排查的现象，例如「连不上网，帮我看一下」或「AT 没有回包」。")


def resolve_port(available, requested=""):
    if requested:
        if any(item["port"].upper() == requested.upper() for item in available):
            return requested.upper()
        raise ValueError("当前串口已变化，请刷新后重新选择。")
    candidates = [item["port"] for item in available if re.search(r"\bAT\s+Port\b|AT\s*串口", item["description"], re.I)]
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError("请在连接设置中选择已确认的 AT 串口。")


def local_summary(report):
    if not report:
        return "当前没有可复用的设备回包。"
    steps = {item["step"]: item for item in report["steps"]}
    if report["status"] == "identified":
        if report["workflow"] == "registration" and {"AT+CEREG?", "AT+CGATT?"} <= steps.keys():
            registration = steps["AT+CEREG?"]
            attachment = steps["AT+CGATT?"]
            if registration["assessment"].startswith("已注册") and attachment["assessment"] == "已分组域附着":
                follow_up = "如果业务仍不通，告诉我用的是模组内置 TCP/IP 还是主机 PPP，我再查数据连接。"
            else:
                follow_up = registration["next_check"]
                for name in ("AT+CPIN?", "AT+CFUN?"):
                    item = steps.get(name)
                    if item and item["assessment"] not in ("当前没有等待输入的 SIM 密码", "全功能模式"):
                        follow_up = item["next_check"]
                        break
            return registration["assessment"] + "，" + attachment["assessment"] + "。" + follow_up
        if report["workflow"] == "identify":
            return f"AT 通道可用。模组报告型号 {report['model']}，固件 {report['firmware'] or '尚未识别'}。"
    if report["steps"]:
        item = report["steps"][-1]
        return item["assessment"] + "。" + item["next_check"]
    return "本次没有取得可判断的串口证据，请核对端口后重新排查。"


def reply_lines(result):
    if result["status"] == "timeout":
        return [*result["response"], "超时，未收到终止回包"]
    return [*result["response"], result.get("final", "未收到终止回包")]


def matching_cases(steps):
    cases_path = KNOWLEDGE / "cases" / "at-diagnostics.json"
    if not cases_path.is_file():
        return []
    cases = json.loads(cases_path.read_text("utf-8"))
    return [
        {key: case[key] for key in ("title", "scope", "finding", "url")}
        for case in cases
        if any(item["step"] == case["step"] and case["observed"] in item["observed"]
               for item in steps)
    ][:4]


def step(command, purpose, observed, assessment, next_check, **extra):
    return dict(step=command, purpose=purpose, observed=observed,
                assessment=assessment, next_check=next_check, **extra)


def identify_steps(report):
    steps = []
    items = (
        ("AT", "确认 AT 通道", "通道可用", "核对 AT 口、供电、串口设置和占用情况。", 15),
        ("AT+CGMM", "读取模组型号", "已读取设备报告的型号", "核对铭牌及该固件的型号查询方式。", 21),
        ("AT+CGMR", "读取固件版本", "已读取设备报告的固件", "核对串口和版本查询回包，确认该固件适用资料。", 21),
    )
    profile = report.get("profile", {})
    for command, purpose, assessment, recovery, page in items:
        result = report["probes"].get(command)
        if result is None:
            break
        ref = dict(reference=dict(source=profile.get("source"), version=profile.get("version"), pdf_page=page)) if profile else {}
        if result["status"] == "ok" and (command == "AT" or any(
                line != "[已隐藏]" for line in result["response"])):
            steps.append(step(command, purpose, " / ".join([*result["response"], "OK"]),
                              assessment, "结合后续步骤和本地型号资料核对。",
                              sent=command, replies=reply_lines(result), **ref))
        else:
            observed = result.get("final") or ("超时" if result["status"] == "timeout" else "未识别的回包")
            steps.append(step(command, purpose, observed, "本项未确认", recovery,
                              sent=command, replies=reply_lines(result), **ref))
    if report["status"] == "model_not_in_catalog":
        steps.append(step("型号匹配", "核对适用资料", "知识库未收录回包型号",
                          "设备命令支持待核实", "加入该型号和固件的手册后再执行功能查询。"))
    return steps


def data_steps(report, path, context_id):
    queries = report.get("data_queries", {})
    if not queries:
        return [step("数据连接", "确认数据链路前置条件", "未取得数据查询结果",
                     "本次无法判断数据连接",
                     "先确认 EPS 注册、分组域附着及型号命令支持，再重跑。PPP 正在占用端口时使用主机日志。")]
    steps = []
    for command, result in queries.items():
        response = result["response"]
        observed = " / ".join([*response, result.get("final", result["status"])])
        if result["status"] != "ok" or "[已隐藏]" in response:
            assessment = "查询失败或字段无法解析，当前状态待确认"
            next_check = "保留本地日志，核对固件支持、回包格式和串口状态。"
        elif command == "AT+QIACT?":
            target = next((line for line in response if line.startswith(f"+QIACT: {context_id},")), None)
            if context_id is None:
                assessment = "已读取活动场景，业务场景编号尚未确认"
                next_check = "从业务配置确认场景编号，再匹配该场景的状态和地址。"
            elif target and target.startswith(f"+QIACT: {context_id},1,") and "IPv" in target:
                assessment = "目标场景已激活且取得地址"
                next_check = "业务仍不通时，转 DNS、Socket 或业务协议排查。"
            else:
                assessment = "本次未看到目标场景已激活并取得有效地址"
                next_check = "结合场景配置，核对 APN、协议类型和鉴权要求。"
        elif command == "AT+CGDCONT?":
            assessment = "已查询模组侧上下文，PPP 协商结果待确认"
            next_check = "从主机拨号日志检查 CONNECT、LCP、鉴权、IPCP 和分配地址。"
        else:
            assessment = "已读取场景配置字段是否填写和鉴权方式，正确性待对照"
            next_check = "在授权环境核对实际 APN 和鉴权配置与运营商要求。"
        entry_key = "AT+QICSGP=<contextID>" if command.startswith("AT+QICSGP=") else command
        profile = report["profile"]
        entry = profile["commands"].get(entry_key) or profile.get("data_entries", {}).get(entry_key, {})
        reference = dict(source=entry.get("source", profile["source"]),
                         version=entry.get("version", profile["version"]), pdf_page=entry.get("pdf_page"))
        steps.append(step(command, entry.get("purpose", "查询数据连接状态"),
                          observed, assessment, next_check, reference=reference,
                          sent=command, replies=reply_lines(result)))
    return steps


def investigate(port, baud, workflow, data_path="modem", context_id=None, timeout=10.0):
    if workflow not in WORKFLOWS:
        raise ValueError("请选择已有的排查流程")
    if data_path not in ("modem", "ppp"):
        raise ValueError("数据路径须为模组内置 TCP/IP 或主机 PPP")
    if context_id is not None and (type(context_id) is not int or not 1 <= context_id <= 15):
        raise ValueError("场景编号须为 1 到 15 的整数")
    raw = inspect_module(port, baud, timeout=timeout, network=workflow == "registration",
                         data_path=data_path if workflow == "data" else None, context_id=context_id)
    steps = identify_steps(raw)
    if workflow != "identify" and raw["status"] not in ("no_at_response", "model_unidentified", "model_not_in_catalog"):
        profile = raw.get("profile", {})
        entries = profile.get("commands", {})
        for item in registration_steps(raw):
            item["purpose"] = entries.get(item["step"], {}).get("purpose", "确认网络状态")
            if "reference" in item:
                item["reference"]["source"] = profile.get("source")
            query = raw.get("queries", {}).get(item["step"])
            if query:
                item["sent"] = item["step"]
                item["replies"] = reply_lines(query)
            steps.append(item)
        if workflow == "data":
            steps.extend(data_steps(raw, data_path, context_id))
    return dict(workflow=workflow, title=WORKFLOWS[workflow], status=raw["status"], port=port,
                model=raw.get("reported_model"), firmware=raw.get("reported_firmware"),
                log=raw["log"], steps=steps, cases=matching_cases(steps))


def agent_messages(question, report=None, history=()):
    if not question.strip() or len(question) > 1500:
        raise ValueError("请输入 1 到 1500 字符的问题")
    inputs = [dict(role="system", content=(
        "你是模组排障助手。中文回答，按已确认、可能原因、下一步、资料依据组织。"
        "把诊断结果当作证据，只引用给定资料；说明哪些结论仍待验证。"
        "你只能分析，不能发 AT 指令或改变配置，不得声称执行过其他操作。"
        "如果没有设备证据，先说明应如何取证。"))]
    inputs.extend(history)
    if report:
        # 型号和固件回包、物理端口以及日志位置留在本机。
        steps = [item for item in report["steps"] if item["step"] not in ("AT+CGMM", "AT+CGMR")]
        inputs.append(dict(role="user", content=json.dumps(
            {"工作流": report["title"], "步骤": steps, "参考案例": report.get("cases", [])}, ensure_ascii=False)))
    inputs.append(dict(role="user", content=question))
    return inputs


def answer(messages):
    url, model, key = model_config()
    return complete(url, model, key, messages, 700)
