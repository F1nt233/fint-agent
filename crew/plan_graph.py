import json,time

from resource import config


#对资产图的唯一更新函数，返回asset_id
def upsert_asset(conn, session_id: str, type: str, key: str,
                 props: dict | None = None, source: str = "unknown") -> int:
    if type not in config.ASSET_TYPES:
        raise ValueError(f"未知资产类型: {type}")

    payload = json.dumps(props, ensure_ascii=False) if props else None
    conn.execute(
        """
        INSERT INTO assets(session_id, type, key, props, source, first_seen)
        VALUES(?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id, type, key) DO UPDATE SET
            props  = COALESCE(excluded.props, assets.props),
            source = excluded.source
        """,
        (session_id, type, key, payload, source, time.time()),
    )
    conn.commit()
    row = conn.execute(
        "SELECT id FROM assets WHERE session_id=? AND type=? AND key=?",
        (session_id, type, key),
    ).fetchone()
    return row[0]

#对意图图的唯一更新函数，返回intent_id
def upsert_intent(conn, session_id: str, kind: str, objective: str,
                  done_when: str | None = None, evidence: str | None = None,
                  state: str | None = None) -> int:
    if kind not in config.KINDS:
        raise ValueError(f"未知意图: {kind}")
    st = state or config.DEFAULT_STATE[kind]
    if st not in config.ALLOWED_STATES[kind]:
        raise ValueError(f"{kind} 不能是 {st}")

    cur = conn.execute(
        """INSERT INTO intents(session_id, kind, state, objective, done_when, evidence, created_at)
           VALUES(?, ?, ?, ?, ?, ?, ?)""",
        (session_id, kind, st, objective.strip()[:config.OBJECTIVE_MAX], done_when, evidence, time.time()),
    )
    conn.commit()
    return cur.lastrowid

#对意图关系的唯一更新函数，返回是否新建
def add_edge(conn, session_id: str, src_id: int, rel: str, dst_id: int,
             src_kind: str = "intent", dst_kind: str = "intent") -> bool:
    if rel not in config.REL_TYPES:
        raise ValueError(f"未知关系: {rel}")
    if src_id == dst_id:
        return False                  # 自环，直接拒，不劳烦数据库

    cur = conn.execute(
        "INSERT OR IGNORE INTO intent_edges"
        "(session_id, src_id, src_kind, rel, dst_id, dst_kind) VALUES(?, ?, ?, ?, ?, ?)",
        (session_id, src_id, src_kind, rel, dst_id, dst_kind),
    )
    conn.commit()
    return cur.rowcount == 1          # 已存在返回 False，不算错误

#检验状态转移是否真正落实,是否符合转移类型
def set_intent_state(conn, session_id: str, intent_id: int, to_state: str) -> bool:
    row = conn.execute(
        "SELECT kind, state, attempt FROM intents WHERE id=? AND session_id=?",
        (intent_id, session_id),
    ).fetchone()
    if row is None:
        return False

    kind, from_state, attempt = row
    if to_state not in config.TRANSITIONS.get(kind, {}).get(from_state, set()):
        return False

    # failed → ready 是重试，attempt+1；超过上限直接拒绝
    new_attempt = attempt + 1 if (from_state == "failed" and to_state == "ready") else attempt
    if new_attempt > config.MAX_ATTEMPT:
        return False

    cur = conn.execute(
        "UPDATE intents SET state=?, attempt=? WHERE id=? AND session_id=? AND state=?",
        (to_state, new_attempt, intent_id, session_id, from_state),
    )
    conn.commit()
    return cur.rowcount == 1

#下一步改派谁，列出下一步谁准备好了
def list_ready(conn, session_id: str) -> list[dict]:
    """可派的任务：显式 ready，或 pending 且 depends_on 全部收尾。"""
    rows = conn.execute(
        """
        SELECT i.id, i.objective, i.state, i.attempt
        FROM intents i
        WHERE i.session_id = ? AND i.kind = 'intent'
          AND (
              i.state = 'ready'
              OR (i.state = 'pending' AND NOT EXISTS (
                    SELECT 1 FROM intent_edges e
                    JOIN intents d ON d.id = e.dst_id
                    WHERE e.session_id = i.session_id
                      AND e.src_id = i.id
                      AND e.rel = 'depends_on'
                      AND d.state NOT IN ('done', 'abandoned')
              ))
          )
        ORDER BY i.id
        """,
        (session_id,),
    ).fetchall()
    return [{"id": r[0], "objective": r[1], "state": r[2], "attempt": r[3]} for r in rows]

#列出已经确定的fact
def list_facts(conn, session_id: str, limit: int = 500) -> list[dict]:
    """只取 confirmed 的 fact/finding，附带 about 指向的资产 key。"""
    rows = conn.execute(
        """
        SELECT i.id, i.kind, i.objective, i.evidence,
               (SELECT a.key FROM intent_edges e
                JOIN assets a ON a.id = e.dst_id
                WHERE e.session_id = i.session_id AND e.src_id = i.id
                  AND e.rel = 'about' AND e.dst_kind = 'asset'
                LIMIT 1) AS about_key
        FROM intents i
        WHERE i.session_id = ? AND i.kind IN ('fact', 'finding') AND i.state = 'confirmed'
        ORDER BY i.id DESC
        LIMIT ?
        """,
        (session_id, limit),
    ).fetchall()
    return [{"id": r[0], "kind": r[1], "statement": r[2],
             "evidence": r[3], "about": r[4]} for r in rows]

#最终函数，planner的输入
def render_snapshot(conn, session_id: str,
                    max_assets: int = 500, max_facts: int = 500) -> str:
    parts = []

    goal = conn.execute(
        "SELECT objective, state FROM intents WHERE session_id=? AND kind='goal' "
        "ORDER BY id DESC LIMIT 1",
        (session_id,),
    ).fetchone()

    if goal:
        parts.append(f"## 目标\n{goal[0]}（{goal[1]}）")

    assets = conn.execute(
        "SELECT type, key, props FROM assets WHERE session_id=? ORDER BY id DESC LIMIT ?",
        (session_id, max_assets),
    ).fetchall()
    if assets:
        lines = []
        for t, k, p in assets:
            brief = ""
            if p:
                try:
                    brief = "  " + ", ".join(f"{a}={b}" for a, b in json.loads(p).items())[:60]
                except json.JSONDecodeError:
                    brief = ""
            lines.append(f"- {t:10} {k}{brief}")
        parts.append("## 资产\n" + "\n".join(lines))

    tasks = conn.execute(
        """
        SELECT i.id, i.objective, i.state, i.attempt,
               (SELECT count(*) FROM intent_edges e JOIN intents d ON d.id=e.dst_id
                WHERE e.session_id=i.session_id AND e.src_id=i.id
                  AND e.rel='depends_on' AND d.state NOT IN ('done','abandoned')) AS waiting
        FROM intents i
        WHERE i.session_id=? AND i.kind='intent'
          AND i.state IN ('pending','ready','active','failed')
        ORDER BY i.id 
        """,
        (session_id,),
    ).fetchall()
    if tasks:
        mark = {"active": "[>]", "ready": "[ ]", "failed": "[!]", "pending": "[ ]"}
        lines = []
        for tid, obj, st, att, waiting in tasks:
            tail = f"  attempt {att}" if att > 1 else ""
            if st == "pending" and waiting:
                tail += f"  等 {waiting} 个依赖"
            lines.append(f"{mark.get(st, '[ ]')} t{tid}  {obj}{tail}")
        parts.append("## 计划\n" + "\n".join(lines))

    facts = list_facts(conn, session_id, max_facts)
    if facts:
        lines = []
        for f in reversed(facts):      # 时间正序，便于阅读
            tag = "漏洞" if f["kind"] == "finding" else "事实"
            about = f" ({f['about']})" if f["about"] else ""
            lines.append(f"- #{f['id']} {tag}{about}: {f['statement']}")
        parts.append("## 已知\n" + "\n".join(lines))

    return "\n\n".join(parts)
