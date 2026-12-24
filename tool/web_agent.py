"""仅监听本机的 Agent 浏览器入口。"""
import argparse
import json
import secrets
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from .agent import WORKFLOWS, agent_messages, answer, choose_workflow, investigate, local_summary, resolve_port
from .model_api import model_config
from .serial_at import ports

ASSETS = Path(__file__).with_name("web")
ASSET_TYPES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
               "/style.css": ("style.css", "text/css")}
STATE = OrderedDict()
TOKEN = secrets.token_urlsafe(24)
OPERATION = Lock()


def recent_session(session_id):
    session = STATE.get(session_id)
    if session is None:
        raise ValueError("当前会话已失效，请重新运行排查")
    return session


def new_session(report):
    session_id = secrets.token_urlsafe(18)
    STATE[session_id] = dict(report=report, history=[])
    if len(STATE) > 16:
        STATE.popitem(last=False)
    return session_id


def ask_device(body):
    question = body.get("question")
    if not isinstance(question, str):
        raise ValueError("请输入问题")
    session_id = body.get("session")
    old = recent_session(session_id) if session_id else None
    previous = old["report"] if old else None
    workflow = choose_workflow(question, previous)
    report = previous
    if workflow is not None:
        requested, baud = body.get("port", ""), body.get("baud", 115200)
        if not isinstance(requested, str) or type(baud) is not int or baud <= 0:
            raise ValueError("串口及波特率格式无效")
        port = resolve_port(ports(), requested)
        path = "ppp" if "PPP" in question.upper() else "modem"
        report = investigate(port, baud, workflow, path)
        session_id = new_session(report)
    session = recent_session(session_id)
    result = dict(session=session_id, report=report if workflow is not None else None,
                  summary=local_summary(report), model=None)
    if body.get("use_model") is True:
        try:
            messages = agent_messages(question, report, session["history"])
            result["model"] = answer(messages)
            session["history"] = [*session["history"], dict(role="user", content=question),
                                  dict(role="assistant", content=result["model"]["text"][:4000])][-4:]
        except (ValueError, OSError) as exc:
            result["model_error"] = str(exc)
    return result


class Handler(BaseHTTPRequestHandler):
    timeout = 8

    @property
    def host(self):
        return f"127.0.0.1:{self.server.server_port}"

    def send_body(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, status=200):
        self.send_body(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json")

    def do_GET(self):
        if self.headers.get("Host") != self.host:
            self.send_json({"error": "请从本机地址访问"}, 403)
            return
        if self.path == "/api/status":
            try:
                _, model, _ = model_config()
            except ValueError:
                model = None
            self.send_json(dict(model=model, workflows=WORKFLOWS, ports=ports(), token=TOKEN))
        elif self.path in ASSET_TYPES:
            name, mime = ASSET_TYPES[self.path]
            self.send_body(200, (ASSETS / name).read_bytes(), mime)
        else:
            self.send_json({"error": "页面不存在"}, 404)

    def do_POST(self):
        if (self.headers.get("Host") != self.host or self.headers.get("Origin") != f"http://{self.host}"
                or not secrets.compare_digest(self.headers.get("X-AT-Session", "").encode(), TOKEN.encode())):
            self.send_json({"error": "请求来源无效，请重新打开本机页面"}, 403)
            return
        if not OPERATION.acquire(blocking=False):
            self.send_json({"error": "另一项操作正在执行，请稍后再试"}, 409)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192 or self.headers.get_content_type() != "application/json":
                raise ValueError("请求格式无效")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("请求格式无效")
            if self.path == "/api/run":
                port, baud = body["port"], body["baud"]
                if not isinstance(port, str) or type(baud) is not int or baud <= 0:
                    raise ValueError("请选择串口并填写有效波特率")
                result = investigate(port, baud, body["workflow"],
                                     body.get("data_path", "modem"), body.get("context_id"))
                session_id = new_session(result)
                self.send_json(dict(report=result, session=session_id))
            elif self.path == "/api/ask":
                self.send_json(ask_device(body))
            elif self.path == "/api/chat":
                session = recent_session(body["session"])
                question = body["question"]
                if not isinstance(question, str):
                    raise ValueError("请输入问题")
                messages = agent_messages(question, session["report"], session["history"])
                result = answer(messages)
                session["history"] = [*session["history"], dict(role="user", content=question),
                                      dict(role="assistant", content=result["text"][:4000])][-4:]
                self.send_json(result)
            elif self.path == "/api/preview":
                session = recent_session(body["session"])
                question = body["question"]
                if not isinstance(question, str):
                    raise ValueError("请输入问题")
                self.send_json({"messages": agent_messages(question, session["report"], session["history"])})
            else:
                self.send_json({"error": "接口不存在"}, 404)
        except (ValueError, KeyError, TypeError) as exc:
            self.send_json({"error": str(exc)}, 400)
        except OSError as exc:
            self.send_json({"error": str(exc)}, 502)
        finally:
            OPERATION.release()


def main():
    parser = argparse.ArgumentParser(description="启动本机 AT 排障 Agent")
    parser.add_argument("--http-port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.http_port), Handler) as server:
        print(f"AT 排障 Agent  ·  http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
