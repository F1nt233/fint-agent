"""跨会话长期记忆：两个 Markdown 文件，§ 分隔条目。"""
from pathlib import Path

# 放在项目里，和 resource/prompt_set/soul.md 一个思路
MEMORY_DIR = Path(__file__).resolve().parent.parent / "resource" / "prompt_set"
MEMORY_FILE = MEMORY_DIR / "MEMORY.md"
USER_FILE = MEMORY_DIR / "USER.md"

ENTRY_SEP = "\n\n\u00a7\n\n"          # § 分隔，正文几乎不会出现这个字符

MEMORY_CHAR_LIMIT = 2200
USER_CHAR_LIMIT = 1375


def parse_entries(text: str) -> list[str]:
    if not text.strip():
        return []
    return [entry.strip() for entry in text.split("\u00a7") if entry.strip()]


def render_entries(entries: list[str]) -> str:
    return ENTRY_SEP.join(entries)


def load_entries(path: Path) -> list[str]:
    if not path.exists():
        return []
    return parse_entries(path.read_text(encoding="utf-8"))


def save_entries(path: Path, entries: list[str], char_limit: int) -> str:
    """写盘；超限时从末尾裁掉，返回提示文本。"""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    text = render_entries(entries)
    warning = ""
    if len(text) > char_limit:
        while entries and len(render_entries(entries)) > char_limit:
            entries.pop()
        text = render_entries(entries)
        warning = f"已裁剪到 {len(entries)} 条以符合 {char_limit} 字符上限"
    path.write_text(text, encoding="utf-8")
    return warning