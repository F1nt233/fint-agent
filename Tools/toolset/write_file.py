from ..tool_func import registry
from resource import config
import os
from pathlib import Path

# 相对路径统一收口到这个目录，避免临时脚本/探测产物污染项目根目录
TEST_DIR = Path(__file__).resolve().parent.parent.parent / "test"

def handle_write_file(args, **kwargs):
    """往文件内写入文本或者创建文件"""
    path = args.get("path", "")
    content = args.get("content", "")

    # 相对路径（不含盘符、非绝对路径）强制落到 test/ 下；绝对路径保持原样
    if not os.path.isabs(path):
        path = str(TEST_DIR / path)

    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as file_handle:
            file_handle.write(content)
        return f"在为{path}的路径写入了长度为{len(content)}的文件"
    except Exception as exc:
        return f"(error: {exc})"


registry.register(
    name="write_file",
    toolset="file",
    Executable_Role=(config.ROLE_MAIN,config.ROLE_EXPERT),
    schema={
        "name": "write_file",
        "description": "往文件内写入文本或者创建文件",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径",
                },
                "content": {
                    "type": "string",
                    "description": "要写入的内容",
                },
            },
            "required": ["path", "content"],
        },
    },
    handler=handle_write_file,
)
