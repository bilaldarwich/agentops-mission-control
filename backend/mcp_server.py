"""Optional local MCP server: three bounded read-only evidence tools."""
from mcp.server.fastmcp import FastMCP
from .tools import execute_read_tool

server = FastMCP("mission-control-evidence")

@server.tool()
def extract_highlights(text: str) -> dict:
    """Extract release highlights from supplied text."""
    return execute_read_tool("extract_highlights", text)

@server.tool()
def inspect_evidence(text: str) -> dict:
    """Classify supplied service health observations; never probes a host."""
    return execute_read_tool("inspect_evidence", text)

@server.tool()
def summarize_input(text: str) -> dict:
    """Normalize and excerpt supplied text."""
    return execute_read_tool("summarize_input", text)

if __name__ == "__main__":
    server.run(transport="stdio")
