## AT Log Studio v1.7.0

- [Windows x64 独立版](distributions/1.7.0/ATLogStudio-1.7.0-Windows-x64.zip)
- [Python 源码版](distributions/1.7.0/ATLogStudio-1.7.0-Python.zip)
- [AT_CMD Skill](skills/AT_CMD.zip)
- [SHA-256 校验值](distributions/1.7.0/SHA256SUMS.txt)

在 VS Code 的 Codex 面板打开「Codex 设置 → 打开 config.toml」，填入实际解压路径。

```toml
[mcp_servers.at_log_studio]
command = 'D:\Tools\ATLogStudio\ATLogMCP.exe'
```

打开 AT Log Studio 并勾选「启用 MCP」。在 Codex 新会话中用 log_status 查询串口状态，用 log_read 读取日志。

通过 log_at_execute 提交多步 AT 任务，并用 log_at_result 查看执行证据。支持等待提示符、定长收发、异步上报、按回包条件分支，以及原 COM 口重启恢复。TCP 单向发送可通过 tcp_ack_only 核对确认字节数。详见 [通用执行与工况](skills/at-cmd/references/mcp-execution.md)。


# AT 排障 Agent

连接移远 4G 模组，在 WorkBuddy 对话里执行只读 AT 排查。三条工作流覆盖 AT 通信与型号识别、SIM 与网络注册、PDP 数据连接。每一步都会返回发送的指令、脱敏回包、判断和下一步。

## 在 Windows 上准备

安装 Python 3.10 和模组 USB 驱动。把仓库解压到 `D:\AT-Agent` 或自己的目录，然后在该目录打开 PowerShell。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m tool ports
```

记下设备管理器中明确标识为 AT Port 的 COM 号。不要把诊断口或 Modem 口当成 AT 口。

## 在 WorkBuddy 中接入

在 WorkBuddy 打开「专家·技能·连接器 → 连接器 → 自定义连接器 → 配置 MCP」，加入下面的配置。把路径和示例 COM6 改为本机值。已有其他 MCP 时，只合并 `at-agent` 条目。[腾讯云 WorkBuddy 配置说明](https://cloud.tencent.com/document/product/409/134704#step2)

```json
{
  "mcpServers": {
    "at-agent": {
      "command": "D:/AT-Agent/.venv/Scripts/python.exe",
      "args": ["-m", "tool.server"],
      "env": {
        "PYTHONPATH": "D:/AT-Agent",
        "PYTHONUTF8": "1",
        "AT_PORTS": "COM6"
      }
    }
  }
}
```

连接器列出 `at_help` 后，在聊天里发送：

> 调用 at_help，帮我看一下模组为什么连不上网。请列出实际发送的 AT、模组回包、每步判断和下一步。

WorkBuddy 使用已有的模型配置。连接器在接板电脑上启动本地 Python 进程。只授权一个 AT 口时可在提问中省略端口。MCP 接口已做本机握手验证，WorkBuddy 客户端需首次联调。

## 在浏览器里试用

在项目目录运行 `.\.venv\Scripts\python.exe -m tool.web_agent`，浏览器打开 [本机聊天页](http://127.0.0.1:8765)。未配置模型时，页面可运行规则排查。独立网页的可选模型配置项为 `AT_MODEL_URL`、`AT_MODEL_NAME`、`AT_MODEL_API_KEY`，采用 HTTPS Chat Completions。

`knowledge/` 包含指令索引和案例。工具通过该目录运行，原始厂商 PDF 可以按授权另行配置。实际支持情况以型号、固件和实测为准。
