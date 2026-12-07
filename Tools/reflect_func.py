'''外部库'''
from __future__ import annotations
import json
import re
import time
from pathlib import Path
from openai import OpenAI

'''内部库'''
from memory import memory_func_sqlite as mfs
from resource import config
from Tools import skill_func

_client = OpenAI(base_url=config.BASE_URL, api_key=config.API_KEY)

# ---------- 输入 ----------

# 载入并检验skill_template模板
def load_template() -> str:
    if config.TEMPLATE_FILE.exists():
        return config.TEMPLATE_FILE.read_text(encoding="utf-8")
    return ("---\nname: example-skill\ndescription: 一句话触发条件\n---\n\n"
            "# 何时用\n# 步骤\n# 判据\n# 反模式\n")

#trace标准化
def format_trace(messages: list[dict]) -> str:
    """铺成 [call]/[result] 序列。只截断，不摘要。"""
    lines = []
    for m in messages:
        role = m.get("role")
        if role == "user":
            text = (m.get("content") or "").strip()
            if text:
                lines.append(f"[user] {text[:config.PER_MSG_CHARS]}")
        elif role == "assistant":
            for tc in (m.get("tool_calls") or []):
                fn = tc.get("function", {})
                args = (fn.get("arguments") or "")[:120]
                lines.append(f"[call] {fn.get('name')}({args})")
            said = (m.get("content") or "").strip()
            if said:
                lines.append(f"[say] {said[:config.PER_MSG_CHARS]}")
        elif role == "tool":
            out = (m.get("content") or "").replace("\n", " ")[:config.MAX_TOOL_OUTPUT_CHARS]
            failed = any(k in out for k in config.FAIL_MARKERS)
            lines.append(f"[result]{' ⚠失败' if failed else ''} {out}")

    text = "\n".join(lines)
    if len(text) > config.MAX_TRACE_CHARS:
        text = "…（前段省略）\n" + text[-config.MAX_TRACE_CHARS:]
    return text

#数有几次工具调用
def count_tool_calls(messages: list[dict]) -> int:
    return sum(len(m.get("tool_calls") or []) for m in messages if m.get("role") == "assistant")

#粗判：值不值得花一次 API 调用
def should_reflect(messages: list[dict]) -> tuple[bool, str]:
    if not messages:
        return False, "会话没有消息"
    n = count_tool_calls(messages)
    if n < config.REFLECT_MIN_TOOL_CALLS:
        return False, f"工具调用只有 {n} 次，低于阈值 {config.REFLECT_MIN_TOOL_CALLS}"
    return True, f"工具调用 {n} 次"

# ---------- 生成 ----------

PROMPT = """你在做经验沉淀。下面附一次任务的轨迹和一份技能模板。

先判断：这次任务是否产生了可复用的流程知识？
- 只是读了几个文件、改了一两行、没有试错 → worth=false
- 有明确的多步流程，或踩过不明显的坑 → worth=true

worth=true 时，按模板结构写一份技能，硬性要求：
1. name 用 kebab-case（小写字母、数字、连字符），且适合做目录名
2. description 不超过 40 字，写"什么时候用"，不要写"这是什么"
3. 正文必须包含这四节：# 何时用 / # 步骤 / # 判据 / # 反模式
4. 不许出现绝对路径、盘符、IP、具体日期；用 <项目根>、<目标> 等占位
5. # 反模式 必须来自轨迹里带 ⚠失败 的真实尝试；没有就写"无"
6. quality 自评 0-10（可复用性 3 + 参数化 2 + 反模式 2 + 可判定性 2 + 篇幅 1）

只输出 JSON，不要代码块、不要解释：
{{"worth": true/false, "reason": "一句话", "name": "...", "description": "...",
 "quality": 0-10, "body": "markdown 正文（不含 frontmatter）"}}

## 任务目标
{goal}

## 轨迹
{trace}

## 技能模板（参考结构，不要照抄内容）
{template}
"""


def parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("模型输出里没有 JSON")
    return json.loads(text[start:end + 1])


def call_llm(prompt: str) -> dict:
    resp = _client.chat.completions.create(
        model=config.BASE_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=30000,
    )
    return parse_json(resp.choices[0].message.content or "")


# ---------- 校验 ----------

def validate(skill: dict, existing: dict[str, str]) -> str | None:
    if not skill.get("worth"):
        return f"worth=false：{skill.get('reason', '')}"

    name = skill.get("name", "")
    if not config.NAME_RE.match(name):
        return f"name 不合规：{name!r}"
    if name in existing:
        return f"同名技能已存在：{name}"

    desc = (skill.get("description") or "").strip()
    if not desc:
        return "description 为空"
    if len(desc) > 40:
        return f"description 超长（{len(desc)} 字）"
    if any(desc[:15] == d[:15] for d in existing.values() if d):
        return "与已有技能的 description 高度重复"

    body = (skill.get("body") or "").strip()
    for sec in config.REQUIRED_SECTIONS:
        if sec not in body:
            return f"缺少章节：{sec}"
    if config.ABS_PATH_RE.search(body):
        return "正文含绝对路径，必须参数化"
    if len(body) > 6000:
        return f"正文过长（{len(body)} 字）"

    quality = skill.get("quality", 0)
    if not isinstance(quality, int) or quality < 6:
        return f"自评质量 {quality} 低于 6"
    return None


# ---------- 输出 ----------

def write_draft(skill: dict, session_id: str, final: bool) -> Path:
    base = config.SKILLS_DIR if final else config.DRAFT_DIR
    target = base / skill["name"]
    target.mkdir(parents=True, exist_ok=True)
    path = target / "SKILL.md"

    front = (
        "---\n"
        f"name: {skill['name']}\n"
        f"description: {skill['description']}\n"
        f"quality: {skill['quality']}\n"
        f"source_session: {session_id[:8]}\n"
        f"created_at: {time.strftime('%Y-%m-%d')}\n"
        + ("provisional: true\n" if final else "")
        + "---\n\n"
    )
    path.write_text(front + skill["body"].strip() + "\n", encoding="utf-8")
    return path



def log_reject(session_id: str, skill: dict, reason: str) -> Path:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = config.LOG_DIR / f"reject_{session_id[:8]}_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(
        json.dumps({"session_id": session_id, "reason": reason, "raw": skill},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


# ---------- 对外入口 ----------

def reflect_session(conn, session_id: str, dry_run: bool = False) -> dict:
    """核心逻辑：读轨迹 → 调模型 → 校验 → 写草稿。"""
    messages = mfs.get_full_messages(conn, session_id)
    ok, why = should_reflect(messages)
    if not ok:
        return {"status": "skip", "reason": why}

    goal = mfs.get_goal(conn, session_id) or "(未设置目标)"
    prompt = PROMPT.format(
        goal=goal,
        trace=format_trace(messages),
        template=load_template(),
    )

    try:
        skill = call_llm(prompt)
    except Exception as exc:
        return {"status": "error", "reason": f"模型调用失败: {exc}"}

    existing = {s["name"]: s["description"] for s in skill_func.discover_skills()}
    reason = validate(skill, existing)
    if reason:
        return {"status": "reject", "reason": reason,
                "log": str(log_reject(session_id, skill, reason))}

    if dry_run:
        return {"status": "dry-run", "skill": skill}

    path = write_draft(skill, session_id, True)
    mfs.register_skill(conn, skill["name"], skill["quality"])
    return {"status": "written", "path": str(path), "skill": skill}



def reflect_on_exit(conn, session_id: str) -> None:
    """主循环退出时调用。任何异常都只打印，不影响退出流程。"""
    if not config.REFLECT_ON_EXIT:
        return
    if not config.API_KEY:
        return

    try:
        messages = mfs.get_full_messages(conn, session_id)
        ok, why = should_reflect(messages)
        if not ok:
            print(f"  [reflect] 跳过（{why}）")
            return

        print(f"  [reflect] 复盘本次会话（{why}）…")
        result = reflect_session(conn, session_id)
        if result['quality'] < config.quality_threshold:
            print(f"  [reflect] skill 质量 {result['quality']} 低于阈值 {config.quality_threshold}，不入库")
            return

        status = result["status"]
        if status == "written":
            s = result["skill"]
            print(f"  [reflect] 技能已入库: {result['path']}")
            print(f"  [reflect] name={s.get('name')} quality={s.get('quality')}")
        elif status == "reject":
            print(f"  [reflect] 未通过：{result['reason']}")
        elif status == "error":
            print(f"  [reflect] 失败：{result['reason']}")
    except Exception as exc:
        print(f"  [reflect] 异常已忽略: {exc}")
