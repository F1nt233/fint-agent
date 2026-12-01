from ..tool_func import registry
from memory import memory_store
from resource import config


def handle_memory(args, **kwargs):
    action = args.get("action", "")
    target = args.get("target", "memory")
    content = (args.get("content") or "").strip()

    path = memory_store.USER_FILE if target == "user" else memory_store.MEMORY_FILE
    limit = (memory_store.USER_CHAR_LIMIT if target == "user"
             else memory_store.MEMORY_CHAR_LIMIT)

    if action == "read":
        entries = memory_store.load_entries(path)
        if not entries:
            return f"({target} 目前为空)"
        return (f"=== {target} ({len(entries)} 条) ===\n"
                + memory_store.render_entries(entries))

    if action == "add":
        if not content:
            return "(error: add 操作需要 content)"
        entries = memory_store.load_entries(path)
        entries.append(content)
        warning = memory_store.save_entries(path, entries, limit)
        msg = f"已写入 {target}，当前 {len(entries)} 条。"
        return msg + (f" 注意: {warning}" if warning else "")

    if action == "remove":
        if not content:
            return "(error: remove 操作需要关键词)"
        entries = memory_store.load_entries(path)
        keyword = content.lower()
        kept = [e for e in entries if keyword not in e.lower()]
        removed = len(entries) - len(kept)
        if removed == 0:
            return f"{target} 里没有匹配 '{content}' 的条目"
        memory_store.save_entries(path, kept, limit)
        return f"已从 {target} 删除 {removed} 条，剩余 {len(kept)} 条。"

    return f"(error: 未知 action '{action}'，只能是 add/remove/read)"


registry.register(
    name="memory_fix",
    toolset="memory",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "memory_fix",
        "description": (
            "管理跨会话的长期记忆。"
            "action: add 保存一条事实，remove 按关键词删除，read 列出全部。"
            "target: 'memory' 存通用知识，'user' 存用户偏好。"
            "写入会立即落盘，但系统提示词要到下次启动才会更新——"
            "所以本轮对话里你刚写的记忆自己看不到，这属于正常行为。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["add", "remove", "read"],
                    "description": "要执行的操作",
                },
                "target": {
                    "type": "string",
                    "enum": ["memory", "user"],
                    "description": "操作哪个记忆文件：memory=通用知识，user=用户画像",
                },
                "content": {
                    "type": "string",
                    "description": "add 时是要保存的内容，remove 时是匹配关键词",
                },
            },
            "required": ["action"],
        },
    },
    handler=handle_memory,
)