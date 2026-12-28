import sqlite3,time,uuid,json
from datetime import datetime,timezone,timedelta



#时间转换
CST = timezone(timedelta(hours=8))
def ts_to_cst(ts:float) -> str:
    return datetime.fromtimestamp(ts, tz=CST).strftime("%Y-%m-%d %H:%M:%S")

#初始化数据库，建表，返回连接对象
def init_db(db_path: str) -> sqlite3.Connection:
    """初始化 SQLite 数据库."""
    conn = sqlite3.connect(db_path)
    # WAL 模式：读不阻塞写，多进程场景更安全；对单用户 CLI 也没坏处
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    #初始创建session/messages/session_goal/tasks表，实现todo落库
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS assets (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            type       TEXT NOT NULL CHECK (type IN
                        ('root_domain','subdomain','ip','service','endpoint','credential')),
            key        TEXT NOT NULL,
            props      TEXT,
            source     TEXT NOT NULL,
            first_seen REAL NOT NULL,
            UNIQUE(session_id, type, key)
        );

        CREATE TABLE IF NOT EXISTS intents (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            kind       TEXT NOT NULL CHECK (kind IN ('goal','intent','fact','finding')),
            state      TEXT NOT NULL,
            objective  TEXT NOT NULL,
            done_when  TEXT,
            attempt    INTEGER NOT NULL DEFAULT 1,
            evidence   TEXT,
            created_at REAL NOT NULL,
            CHECK (
                (kind='goal'    AND state IN ('open','met','abandoned')) OR
                (kind='intent'  AND state IN ('pending','ready','active','done','failed','abandoned')) OR
                (kind='fact'    AND state IN ('confirmed','dismissed')) OR
                (kind='finding' AND state IN ('confirmed','dismissed'))
            )
        );

        CREATE TABLE IF NOT EXISTS intent_edges (
            session_id TEXT NOT NULL,
            src_id     INTEGER NOT NULL,
            src_kind   TEXT NOT NULL,
            rel        TEXT NOT NULL CHECK (rel IN ('spawns','depends_on','yields','about','justifies','targets')),
            dst_id     INTEGER NOT NULL,
            dst_kind   TEXT NOT NULL,
            PRIMARY KEY (session_id, src_id, src_kind, rel, dst_id, dst_kind),
            CHECK (src_id <> dst_id),
            -- 用约束锁死「什么边配什么指向」：
            --   about   : fact/finding -> asset（事实关于某资产）
            --   targets : intent -> asset（意图针对某目标资产）
            --   其余    : intent -> intent（任务间关系）
            CHECK (
                (rel = 'about' AND src_kind = 'intent' AND dst_kind = 'asset')
                OR
                (rel = 'targets' AND src_kind = 'intent' AND dst_kind = 'asset')
                OR
                (rel = 'justifies' AND src_kind='intent' AND dst_kind='intent')
                OR
                (rel IN ('spawns','depends_on','yields') AND src_kind = 'intent' AND dst_kind = 'intent')
            )
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            time REAL NOT NULL,
            description TEXT
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id),
            role TEXT NOT NULL,
            content TEXT,
            tool_calls TEXT,
            tool_call_id TEXT,
            reasoning TEXT,
            finish_reason TEXT,
            usage TEXT,
            model TEXT,
            time REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS session_goals (
            session_id  TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
            goal        TEXT NOT NULL,
            updated_at  REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            id          TEXT NOT NULL,
            seq         INTEGER NOT NULL,
            subject     TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','in_progress','completed','skipped','blocked')),
            note        TEXT,
            created_at  REAL NOT NULL,
            updated_at  REAL NOT NULL,
            PRIMARY KEY (session_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_tasks_session_seq ON tasks(session_id, seq);

        CREATE TABLE IF NOT EXISTS skill_stats (
            name       TEXT PRIMARY KEY,
            uses       INTEGER NOT NULL DEFAULT 0,   -- 被加载次数（主控 skill_view + 专家静态注入）
            success    INTEGER NOT NULL DEFAULT 0,   -- 加载后任务成功收尾次数
            quality    INTEGER NOT NULL DEFAULT 0,   -- 审核时人工打分 0-10
            last_used  REAL,                          -- 最后一次加载时间（unix 秒）
            created_at REAL NOT NULL,
            status     TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active','archived','deleted')) --status是可用，archived是存档，deleted是删除
        );

        CREATE INDEX IF NOT EXISTS idx_skill_stats_status ON skill_stats(status, last_used);

        -- FTS5 contentless 表：靠下面的 AFTER INSERT 触发器把 content 同步进来
        CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
            USING fts5(content, content=messages, content_rowid=id);

        CREATE TRIGGER IF NOT EXISTS messages_ai
            AFTER INSERT ON messages
        BEGIN
            INSERT INTO messages_fts(rowid, content)
            VALUES (new.id, new.content);
        END;
    """)
    return conn

#初始化session，返回session_id
def init_session(
    conn: sqlite3.Connection,
    source: str = "cli",
) -> str:
    """Create a new session and return its ID."""
    session_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO sessions (id, source, time) "
        "VALUES (?, ?, ?)",
        (session_id, source, ts_to_cst(time.time())),
    )
    conn.commit()
    return session_id

#数据库添加message,无返回
def add_message(
    conn: sqlite3.Connection,
    session_id: str,
    msg: dict,
) -> None:
    """Persist a message to the database."""
    # tool_calls 是结构化字段，序列化成 JSON 存列；读取时再解析回来
    tool_calls_json = json.dumps(msg["tool_calls"]) if msg.get("tool_calls") else None
    usage_json = json.dumps(msg["usage"]) if msg.get("usage") else None

    conn.execute(
        """
        INSERT INTO messages
            (session_id, role, content, tool_calls, tool_call_id, 
            reasoning ,finish_reason ,usage ,model ,time)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            msg["role"],
            msg.get("content", ""),
            tool_calls_json,
            msg.get("tool_call_id"),
            msg.get("reasoning"),
            msg.get("finish_reason"),
            usage_json,
            msg.get("model"),
            ts_to_cst(time.time()),
        ),
    )
    conn.commit()

#把session内的所有消息取出来，按时间顺序返回
def get_session_messages(
    conn: sqlite3.Connection,
    session_id: str,
) -> list[dict]:
    rows = conn.execute(
        """
        SELECT role, content, tool_calls, tool_call_id
        FROM messages
        WHERE session_id = ?
        ORDER BY id
        """,
        (session_id,),
    ).fetchall()

    messages = []
    for role, content, tool_calls_json, tool_call_id in rows:
        msg: dict = {"role": role, "content": content or ""}
        if tool_calls_json:
            msg["tool_calls"] = json.loads(tool_calls_json)
        if tool_call_id:
            msg["tool_call_id"] = tool_call_id
        messages.append(msg)
    return messages

#抓取全量内容
def get_full_messages(
    conn: sqlite3.Connection, 
    session_id: str
) -> list[dict]:
    """全量读取，含 reasoning / usage / finish_reason / model。"""
    rows = conn.execute(
        "SELECT id, role, content, tool_calls, tool_call_id, "
        "reasoning, finish_reason, usage, model, time "
        "FROM messages WHERE session_id = ? ORDER BY id",
        (session_id,),
    ).fetchall()

    out = []
    for r in rows:
        out.append({
            "id": r[0], "role": r[1], "content": r[2] or "",
            "tool_calls": json.loads(r[3]) if r[3] else None,
            "tool_call_id": r[4],
            "reasoning": r[5],
            "finish_reason": r[6],
            "usage": json.loads(r[7]) if r[7] else None,
            "model": r[8],
            "time": r[9],
        })
    return out

#确定session的description并就用text的前30个字符作为简介
def ensure_description(
        conn: sqlite3.Connection, 
        session_id: str,
        text: str,
        limit: int = 30) -> None:
    row = conn.execute(
        "SELECT description FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    if row is None or row[0]:        # 会话不存在，或已经有简介了 → 不动
        return

    # 压掉换行和多余空格（多行输入、粘贴的代码会带一堆 \n）
    title = " ".join((text or "").split())[:limit]
    if not title:
        return

    conn.execute(
        "UPDATE sessions SET description = ? WHERE id = ?", (title, session_id)
    )
    conn.commit()

#生成新的session
def create_new_session(
    conn: sqlite3.Connection
) -> str:
    session_id = init_session(conn, source="cli")
    print(f"已切换到新会话: {session_id[:8]}")
    return session_id

#根据前八位id切换session,成功返回完整session_id，失败返回None
def switch_session(
    conn: sqlite3.Connection,
    session_id: str,
) -> str | None:
    prefix = (session_id or "").strip().lower()

    # ① 安全阀：空输入会让 LIKE '%' 匹配到随便一个会话
    if len(prefix) < 4:
        print("  请至少输入 4 位 session id")
        return None

    # ② 去掉 LIMIT 1，先把所有候选查出来
    rows = conn.execute(
        "SELECT id FROM sessions WHERE id LIKE ?", (prefix + "%",)
    ).fetchall()

    if not rows:
        print("  找不到这个会话")
        return None

    # ③ 前缀不唯一时拒绝，而不是随便挑一个
    if len(rows) > 1:
        print("  前缀不唯一，请多给几位：")
        for r in rows:
            print(f"    {r[0]}")
        return None

    full_id = rows[0][0]
    n = len(get_session_messages(conn, full_id))
    print(f"  已切到 {full_id[:8]}，共 {n} 条历史")
    return full_id

#得到任务总目标
def get_goal(
    conn: sqlite3.Connection,
    session_id: str
) -> str:
    row = conn.execute(
        "SELECT goal from session_goals WHERE session_id = ?",(session_id,)
        ).fetchone()
    return row[0] if row else ""

#设置任务总目标
def set_goal(
    conn: sqlite3.Connection,
    session_id: str,
    goal: str
) -> None:
    conn.execute(
        "INSERT INTO session_goals(session_id, goal, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(session_id) DO UPDATE SET goal=excluded.goal, updated_at=excluded.updated_at",
        (session_id, goal, time.time()),
    )
    conn.commit()

#得到todo list
def list_todos(
    conn:sqlite3.Connection, 
    session_id: str
) -> list[dict]:
    rows = conn.execute(
        "SELECT id, subject, status, note FROM tasks WHERE session_id=? ORDER BY seq",
        (session_id,),
    ).fetchall()
    return [{"id": r[0], "subject": r[1], "status": r[2], "note": r[3]} for r in rows]

#全量替换：一个事务里删旧插新，中途失败不会留半个列表。
def replace_todos(
    conn:sqlite3.Connection, 
    session_id: str, 
    items: list[dict]
):
    now = time.time()
    old = {r[0]: r[1] for r in conn.execute(
        "SELECT id, note FROM tasks WHERE session_id=?", (session_id,))}
    with conn:
        conn.execute("DELETE FROM tasks WHERE session_id=?", (session_id,))
        conn.executemany(
            "INSERT INTO tasks(session_id,id,seq,subject,status,note,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            [(session_id, it["id"], i, it["subject"], it["status"],
              it.get("note") if it.get("note") is not None else old.get(it["id"]),
              now, now)
             for i, it in enumerate(items)],
        )
    
#CAS：只有当前状态仍是 old_status 时才改。返回是否成功
def update_todo_status(
    conn:sqlite3.Connection, 
    session_id: str, 
    todo_id: str,
    old_status: str, 
    new_status: str,
    note: str | None = None) -> bool:
    if note is None and new_status not in ("blocked", "skipped"):
        cur = conn.execute(
            "UPDATE tasks SET status=?, note=NULL, updated_at=? "
            "WHERE session_id=? AND id=? AND status=?",
            (new_status, time.time(), session_id, todo_id, old_status),
        )
    elif note is None:
            cur = conn.execute(
                "UPDATE tasks SET status=?, updated_at=? "
                "WHERE session_id=? AND id=? AND status=?",
                (new_status, time.time(), session_id, todo_id, old_status),
            )
    else:
        cur = conn.execute(
            "UPDATE tasks SET status=?, note=?, updated_at=? "
            "WHERE session_id=? AND id=? AND status=?",
            (new_status, note, time.time(), session_id, todo_id, old_status),
        )
    conn.commit()
    return cur.rowcount == 1

#技能使用计数：每次加载 +1
def touch_skill(conn: sqlite3.Connection, name: str) -> None:
    now = time.time()
    conn.execute(
        "INSERT INTO skill_stats(name, uses, last_used, created_at) VALUES(?, 1, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET uses = uses + 1, last_used = excluded.last_used",
        (name, now, now),
    )
    conn.commit()

#新技能转正：审核通过时调用
def register_skill(conn: sqlite3.Connection, name: str, quality: int) -> None:
    conn.execute(
        "INSERT INTO skill_stats(name, quality, created_at) VALUES(?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET quality = excluded.quality, status = 'active'",
        (name, quality, time.time()),
    )
    conn.commit()

#任务成功收尾时回填
def bump_skill_success(conn: sqlite3.Connection, names: list[str]) -> None:
    if not names:
        return
    conn.executemany(
        "UPDATE skill_stats SET success = success + 1 WHERE name = ?",
        [(n,) for n in names],
    )
    conn.commit()

#启动时对齐：磁盘上有、表里没有的技能自动补登记，避免漏统计
def sync_skills(conn: sqlite3.Connection, skills: list[dict]) -> list[str]:
    """skills 传 discover_skills() 的结果；返回本次新补登的技能名。"""
    rows = {r[0] for r in conn.execute("SELECT name FROM skill_stats")}
    new = [s for s in skills if s["name"] not in rows]
    if new:
        conn.executemany(
            "INSERT INTO skill_stats(name, quality, created_at) VALUES(?, ?, ?)",
            [(s["name"], s.get("quality", 0), time.time()) for s in new],
        )
        conn.commit()
    return [s["name"] for s in new]

