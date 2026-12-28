#外部库
import re
from openai import OpenAI

#内部库
from crew import plan_graph as pg
from resource import config

_client = OpenAI(base_url=config.BASE_URL, api_key=config.API_KEY)

ACTIONS = ("add", "dispatch", "finish")

SYSTEM = """你是渗透测试任务的规划者。你没有执行能力，只能决定下一步做什么。

规则（必须遵守）：
1. 每轮只输出一个动作，不要解释、不要列多个候选。
2. dispatch 的 TASK_ID 必须来自【可派任务】列表里的 id，不许臆造。
3. add 必须给出可验证的 DONE_WHEN（例如"拿到 22 端口的服务版本"），不要写"仔细测试"这类无法判断的标准。
4. 已有凭据、服务信息要优先利用；不要重复测试已经确认过的内容。
5. 目标达成，或确认当前凭据/信息下无法继续时，输出 finish。
6. 如果【当前状态】里还没有任何任务，先 add 一个最小可行的侦察任务（例如探测目标开放的服务/路径），不要直接 finish。
7. add 新任务时，必须用 JUSTIFIED_BY 声明它依据哪几条已知事实（从【当前状态】的「已知」列表里取 id）；如果「已知」里没有任何 fact/finding（首轮侦察），JUSTIFIED_BY 填 0 或留空。



严格按下面格式输出，不要 markdown、不要代码块：

ACTION: add 或 dispatch 或 finish
OBJECTIVE: （add 时必填，一句话，不超过 100 字）
DONE_WHEN: （add 时必填，可验证的完成标准）
DEPENDS_ON: （add 时可选，任务 id，多个用逗号分隔）
JUSTIFIED_BY: （add 时必填，本任务依据的事实 id，多个用逗号分隔）
TASK_ID: （dispatch 时必填，整数）
REASON: （一句话，说明为什么这一步）"""


def build_user_msg(snapshot: str, candidates: list[dict], last_result: str) -> str:
    parts = ["## 当前状态", snapshot or "(空)"]

    if candidates:
        lines = [f"- t{c['id']}  {c['objective']}  (attempt {c['attempt']})"
                 for c in candidates]
        parts.append("## 可派任务\n" + "\n".join(lines))
    else:
        parts.append("## 可派任务\n(无)")

    if last_result:
        parts.append("## 上一轮执行结果\n" + last_result[:500])

    parts.append("现在输出你的下一步动作。")
    return "\n\n".join(parts)


def parse_decision(text: str) -> dict:
    """行格式解析，容忍 markdown 星号、全角冒号、前后空白。"""
    t = (text or "").replace("*", "").replace("`", "")
    t = t.replace("：", ":")

    def field(name: str) -> str:
        m = re.search(rf"^{name}\s*:\s*(.*)$", t, re.M)
        return m.group(1).strip() if m else ""

    action = field("ACTION").lower()
    deps_raw = field("DEPENDS_ON")
    deps = [int(x) for x in re.findall(r"\d+", deps_raw)]
    just_raw = field("JUSTIFIED_BY")
    # 0 是「首轮无事实」的占位符，过滤掉，不作为真实 fact id
    just = [int(x) for x in re.findall(r"\d+", just_raw) if int(x) != 0]
    tid_raw = field("TASK_ID")
    tid = int(tid_raw) if tid_raw.isdigit() else None

    return {
        "action": action,
        "objective": field("OBJECTIVE"),
        "done_when": field("DONE_WHEN"),
        "depends_on": deps,
        "justified_by": just,
        "task_id": tid,
        "reason": field("REASON"),
    }


def _open_objectives(conn, session_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT objective FROM intents WHERE session_id=? AND kind='intent' "
        "AND state IN ('pending','ready','active')",
        (session_id,),
    ).fetchall()
    return [r[0] for r in rows]


def validate(decision: dict, candidates: list[dict],
             conn, session_id: str) -> str | None:
    """返回错误串；None 表示可以执行。错误串会回喂给模型。"""
    act = decision["action"]
    if act not in ACTIONS:
        return f"未知动作: {act!r}，只能是 add / dispatch / finish"

    if act == "add":
        obj = decision["objective"]
        if not obj:
            return "OBJECTIVE 为空"
        if len(obj) > config.OBJECTIVE_MAX:
            return f"OBJECTIVE 超过 {config.OBJECTIVE_MAX} 字"
        if not decision["done_when"]:
            return "DONE_WHEN 为空（必须写可验证的完成标准）"
        for old in _open_objectives(conn, session_id):
            if old[:20] == obj[:20]:
                return f"与未收尾任务重复: {old[:30]}"
            
        # 条件必填：已有 confirmed fact/finding 时，JUSTIFIED_BY 不允许为空
        fact_rows = conn.execute(
            "SELECT id FROM intents WHERE session_id=? AND kind IN ('fact','finding') "
            "AND state='confirmed' ORDER BY id", (session_id,)).fetchall()
        has_facts = len(fact_rows) > 0
        if has_facts and not decision["justified_by"]:
            avail = ", ".join(f"#{r[0]}" for r in fact_rows)
            return (f"已有已确认的事实，add 必须用 JUSTIFIED_BY 声明依据。"
                    f"当前可引用的事实 id：{avail}。"
                    f"请补一行 JUSTIFIED_BY: <id>（多个用逗号分隔）后重试。")


        for j in decision["justified_by"]:
            row = conn.execute(
                "SELECT kind, state FROM intents WHERE id=? AND session_id=?",
                (j, session_id),
            ).fetchone()
            if row is None or row[0] not in ("fact", "finding") or row[1] != "confirmed":
                avail = ", ".join(f"#{r[0]}" for r in fact_rows) if fact_rows else "（无）"
                return (f"JUSTIFIED_BY 里的 {j} 不是已确认的 fact/finding。"
                        f"当前可引用的事实 id：{avail}。")
        for d in decision["depends_on"]:
            row = conn.execute(
                "SELECT kind FROM intents WHERE id=? AND session_id=?",
                (d, session_id),
            ).fetchone()
            if row is None or row[0] != "intent":
                return f"DEPENDS_ON 里的 {d} 不是有效任务"

    if act == "dispatch":
        ready_ids = {c["id"] for c in candidates}
        if decision["task_id"] is None:
            return "dispatch 缺 TASK_ID"
        if decision["task_id"] not in ready_ids:
            return f"只能派【可派任务】里的 id，{decision['task_id']} 不在其中"

    if act == "finish":
        left = conn.execute(
            "SELECT count(*) FROM intents WHERE session_id=? AND kind='intent' "
            "AND state IN ('pending','ready','active')", (session_id,)).fetchone()[0]
        if left:
            return f"还有 {left} 个任务未收尾，不能 finish"

        done = conn.execute(
            "SELECT count(*) FROM intents WHERE session_id=? AND kind='intent' "
            "AND state='done'", (session_id,)).fetchone()[0]
        if done == 0:
            return "还没有任何任务完成，先 add 一个侦察任务再考虑结束"


    return None


def decide(conn, session_id: str, last_result: str = "",
           max_assets: int = 15, max_facts: int = 20) -> dict:
    """一次规划调用。只有"目标已达成"才短路，其余一律让模型决策。"""
    candidates = pg.list_ready(conn, session_id)

    pending = conn.execute(
        "SELECT count(*) FROM intents WHERE session_id=? AND kind='intent' "
        "AND state IN ('pending','active')",
        (session_id,),
    ).fetchone()[0]

    goal = conn.execute(
        "SELECT state FROM intents WHERE session_id=? AND kind='goal' "
        "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
    goal_state = goal[0] if goal else "open"

    # 唯一的短路：目标已达成，且确实没有可干的活
    if not candidates and not pending and goal_state == "met":
        return {"action": "finish", "objective": "", "done_when": "",
                "depends_on": [], "justified_by": [], "task_id": None, "reason": "目标已达成"}


    snapshot = pg.render_snapshot(conn, session_id, max_assets, max_facts)
    user_msg = build_user_msg(snapshot, candidates, last_result)

    resp = _client.chat.completions.create(
        model=config.BASE_MODEL,
        messages=[{"role": "system", "content": SYSTEM},
                  {"role": "user", "content": user_msg}],
        temperature=0.1,
        max_tokens=16000,
    )
    choice = resp.choices[0]
    if choice.finish_reason == "length":
        raise RuntimeError("planner 输出被截断（reasoning 吃掉了预算），调大 max_tokens")

    return parse_decision(choice.message.content or "")

