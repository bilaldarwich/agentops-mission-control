"""Allowlisted MCP stdio client. No arbitrary MCP hosts, tools or commands."""
import asyncio
import json
import os
import sys
from .tools import READ_FUNCTIONS, execute_read_tool

async def call_mcp(name: str, text: str) -> dict:
    if name not in READ_FUNCTIONS:
        raise ValueError("Unknown read-only tool")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=["-m", "backend.mcp_server"])
    async with asyncio.timeout(20):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await session.call_tool(name, {"text": text[:12000]})
                if result.isError:
                    raise RuntimeError("MCP tool error")
                structured = result.structuredContent
                if structured is not None:
                    return structured
                return json.loads(result.content[0].text)

def read_tool(name: str, text: str) -> dict:
    if os.getenv("TOOL_TRANSPORT", "direct") == "mcp":
        return asyncio.run(call_mcp(name, text))
    return execute_read_tool(name, text)
