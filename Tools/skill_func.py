"""技能的发现、解析与读取。所有逻辑在这里，工具文件只负责注册。"""
from pathlib import Path
SKILLS_DIR = Path(__file__).resolve().parent.parent / "resource" / "skills"

DELIM = "---"


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """拆分 SKILL.md：文件头用 --- 包一段 key: value，之后是正文。

    返回 (metadata, body)；没有 frontmatter 时返回 ({}, 原文)。
    """
    if not text.startswith(DELIM):
        return {}, text

    parts = text.split(DELIM, 2)
    if len(parts) < 3:
        return {}, text

    metadata: dict[str, str] = {}
    for line in parts[1].strip().splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata[key.strip()] = value.strip()

    return metadata, parts[2].strip()


def _render_skill(name: str, description: str, body: str) -> str:
    """把三段拼回 SKILL.md 的磁盘格式。"""
    return f"{DELIM}\nname: {name}\ndescription: {description}\n{DELIM}\n\n{body}"


def _resolve_skill_dir(name: str) -> Path | None:
    """把模型给的 name 解析成 SKILLS_DIR 的直接子目录，拒绝路径穿越。

    没有这层防护，name 传 ".." 会指到 resource/，后续 rmtree 能删掉整个目录。
    """
    if not name or "/" in name or "\\" in name:
        return None
    candidate = (SKILLS_DIR / name).resolve()
    if candidate.parent != SKILLS_DIR.resolve():
        return None
    return candidate


def discover_skills() -> list[dict]:
    """扫描目录，只读 frontmatter 不读正文。

    返回 [{"name", "description", "path"}]，按目录名排序。
    """
    if not SKILLS_DIR.exists():
        return []

    skills = []
    for skill_dir in sorted(SKILLS_DIR.iterdir()):
        # 只读直接子目录，忽略 _ 开头的隐藏目录
        if not skill_dir.is_dir() or skill_dir.name.startswith("_"):
            continue
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.exists():
            continue
        try:
            metadata, _body = _parse_frontmatter(skill_file.read_text(encoding="utf-8"))
        except OSError:
            continue
        skills.append({
            "name": metadata.get("name", skill_dir.name),
            "description": metadata.get("description", "(无描述)"),
            "quality": int(metadata.get("quality", 0) or 0),      # ← 新增
            "path": str(skill_file),
        })
    return skills


def render_skill_index() -> str:
    """渲染成可以直接拼进 system prompt 的清单段。没有技能时返回空串。"""
    skills = discover_skills()
    if not skills:
        return ""
    lines = [f"- **{s['name']}**: {s['description']}" for s in skills]
    return "# Available Skills\nUse skill_view to load full content.\n" + "\n".join(lines)


def load_skill(name: str) -> str | None:
    """按名称取回正文。找不到或名字非法返回 None。"""
    skill_dir = _resolve_skill_dir(name)
    if skill_dir is None:
        return None
    skill_file = skill_dir / "SKILL.md"
    if not skill_file.exists():
        return None

    metadata, body = _parse_frontmatter(skill_file.read_text(encoding="utf-8"))
    title = metadata.get("name", name)
    desc = metadata.get("description", "")
    return f"=== Skill: {title} ===\n{desc}\n\n{body}"
