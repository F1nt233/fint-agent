#依赖项（外部库）
import importlib,json,sqlite3,pkgutil,argparse
from openai import OpenAI



#依赖项（内部包）
import Tools.tool_func
from Tools import reflect_func as rf
from Tools import skill_func as sf
from Tools import prompt_assamble as pa
from memory import memory_func_sqlite as mfs
from memory import memory_summarise as ms
from Tools import toolset as ts
from resource import config
from crew import crew_loop


#创建/系统提示词
client = OpenAI(base_url=config.BASE_URL, api_key=config.API_KEY)

#工具上线：自动导入 Tools/toolset 下所有模块，import 的副作用即注册
for _mod in pkgutil.iter_modules(ts.__path__):
    if _mod.name.startswith("_"):
        continue
    importlib.import_module(f"Tools.toolset.{_mod.name}")

for _problem in Tools.tool_func.registry.validate():
    print(f"  [tool] {_problem}")

 
#核心循环
def run_conversation(
        user_message: str, 
        conn:sqlite3.Connection,
        session_id:str,
        cached_prompt:str,
        task_state:ms.TaskState,
) -> dict:
    # 从 DB 恢复完整历史，然后把这一轮的 user 消息追加进去
    messages = mfs.get_session_messages(conn, session_id)

    user_msg = {"role": "user", "content": user_message}
    messages.append(user_msg)
    mfs.add_message(conn, session_id, user_msg)
    mfs.ensure_description(conn, session_id, user_message)

    tools = Tools.tool_func.registry.get_definitions(Executable_Role=config.ROLE_MAIN)
    previous_summary:str| None = None
    continuation_count = 0

    for iteration in range(config.MAX_ITERATIONS):
        # ③ 发请求前体检
        if ms.estimate_tokens(messages) >= config.COMPRESSION_THRESHOLD:
            try:
                messages, new_summary = ms.compress(
                    messages, previous_summary=previous_summary or ""
                )
                if new_summary:
                    previous_summary = new_summary
            except ms.CompressionStuckError as exc:
                return {
                    "final_response": f"(context cannot be compressed further: {exc})",
                    "messages": messages,
                }

        api_messages = [
            {"role": "system",
             "content": pa.compose_system_prompt(cached_prompt, task_state)}   
        ] + messages

        #总共参数看OpenAI——SDK文档
        response = client.chat.completions.create(
            model=config.BASE_MODEL,
            messages=api_messages,
            tools=tools,
        )

        assistant_msg = response.choices[0].message
        finish_reason = response.choices[0].finish_reason

        # 组装成历史消息；有 tool_calls 时必须原样回写，否则模型无法匹配 tool 结果
        #这份是发给模型API的
        msg_dict: dict = {
            "role": "assistant",
            "content": assistant_msg.content or "",
        }
        if assistant_msg.tool_calls:
            msg_dict["tool_calls"] = [
                {
                    "id": tool_call.id,
                    "type": "function",
                    "function": {
                        "name": tool_call.function.name,
                        "arguments": tool_call.function.arguments,
                    },
                }
                for tool_call in assistant_msg.tool_calls
            ]

        #这份是落库的
        record = {
            **msg_dict,
            "reasoning": getattr(assistant_msg, "reasoning_content", None),
            "finish_reason": finish_reason,
            "usage": response.usage.model_dump() if response.usage else None,
            "model": config.BASE_MODEL,
        }

        messages.append(msg_dict)
        mfs.add_message(conn, session_id, record)

        # 输出被长度截断：让模型接着说完，而不是把半句话当最终答复返回
        if finish_reason == "length" and continuation_count < config.MAX_CONTINUATIONS:
            continuation_count += 1
            cont_msg = {"role": "user", "content": config.CONTINUE_MESSAGE}
            messages.append(cont_msg)
            mfs.add_message(conn, session_id, cont_msg)
            print(f"  [continue] {continuation_count}/{config.MAX_CONTINUATIONS}")
            continue

        # 终止条件：模型不再请求工具，说明它已经得到了回答所需的一切
        if not assistant_msg.tool_calls:
            return {
                "final_response": assistant_msg.content,
                "messages": messages,
            }

        # 依次执行工具调用；每条结果作为一条 role=tool 消息返回
        for tool_call in assistant_msg.tool_calls:
            tool_name = tool_call.function.name
            tool_args = json.loads(tool_call.function.arguments)
            print(
                f"  [tool] {tool_name}: "
                f"{json.dumps(tool_args, ensure_ascii=False)[:120]}"
            )
            output = Tools.tool_func.registry.dispatch(
                tool_name, tool_args,
                Executable_Role = config.ROLE_MAIN,
                conn=conn, task_state=task_state,
            )
            tool_msg ={
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": output,
            }
            messages.append(tool_msg)
            mfs.add_message(conn, session_id, tool_msg)

        continuation_count = 0

    
    # 达到最大轮数仍没结束：防止模型陷入死循环烧钱
    return {
        "final_response": "(已到最大循环)",
        "messages": messages,
    }

#入口
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="fint agent")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--solo", action="store_true", help="单智能体模式（默认）")
    group.add_argument("--crew", action="store_true", help="多智能体：规划者 + 专家执行")
    args = parser.parse_args()

    MODE = "crew" if args.crew else "solo"

    print(f"=== fint 自组agent_v0.1.1 | mode={MODE} ===")

    conn = mfs.init_db(config.DB_PATH)
    added = mfs.sync_skills(conn, sf.discover_skills())
    if added:
        print(f"已同步 {added} 技能到数据库")

    session_id = mfs.init_session(conn, source=f"cli-{MODE}")

    # 两个模式各自准备自己的运行体，互不影响
    if MODE == "solo":
        task_state = ms.TaskState(conn, session_id)
        cached_prompt = pa.build_system_prompt()

        def runner(text: str) -> dict:
            return run_conversation(text, conn, session_id, cached_prompt, task_state)
    else:
        def runner(text: str) -> dict:
            return crew_loop.run_crew_turn(conn, session_id, text)

    print("打exit退出\n")

    try:
        while True:
            user_input = input("You:").strip()
            if not user_input or user_input.lower() in ("quit", "exit"):
                break
            result = runner(user_input)
            print(f"\nAssistant: {result['final_response']}\n")
    except KeyboardInterrupt:
        print("\n已中断。")
    finally:
        if MODE == "solo":
            rf.reflect_on_exit(conn, session_id)     # crew 暂不跑 reflect，见下
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
        print("数据库已关闭。")
