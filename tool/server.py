import os

from mcp.server.fastmcp import FastMCP

from .agent import choose_workflow, investigate, local_summary
from .catalog import lookup
from .serial_at import ports
from .workflow import inspect_module

server = FastMCP("AT Debug")


@server.tool()
def list_ports() -> list[dict]:
    """列出本机串口，不打开设备。"""
    return ports()


@server.tool()
def at_lookup(command: str = "", model: str = "EC800M-CN",
              platform: str = "ASR", firmware: str = "") -> dict:
    """按精确命令形式查询手册依据。固件参数仅作记录，未验证兼容性。"""
    return lookup(command, model, platform, firmware)


@server.tool()
def at_query(command: str, timeout: float = 6.0) -> dict:
    """在预先指定的 AT 口识别型号并执行资料支持的只读查询。"""
    port = os.environ.get("AT_PORT")
    baud = os.environ.get("AT_BAUD")
    if not port or not baud:
        raise ValueError("未启用设备访问，请在服务启动前配置 AT_PORT 和 AT_BAUD")
    result = inspect_module(port, int(baud), command, timeout)
    if "query" in result:
        return dict(result["query"], log=result["log"], reported_model=result["reported_model"])
    return result


@server.tool()
def at_diagnose(port: str, baud: int, command: str = "", timeout: float = 6.0) -> dict:
    """在用户选定的 AT 口读型号及固件，按型号加载资料，可执行一条只读查询。"""
    require_port(port)
    return inspect_module(port, baud, command, timeout)


def allowed_ports():
    allowed = {item.strip().upper() for item in os.getenv("AT_PORTS", "").split(",") if item.strip()}
    if os.getenv("AT_PORT"):
        allowed.add(os.environ["AT_PORT"].upper())
    return allowed


def require_port(port):
    if port.upper() not in allowed_ports():
        raise ValueError("请先由用户在 AT_PORTS 或 AT_PORT 中授权当前 AT 端口")


@server.tool()
def at_investigate(port: str, baud: int, workflow: str, data_path: str = "modem",
                   context_id: int | None = None, timeout: float = 10.0) -> dict:
    """运行已审核的排查流程。workflow 为 identify、registration 或 data，返回步骤及证据。"""
    require_port(port)
    return investigate(port, baud, workflow, data_path, context_id, timeout)


@server.tool()
def at_help(question: str, port: str = "", baud: int | None = None) -> dict:
    """用现场描述发起只读排查，例如「连不上网，帮我看一下」。
    返回实际发出的 AT、脱敏回包、逐步解释和下一步，供聊天界面展示。
    已配置唯一授权 AT 口时可省略 port，默认波特率为 115200。
    """
    workflow = choose_workflow(question)
    allowed = allowed_ports()
    port = port or os.getenv("AT_PORT") or (next(iter(allowed)) if len(allowed) == 1 else "")
    require_port(port)
    path = "ppp" if "PPP" in question.upper() else "modem"
    report = investigate(port, baud if baud is not None else int(os.getenv("AT_BAUD", "115200")),
                         workflow, path)
    return dict(report=report, summary=local_summary(report))


if __name__ == "__main__":
    server.run(transport="stdio")
