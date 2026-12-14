"""专家代理定义：独立的消息列表（需要可落盘）+受限工具集（通过executable_role限制）"""
#外部库
import json
import os
from datetime import datetime
from openai import OpenAI
from pathlib import Path


#内部库
import Tools.tool_func as tool_func
from resource import config
import Tools.skill_func as skill_func


#chat定义
_client = OpenAI(base_url=config.BASE_URL, api_key=config.API_KEY)


#expert目录定义
EXPERT_DIR = Path(__file__).resolve().parent.parent / "resource" / "prompt_set" /"experts"
DELIM = "---"


def build_expert_agent(goal: str, context: str, expert: str) -> dict | None:
    """按专家定义组装子代理：目标描述 + 完成目标所需背景 + 指定的专家"""
    role = load_expert(expert)
    if role is None:
        return None

    # 工具集只能来自专家定义的工具
    allowed = role["toolsets"] or [""]

    child_tools = tool_func.registry.get_definitions(
        enabled_toolsets=allowed,
        Executable_Role=config.ROLE_EXPERT,
    )

    # 专家正文 + skill全文静态注入
    parts = [role["body"]]
    for s in role["skills"]:
        body = skill_func.load_skill(s)
        if body:
            parts.append(f"# 技能：{s}\n\n{body}")

    parts.append(f"# Task\n{goal}")
    if context:
        parts.append(f"# Context\n{context}")
    parts.append(
        f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"Working directory: {os.getcwd()}"
    )

    return {
        "system_prompt": "\n\n---\n\n".join(parts),
        "messages": [{"role": "user", "content": goal}],
        "tools": child_tools,
    }

def run_expert_conversation(child_env: dict,
                            conn=None,
                            session_id: str = None) -> str:
    """跑子代理自己的循环，只返回最终文本。

    conn / session_id 非空时，每一步都落库（assistant 含 reasoning、tool 结果），
    便于回溯和 reflect。落库失败不影响主流程。
    """
    messages = child_env["messages"]
    tools = child_env["tools"]
    system_prompt = child_env["system_prompt"]

    def _persist(msg: dict) -> None:
        if conn is not None and session_id:
            try:
                import memory.memory_func_sqlite as mfs
                mfs.add_message(conn, session_id, msg)
            except Exception:
                pass

    for _ in range(config.MAX_CHILD_ITERATIONS):
        api_messages = [{"role": "system", "content": system_prompt}] + messages

        try:
            response = _client.chat.completions.create(
                model=config.BASE_MODEL,
                messages=api_messages,
                tools=tools if tools else None,
            )
        except Exception as exc:
            return f"(child agent error: {exc})"

        assistant_msg = response.choices[0].message

        msg_dict: dict = {"role": "assistant", "content": assistant_msg.content or ""}
        if assistant_msg.tool_calls:
            msg_dict["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in assistant_msg.tool_calls
            ]
        # 推理模型的思考过程（如有），存进 reasoning 字段
        reasoning = getattr(assistant_msg, "reasoning_content", None)
        if reasoning:
            msg_dict["reasoning"] = reasoning
        messages.append(msg_dict)
        _persist(msg_dict)

        if not assistant_msg.tool_calls:
            return assistant_msg.content or "(child returned empty response)"

        for tool_call in assistant_msg.tool_calls:
            tool_name = tool_call.function.name
            try:
                tool_args = json.loads(tool_call.function.arguments)
                print(f"    [child-tool] {tool_name}: "
                        f"{json.dumps(tool_args, ensure_ascii=False)[:100]}")
                # 子代理没有 conn / task_state，必须显式传 None，
                # 否则依赖它们的 handler 会抛 AttributeError 把父对话带崩
                output = tool_func.registry.dispatch(
                    tool_name, tool_args,
                    Executable_Role=config.ROLE_EXPERT,
                    conn=None, task_state=None,
                )
            except Exception as exc:
                output = f"(tool error: {exc})"
            tool_msg = {
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": output,
            }
            messages.append(tool_msg)
            _persist(tool_msg)

    return "(child agent: max iterations reached)"

def discover_experts() -> list[dict]:
    """扫描专家目录，返回 [{name, description, toolsets, skills, path}]。

    跳过下划线开头的目录（模板、草稿）。
    """
    if not EXPERT_DIR.exists():
        return []

    experts = []
    for d in sorted(EXPERT_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        role_file = d / "role.md"
        if not role_file.exists():
            continue
        try:
            meta, _body = _parse_frontmatter(role_file.read_text(encoding="utf-8"))
        except OSError:
            continue
        experts.append({
            "name": meta.get("name", d.name),
            "description": meta.get("description", "(无描述)"),
            "toolsets": _split_list(meta.get("toolsets", "")),
            "skills": _split_list(meta.get("skills", "")),
            "path": str(role_file),
        })
    return experts

def load_expert(name: str) -> dict | None:
    """按名称取回专家全文（frontmatter + 正文）。找不到返回 None。"""
    role_file = EXPERT_DIR / name / "role.md"
    if not role_file.exists():
        return None
    meta, body = _parse_frontmatter(role_file.read_text(encoding="utf-8"))
    return {
        "name": meta.get("name", name),
        "description": meta.get("description", ""),
        "toolsets": _split_list(meta.get("toolsets", "")),
        "skills": _split_list(meta.get("skills", "")),
        "body": body,
    }

def render_expert_index() -> str:
    """渲染成可以直接拼进 system prompt 的清单段。没有技能时返回空串。"""
    skills = discover_experts()
    if not skills:
        return ""
    lines = [f"- **{s['name']}**: {s['description']}" for s in skills]
    return "# Available Experts\nUse designate_expert to load full content.\n" + "\n".join(lines)

def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """拆分role.md：文件头用 --- 包一段 key: value,之后是正文。
    """
    if not text.startswith(DELIM):
        return {}, text

    parts = text.split(DELIM, 2)
    if len(parts) < 3:
        return {}, text

    metadata: dict[str, str] = {}
    for line in parts[1].strip().splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata[key.strip()] = value.strip()

    return metadata, parts[2].strip()

def _split_list(value: str) -> list[str]:
    """把 'terminal, web' 拆成 ['terminal', 'web']；空串返回 []。"""
    if not value:
        return []
    return [x.strip() for x in value.replace("，", ",").split(",") if x.strip()]