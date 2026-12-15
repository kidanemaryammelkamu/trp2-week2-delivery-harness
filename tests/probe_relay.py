"""Look around the Sim Hours relay: list its tools and their input schemas.

Read-only. Does not take any inbox item and does not spend a health check.
Run: .venv/Scripts/python tests/probe_relay.py
"""

import asyncio
import json
import os

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import httpx2 as httpx

load_dotenv()
URL = os.environ["SIMHOURS_RELAY_URL"]
KEY = os.environ["SIMHOURS_RELAY_KEY"]  # never printed


async def main() -> None:
    headers = {"Authorization": f"Bearer {KEY}"}
    async with httpx.AsyncClient(headers=headers, timeout=60) as http:
        async with streamable_http_client(URL, http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                print("server:", init.server_info.name, init.server_info.version)
                tools = await session.list_tools()
                for t in tools.tools:
                    print("\n==", t.name)
                    print("  ", (t.description or "")[:300])
                    print("  input:", json.dumps(t.input_schema)[:800])
                    if t.output_schema:
                        print("  output:", json.dumps(t.output_schema)[:800])


asyncio.run(main())
