"""Check the shipped launcher and MCP SDK without a daemon or CAD session."""
import asyncio
from pathlib import Path
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def smoke(launcher):
    with tempfile.TemporaryDirectory(prefix="macsw-mcp-") as home:
        params = StdioServerParameters(command=str(launcher.absolute()), args=["mcp", "serve"],
                                       env={"HOME": home, "MACSW_WINEPREFIX": home + "/bottle"})
        async with asyncio.timeout(30), stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                hello = await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                if hello.serverInfo.name != "swcli" or not {"status", "execute"} <= names:
                    raise RuntimeError("Packaged SWCLI MCP discovery failed")
    print("Packaged SWCLI MCP handshake, tool discovery and shutdown passed")


if __name__ == "__main__":
    asyncio.run(smoke(Path(sys.argv[1])))
