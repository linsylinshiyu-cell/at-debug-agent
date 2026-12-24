"""可替换的 Chat Completions 适配器。"""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def model_config():
    url = os.getenv("AT_MODEL_URL", "").strip()
    model = os.getenv("AT_MODEL_NAME", "").strip()
    key = os.getenv("AT_MODEL_API_KEY", "").strip()
    if not url or not model or not key:
        raise ValueError("请设置 AT_MODEL_URL、AT_MODEL_NAME 和 AT_MODEL_API_KEY")
    target = urlsplit(url)
    if (target.scheme != "https" or not target.hostname or target.username is not None
            or target.query or target.fragment):
        raise ValueError("AT_MODEL_URL 必须是无凭据、查询参数或片段的 HTTPS 完整请求地址")
    if any(char.isspace() for char in key):
        raise ValueError("API Key 中包含空白字符，请检查环境变量")
    return url, model, key


def complete(url, model, key, messages, max_tokens):
    payload = json.dumps(dict(model=model, messages=messages, max_tokens=max_tokens)).encode("utf-8")
    request = Request(url, data=payload, headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }, method="POST")
    try:
        with build_opener(RejectRedirects()).open(request, timeout=45) as response:
            raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("模型响应超过 1 MB")
        data = json.loads(raw)
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except HTTPError as exc:
        exc.close()
        raise OSError(f"公司模型网关返回 HTTP {exc.code}，请核对网关配置、模型权限或额度") from None
    except (URLError, OSError):
        raise OSError("模型请求连接或读取失败，请检查公司网络、代理和网关状态") from None
    except (KeyError, IndexError, TypeError, UnicodeError, json.JSONDecodeError):
        raise ValueError("未收到兼容的 Chat Completions 响应") from None
    if not isinstance(content, str) or not content.strip():
        raise ValueError("模型未返回可显示的文本，请检查所选模型和输出上限")
    usage = data.get("usage")
    counts = {field: usage[field] for field in ("prompt_tokens", "completion_tokens", "total_tokens")
              if isinstance(usage, dict) and type(usage.get(field)) is int}
    return dict(text=content, usage=counts, truncated=choice.get("finish_reason") == "length")
