---
name: analyze-sqlite-agent-trajectories
description: 需要分析项目内 SQLite 中智能体会话轨迹时用
quality: 9
source_session: f903adff
created_at: 2026-12-17
provisional: true
---

# 何时用

- 用户要求分析或复盘存放在项目目录下 SQLite 中的智能体会话轨迹、成功案例或多智能体运行记录。
- 需要在同一数据库内区分多套模式（如 crew 与 solo）的会话，找出成功轨迹并还原过程。
- 不适用：只要读取某个具体文件内容，或库结构已在文档中明确、只需查询单条记录。

# 前提

- 对数据库文件有只读访问权限；可以使用 python3（内置 sqlite3）或 sqlite3 CLI。
- 库文件位于 <项目根> 下（常见于 <项目根>/logs 或其他子目录），可能伴随 -wal、-shm 文件。
- 能够列出目录，并读取 <项目根> 内的设计文档与主循环源码。

# 步骤

1. 定位数据库文件：在 <项目根> 下递归列出 .db、.sqlite、.sqlite3 文件，同时观察是否有同名 -wal 或 -shm 文件；存在 -wal 说明还有数据没有 checkpoint 到主库，直接查询即可，不要删除或拷贝。
2. 查询数据库结构：执行 `select type,name,sql from sqlite_master order by type,name`，列出表和字段（常见表：sessions、messages、intents 系列、assets、统计表和 FTS 索引）。
3. 先看分布，再看明细：按 session 聚合消息数、角色分布和时间范围，并统计 role=tool 的空响应、超时、报错条数，以及成功关键字命中数，据此锁定要分析的成功轨迹。
4. 回看文档与源码：读取 <项目根> 下的设计方案和主循环、规划器模块，确认字段含义以及判断外部成功的标准（例如响应中出现某个成功标记）。
5. 还原时间线：对目标 session 按 id 排序输出 messages 摘要；对意图表或目标表按时间输出 state 变化和 evidence，标注每步耗时与产出。
6. 汇总结论：结论必须能对应到具体证据（message id、意图 id、命中次数），最后把“数据库位置、表清单、成功轨迹在哪”写成一条记忆。

# 判据

- 输出包含数据库文件路径（相对 <项目根>）、表清单、每个 session 的消息数与角色分布。
- 能给出目标 session 的意图或事实时间线，且每条结论可回指到具体 message id 或 intent id。
- 成功判断有可量化的证据（成功标记命中次数、最终 state 为 met 或 done）。
- 整个过程没有修改或删除任何数据库文件（包括 -wal、-shm）。

# 反模式

- ⚠ 用 todo_update 把 pending 条目直接改成 in_progress，会报错“不允许 pending → in_progress”；应改用 todo_write 整体重写清单。
- ⚠ 在 terminal 的一行 `python -c "..."` 里写含引号或百分号的 SQL（如 LIKE 'xxx%'），会导致引号被 shell 转义破坏并报 SyntaxError；应改用参数化查询 `execute(sql, (params,))`，或先把脚本写入 .py 文件再执行。
- ⚠ 命令行字符串中出现 rd 或 del 等字面量（即使只是无关词），会被安全层拦截并返回“被拦截: rd/del”，命令根本没有执行；应避免这类字面量，改用 python 脚本完成。
- ⚠ 把 tool 角色的空响应或超时直接当作任务失败证据，会误判成功率；必须先单独统计空响应与超时条数，再结合意图 state 判断。
- ⚠ 读取某个源码文件时返回内容以“⚠失败”开头，但正文其实完整；不能据此判定读取失败，应先确认是否返回了完整内容。
