"""crew 模式主循环：planner 决策 → 派活给专家 → 回写图。"""
#外部库
import json
import re
import time
#内部库
from crew import plan_graph as pg
from crew import planner as pl
from memory import memory_func_sqlite as mfs
from Tools import expert_func
from resource import config

EXPERT = "general_expert"      # v1 固定一个执行者
MAX_SAME_DISPATCH = 2          # 同一任务连派 2 次就放弃
STALL_ROUNDS = 3               # 连续 N 轮状态不变就停


def _signature(conn, sid):
    """进展签名：资产数 + 事实数 + 所有任务的状态串。"""
    a = conn.execute("SELECT count(*) FROM assets WHERE session_id=?", (sid,)).fetchone()[0]
    f = conn.execute("SELECT count(*) FROM intents WHERE session_id=? "
                     "AND kind IN ('fact','finding')", (sid,)).fetchone()[0]
    s = conn.execute("SELECT group_concat(id || ':' || state) FROM intents "
                     "WHERE session_id=? AND kind='intent'", (sid,)).fetchone()[0] or ""
    return (a, f, s)


def _facts_summary(conn, sid, n: int = 5) -> str:
    rows = conn.execute(
        "SELECT objective FROM intents WHERE session_id=? AND kind IN ('fact','finding') "
        "AND state='confirmed' ORDER BY id DESC LIMIT ?", (sid, n)).fetchall()
    if not rows:
        return ""
    return "；".join(r[0] for r in reversed(rows))


def _extract_result(text: str) -> tuple[str, str]:
    t = text or ""

    if "(child agent: max iterations reached)" in t or "(child agent error:" in t:
        return "failed", "专家代理触顶或报错，未得出有效结论"

    # 只认显式的结论行：RESULT: 或 SUMMARY:
    m = re.search(r"(?:RESULT|SUMMARY)[:：]\s*(.+)", t, re.I)
    if m:
        summary = m.group(1).strip()[:200]
        head = t[:300].lower()
        status = "failed" if ("result: fail" in head or "失败" in head) else "done"
        return status, summary

    # 没写 RESULT/SUMMARY，就是没产出有效结论，判失败，绝不抓末行兜底
    return "failed", "专家未给出 RESULT/SUMMARY 结论"


def _failure_feedback(text: str) -> str:
    """从失败输出里抠出「专家到底试了什么、卡在哪」，回喂给 planner 供其调整。"""
    t = text or ""
    # 优先取显式的失败结论行
    m = re.search(r"(?:RESULT|SUMMARY)[:：]\s*(.+)", t, re.I)
    if m:
        return m.group(1).strip()[:300]
    # 退而求其次：取末尾若干行作为「现场」，让 planner 看到专家停在何处
    tail = [ln.strip() for ln in t.strip().splitlines() if ln.strip()][-8:]
    return "专家输出未给显式结论，末尾现场：" + (" | ".join(tail))[:300]



# 完整 URL，或裸 IP（可带端口）
_URL_RE = re.compile(
    r"(?:https?://[\w.-]+|(?:\d{1,3}\.){3}\d{1,3})(?::\d+)?(?:/[\w./?#=&-]*)?"
)

# 相对路径：以 / 开头，段名含 \w、-、.，段间用 / 连接。
# 起点由前面的分隔符（空白/中英文标点/反引号/括号）或行首界定，避免把完整 URL 的路径部分误当相对路径
_REL_PATH_RE = re.compile(
    r"(?:^|[\s,`'\"()，。、；：])/([\w.-]+(?:/[\w.-]+)*)"
)



# 回环 / 本机 / 占位地址：127.x、localhost、0.0.0.0、::1（可带端口和路径）
_LOOPBACK_RE = re.compile(
    r"^(?:127\.\d{1,3}\.\d{1,3}\.\d{1,3}|localhost|0\.0\.0\.0|::1)(?::\d+)?(?:/.*)?$"
)


def _upsert_url_asset(conn, sid, url, source="planner") -> int | None:
    url = (url or "").strip().rstrip("/")
    if not url:               # 空就返回 None，不再用长度卡
        return None
    key = re.sub(r"^https?://", "", url)
    # 回环地址不是「目标站点的资产」，是 SSRF 探测时专家脑内的内部资源，不落库
    if _LOOPBACK_RE.match(key):
        return None
    return pg.upsert_asset(conn, sid, "endpoint", key, {"url": url}, source=source)



def _extract_assets_from_output(conn, sid, output) -> list[int]:
    """从专家输出里抠 URL / 端口 / 相对路径，落库，返回 asset_id 列表。"""
    ids = []
    seen = set()

    # ① 完整 URL / 裸 IP
    for m in _URL_RE.finditer(output or ""):
        u = m.group(0)
        if u in seen:
            continue
        seen.add(u)
        aid = _upsert_url_asset(conn, sid, u, source="expert")
        if aid is not None:
            ids.append(aid)

    # ② 相对路径：拼到当前目标 host 下再落库
    for m in _REL_PATH_RE.finditer(output or ""):
        path = m.group(1)
        u = _attach_host(conn, sid, path)
        if u in seen:
            continue
        seen.add(u)
        aid = _upsert_url_asset(conn, sid, u, source="expert")
        if aid is not None:
            ids.append(aid)

    for m in re.finditer(r"(?:port|端口)\s*[:：]?\s*(\d{1,5})", output or "", re.I):
        port = int(m.group(1))
        aid = pg.upsert_asset(conn, sid, "service", str(port),
                              {"port": port}, source="expert")
        ids.append(aid)

    return ids


def _attach_host(conn, sid, path: str) -> str:
    """把相对路径拼到当前 session 的「根 host」上（纯 host:port、不含路径的 endpoint），
    返回完整 URL；找不到根 host 就返回原路径。"""
    row = conn.execute(
        "SELECT key FROM assets WHERE session_id=? AND type='endpoint' "
        "AND key NOT LIKE '%/%' "
        "AND key NOT LIKE '127.%' "
        "AND key NOT LIKE 'localhost%' "
        "AND key NOT LIKE '0.0.0.0%' "
        "AND key NOT LIKE '::1%' "
        "ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
    if not row:
        return path
    host = row[0].rstrip("/")
    path = path if path.startswith("/") else "/" + path
    return f"{host}{path}"


def _write_back(conn, sid, task: dict, output: str) -> str:
    status, summary = _extract_result(output)

    if status == "failed":
        pg.set_intent_state(conn, sid, task["id"], "failed")
        # 回喂失败原因，让 planner 承担反馈作用：知道专家试了什么、卡在哪，才能针对性调整而不是盲目重建
        return f"任务 t{task['id']} 失败：{_failure_feedback(output)}"

    if not pg.set_intent_state(conn, sid, task["id"], "done"):
        return f"任务 t{task['id']} 状态已被改动，跳过回写"

    # ① objective 里的目标 URL → endpoint 资产
    goal_url_ids = []
    for m in _URL_RE.finditer(task["objective"] or ""):
        aid = _upsert_url_asset(conn, sid, m.group(0), source="planner")
        if aid is not None:
            goal_url_ids.append(aid)

    # ② 专家输出里的 URL / 端口 → 资产
    expert_asset_ids = _extract_assets_from_output(conn, sid, output)

    # ③ 建 fact，挂 yields 边 + fact→asset 的 about 边（dst_kind 显式指向 asset 表）
    fid = pg.upsert_intent(conn, sid, "fact", summary, evidence=f"expert:{EXPERT}")
    pg.add_edge(conn, sid, task["id"], "yields", fid)
    for aid in goal_url_ids + expert_asset_ids:
        pg.add_edge(conn, sid, fid, "about", aid, dst_kind="asset")

    return f"任务 t{task['id']} 完成：{summary}"


def run_crew_turn(conn, session_id: str, user_message: str) -> dict:
    """一次用户输入 → 多轮 planner/executor，直到 finish 或无进展。"""
    t0 = time.time()
    mfs.add_message(conn, session_id, {"role": "user", "content": user_message})

    goal = conn.execute(
        "SELECT id, state FROM intents WHERE session_id=? AND kind='goal' "
        "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
    if goal is None or goal[1] == "met":
        pg.upsert_intent(conn, session_id, "goal", user_message[:config.OBJECTIVE_MAX])
        # 建 goal 的同时，把目标里的 URL / 裸 IP 预提取成资产，让 planner 首轮就能看到目标资产
        for m in _URL_RE.finditer(user_message):
            _upsert_url_asset(conn, session_id, m.group(0), source="planner")



    last_result = ""
    last_sig, same = None, 0
    dispatched = {}

    while True:
        sig = _signature(conn, session_id)
        if sig == last_sig:
            same += 1
            if same >= STALL_ROUNDS:
                return _close(conn, session_id, "连续多轮状态无变化，已停止")
        else:
            same, last_sig = 0, sig

        candidates = pg.list_ready(conn, session_id)
        try:
            decision = pl.decide(conn, session_id, last_result)
        except Exception as exc:
            return _close(conn, session_id, f"planner 调用失败：{exc}")

        err = pl.validate(decision, candidates, conn, session_id)
        if err:
            # 拒绝也是「有活动」：planner 正在尝试但被拦下，不能算 stall。
            # 否则会陷入「输出动作→被拒→DB 不变→连续 N 轮→误判 stall 停掉」的死锁。
            same, last_sig = 0, sig
            last_result = f"上一轮动作被拒绝：{err}"
            continue

        action = decision["action"]

        if action == "finish":
            gid = conn.execute("SELECT id FROM intents WHERE session_id=? AND kind='goal' LIMIT 1",
                               (session_id,)).fetchone()[0]
            pg.set_intent_state(conn, session_id, gid, "met")
            text = _facts_summary(conn, session_id) or decision.get("reason") or "任务结束"
            mfs.add_message(conn, session_id, {"role": "assistant", "content": text})
            print(f"[crew] 任务完成，总耗时 {time.time() - t0:.1f}s")
            return {"final_response": text}

        if action == "add":
            tid = pg.upsert_intent(conn, session_id, "intent",
                                   decision["objective"], done_when=decision["done_when"])
            for dep in decision["depends_on"]:
                pg.add_edge(conn, session_id, tid, "depends_on", dep)
            for j in decision["justified_by"]:
                pg.add_edge(conn, session_id, j, "justifies", tid)
            # intent 显式指向目标资产：把 objective 里出现的 URL / 相对路径 挂 targets 边
            for m in _URL_RE.finditer(decision["objective"] or ""):
                aid = _upsert_url_asset(conn, session_id, m.group(0), source="planner")
                if aid is not None:
                    pg.add_edge(conn, session_id, tid, "targets", aid, dst_kind="asset")
            for m in _REL_PATH_RE.finditer(decision["objective"] or ""):
                u = _attach_host(conn, session_id, m.group(1))
                aid = _upsert_url_asset(conn, session_id, u, source="planner")
                if aid is not None:
                    pg.add_edge(conn, session_id, tid, "targets", aid, dst_kind="asset")
            last_result = f"已添加任务 t{tid}：{decision['objective']}"
            continue

        # dispatch
        task = next((c for c in candidates if c["id"] == decision["task_id"]), None)
        if task is None:
            last_result = "该任务已不可派"
            continue

        n = dispatched.get(task["id"], 0) + 1
        dispatched[task["id"]] = n
        if n > MAX_SAME_DISPATCH:
            pg.set_intent_state(conn, session_id, task["id"], "abandoned")
            last_result = f"任务 t{task['id']} 重复派发 {n} 次，已放弃"
            continue

        if not pg.set_intent_state(conn, session_id, task["id"], "active"):
            last_result = f"任务 t{task['id']} 状态竞争，跳过"
            continue

        snapshot = pg.render_snapshot(conn, session_id, 30, 30)
        goal_text = task["objective"]
        try:
            child = expert_func.build_expert_agent(goal_text, snapshot[:2000], EXPERT)
            if child is None:
                raise RuntimeError(f"专家 {EXPERT} 不存在")
            output = expert_func.run_expert_conversation(
                child, conn=conn, session_id=session_id)
        except Exception as exc:
            pg.set_intent_state(conn, session_id, task["id"], "failed")
            last_result = f"任务 t{task['id']} 执行异常：{exc}"
            continue

        last_result = _write_back(conn, session_id, task, output)


def _close(conn, session_id: str, text: str) -> dict:
    mfs.add_message(conn, session_id, {"role": "assistant", "content": text})
    return {"final_response": text}
