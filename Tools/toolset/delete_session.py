from ..tool_func import registry
from resource import config

#按照前八位id删除session,成功返回完整session_id，失败返回None
def handle_delete_session(args, conn=None,**kwargs):
    prefix = (args.get("session_id") or "").strip().lower()

    # 安全阀：空串会让 LIKE '%' 匹配到所有会话
    if len(prefix) < 4:
        return ("输入格式错误，位数过少")

    # 1) 前缀 → 唯一完整 id
    rows = conn.execute(
        "SELECT id FROM sessions WHERE id LIKE ?", (prefix + "%",)
    ).fetchall()

    if not rows:
        return ("  找不到这个会话")
    if len(rows) > 1:
        return ("  前缀不唯一，请多给几位")

    full_id = rows[0][0]

    # 2) FTS 是外部内容表，DELETE 不会自动同步，先把 (id, content) 取出来
    msgs = conn.execute(
        "SELECT id, content FROM messages WHERE session_id = ?", (full_id,)
    ).fetchall()

    # 3) 同一个事务里：清索引 → 删消息 → 删会话
    try:
        conn.executemany(
            "INSERT INTO messages_fts(messages_fts, rowid, content) "
            "VALUES('delete', ?, ?)",
            [(mid, content or "") for mid, content in msgs],
        )

        conn.execute("DELETE FROM intent_edges WHERE session_id = ?", (full_id,))
        conn.execute("DELETE FROM intents WHERE session_id = ?", (full_id,))
        conn.execute("DELETE FROM assets WHERE session_id = ?", (full_id,))
        
        cur = conn.execute(
            "DELETE FROM messages WHERE session_id = ?", (full_id,)
        )
        conn.execute("DELETE FROM sessions WHERE id = ?", (full_id,))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return (f"  删除失败，已回滚: {exc}")

    return (f"  已删除 {full_id[:8]}，共 {cur.rowcount} 条消息")

registry.register(
    name="delete_session",
    toolset="database",
    Executable_Role=(config.ROLE_MAIN,),
    schema={
        "name": "delete_session",
        "description": "按照前八位id删除session,并删除该session下的所有消息",
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "想要删除session的前八位id",
                }
            },
            "required": ["session_id"],
        },
    },
    handler=handle_delete_session,
)