# learn_agent 与 BaiZe 对照改进清单

> 对照对象：`Aqr325/BaiZe`（Go，15 万行，AGPL-3.0）
> 被改对象：`D:\learn_agent`（Python，1,567 行）
> 原则：**按自己的规模取用，不照搬**

## 规模前提

| | learn_agent | BaiZe |
| --- | --- | --- |
| 代码量 | 1,567 行 | 151,000 行（96 倍） |
| 工具数 | 12 | 约 40（含 SDK 通用） |
| 角色数 | 主控 + 4 专家 | 7 内置 + 自定义 |
| 存储 | SQLite 单文件 | PostgreSQL + pgvector |
| 并发 | 单线程 CLI | planner + N worker goroutine |

**结论：能直接搬的是"结构思路"，不是"实现规模"。**

---

## 一、全景对照（十层）

| # | 层 | BaiZe 做法 | learn_agent 现状 | 差距 |
| :-: | --- | --- | --- | :-: |
| 1 | **数据约束** | 二维 CHECK 状态机、边类型枚举、禁自环 | 无 CHECK，`status` 任意字符串 | 🔴 大 |
| 2 | **计划持久化** | intent 落库，状态机可断点续跑 | `TaskState` 纯内存，重启即失 | 🔴 大 |
| 3 | **工具权限（三层）** | 代码 ToolSet + DB `tools.agents` + ToolResolve | role.md 的 `toolsets`（类别级） | 🟡 中 |
| 4 | **调用守门** | guard：审计/规则/Fence/预算/循环/注入 | `dispatch` 只查表 | 🟡 中 |
| 5 | **装配后处理** | ToolResolve 按 agent 精确过滤 + 改描述 + 注默认值 | `get_definitions` 按 toolset 过滤 | 🟢 小 |
| 6 | **主循环** | 事件驱动（heartbeat + notify + debounce） | `for iteration in range(30)` | 🟢 小（场景不同） |
| 7 | **规划结构** | 双图：7 类节点 + 5 种边 + basis 溯源 | 线性 todo 列表 | 🔴 大 |
| 8 | **上下文压缩** | 冷热分层 digest、AST 分节摘要 | prune + summarize（较早实现） | 🟡 中 |
| 9 | **观测** | activity 流、audit log、llm_usage、成本预算 | `print` 到终端 | 🟡 中 |
| 10 | **错误处理** | classify + retry + fallback | 裸调用，异常即崩 | 🟡 中 |

---

## 二、P0 · 必修（会丢数据 / 会静默失效 / 会崩）

### P0-1  计划状态落库 + CHECK 约束

**现状**

```python
@dataclass
class TaskState:
    goal: str = ""
    todos: list[dict] = field(default_factory=list)
```

`TaskState` 是纯内存对象，`main.py:143` 里 `task_state = ms.TaskState()` 创建一次。后果：

- 进程退出，`goal` 和所有 todo 全丢
- `switch_session` 不重置，会串会话（现在没有切换入口，但迟早加）
- 无任何约束，`todo_write` 里 `item.get("status", "pending")` 照抄模型给的值

**改什么**

在 `memory_func_sqlite.py` 的 `init_db` 里加表：

```sql
CREATE TABLE IF NOT EXISTS tasks (
    id           TEXT PRIMARY KEY,
    session_id   TEXT NOT NULL REFERENCES sessions(id),
    kind         TEXT NOT NULL DEFAULT 'step' CHECK (kind IN ('step','check')),
    subject      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL,
    CONSTRAINT ck_task_status CHECK (
        (kind='step'  AND status IN ('pending','in_progress','completed','skipped')) OR
        (kind='check' AND status IN ('pending','completed','skipped'))
    )
);

CREATE TABLE IF NOT EXISTS session_goals (
    session_id  TEXT PRIMARY KEY REFERENCES sessions(id),
    goal        TEXT NOT NULL,
    updated_at  REAL NOT NULL
);
```

**改哪里**

| 文件 | 改动 |
| --- | --- |
| `memory_func_sqlite.py` | 建表 + 5 个 CRUD（list/insert/replace/update_status/set_goal） |
| `memory_summarise.py` | `TaskState.render()` 改成读库；或让 `TaskState` 持有 `conn` |
| `todo_write.py` | 从内存赋值改成落库替换 |
| `todo_update.py` | 改成 `UPDATE ... WHERE id=? AND status=?`，检查 `rowcount` |
| `task_set_goal.py` | 改成 upsert `session_goals` |
| `main.py:143` | `TaskState()` → `TaskState(conn, session_id)` |

**行数**：约 80 行

**为什么优先级最高**

CHECK 约束的价值不是"防模型乱来"，是**防你自己以后加的新写入路径绕过校验**。你现在所有校验都在 handler 里，任何新代码只要直接操作 `task_state.todos` 就绕过了。

**关键设计点（抄 BaiZe）**：`kind` + `status` 的二维 CHECK。`check` 类步骤不允许 `in_progress`——这类规则用独立枚举表达不了。

---

### P0-2  专家装配失败时给出可读错误

**现状**

```python
expert_img = expert_func.build_expert_agent(goal, context, expert)
result = expert_func.run_expert_conversation(expert_img)   # ← 可能是 None
```

实测：模型传 `expert="coder"`（真名是 `coding_expert`）→ `build_expert_agent` 返回 `None` → `run_expert_conversation(None)` 抛 `TypeError: 'NoneType' object is not subscriptable`。

而 `main.py` 的 tool 循环没有 `try`，这个 TypeError 会一路抛出 → **整个进程中断**。

**改什么**

```python
expert_img = expert_func.build_expert_agent(goal, context, expert)
if expert_img is None:
    available = "、".join(e["name"] for e in expert_func.discover_experts())
    return f"(错误：没有名为 '{expert}' 的专家。可选：{available})"
```

**行数**：5 行

**顺带做**：把 `expert` 参数改成动态 enum，让模型只能选真实存在的专家：

```python
"expert": {
    "type": "string",
    "enum": [e["name"] for e in expert_func.discover_experts()],
}
```

---

### P0-3  压缩结果进程内缓存

**现状**

```python
messages = mfs.get_session_messages(conn, session_id)     # 每轮从 DB 读全量
...
if ms.estimate_tokens(messages) >= COMPRESSION_THRESHOLD:
    messages, new_summary = ms.compress(...)               # 只改内存
```

`compress()` 的结果不回写 DB，所以下一轮 `run_conversation` 又从库里读出全量，**再压一遍**。同一段中段被反复摘要，白烧钱且摘要质量不稳定。

**改什么**

最小修法——模块级缓存：

```python
# main.py
_compact_cache: dict[str, tuple[int, list[dict], str]] = {}

def run_conversation(...):
    cached = _compact_cache.get(session_id)
    if cached and cached[0] == 当前最大 msg id:
        messages, prev = cached[1], cached[2]
    else:
        messages = mfs.get_session_messages(conn, session_id)
        prev = ""
```

压缩后写回缓存：

```python
_compact_cache[session_id] = (current_max_id, messages, new_summary)
```

**行数**：约 25 行

**为什么不做"真正回写 DB"**

回写会破坏 `messages.id` 的递增语义（FTS 索引依赖它），要么删旧插新（破坏 `AUTOINCREMENT` 的可复用性），要么加一张新表。**当前规模下，进程内缓存够用**，重启重压一次的成本可接受。

---

## 三、P1 · 该修（架构缺口，影响可维护性）

### P1-1  role.md 的 `toolsets` 加校验

**现状**

```python
allowed = role["toolsets"] or [""]
child_tools = tool_func.registry.get_definitions(allowed)
```

`role.md` 里写 `toolsets: database`，专家就会拿到 `print_session`（需要 `conn`）→ `conn=None` → `AttributeError`。写错没人拦。

**改什么**

```python
VALID_TOOLSETS = {"terminal", "file", "web"}
bad = [t for t in role["toolsets"] if t not in VALID_TOOLSETS]
if bad:
    raise ValueError(f"专家 {expert} 声明了不可用的 toolset: {bad}")
```

**行数**：10 行

**为什么用 raise 而不是静默过滤**：这是作者写错，不是模型运行时错误。早炸比晚静默好——静默过滤会让你以为专家有某项能力，实际没有。

---

### P1-2  `dispatch` 加审计日志

**现状**

```python
def dispatch(self, name, args, **kwargs):
    entry = self.tools_lib.get(name)
    if not entry:
        return json.dumps({"error": f"Unknown tool: {name}"})
    return entry.handler(args, **kwargs)
```

没有一个地方记录"谁在什么时候调了什么工具"。

**改什么**

```python
def dispatch(self, name, args, *, caller_role=None, **kwargs):
    entry = self.tools_lib.get(name)
    ts = datetime.now().strftime("%H:%M:%S")
    if not entry:
        print(f"  [{ts}] DENY {name}: unknown tool")
        return json.dumps({"error": f"Unknown tool: {name}"})
    if caller_role and entry.Executable_Role != caller_role:
        print(f"  [{ts}] DENY {name}: role={caller_role} not permitted")
        return json.dumps({"error": f"Tool '{name}' is not permitted for role '{caller_role}'"})
    print(f"  [{ts}] ALLOW {name}")
    return entry.handler(args, **kwargs)
```

**行数**：12 行

**价值**：出问题时你能看到"模型试了哪些被拒的调用"，这是排查越界行为的唯一线索。

---

### P1-3  triggers 显式化（抄 BaiZe 的 `renderTriggers`）

**现状**

工具结果以 `role: tool` 消息追加进 `messages`，模型要自己从历史里回忆"上一条结果是什么"。循环超过 10 轮后，靠回忆不可靠。

**改什么**

每轮把上一轮的关键结果显式写成本轮提示的开头：

```python
# run_conversation 里，每轮 for iteration 开头
if last_tool_summary:
    head = "上一轮执行结果：\n" + "\n".join(f"- {s[:150]}" for s in last_tool_summary)
    api_messages.append({"role": "user", "content": head})
```

注意：**拼进 api_messages，不拼进 messages**——否则会重复累积到数据库里。

**行数**：15 行

**为什么值得做**

这是四项里性价比最高的：成本极低，直接改善长循环表现。BaiZe 的 `renderTriggers` 就是这个思路，而且他们把"哪个 worker 完成了哪个 intent、结论是什么"作为本轮 user 输入的第一段。

---

### P1-4  专家轨迹落盘

**现状**

`run_expert_conversation` 里的 `messages` 是纯内存的，跑完 15 轮直接丢弃。`state.db` 里只有父代理收到的那一条 tool 结果。

**改什么**

```python
# run_expert_conversation 返回前
try:
    dump = {"expert": expert, "goal": goal, "messages": messages}
    path = LOG_DIR / "children" / f"{session_id}_{timestamp}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dump, ensure_ascii=False, indent=2), encoding="utf-8")
except Exception:
    pass      # 落盘失败不能影响主流程
```

**行数**：15 行

**价值**：出问题时能复盘"子代理到底试了什么"。现在完全黑盒。

---

## 四、P2 · 可选（能力增强，等有需求再做）

### P2-1  工具级白名单（替代类别级）

现在 `role.md` 写 `toolsets: terminal, file`，粒度是类别。`terminal` 是全权 shell，"收敛"实际没发生。

BaiZe 的做法是**从父代理的工具集里挑子集**，粒度到工具。要做的话：

```yaml
# role.md
tools: [read_file, write_file, terminal]
# 而不是 toolsets: terminal, file
```

代价：失去"专家有主控没有的工具"这种可能（你现在也没有）。

### P2-2  skill 正文检查

现在 `load_skill()` 完全裸奔，而且在 `build_expert_agent` 里是**静态注入 system prompt**——比 tool 结果优先级更高，注入效果更强。

按成本三段：

1. 正则匹配（0 成本）——挡明显注入
2. 结构规范（写文档）——禁止祈使句式正文
3. LLM 审查（每次多一次调用）——只在来源不可信时开

**现在不做**：两个 skill 都是你自己写的，风险≈0。但要**预留空接口**：

```python
def _check_skill_body(name: str, body: str) -> str | None:
    """返回拒绝原因；None 表示通过。以后要加规则就改这里。"""
    return None
```

### P2-3  图结构（basis / 依赖）

BaiZe 的 `exploration_edges` 有 5 种关系，其中 `derived_from` 和 `proves` 就是你说的 basis 溯源。

做到了能解决"任务凭空捏造"的问题。但需要：

- tasks 表加 `depends_on` 和 `basis_ids`
- `compile_plan` 式的校验（环检测、scope、basis 必须指向真实 observation）

**行数**：150+ 行，且要想清楚才做。等你觉得"模型拆出来的步骤没有依据"成为真痛点时再动。

### P2-4  事件驱动主循环

BaiZe 用 `heartbeat + notify + debounce` 替代 `for range`。

**不建议现在做。** 这套机制是为"长跑 + 多 worker 并发 + 外部干预"设计的。你是单线程 CLI，一问一答，`for range(30)` 完全够用。加事件驱动只会增加复杂度，没有收益。

---

## 五、明确不做（照搬会亏）

| 项 | BaiZe 的规模 | 为什么你不该做 |
| --- | --- | --- |
| ToolResolve 的 DB 覆盖 | `tools` 表存 seed，运行时改描述 | 12 个工具，改文案直接改代码更快 |
| Fence（允许清单 + 越权授权） | 需要 UI 让用户配置 allow 规则 | 你没有 UI，规则只能改文件 |
| ActionBudget A0-A4 | 五档配额 + 耗尽即停 | `MAX_ITERATIONS` 已经够 |
| LoopDetector | 动作指纹窗口检测 | 30 轮上限天然防死循环 |
| 7 个 agent 并存 | goals/planner/worker/main/auto/asset_mapper/pentest | 你只有一种编排模式，不需要并存 |
| 双层 prompt 变量系统 | `agent_prompts` + `agent_prompt_vars` + 版本管理 | 直接读 md 文件更简单 |
| JWT / 多用户 / SSE / 前端 | 206 个文件 6.1 万行 | 你是 CLI |
| AGPL 继承 | — | 自己的代码没这个约束 |

---

## 六、落地顺序

```
第 1 周   P0-2（5 行）+ P0-3（25 行）+ P1-3（15 行）
         → 半天工作量，解决"会崩"和"白烧钱"

第 2 周   P0-1（80 行）
         → 计划状态落库 + CHECK 约束，这是结构升级

第 3 周   P1-1（10 行）+ P1-2（12 行）+ P1-4（15 行）
         → 权限校验 + 审计 + 可复盘

之后按需  P2-1 / P2-2 / P2-3
```

**如果只做一件事**：P0-1。它一次性解决"计划是内存态"这个最根本的架构债，而且改动集中在建表和三个 todo 工具里，不动主循环。

---

## 七、一句话总结

BaiZe 那套东西的本质是：**用数据库约束和代码拓扑，把"模型可能做错的事"变成"做不到的事"**。

- 状态非法 → CHECK 拒绝写入
- 工具越界 → 不在 tools 数组里
- 子代理提权 → 只能从父集里挑
- skill 注入 → 正文在进上下文前就被拦

你现在做的所有约束都是"事后检查"（handler 里的 if）。升级方向是**把它们前移到"结构层"**——表约束、工具装配、数据通路。这就是 P0-1 和 P1-1 的价值。
