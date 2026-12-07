#外部包
from pathlib import Path
from datetime import datetime
#依赖项（内部包）
from Tools import skill_func,expert_func
from memory import memory_store as mstore
from memory import memory_summarise as ms
from resource import config


# 数据库固定放在脚本同目录的 logs 下，和从哪个目录启动无关
BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
DB_PATH = str(LOG_DIR / "state.db")

#soul提示词路径
PROMPT_DIR = BASE_DIR / "resource" / "prompt_set"


#agent人格/身份定义；缺失就给一个保底串
def load_soul() -> str:
    soul_file = str(PROMPT_DIR / "soul.md")
    if Path(soul_file).exists():
        return Path(soul_file).read_text(encoding="utf-8")[:20000]
    return "你是一个优秀的通用智能体"

#taskstate辅助提示词
def load_task_guidance() -> str:
    task_guidance = str(PROMPT_DIR / "TASK_GUIDANCE.md")
    if Path(task_guidance).exists():
        return Path(task_guidance).read_text(encoding="utf-8")[:20000]
    return "你知道工具的使用"

#把taskState的prompt也拼接
def compose_system_prompt(cached_prompt: str, task_state: ms.TaskState) -> str:
    """把活的 TaskState 拼到缓存提示词后面（这部分不参与缓存）。"""
    stamp = f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    rendered = task_state.render()
    if not rendered:
        return f"{cached_prompt}\n\n{stamp}"
    return f"{cached_prompt}\n\n{stamp}\n\n{rendered}"

#agent跨会话记忆；缺失就返回空串,未实现
def load_memory() -> str:
    entries = mstore.load_entries(mstore.MEMORY_FILE)
    return mstore.render_entries(entries) if entries else ""


def load_user_profile() -> str:
    entries = mstore.load_entries(mstore.USER_FILE)
    return mstore.render_entries(entries) if entries else ""

#项目上下文：按优先级找配置文件，找不到返回空串
def find_project_context(cwd: str) -> str:
    for name in [".fint.md", "FINT.md"]:
        path = Path(cwd) / name
        if path.exists():
            return path.read_text(encoding="utf-8")[:20000]

    for name in ["AGENTS.md", "CLAUDE.md", ".cursorrules"]:
        path = Path(cwd) / name
        if path.exists():
            return path.read_text(encoding="utf-8")[:20000]

    return ""

#提示词拼装：顺序即优先级：身份在最前，记忆次之，技能与项目上下文随后，最后注入任务指引
def build_system_prompt() -> str:
    parts = [load_soul()]

    memory = load_memory()
    if memory:
        parts.append(f"# Memory\n{memory}")

    user = load_user_profile()
    if user:
        parts.append(f"# User Profile\n{user}")

    skill = skill_func.render_skill_index()
    if skill:
        parts.append(f"#skill_list\n{skill}")

    expert = expert_func.render_expert_index()
    if expert:
        parts.append(f"#expert_list\n{expert}")

    project = find_project_context(str(Path.cwd()))
    if project:
        parts.append(f"# Project Context\n{project}")

    parts.append(load_task_guidance())
    return "\n\n".join(parts)