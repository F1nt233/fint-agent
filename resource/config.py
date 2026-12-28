import os
import re
from pathlib import Path

def _load_dotenv(path: Path) -> None:
    """读取项目根目录的 .env（如果存在），不覆盖已有的环境变量。

    这样做是为了不用额外依赖 python-dotenv：一行 KEY=VALUE，忽略空行和 # 注释。
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

_load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# 密钥从环境变量读取（或项目根目录的 .env），不写进仓库
API_KEY = os.getenv("DEEPSEEK_API_KEY", "")

# API base URL
BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")

# Model to use
BASE_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")

# 单次loop数限制
MAX_ITERATIONS=30

#上下文压缩参数
COMPRESSION_THRESHOLD = 50000       # 估算 token 超过这个阈值就触发压缩
PROTECT_FIRST = 3                   # 头部保护区消息数（user 首问 + 早期工具成果往往最关键）
KEEP_RECENT_TOOL_RESULTS = 3        # 仅保留最近 N 条 tool 输出原文，更早的清空占位
TAIL_TOKEN_BUDGET = 20000           # 尾部预算：从后往前累加，直到撞线，留给模型"最近记忆"
SUMMARY_MAX_TOKENS = 3000           # 摘要 LLM 调用的 max_tokens
SUMMARY_PER_MSG_CHARS = 2000        # 喂给摘要器时，单条消息的截断上限
COMPRESSION_MIN_SHRINK = 0.9        # 压缩后必须降到原 token 的 90% 以下，否则视为卡死

#截断续写
CONTINUE_MESSAGE = "Please continue from where you left off."
MAX_CONTINUATIONS = 3               # 单轮对话内最多自动续写几次

#子代理委托
MAX_CHILD_ITERATIONS = 50

# 数据库固定放在脚本同目录的 logs 下，和从哪个目录启动无关
BASE_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
DB_PATH = str(LOG_DIR / "state.db")

#skill库地址
SKILLS_DIR = BASE_DIR / "resource" / "skills"
DRAFT_DIR = SKILLS_DIR / "_drafts"
LOG_DIR = BASE_DIR / "logs" / "reflect"
TEMPLATE_FILE = BASE_DIR / "resource" / "templates" / "SKILL_example.md"

# skill引入参数
MAX_TRACE_CHARS = 24000
PER_MSG_CHARS = 300
MAX_TOOL_OUTPUT_CHARS = 600
NAME_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
REQUIRED_SECTIONS = ("# 何时用", "# 步骤", "# 判据", "# 反模式")
ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z])[A-Za-z]:[\\/]"                          # C:\ 或 C:/
    r"|\\\\"                                                 # UNC \\server
    r"|(?:^|[\s\"'(])/(?:home|Users|mnt|root|tmp|opt|d)/"    # unix / git-bash
    r"|(?:^|[\s\"'(])~/"                                     # ~/
)


#退出时自动复盘
REFLECT_ON_EXIT = True
REFLECT_MIN_TOOL_CALLS = 8        # 工具调用少于这个数就不跑，省一次 API
QUALITY_THRESHOLD = 8            # 复盘后技能质量低于这个值就不入库

# 错误标识
FAIL_MARKERS = (
    "error", "Error", "Traceback", "Exception",
    "not found", "No such file", "Permission denied",
    "错误", "失败", "找不到", "不是内部或外部命令",
)


# 调用者身份：主控 / 专家代理
ROLE_MAIN = "fint-agent"
ROLE_EXPERT = "expert"
VALID_ROLES = (ROLE_MAIN, ROLE_EXPERT)

#可以处于的合法状态
VALID_STATUS = ("pending", "in_progress", "completed", "skipped", "blocked")

#合法状态的标识
STATUS_MARK = {
    "pending":     "[ ]",
    "in_progress": "[~]",
    "completed":   "[x]",
    "skipped":     "[-]",
    "blocked":     "[!]",
}

# 合法迁移：当前状态 -> 允许迁到
TRANSITIONS = {
    "pending":     {"in_progress", "skipped", "blocked", "pending","completed"},
    "in_progress": {"completed", "blocked", "pending", "in_progress"},
    "blocked":     {"pending", "skipped", "blocked"},
    "completed":   {"pending", "completed"},     # 只能显式重开
    "skipped":     {"pending", "skipped"},
}

# 搜索服务：bocha(博查)
SEARCH_PROVIDER = "bocha"
BOCHA_API_KEY = os.getenv("BOCHA_API_KEY", "")          # 从 open.bochaai.com 控制台拿

#规划图参数
"""
ASSET_TYPES是资产图节点类型,包含根域名、子域名、IP、服务、端点和凭证。
KINDS是意图节点类型,包含目标、意图、事实和发现。
REL_TYPES是意图关系类型,包含生成、依赖、产生、关于、依据和针对。
MAX_ATTEMPT是最大尝试次数,OBJECTIVE_MAX是写库前截断长度,防止planner灌长文本。
ALLOWED_STATES是每种意图节点类型允许的状态,DEFAULT_STATE是默认状态。
TRANSITIONS是每种意图节点类型允许的状态迁移。
"""
ASSET_TYPES = ("root_domain", "subdomain", "ip", "service", "endpoint", "credential")
KINDS = ("goal", "intent", "fact", "finding")
REL_TYPES = ("spawns", "depends_on", "yields", "about", "justifies", "targets")
MAX_ATTEMPT = 3
OBJECTIVE_MAX = 200          # 写库前截断，防 planner 灌长文本

ALLOWED_STATES = {
    "goal":    ("open", "met", "abandoned"),
    "intent":  ("pending", "ready", "active", "done", "failed", "abandoned"),
    "fact":    ("confirmed", "dismissed"),
    "finding": ("confirmed", "dismissed"),
}
DEFAULT_STATE = {"goal": "open", "intent": "pending", "fact": "confirmed", "finding": "confirmed"}

TRANSITIONS = {
    "goal":    {"open": {"met", "abandoned"}},
    "intent":  {"pending": {"ready", "abandoned","active"},
                "ready":   {"active", "abandoned"},
                "active":  {"done", "failed", "abandoned"},
                "failed":  {"ready", "abandoned"}},
    "fact":    {"confirmed": {"dismissed"}},
    "finding": {"confirmed": {"dismissed"}},
}