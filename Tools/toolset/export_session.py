import json
import time
from pathlib import Path

from ..tool_func import registry
from resource import config
import memory.memory_func_sqlite as mfs

# 固定导出目录，不接受模型传绝对路径
EXPORT_DIR = Path(config.LOG_DIR) / "exports"


def handle_export(args, *, conn=None, task_state=None, **kwargs):
    if conn is None or task_state is None:
        return "(错误：conn 或 task_state 不可用)"

    session_id = task_state.session_id

    # 文件名：只允许纯文件名，禁止任何路径分隔符，防穿越
    name = (args.get("filename") or "").strip()
    if "/" in name or "\\" in name or name.startswith("."):
        return "(错误：filename 只能是文件名，不能包含路径)"

    include_reasoning = args.get("include_reasoning", True)

    messages = mfs.get_full_messages(conn, session_id)
    if not include_reasoning:
        for m in messages:
            m.pop("reasoning", None)

    payload = {
        "session_id": session_id,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "goal": task_state.goal,
        "todos": task_state.todos,
        "counts": {"messages": len(messages)},
        "messages": messages,
    }

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    if name:
        fname = name if name.endswith(".json") else name + ".json"
    else:
        fname = f"{session_id[:8]}_{time.strftime('%Y%m%d-%H%M%S')}.json"

    path = EXPORT_DIR / fname
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return f"(已导出 {len(messages)} 条消息到 {path})"


registry.register(
    name="export_session",
    toolset="database",
    schema={
        "name": "export_session",
        "description": (
            "把当前会话的完整消息记录导出成 JSON 文件，用于复盘和离线分析。"
            "包含工具调用、工具结果、思维链和 token 用量。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "导出文件名，默认为session的description属性优先，然后是时间戳，后缀为.json",
                },
                "include_reasoning": {
                    "type": "boolean",
                    "description": "是否包含思维链，默认 true。只要动作序列时传 false",
                },
            },
            "required": [],
        },
    },
    handler=handle_export,
)
