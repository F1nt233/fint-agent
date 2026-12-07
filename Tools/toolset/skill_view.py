from ..tool_func import registry
from ..skill_func import load_skill
from resource import config
from memory import memory_func_sqlite as mfs


def handle_skill_view(args, conn = None,**kwargs):
    """按名称加载技能正文；找不到时返回错误串让模型自己改。"""
    name = args.get("name", "")
    content = load_skill(name)
    if not content:
        return f"(error: skill '{name}' not found)"
    if conn is not None:
        mfs.touch_skill(conn, name)
    return content


registry.register(
    name="skill_view",
    toolset="skill",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "skill_view",
        "description": (
            "按名称加载某个技能的完整内容。"
            "system prompt 里只列出了技能名和一句话描述，"
            "当你判断某个技能与当前任务相关时，先调用本工具获取正文再动手。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "技能目录名，必须是 # Available Skills 里出现过的名字",
                }
            },
            "required": ["name"],
        },
    },
    handler=handle_skill_view,
)
