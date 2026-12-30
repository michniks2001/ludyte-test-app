"""Discovery and tool calls over a shared FastMCP Streamable HTTP client."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from typing import Any

import httpx2
import keyring
from fastmcp import Client
from fastmcp.client.auth import OAuth
from fastmcp.exceptions import AuthorizationError, MCPError, ToolError
from jsonschema import Draft202012Validator
from key_value.aio.stores.keyring import KeyringStore
from keyring.errors import KeyringError
from mcp.client.auth import OAuthFlowError
from mcp.shared.exceptions import RequestTimeoutError
from mcp.types import Tool
from pydantic import ValidationError

from backend.config import Settings


class LudyteError(Exception):
    """Safe to display without the underlying SDK exception."""


class AuthenticationError(LudyteError):
    pass


class LudyteConnectionError(LudyteError):
    pass


class ProtocolError(LudyteError):
    pass


class OperationTimeout(LudyteConnectionError):
    pass


class ProviderError(LudyteError):
    """Retain machine-readable recovery hints without exposing provider payloads."""

    def __init__(self, detail: dict[str, Any]):
        code = detail.get("code")
        self.code = (
            code if isinstance(code, str) and re.fullmatch(r"[\w.-]{1,64}", code) else "tool_error"
        )
        self.current_revision = detail.get("current_revision")
        context = detail.get("context") or {}
        delay = detail.get("retry_after_seconds")
        if delay is None and isinstance(context, dict):
            delay = context.get("retry_after_seconds")
        self.retry_after = delay if isinstance(delay, (float, int)) and delay > 0 else None
        self.retryable = detail.get("retryable") is True or self.code == "rate_limited"
        super().__init__(f"Ludyte reported {self.code}.")


def _failure(error: Exception) -> LudyteError:
    # FastMCP can wrap transport errors in RuntimeError or a task group.
    if isinstance(error, ExceptionGroup):
        return _failure(error.exceptions[0])
    if isinstance(error, KeyringError):
        return AuthenticationError("Unlock the OS keyring or use LUDYTE_TOKEN_STORAGE=memory.")
    if isinstance(error, httpx2.HTTPStatusError):
        status = error.response.status_code
        if status in (401, 403):
            return AuthenticationError(f"Ludyte denied access (HTTP {status}).")
        if status == 429:
            delay = error.response.headers.get("Retry-After", "")
            return ProviderError(
                {
                    "code": "rate_limited",
                    "retry_after_seconds": int(delay) if delay.isdecimal() else None,
                }
            )
        return LudyteConnectionError(f"Ludyte returned HTTP {status}.")
    if isinstance(error, (OAuthFlowError, AuthorizationError)) or (
        isinstance(error, (RuntimeError, OSError))
        and any(word in str(error).lower() for word in ("authoriz", "oauth"))
    ):
        return AuthenticationError("OAuth failed. Check browser consent and the callback port.")
    if isinstance(error, (TimeoutError, httpx2.TimeoutException, RequestTimeoutError)):
        return OperationTimeout("MCP request timed out. Its outcome is unknown.")
    if isinstance(error, MCPError) and isinstance(error.data, dict):
        detail = error.data.get("error", error.data)
        if isinstance(detail, dict) and "code" in detail:
            return ProviderError(detail)
    if isinstance(error, (MCPError, ToolError, ValidationError, json.JSONDecodeError)):
        return ProtocolError("Ludyte returned an MCP error or invalid data.")
    if isinstance(error.__cause__, Exception):
        return _failure(error.__cause__)
    return LudyteConnectionError("Could not communicate with Ludyte. Check the URL and network.")


@contextmanager
def _sdk_errors() -> Iterator[None]:
    """Keep SDK payloads out of diagnostics without masking caller errors."""
    try:
        yield
    except LudyteError:
        raise
    except Exception as exc:  # noqa: BLE001 - SDK errors can contain secrets
        raise _failure(exc) from None


class _LudyteOAuth(OAuth):
    def _select_authorization_server(self, advertised: list[str]) -> str:
        # Ludyte's resource metadata adds a slash absent from its RFC 8414
        # issuer. Pin that exact issuer before discovery, including on refresh.
        if self.mcp_url == "https://mcp.ludyte.com/mcp":
            issuer = "https://mcp.ludyte.com"
            if issuer not in advertised and issuer + "/" not in advertised:
                raise OAuthFlowError("Unexpected Ludyte authorization server")
            return issuer
        return super()._select_authorization_server(advertised)


def _build_client(settings: Settings) -> Client:
    port = settings.ludyte_callback_port
    # A cached registration is bound to its redirect URI.
    storage = None
    if settings.ludyte_token_storage == "keyring":
        if keyring.get_keyring().priority <= 0:
            raise AuthenticationError(
                "No OS keyring available. Enable one or set LUDYTE_TOKEN_STORAGE=memory."
            )
        storage = KeyringStore(service_name=f"ai-ad-generator.ludyte.{port}")
    auth = _LudyteOAuth(
        client_name="AI Ad Campaign Generator",
        scopes=["mcp:tools"],
        callback_host="127.0.0.1",
        callback_port=port,
        callback_timeout=300,
        token_storage=storage,
    )
    return Client(str(settings.ludyte_mcp_url), auth=auth, init_timeout=330, timeout=330)


class LudyteClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._client: Client | None = None
        self._tools: dict[str, Tool] = {}

    @asynccontextmanager
    async def connect(self) -> AsyncIterator["LudyteClient"]:
        """Open lazily. FastMCP shares a connection across overlapping contexts."""
        stack = AsyncExitStack()
        with _sdk_errors():
            if self._client is None:
                self._client = _build_client(self.settings)
            await stack.enter_async_context(self._client)
        try:
            yield self
        finally:
            with _sdk_errors():
                await stack.aclose()

    async def close(self) -> None:
        if self._client is not None:
            client, self._client = self._client, None
            with _sdk_errors():
                await client.close()

    @property
    def _session(self) -> Client:
        if self._client is None or not self._client.is_connected():
            raise LudyteConnectionError("Use the Ludyte connection context for discovery.")
        return self._client

    async def list_tools(self) -> list[Tool]:
        with _sdk_errors():
            async with asyncio.timeout(self.settings.ludyte_operation_timeout):
                tools = await self._session.list_tools()
                self._tools = {tool.name: tool for tool in tools}
                return tools

    async def call_tool(
        self, name: str, arguments: dict[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        """Invoke an advertised tool once. Callers decide whether a retry is safe."""
        if not self._tools:
            await self.list_tools()
        if name not in self._tools:
            raise ProtocolError("The requested MCP tool is unavailable.")
        with _sdk_errors():
            schema = self._tools[name].input_schema
            if not Draft202012Validator(schema).is_valid(arguments):
                raise ProtocolError("Arguments do not match the advertised tool schema.")
            limit = timeout if timeout is not None else self.settings.ludyte_operation_timeout
            async with asyncio.timeout(limit):
                result = await self._session.call_tool(
                    name, arguments, timeout=limit, raise_on_error=False
                )
            payload = result.structured_content
            if payload is None and result.content and result.content[0].type == "text":
                try:
                    payload = json.loads(result.content[0].text)
                except json.JSONDecodeError:
                    if not result.is_error:
                        raise
            if result.is_error or (
                isinstance(payload, dict) and payload.get("error") and "run_id" not in payload
            ):
                detail = payload.get("error", payload) if isinstance(payload, dict) else {}
                raise ProviderError(detail if isinstance(detail, dict) else {})
            if not isinstance(payload, dict):
                raise ProtocolError("Expected an object from the MCP tool.")
            return payload

    async def list_capabilities(self, tools: list[Tool]) -> list[dict[str, Any]] | None:
        """Only invoke the advertised, read-only catalog. None means unavailable."""
        if not any(tool.name == "list_capabilities" for tool in tools):
            return None

        items = []
        seen = set()
        arguments = {}
        while True:
            with _sdk_errors():
                result = await self._session.call_tool("list_capabilities", arguments, timeout=30)
                page = result.structured_content
                if page is None and len(result.content) == 1 and result.content[0].type == "text":
                    page = json.loads(result.content[0].text)
            if not isinstance(page, dict) or not isinstance(page.get("items"), list):
                raise ProtocolError("Unexpected capability catalog format.")
            if not all(isinstance(item, dict) for item in page["items"]):
                raise ProtocolError("Invalid capability entry.")
            items.extend(page["items"])
            cursor = page.get("next_cursor")
            if cursor is None:
                return items
            if not isinstance(cursor, str) or not cursor or cursor in seen or len(seen) >= 249:
                raise ProtocolError("Invalid or excessive capability pagination.")
            seen.add(cursor)
            arguments = {"cursor": cursor}
