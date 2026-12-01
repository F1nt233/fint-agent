from ..tool_func import registry
from memory.memory_summarise import TaskState
import memory.memory_func_sqlite as mfs
from resource import config
import memory.memory_summarise as ms

def handle_todo_update(args, *, task_state: TaskState | None = None, **kwargs):
    if task_state is None:
        return "(错误：task_State不可用)"
    todo_id = args.get("id", "")
    new_status = args.get("status", "")
    note = args.get("note")

    if new_status not in config.VALID_STATUS:
        return f"(错误：非法状态 '{new_status}'，可选：{', '.join(config.VALID_STATUS)})"

    for todo in task_state.todos:
        if todo["id"] != todo_id:
            continue
        old = todo["status"]
        if not ms.can_transition(old, new_status):
            return f"(错误：不允许 {old} → {new_status})"

        if task_state.conn is not None:
            ok = mfs.update_todo_status(
                task_state.conn, task_state.session_id, todo_id, old, new_status, note
            )
            if not ok:
                task_state.reload()          # 状态被改过，重新拉一次
                return "(错误：状态已被并发修改，已重新加载，请重试)"
            task_state.reload() 
        else:
            todo["status"] = new_status
            if note is not None:
                todo["note"] = note
        return f"TODO {todo_id} -> {new_status}"

    return f"(错误：未找到id为{todo_id}的步骤)"


registry.register(
    name="todo_update",
    toolset="task",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "todo_update",
        "description": (
            "当你需要更新步骤阶段时。调用该工具通过todo_id来修改当前阶段状态"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "status": {
                    "type": "string",
                    "enum": ["pending", "in_progress", "completed","skipped","blocked"],
                },
                "note": {
                    "type": "string",
                    "description": "可选备注。status=blocked 时写阻塞原因,skipped 时写跳过理由"
                        }
            },
            "required": ["id", "status"],
        },
    },
    handler=handle_todo_update,
)