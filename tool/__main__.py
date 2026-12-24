import argparse
import json
import sys

from .catalog import lookup
from .model_analysis import analysis_messages
from .model_api import complete, model_config
from .serial_at import ports, run
from .workflow import inspect_module, network_registration


def select_port(port):
    available = ports()
    if not available:
        raise ValueError("未扫描到串口")
    if port is None:
        for index, item in enumerate(available, 1):
            print(f"{index}. {item['port']}  {item['description']}", file=sys.stderr)
        try:
            selected = int(input("请输入已确认的 AT 串口序号 > "))
        except (EOFError, ValueError) as exc:
            raise ValueError("请指定有效的串口序号或使用 --port") from exc
        if not 1 <= selected <= len(available):
            raise ValueError("串口序号超出范围")
        port = available[selected - 1]["port"]
    return port


def diagnose(port, baud, **settings):
    return inspect_module(select_port(port), baud, **settings)


def network_report(port, baud, **settings):
    return network_registration(select_port(port), baud, **settings)


def network_diagnose(port, baud, **settings):
    report = network_report(port, baud, **settings)
    return {key: report.get(key) for key in (
        "workflow", "status", "port", "reported_model", "reported_firmware", "steps", "log"
    )}


def assist(question, submit, max_tokens, **settings):
    if not question.strip() or len(question) > 1000:
        raise ValueError("问题长度须为 1 到 1000 字符")
    if not 128 <= max_tokens <= 4096:
        raise ValueError("输出 token 上限须为 128 到 4096")
    config = model_config() if submit else None
    report = network_report(**settings)
    messages = analysis_messages(report, question)
    result = dict(status=report["status"], log=report["log"], api_called=False,
                  reported_model=report.get("reported_model"),
                  reported_firmware=report.get("reported_firmware"))
    if config is None:
        return dict(result, preview=messages)

    url, model, key = config
    print(json.dumps(dict(destination=url, model=model, max_tokens=max_tokens, messages=messages),
                     ensure_ascii=False, indent=2))
    try:
        answer = input("输入 SEND 发送这一次模型请求 > ")
    except EOFError:
        answer = ""
    if answer != "SEND":
        return dict(result, submission="cancelled")
    return dict(result, api_called=True, analysis=complete(url, model, key, messages, max_tokens))


def add_serial_options(parser):
    parser.add_argument("--port", help="已确认的 AT 串口，省略时从扫描结果选择")
    parser.add_argument("--baud", required=True, type=int)
    parser.add_argument("--timeout", type=float, default=6)
    parser.add_argument("--bits", type=int, choices=[5, 6, 7, 8], default=8)
    parser.add_argument("--parity", choices=list("NEOMS"), default="N")
    parser.add_argument("--stop", type=float, choices=[1, 1.5, 2], default=1)
    parser.add_argument("--flow", choices=["none", "rtscts", "xonxoff"], default="none")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="AT 智能调试工具 · 只读预览版")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("ports", help="枚举串口")
    query = actions.add_parser("lookup", help="查询命令依据")
    query.add_argument("command", nargs="?", default="")
    query.add_argument("--model", default="EC800M-CN")
    query.add_argument("--platform", default="ASR")
    query.add_argument("--firmware", default="")
    send = actions.add_parser("send", help="在已确认的 AT 口执行单条查询")
    send.add_argument("command")
    send.add_argument("--port", required=True)
    send.add_argument("--baud", required=True, type=int)
    send.add_argument("--timeout", type=float, default=6)
    send.add_argument("--bits", type=int, choices=[5,6,7,8], default=8)
    send.add_argument("--parity", choices=list("NEOMS"), default="N")
    send.add_argument("--stop", type=float, choices=[1,1.5,2], default=1)
    send.add_argument("--flow", choices=["none","rtscts","xonxoff"], default="none")
    workflow = actions.add_parser("diagnose", help="扫描串口、识别模组并按型号查询")
    workflow.add_argument("command", nargs="?", default="")
    add_serial_options(workflow)
    network = actions.add_parser("network", help="离线运行网络注册排查")
    add_serial_options(network)
    assistant = actions.add_parser("assist", help="执行本地网络诊断并预览模型输入")
    assistant.add_argument("question", nargs="?", default="请分析模组的网络注册状态")
    assistant.add_argument("--send", dest="submit", action="store_true", help="预览并确认后调用公司模型 API")
    assistant.add_argument("--max-tokens", type=int, default=600)
    add_serial_options(assistant)
    args = vars(parser.parse_args())
    action = args.pop("action")
    try:
        result = {"ports": ports, "lookup": lookup, "send": run,
                  "diagnose": diagnose, "network": network_diagnose, "assist": assist}[action](**args)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if action in ("diagnose", "network", "assist"):
        return int(result["status"] not in ("identified", "ok"))
    return int(action == "send" and result["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
