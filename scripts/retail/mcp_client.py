"""Direct MCP demo and an opt-in DeepSeek agent for local retail snapshots."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

from retail_settings import settings


TOOLS = {"query_sales", "query_inventory", "query_sales_rank", "query_orders"}
ENDPOINT = "/api/retail/mcp"
MODEL = "deepseek-flash"


class DemoError(Exception):
    pass


def credentials(args):
    username, password = os.environ.get("ERP_MCP_USERNAME"), os.environ.get("ERP_MCP_PASSWORD")
    if username or password:
        if not (username and password):
            raise DemoError("Set both ERP_MCP_USERNAME and ERP_MCP_PASSWORD.")
        return username, password
    values = settings(args.env_file) if args.env_file.is_file() else {}
    if not (password := values.get(f"RETAIL_{args.role.upper()}_PASSWORD")):
        raise DemoError(f"The password for {args.role} is missing from the local settings.")
    return args.role, password


@asynccontextmanager
async def connect(url, auth=None):
    endpoint = urlsplit(url)
    if (endpoint.scheme != "http" or endpoint.hostname not in {"localhost", "127.0.0.1"}
            or endpoint.username is not None or endpoint.path != ENDPOINT or endpoint.query or endpoint.fragment):
        raise DemoError(f"Use a loopback HTTP endpoint such as http://127.0.0.1:28088{ENDPOINT}.")
    async with httpx.AsyncClient(auth=auth, trust_env=False, timeout=15, follow_redirects=False) as client:
        async with streamable_http_client(url, http_client=client, terminate_on_close=False) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                initialized = await asyncio.wait_for(session.initialize(), timeout=20)
                yield initialized, session


def from_cli(words, tool):
    values = {}
    properties = tool.inputSchema.get("properties", {})
    for word in words:
        key, separator, value = word.partition("=")
        if not separator or key not in properties or key in values:
            raise DemoError("Use distinct schema fields in key=value form. Run list to see the schema.")
        values[key] = int(value) if properties[key]["type"] == "integer" else value
    return values


async def invoke(session, name, arguments):
    result = await asyncio.wait_for(session.call_tool(name, arguments), timeout=20)
    if not isinstance(result.structuredContent, dict):
        if result.isError:
            return result.model_copy(update={"structuredContent": {
                "error": {"code": "SDK_REJECTED", "message": "The MCP server rejected the request before execution."}}})
        raise DemoError("The MCP tool did not return structured data.")
    return result


async def agent(session, tools, question, key):
    if not key:
        raise DemoError("Set DEEPSEEK_API_KEY in the process or the project-local env file.")
    if not question.strip() or len(question) > 500:
        raise DemoError("The agent accepts a single question of up to 500 characters.")
    messages = [
        {"role": "system", "content": "你是本地零售演示助手。需要数据时调用工具。仅依据工具返回，"
                                      "报告日期、币种和数据来源；权限拒绝时说明限制，不猜测结果。"},
        {"role": "user", "content": question},
    ]
    advertised = [{"type": "function", "function": {"name": t.name, "description": t.description,
                   "parameters": t.inputSchema}} for t in tools]
    trace, usage = [], []
    async with httpx.AsyncClient(timeout=25, follow_redirects=False) as provider:
        for _ in range(3):
            response = await provider.post("https://api.deepseek.com/chat/completions",
                headers={"Authorization": "Bearer " + key},
                json={"model": MODEL, "thinking": {"type": "disabled"}, "messages": messages,
                      "tools": advertised, "temperature": 0, "max_tokens": 512})
            if not response.is_success:
                raise DemoError(f"DeepSeek returned HTTP {response.status_code}.")
            payload = response.json()
            usage.append({field: payload.get("usage", {}).get(field) for field in
                          ("prompt_tokens", "completion_tokens", "total_tokens")})
            message = payload["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            if not calls:
                return {"kind": "live_deepseek_agent", "model": payload["model"], "tools": trace,
                        "usage": usage, "answer": message.get("content")}
            if len(trace) + len(calls) > 3:
                raise DemoError("The agent reached its tool-call limit.")
            messages.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
            for call in calls:
                function = call["function"]
                name = function["name"]
                if name not in {tool.name for tool in tools}:
                    raise DemoError("The provider requested an unadvertised tool.")
                arguments = json.loads(function["arguments"])
                result = await invoke(session, name, arguments)
                trace.append({"tool": name, "arguments": arguments, "isError": bool(result.isError),
                              "result": result.structuredContent})
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": json.dumps(result.structuredContent, ensure_ascii=False)})
    raise DemoError("The agent reached its model-round limit.")


async def run(args):
    async with connect(args.url, credentials(args)) as (initialized, session):
        tools = (await session.list_tools()).tools
        indexed = {tool.name: tool for tool in tools}
        if indexed.keys() != TOOLS:
            raise DemoError("The MCP server did not advertise exactly the four expected ERP tools.")
        if args.command == "list":
            return {"kind": "direct_mcp_discovery", "protocol": initialized.protocolVersion,
                    "tools": [tool.model_dump(exclude_none=True) for tool in tools]}, 0
        if args.command == "check":
            outcome = await invoke(session, "query_sales", {"from": "2010-01-05", "until": "2010-01-06"})
            return {"kind": "direct_mcp_check", "protocol": initialized.protocolVersion,
                    "tools": sorted(indexed), "result": outcome.structuredContent}, int(bool(outcome.isError))
        if args.command == "call":
            if args.tool not in indexed:
                raise DemoError("Unknown tool. Run list to see the tool names.")
            result = await invoke(session, args.tool, from_cli(args.fields, indexed[args.tool]))
            return {"kind": "direct_mcp_call", "tool": args.tool, "isError": bool(result.isError),
                    "result": result.structuredContent}, int(bool(result.isError))
        config = settings(args.env_file) if args.env_file.is_file() else {}
        report = await agent(session, tools, args.question, os.environ.get("DEEPSEEK_API_KEY")
                             or config.get("DEEPSEEK_API_KEY"))
        return report, 0


def error_message(error):
    if isinstance(error, BaseExceptionGroup):
        return error_message(error.exceptions[0])
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        messages = {401: "Check the configured username and password.", 403: "The local transport rejected the request.",
                    404: "Start the retail app with MCP enabled."}
        return f"HTTP {code}. {messages.get(code, '')}".strip()
    if isinstance(error, (httpx.ConnectError, TimeoutError, httpx.TimeoutException)):
        return "The endpoint is unreachable or timed out. Check the BAT log and port."
    if isinstance(error, DemoError):
        return str(error)
    if isinstance(error, McpError):
        if error.error.message == "Session terminated":
            return "The server did not expose an active MCP endpoint. Check its port and MCP setting."
        return f"MCP protocol error ({error.error.code})."
    if isinstance(error, (ValueError, KeyError, TypeError)):
        return "Invalid argument or unexpected response format."
    return "The MCP demo failed. Check the selected command, local settings and server log."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("ERP_MCP_URL", "http://127.0.0.1:28088" + ENDPOINT))
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--role", choices=("employee", "finance", "warehouse", "admin"), default="finance")
    parser.add_argument("--output", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("check")
    call = commands.add_parser("call")
    call.add_argument("tool")
    call.add_argument("fields", nargs="*", metavar="key=value")
    live = commands.add_parser("agent")
    live.add_argument("--live-model", action="store_true", required=True)
    live.add_argument("question")
    args = parser.parse_args()
    try:
        result, code = asyncio.run(run(args))
        formatted = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(formatted, encoding="utf-8")
        print(formatted, end="")
        return code
    except (Exception, KeyboardInterrupt) as error:
        print(error_message(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
