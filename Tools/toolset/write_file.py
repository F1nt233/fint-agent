from ..tool_func import registry
from resource import config
import os

def handle_write_file(args, **kwargs):
    """往文件内写入文本或者创建文件"""
    path = args.get("path", "")
    content = args.get("content", "")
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
