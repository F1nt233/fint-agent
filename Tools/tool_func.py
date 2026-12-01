from typing import Callable
from dataclasses import dataclass
from resource import config 
import json


@dataclass
class Tool_unit:
    """工具定义入口，包含工具名称(name)，工具类型(toolset)，可执行专家类型(Executable_Role),模型调用范式(schema)和调用函数(handler)"""
    name: str
    toolset: str
    Executable_Role:tuple[str,...]
    schema: dict
    handler: Callable

class ToolRegistry:
    """工具注册类"""

    def __init__(self):
        """tools_lib 是工具注册表(传的就是这个),key 是工具名称,value 是 Tool_unit 实例"""
        self.tools_lib: dict[str, Tool_unit] = {}

    def register(
        self,
        name: str,
        toolset: str,
        schema: dict,
        handler: Callable,
        Executable_Role: tuple[str,...] = (config.ROLE_MAIN,),
    ):
        """正式注册一个工具到 registry"""
        if name in self.tools_lib:
            print(f"  [warn] 工具重名，后者覆盖: {name}")
        self.tools_lib[name] = Tool_unit(
            name=name,
            toolset=toolset,
            Executable_Role = tuple(Executable_Role),
            schema=schema,
            handler=handler,
        )

    def dispatch(self, name: str, args: dict,*,Executable_Role:str = config.ROLE_MAIN, **kwargs) -> str:
        """在注册表中搜索工具并调用其 handler,返回结果字符串"""
        entry = self.tools_lib.get(name)
        if not entry:
            return json.dumps({"error": f"Unknown tool: {name}"})
        if Executable_Role not in entry.Executable_Role:
            return json.dumps(
                {"error": f"Tool '{name}' is not permitted for role '{Executable_Role}'"},
                ensure_ascii=False,
            )
        return entry.handler(args, **kwargs)


    def get_definitions(
        self,
        enabled_toolsets: list[str] | None = None,
        Executable_Role:str| None = None,
    ) -> list[dict]:
        """返回注册表中所有工具的 schema 定义，按 toolset 过滤"""
        definitions = []
        for entry in self.tools_lib.values():
            if Executable_Role is not None and Executable_Role not in entry.Executable_Role:
                continue
            if enabled_toolsets and entry.toolset not in enabled_toolsets:
                continue
            definitions.append({"type": "function", "function": entry.schema})
        return definitions

    def validate(self) -> list[str]:
        """启动自检：把声明错误在启动时暴露，而不是等模型调用时才炸。"""
        problems = []
        for name, e in self.tools_lib.items():
            if e.schema.get("name") != name:
                problems.append(f"{name}: schema.name 与注册名不一致（{e.schema.get('name')}）")
            params = e.schema.get("parameters", {})
            props = params.get("properties", {})
            missing = [r for r in params.get("required", []) if r not in props]
            if missing:
                problems.append(f"{name}: required 里有未定义的参数 {missing}")
            bad = [r for r in e.Executable_Role if r not in config.VALID_ROLES]
            if bad:
                problems.append(f"{name}: 未知 role {bad}，可选 {config.VALID_ROLES}")
            if not e.Executable_Role:
                problems.append(f"{name}: roles 为空，任何身份都调不到")
            if not callable(e.handler):
                problems.append(f"{name}: handler 不可调用")
        return problems

registry = ToolRegistry()