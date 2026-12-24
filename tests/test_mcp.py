import sys
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tool.catalog import ROOT


class TestServer(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        params = StdioServerParameters(command=sys.executable, args=["-m", "tool.server"],
                                       cwd=str(ROOT), env={"AT_PORT":"","AT_BAUD":"","AT_PORTS":"","PYTHONUTF8":"1"})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual({t.name for t in tools.tools},
                                 {"at_lookup", "list_ports", "at_query", "at_diagnose", "at_investigate", "at_help"})
                entry = await session.call_tool("at_lookup", {"command":"AT+CSQ"})
                self.assertFalse(entry.isError)
                self.assertIn("89", entry.content[0].text)
                denied = await session.call_tool("at_query", {"command":"AT"})
                self.assertTrue(denied.isError)
                self.assertIn("AT_PORT", denied.content[0].text)
                denied = await session.call_tool("at_diagnose", {"port": "COM5", "baud": 115200})
                self.assertTrue(denied.isError)
