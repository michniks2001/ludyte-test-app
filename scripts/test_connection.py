"""Inspect Ludyte tools and capabilities without starting any creative work."""

import asyncio
import json
import sys

from pydantic import ValidationError

from backend.config import Settings, configure_logging
from backend.services.ludyte import LudyteClient, LudyteError


async def discover(settings: Settings) -> None:
    configure_logging(settings)
    client = LudyteClient(settings)
    print("Connecting to Ludyte. If a browser opens, sign in and approve access.", flush=True)
    try:
        async with client.connect():
            tools = await client.list_tools()
            print(f"\n{len(tools)} MCP tools")
            for tool in tools:
                print(f"\n{tool.name}\n{tool.description or '(no description)'}")
                print(json.dumps(tool.input_schema, indent=2))
            capabilities = await client.list_capabilities(tools)
            if capabilities is None:
                print("\nThis server did not advertise list_capabilities.")
            else:
                print("\nCapability catalog (including video availability)")
                print(json.dumps(capabilities, indent=2))
    finally:
        await client.close()


def main() -> int:
    try:
        asyncio.run(discover(Settings()))
    except ValidationError:
        print("Invalid configuration. Check .env against .env.example.", file=sys.stderr)
        return 2
    except LudyteError as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
