from ..tool_func import registry
import json,subprocess,os
from pathlib import Path
from resource import config
BLOCKED_COMMANDS = ["del","rd","format","diskpart", "reg delete","taskkill","shutdown"]
TERMINAL_CWD = Path(__file__).resolve().parent.parent.parent/"test"  # 项目根目录

def handle_terminal(args, **kwargs):
    command = args.get("command", "")

    for blocked in BLOCKED_COMMANDS:
        if blocked in command:
            return json.dumps({"错误": f"被拦截: {blocked}"})

    TERMINAL_CWD.mkdir(exist_ok=True)     # 确保 test/ 存在

    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            timeout=30,
            text=True, 
            encoding="utf-8", 
            errors="replace",
            cwd = str(TERMINAL_CWD)
        )
        output = result.stdout + result.stderr
        return output[:10000] if output else "(无输出)"
    except subprocess.TimeoutExpired:
        return "(命令30s后超时)"
    except Exception as exc:
        return f"(错误: {exc})"


registry.register(
    name="terminal",
    toolset="terminal",
    Executable_Role=(config.ROLE_MAIN,config.ROLE_EXPERT),
    schema={
        "name": "terminal",
        "description": (
            "在 Windows 11 的 cmd.exe 中执行单条命令并返回输出。"
            "使用约定：1) 这是 Windows 不是 Linux，不要用 ls/head/grep/rm，"
            "对应使用 dir/findstr/del；2) 不要用交互式命令（date、time、pause、more、set /p），"
            "它们会等待输入而卡住；3) 查时间用 "
            "powershell -NoProfile -Command \"Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz'\"；"
            "4) 命令须在 30 秒内结束；5) 失败时换写法，不要重复同一条命令。5) 禁止使用危险命令：del、rd、format、diskpart、reg delete、taskkill、shutdown。"
            ),  
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command",
                }
            },
            "required": ["command"],
        },
    },
    handler=handle_terminal,
)