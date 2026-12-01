from ..tool_func import registry
from memory.memory_summarise import TaskState
from resource import config
import memory.memory_func_sqlite as mfs

def handle_todo_write(args, *, task_state: TaskState | None = None, **kwargs):
    if task_state is None:
        return "(错误：task_State不可用)"
    items = args.get("items", [])
    normalized = []
    correct_tid = set()
    for index, item in enumerate(items):
        '''提前检验status,防止状态出错'''
        status = item.get("status") or "pending"
        if status not in config.VALID_STATUS:
            return f"(错误：非法状态 '{status}'，可选：{', '.join(config.VALID_STATUS)})"
        
        '''提前检验tid,防止抛回重复tid'''
        tid = item.get("id") or f"t{index + 1}"
        if tid in correct_tid:
            return f"(错误：重复的步骤 id '{tid}'，每个步骤的 id 必须唯一)"        
        correct_tid.add(tid)
        normalized.append({
            "id": tid,
            "subject": item.get("subject") or "",
            "status": status,
            "note" : item.get("note"),
        })
    
    if task_state.conn is not None:
        mfs.replace_todos(task_state.conn, task_state.session_id, normalized)
        task_state.reload()
    else:
        task_state.todos = normalized
    return f"(TODO清单更新了一共{len(normalized)}个步骤)"


registry.register(
    name="todo_write",
    toolset="task",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "todo_write",
        "description": (
            "将完整的用户要求的总任务分解成不同的小步骤"
            "然后在你完成步骤或需要更改步骤阶段时候调用工具todo_update来更新"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "subject": {"type": "string"},
                            "status": {
                                "type": "string",
                                "enum": ["pending", "in_progress", "completed","skipped","blocked"],
                            },
                            "note": {
                                    "type": "string",
                                    "description": "可选备注。status=blocked 时写阻塞原因,skipped 时写跳过理由"
                                    }
                        },
                        "required": ["subject"],
                    },
                },
            },
            "required": ["items"],
        },
    },
    handler=handle_todo_write,
)