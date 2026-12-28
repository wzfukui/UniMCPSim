"""仅用于本地验证的动态工具与异步模拟器。"""

import asyncio
from dataclasses import dataclass, field
from secrets import token_urlsafe

import mcp_types as types
from jsonschema import Draft202012Validator
from mcp import MCPError
from mcp.server import CacheHint, Server, ServerRequestContext

VIRUS = "/Security/VirusTotal"
JIRA = "/Ticketing/Jira"


@dataclass(frozen=True)
class Definition:
    parameter: str
    result: str

    def schema(self) -> dict:
        return {
            "type": "object",
            "properties": {self.parameter: {"type": "string", "minLength": 1}},
            "required": [self.parameter],
            "additionalProperties": False,
        }


@dataclass
class Store:
    """在测试中直接修改，模拟后台写入。每个凭据对应独立主体。"""

    token_a: str = field(default_factory=token_urlsafe, repr=False)
    token_b: str = field(default_factory=token_urlsafe, repr=False)
    disabled: set[str] = field(default_factory=set)
    tools: dict[str, dict[str, Definition]] = field(
        default_factory=lambda: {
            VIRUS: {"lookup": Definition("ip", "clean")},
            JIRA: {"lookup": Definition("issue", "open")},
        }
    )

    grants: dict[str, set[str]] = field(default_factory=lambda: {"A": {VIRUS}, "B": {JIRA}})

    def authenticate(self, token: str | None) -> str | None:
        return {self.token_a: "A", self.token_b: "B"}.get(token)


@dataclass
class Generator:
    delay: float = 0
    timeout: float = 2
    started: asyncio.Event = field(default_factory=asyncio.Event)

    async def generate(self, definition: Definition, value: str) -> str:
        self.started.set()
        await asyncio.sleep(self.delay)
        return f"{definition.parameter}={value} → {definition.result}"


def current_tools(ctx: ServerRequestContext) -> dict[str, Definition]:
    return ctx.request.state.tools


def build_server(generator: Generator) -> Server:
    async def list_tools(ctx: ServerRequestContext, params) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(name=name, input_schema=definition.schema())
                for name, definition in current_tools(ctx).items()
            ]
        )

    async def call_tool(ctx: ServerRequestContext, params: types.CallToolRequestParams):
        definition = current_tools(ctx).get(params.name)
        if definition is None:
            raise MCPError(types.INVALID_PARAMS, "工具不存在")
        args = params.arguments or {}
        if not Draft202012Validator(definition.schema()).is_valid(args):
            raise MCPError(types.INVALID_PARAMS, "工具参数不符合当前应用的定义")
        await ctx.session.report_progress(0, total=1)
        try:
            async with asyncio.timeout(generator.timeout):
                text = await generator.generate(definition, args[definition.parameter])
        except TimeoutError:
            return types.CallToolResult(
                is_error=True, content=[types.TextContent(type="text", text="生成超时")]
            )
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)])

    return Server(
        "UniMCPSim-PoC",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        cache_hints={"tools/list": CacheHint(), "server/discover": CacheHint()},
    )
