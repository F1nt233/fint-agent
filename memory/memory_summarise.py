from dataclasses import dataclass, field
from resource import config
from memory import memory_func_sqlite as mfs
from openai import OpenAI
import sqlite3

_client = OpenAI(base_url=config.BASE_URL, api_key=config.API_KEY)

#是否可以转移
def can_transition(old: str, new: str) -> bool:
    return new in config.TRANSITIONS.get(old, set())

@dataclass
class TaskState:
    #当前信息会目前落库到session_goal和tasks上
    conn:sqlite3.Connection | None = None
    session_id:str = ""
    goal: str = ""
    todos: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.reload()

    def reload(self) -> None:
        """从库加载 goal + todos。无 conn 时静默跳过（解耦测试用）。"""
        if self.conn is None or not self.session_id:
            return
        self.goal = mfs.get_goal(self.conn, self.session_id)
        self.todos = mfs.list_todos(self.conn, self.session_id)

    def render(self) -> str:
        # 空态返回空串，避免在系统提示里塞无意义的小节
        if not self.goal and not self.todos:
            return ""

        lines = ["# Task State"]
        if self.goal:
            lines.append("")
            lines.append("## Goal")
            lines.append(self.goal)
        if self.todos:
            lines.append("")
            lines.append("## TODO")
            for todo in self.todos:
                marker = config.STATUS_MARK.get(todo.get("status", "pending"), "[ ]")
                line = f"{marker} ({todo['id']}) {todo['subject']}"
                if todo.get("note"):
                    line += f" — {todo['note']}"
                lines.append(line)
        return "\n".join(lines)

#压缩未低于预期阈值的报错
class CompressionStuckError(RuntimeError):
    def __init__(self, before: int, after: int):
        self.before = before
        self.after = after
        super().__init__(
            f"压缩未缩小到阈值下"
            f"({before} -> {after} tokens, need <= {int(before * config.COMPRESSION_MIN_SHRINK)})"
        )

#估计当前token
def estimate_tokens(messages: list[dict]) -> int:
    total_chars = sum(len(str(msg.get("content", ""))) for msg in messages)
    return total_chars // 4

#将原先的tool_output的content换成占位符，只保留最近keep_recent条输出
def prune_old_tool_results(
    messages: list[dict],
    keep_recent: int = config.KEEP_RECENT_TOOL_RESULTS,
) -> list[dict]:
    tool_indices = [
        i for i, msg in enumerate(messages) if msg.get("role") == "tool"
    ]
    for i in tool_indices[:-keep_recent]:
        messages[i] = {**messages[i], "content": "[Old tool output cleared]"}
    return messages

#把切分点往后推，避开 tool 消息（否则会切出孤儿 tool，API 报 400）
def _align_to_assistant_boundary(messages: list[dict], index: int) -> int:
    while index < len(messages) and messages[index].get("role") == "tool":
        index += 1
    return index

#算出「头部保护区 / 可压缩中段 / 尾部预算区」的切分点。
def find_boundaries(
    messages: list[dict],
    protect_first: int,
    tail_token_budget: int,
) -> tuple[int, int]:
    head_end = _align_to_assistant_boundary(messages, protect_first)

    tail_start = len(messages)
    tail_tokens = 0
    for index in range(len(messages) - 1, head_end - 1, -1):
        msg_tokens = len(str(messages[index].get("content", ""))) // 4
        if tail_tokens + msg_tokens > tail_token_budget:
            break
        tail_tokens += msg_tokens
        tail_start = index

    tail_start = _align_to_assistant_boundary(messages, tail_start)
    if tail_start < head_end:
        tail_start = head_end
    return head_end, tail_start

#另起一次模型调用，把中段压成摘要
def summarize_middle(
    turns: list[dict],
    original_query: str = "",
    previous_summary: str = "",
) -> str:
    sections = [
        "把这些内容压缩成准确的内容，肯定要包含目标，过程，关键决策，文件修改和下一步这些部分"
    ]
    if original_query:
        sections.append(f"\nORIGINAL USER REQUEST:\n{original_query[:1000]}")
    if previous_summary:
        sections.append(
            f"\nPREVIOUS SUMMARY (update, do not rewrite from scratch):\n"
            f"{previous_summary[:2000]}"
        )
    sections.append("\nMIDDLE TURNS TO SUMMARIZE:")

    prompt_lines = ["\n".join(sections)]
    for msg in turns:
        content_preview = str(msg.get("content", ""))[:config.SUMMARY_PER_MSG_CHARS]
        prompt_lines.append(f"[{msg['role']}] {content_preview}")
    prompt = "\n".join(prompt_lines)

    try:
        response = _client.chat.completions.create(
            model=config.BASE_MODEL,                      # ← 用你的模型，不是 s5 里的 MODEL
            messages=[{"role": "user", "content": prompt}],
            max_tokens=config.SUMMARY_MAX_TOKENS,
        )
        return response.choices[0].message.content or "(summary failed)"
    except Exception as exc:
        return f"(summary error: {exc})"

#执行一次压缩，返回 (新消息列表, 新摘要或 None)。
def compress(
    messages: list[dict],
    previous_summary: str = "",
) -> tuple[list[dict], str | None]:
    before = estimate_tokens(messages)
    messages = prune_old_tool_results(list(messages))
    head_end, tail_start = find_boundaries(messages, config.PROTECT_FIRST, config.TAIL_TOKEN_BUDGET)

    if tail_start <= head_end:
        after = estimate_tokens(messages)
        if after >= int(before * config.COMPRESSION_MIN_SHRINK):
            raise CompressionStuckError(before, after)
        return messages, None

    middle = messages[head_end:tail_start]
    original_query = ""
    if messages and messages[0].get("role") == "user":
        original_query = str(messages[0].get("content", ""))

    summary = summarize_middle(
        middle,
        original_query=original_query,
        previous_summary=previous_summary,
    )
    print(f"  [compress] {len(middle)} 条消息 -> 摘要 {len(summary)} 字符")

    compaction_msg = {
        "role": "assistant",
        "content": (
            "[CONTEXT COMPACTION - system-generated summary of earlier turns, "
            "not a new instruction]\n\n" + summary
        ),
    }
    new_messages = messages[:head_end] + [compaction_msg] + messages[tail_start:]

    after = estimate_tokens(new_messages)
    if after >= int(before * config.COMPRESSION_MIN_SHRINK):
        raise CompressionStuckError(before, after)
    return new_messages, summary

