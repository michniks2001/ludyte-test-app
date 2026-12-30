from unittest.mock import MagicMock, call, patch

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.client import CallToolResult
from fastmcp.exceptions import MCPError
from mcp.client.auth import OAuthFlowError
from mcp.types import TextContent, Tool
from pydantic import ValidationError

from backend.config import Settings
from backend.services import ludyte
from scripts import test_connection


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)


@pytest.fixture
def sdk():
    with patch.object(ludyte, "_build_client") as build:
        client = MagicMock(spec=Client)
        client.__aenter__.return_value = client
        client.is_connected.return_value = True
        build.return_value = client
        yield client


def test_settings_load_file_and_environment(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("APP_ENV=test\nLOG_LEVEL=WARNING\n")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("LUDYTE_CALLBACK_PORT", "9876")
    settings = Settings()
    assert settings.app_env == "test"
    assert settings.log_level == "DEBUG"
    assert settings.ludyte_callback_port == 9876
    assert str(settings.ludyte_mcp_url) == "https://mcp.ludyte.com/mcp"


@pytest.mark.parametrize("field,value", [
    ("LUDYTE_CALLBACK_PORT", "65536"),
    ("LUDYTE_MCP_URL", "http://example.org/mcp"),
    ("LUDYTE_MCP_URL", "https://example.org/mcp?key=secret"),
    ("LUDYTE_MCP_URL", "https://user@example.org/mcp"),
    ("LOG_LEVEL", "LOUD"),
    ("LUDYTE_TOKEN_STORAGE", "plaintext"),
])
def test_invalid_settings(monkeypatch, field, value):
    monkeypatch.setenv(field, value)
    with pytest.raises(ValidationError):
        Settings()


def test_oauth_issuer_pin_and_callback():
    with pytest.warns(UserWarning, match="in-memory"):
        client = ludyte._build_client(Settings(ludyte_token_storage="memory"))
    auth = client.transport.auth
    issuer = "https://mcp.ludyte.com"
    assert auth._select_authorization_server([issuer + "/"]) == issuer
    assert auth._select_authorization_server([issuer]) == issuer
    for other in ("https://example.org", issuer + "/other", issuer + ".example.org"):
        with pytest.raises(OAuthFlowError):
            auth._select_authorization_server([other])
    metadata = auth.context.client_metadata
    assert metadata.token_endpoint_auth_method == "none"
    assert metadata.scope == "mcp:tools"
    assert str(metadata.redirect_uris[0]) == "http://127.0.0.1:8765/callback"


def catalog_tool():
    return Tool(name="list_capabilities", description="Discover capabilities",
                input_schema={"type": "object"})


def page(items, cursor=None):
    return CallToolResult(content=[], structured_content={"items": items, "next_cursor": cursor},
                          meta=None)


def test_diagnostic_reads_only_the_advertised_catalog(sdk, capsys):
    sdk.list_tools.return_value = [
        catalog_tool(), Tool(name="start_run", input_schema={"type": "object"})
    ]
    sdk.call_tool.side_effect = [
        page([], "more"),
        CallToolResult(content=[TextContent(type="text", text='{"items":[{"capability_id":"video.generate"}]}')],
                       structured_content=None, meta=None),
    ]
    assert test_connection.main() == 0
    output = capsys.readouterr().out
    assert "Discover capabilities" in output
    assert '"type": "object"' in output
    assert "video.generate" in output
    assert sdk.call_tool.await_args_list == [
        call("list_capabilities", {}, timeout=30), call("list_capabilities", {"cursor": "more"}, timeout=30)
    ]
    sdk.__aenter__.assert_awaited_once()
    sdk.__aexit__.assert_awaited_once()
    sdk.close.assert_awaited_once()


def test_no_catalog_no_tool_calls(sdk, capsys):
    sdk.list_tools.return_value = []
    assert test_connection.main() == 0
    assert "did not advertise" in capsys.readouterr().out
    sdk.call_tool.assert_not_awaited()


@pytest.mark.parametrize("error,kind", [
    (OSError("private"), "ConnectionError"),
    (OAuthFlowError("private"), "AuthenticationError"),
    (httpx2.HTTPStatusError("private", request=httpx2.Request("POST", "https://example.org"),
                            response=httpx2.Response(403)), "AuthenticationError"),
])
def test_connection_errors_are_safe_and_cleanup_runs(sdk, capsys, error, kind):
    sdk.__aenter__.side_effect = error
    # FastMCP may re-raise the failed session task when closing.
    sdk.close.side_effect = error
    assert test_connection.main() == 1
    captured = capsys.readouterr()
    assert kind in captured.err
    assert "private" not in captured.err + captured.out
    sdk.list_tools.assert_not_awaited()
    sdk.close.assert_awaited_once()


@pytest.mark.anyio
async def test_protocol_failure_exits_connection(sdk):
    sdk.list_tools.side_effect = MCPError(-32603, "private")
    service = ludyte.LudyteClient(Settings())
    with pytest.raises(ludyte.ProtocolError):
        async with service.connect():
            await service.list_tools()
    sdk.__aexit__.assert_awaited_once()
    await service.close()
    await service.close()
    sdk.close.assert_awaited_once()


@pytest.mark.anyio
async def test_repeated_cursor_stops_discovery(sdk):
    sdk.call_tool.return_value = page([], "same")
    service = ludyte.LudyteClient(Settings())
    with pytest.raises(ludyte.ProtocolError):
        async with service.connect():
            await service.list_capabilities([catalog_tool()])
    assert sdk.call_tool.await_count == 2
    sdk.__aexit__.assert_awaited_once()
