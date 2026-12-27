"""Check the shipped Skill, CLI and MCP SDK without a daemon or CAD session."""
import asyncio
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


REQUIRED_TOOLS = {"status", "daemon_start", "daemon_stop", "capabilities", "execute", "batch_check"}


def offline_example(launcher):
    guide = launcher.parent.parent / "Resources/SWCLI/skills/macsw/references/mcp.md"
    # Only read JSON data. Never execute commands from the packaged documentation.
    for block in re.findall(r"^```json\n(.*?)\n```$", guide.read_text(encoding="utf-8"), re.M | re.S):
        if re.match(r'\s*\{\s*"plan"\s*:', block):
            plan = json.loads(block)["plan"]
            if isinstance(plan, list) and plan:
                return plan
    raise RuntimeError("Missing inline batch_check example in packaged mcp.md")


async def smoke(launcher, version):
    launcher = launcher.absolute()
    plan = offline_example(launcher)
    with tempfile.TemporaryDirectory(prefix="macsw-mcp-") as home:
        env = {"HOME": home, "MACSW_WINEPREFIX": home + "/bottle", "PATH": "/usr/bin:/bin"}

        def cli(*args):
            return json.loads(subprocess.check_output([launcher, *args, "--json"], env=env, timeout=30))

        if cli("version").get("client_version") != version:
            raise RuntimeError(f"Packaged CLI does not match SWCLI {version}")
        example = Path(home) / "plan.json"
        example.write_text(json.dumps(plan), encoding="utf-8")
        report = cli("batch-check", example)
        if (report.get("offline") is not True or report.get("executed") is not False
                or report.get("live_state_checked") is not False or report.get("step_count") != len(plan)):
            raise RuntimeError("Packaged CLI failed the offline batch contract")

        params = StdioServerParameters(command=str(launcher), args=["mcp", "serve"], env=env)
        async with asyncio.timeout(30), stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                hello = await session.initialize()
                if hello.serverInfo.name != "swcli" or hello.serverInfo.version != version:
                    raise RuntimeError(f"Packaged MCP server does not match SWCLI {version}")
                names = {tool.name for tool in (await session.list_tools()).tools}
                missing = REQUIRED_TOOLS - names
                if missing:
                    raise RuntimeError(f"Packaged MCP missing tools: {sorted(missing)}")
                checked = await session.call_tool("batch_check", {"plan": plan})
                if checked.isError or (checked.structuredContent or {}).get("result") != report:
                    raise RuntimeError("Packaged MCP and CLI offline reports disagree")
    print(f"SWCLI {version}: {len(names)} MCP tools, offline Skill example and shutdown passed")


if __name__ == "__main__":
    asyncio.run(smoke(Path(sys.argv[1]), sys.argv[2]))
