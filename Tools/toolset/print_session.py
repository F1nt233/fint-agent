from ..tool_func import registry
from resource import config

#输出所有的session_id和简介
def handle_print_session(args, conn=None,**kwargs):
    """定义读session_id这个工具的处理函数"""
    rows = conn.execute(
        "SELECT id, description FROM sessions ORDER BY time DESC"
    ).fetchall()

    if not rows:
        return "(当前数据库中没有任何会话。)"
    return "\n".join(f"{sid[:8]}  {desc or '(无简介)'}" for sid, desc in rows)


registry.register(
    name="print_session",
    toolset="database",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "print_session",
        "description": "打印当前存在于数据库的session_id和对应描述。",
        "parameters": {
            "type": "object",
            "properties": {
            },
            "required": [],
        },
    },
    handler=handle_print_session,
)