"""将本机诊断结果转成可预览的模型输入。"""
import json
from .network import RESPONSE_FORMS, query_evidence


def analysis_messages(report, question):
    profile = report.get("profile", {})
    summary = dict(status=report["status"], model=profile.get("model"),
                   probes={command: result["status"] for command, result in report["probes"].items()},
                   queries={}, steps=report.get("steps", []))
    for command, result in report.get("queries", {}).items():
        if command not in RESPONSE_FORMS:
            continue
        evidence = query_evidence(command, result)
        entry = profile.get("commands", {}).get(command)
        if entry:
            evidence["reference"] = dict(version=profile["version"], pdf_page=entry["pdf_page"])
        summary["queries"][command] = evidence
    return [
        {"role": "system", "content": (
            "你是蜂窝模组 AT 调试助手。请用中文解释给定的本地诊断结果，"
            "沿用工作流给出的观测、判断和下一步检查。缺少证据时说明无法判断。"
            "不得声称执行过额外命令，不要输出修改配置的操作。"
        )},
        {"role": "user", "content": json.dumps(dict(question=question, diagnosis=summary), ensure_ascii=False)},
    ]
