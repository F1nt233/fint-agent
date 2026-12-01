from ..tool_func import registry
from resource import config

def handle_read_file(args, **kwargs):
    """定义读文件这个工具的处理函数"""
    path = args.get("path", "")
    try:
        with open(path, "r", encoding="utf-8") as file_handle:
            content = file_handle.read(100000)
        return content if content else "(空文件)"
    except Exception as exc:
        return f"(错误: {exc})"


registry.register(
    name="read_file",
    toolset="file",
    Executable_Role=(config.ROLE_MAIN,config.ROLE_EXPERT),
    schema={
        "name": "read_file",
        "description": "读取文件内容，最多读取 100000 字符。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径",
                }
            },
            "required": ["path"],
        },
    },
    handler=handle_read_file,
)