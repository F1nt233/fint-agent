from ..tool_func import registry
from .. import expert_func
from resource import config


def handle_delegate(args, **kwargs):
    """父代理看到的就是一条普通工具调用：进任务，出文本。"""
    goal = args.get("goal", "")
    context = args.get("context", "")
    expert = args.get("expert", "") 

    if not goal:
        return "(错误：未指定目标)"

    print(f" 启动专家代理: {goal[:80]}")
    expert_img = expert_func.build_expert_agent(goal, context, expert)
    if expert_img is None:
        available = "、".join(e["name"] for e in expert_func.discover_experts())
        return f"(错误：没有名为 '{expert}' 的专家。可选：{available})"
    result = expert_func.run_expert_conversation(expert_img)
    print(f"  [delegate] 专家代理结束 ({len(result)} 字符)")
    return result


registry.register(
    name="designate_expert",
    toolset="delegate",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "designate_expert",
        "description": (
            "把一个独立的任务委托给专家执行。\n"
            "\n"
            "**成本**：启动一个全新会话，固定开销约 600-1000 token,"
            "子代理最多 15 轮，看不到我们当前的对话。\n"
            "\n"
            "**适合**：需要 3 次以上工具调用、或需要反复试错、"
            "且结果能压缩成一两句话的任务。\n"
            "**不适合**：一两次调用就能完成的；需要当前对话上下文的；需要改计划的。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "要完成的任务，必须写清完成判据"},
                "context": {"type": "string", "description": "专家代理需要的背景信息.它看不到我们的对话，所以这里必须写全。没有就留空。"},
                "expert" :{"type": "string", "description": "要指定的最符合该任务的专家类型，如果没有符合的就采用通用执行专家"}
            },
            "required": ["goal","expert"],
        },
    },
    handler=handle_delegate,
)
