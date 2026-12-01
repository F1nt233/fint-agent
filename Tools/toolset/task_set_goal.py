from ..tool_func import registry
from memory.memory_summarise import TaskState
import memory.memory_func_sqlite as mfs
from resource import config

def handle_task_set_goal(args, *, task_state: TaskState | None = None, **kwargs):
    if task_state is None:
        return "(错误：task_State不可用)"
    goal = args.get("goal","").strip()
    if not goal:
        return "(错误：目标不能为空)"
    task_state.goal = goal
    if task_state.conn is not None:
        mfs.set_goal(task_state.conn, task_state.session_id, goal)
    return f"目标已设置: {goal[:80]}"


registry.register(
    name="task_set_goal",
    toolset="task",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "task_set_goal",
        "description": (
            "记录在此次任务中用户需要你实现的目标并在任务一开始就调用该工具"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string"},
            },
            "required": ["goal"],
        },
    },
    handler=handle_task_set_goal,
)