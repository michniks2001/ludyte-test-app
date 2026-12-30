"""Offline regression tests for Ludyte discovery, writes and run transitions."""

import argparse
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp.client.client import CallToolResult
from mcp.types import Tool

from backend.config import Settings
from backend.services.generation import (
    TASK,
    VIDEO,
    GenerationError,
    GenerationService,
    ResultRef,
    VideoRequest,
    WaitTimeout,
)
from backend.services.ludyte import (
    AuthenticationError,
    LudyteClient,
    OperationTimeout,
    ProtocolError,
    ProviderError,
)
from scripts import test_generation as cli

pytestmark = pytest.mark.anyio
REQUEST = VideoRequest(text="A silent test ad")
ASSET = {"id": "ref", "kind": "asset", "asset_id": "asset", "content_type": "video/mp4"}
SESSION = {"session_id": "session", "revision": 4, "capability_id": TASK}
TOOLS = {
    "create_session",
    "send_message",
    "get_session",
    "get_run",
    "wait_for_generations",
    "respond_to_interaction",
    "cancel_run",
    "get_capability_contract",
    "get_capability_options",
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


def snapshot(status="running", name="parent", **values):
    return {
        "run_id": name,
        "capability_id": TASK if name == "parent" else VIDEO,
        "status": status,
        "requires_user_input": False,
        **values,
    }


def event(*runs, action="continue_wait", **fields):
    return {
        "items": [{"kind": "run", "id": r["run_id"], "run": r} for r in runs],
        "next_action": action,
        "cursor": "10-1",
        **fields,
    }


@pytest.fixture
def client():
    c = MagicMock(spec=LudyteClient)
    c.settings = Settings(_env_file=None, ludyte_wait_timeout=10, ludyte_operation_timeout=35)
    c.list_tools.return_value = [Tool(name=t, input_schema={"type": "object"}) for t in TOOLS]
    c.list_capabilities.return_value = [
        {
            "capability_id": TASK,
            "contract_version": "2.3.4",
            "supported_operations": list(TOOLS),
            "availability": {"composer_modes": ["direct"], "requested_media": ["video"]},
        },
        {"capability_id": VIDEO, "supported_operations": ["cancel_run"]},
    ]

    def answer(name, args):
        if name == "get_capability_contract":
            return {"message_input_schema": VideoRequest.model_json_schema()}
        if name == "get_capability_options":
            return {"items": [{"id": str(getattr(REQUEST, args["field"])), "available": True}]}
        if name in ("get_session", "create_session"):
            return SESSION
        if name == "send_message":
            return snapshot("queued", session_revision=5)
        raise AssertionError(f"Unexpected operation {name}")

    c.call_tool.side_effect = answer
    return c


@pytest.fixture
async def service(client):
    s = GenerationService(client)
    await s.discover(REQUEST)
    await s.create_session()
    return s


async def collect(service, **kwargs):
    return [r async for r in service.monitor(**kwargs)]


async def test_complete_one_video_workflow(service, client):
    name, args = client.call_tool.call_args.args
    assert name == "create_session"
    assert args["capability_id"] == TASK and args["contract_version"] == "2.3.4"
    assert service.session_id == "session"
    await service.submit(REQUEST)
    name, args = client.call_tool.call_args.args
    assert name == "send_message"
    assert args["expected_revision"] == 4
    assert args["message"]["audio_policy"] == "no_audio"
    assert args["message"]["video_count"] == 1
    assert service.revision == 5
    parent = snapshot("succeeded", child_runs=["child"], session_revision=7)
    child = snapshot("running", "child", phase="finishing")
    done = snapshot("succeeded", "child", result_refs=[ASSET])
    client.call_tool.side_effect = [
        event(parent, child),
        event(parent, done, action="present_results"),
    ]
    results = await collect(service)
    assert [r.state for r in results] == ["queued", "generating", "completed"]
    assert service.revision == 7
    assert results[-1].video.asset_id == "asset"
    assert results[-1].run_id == "child"
    assert client.call_tool.call_args.args[1]["cursor"] == "10-1"
    with pytest.raises(GenerationError):
        await service.submit(REQUEST)


async def test_unavailable_capability_or_tools(client):
    service = GenerationService(client)
    client.list_capabilities.return_value = []
    with pytest.raises(GenerationError):
        await service.discover(REQUEST)
    client.list_tools.return_value = []
    with pytest.raises(GenerationError, match="Missing tools"):
        await service.discover(REQUEST)
    client.call_tool.assert_not_awaited()


@pytest.mark.parametrize("field,value", [("duration_seconds", 22), ("aspect_ratio", "7:8")])
async def test_reject_unsupported_before_write(client, field, value):
    with pytest.raises(GenerationError, match="Available options"):
        await GenerationService(client).discover(REQUEST.model_copy(update={field: value}))
    assert all(c.args[0].startswith("get_") for c in client.call_tool.await_args_list)


async def test_no_confirmation_no_writes(client, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "")
    await cli.run(GenerationService(client), argparse.Namespace(resume=None, cancel=None))
    assert all(c.args[0].startswith("get_") for c in client.call_tool.await_args_list)


@pytest.mark.parametrize(
    "kind,answer",
    [
        ("plan_review", {"decision": "approve"}),
        ("question", {"question_id": "q1", "custom_text": "Warm lighting"}),
    ],
)
async def test_explicit_interaction_and_new_run(service, client, kind, answer):
    interaction = {
        "interaction_id": "i",
        "kind": kind,
        "revision": 2,
        "status": "open",
        "prompt": "Decide",
        "response_schema": {"const": answer},
    }
    client.call_tool.side_effect = [
        snapshot("succeeded", requires_user_input=True, interactions=[interaction]),
        snapshot("running", "next", capability_id=TASK, session_revision=9),
    ]
    run = await service.submit(REQUEST)
    assert (await collect(service))[0].state == "awaiting_input"
    with pytest.raises(GenerationError):
        await service.respond(run.run_id, run.question, {})
    assert client.call_tool.call_args.args[0] == "send_message"
    await service.respond(run.run_id, run.question, answer)
    name, data = client.call_tool.call_args.args
    assert name == "respond_to_interaction"
    assert data["expected_revision"] == 2 and data["answer"] == answer
    assert service.root_id == "next" and service.revision == 9


async def test_timeout_replay_is_explicit_and_identical(service, client):
    client.call_tool.side_effect = [OperationTimeout(), snapshot()]
    with pytest.raises(OperationTimeout):
        await service.submit(REQUEST)
    first = client.call_tool.call_args
    await service.submit(REQUEST)
    assert client.call_tool.call_args == first


async def test_conflict_uses_updated_revision_only_on_caller_retry(service, client):
    client.call_tool.side_effect = [
        ProviderError({"code": "revision_conflict", "current_revision": 6}),
        snapshot(),
    ]
    with pytest.raises(ProviderError):
        await service.submit(REQUEST)
    key = client.call_tool.call_args.args[1]["idempotency_key"]
    await service.submit(REQUEST)
    args = client.call_tool.call_args.args[1]
    assert args["idempotency_key"] != key
    assert args["expected_revision"] == 6


async def test_timeout_preserves_run_without_cancelling(service, client):
    await service.submit(REQUEST)
    with pytest.raises(WaitTimeout):
        await collect(service, timeout=0)
    assert service.root_id == "parent" and service.session_id == "session"
    assert client.call_tool.call_args.args[0] == "send_message"


async def test_polling_fallback_and_child_failure(service, client):
    service.tools.remove("wait_for_generations")
    client.call_tool.side_effect = [
        snapshot("succeeded", child_runs=["child"], poll_after_seconds=8),
        snapshot("failed", "child", error={"code": "generation_failed"}),
    ]
    await service.submit(REQUEST)
    with patch("backend.services.generation.asyncio.sleep", new_callable=AsyncMock) as sleep:
        results = await collect(service)
    sleep.assert_awaited_once_with(8)
    assert results[-1].state == "failed"
    assert client.call_tool.call_args.args == ("get_run", {"run_id": "child"})


async def test_wait_outage_and_rate_limit(service, client):
    await service.submit(REQUEST)
    client.call_tool.side_effect = [
        event(reason="unavailable", retry_after_seconds=7),
        ProviderError({"code": "rate_limited", "retry_after_seconds": 14}),
        event(snapshot("cancelled"), action="report_error"),
    ]
    with patch("backend.services.generation.asyncio.sleep", new_callable=AsyncMock) as sleep:
        assert (await collect(service))[-1].state == "cancelled"
    assert [c.args[0] for c in sleep.await_args_list] == [0, 7, 14]


async def test_cancel_only_on_request(service, client):
    await service.submit(REQUEST)
    client.call_tool.side_effect = [snapshot("cancelled")]
    await service.cancel("parent")
    assert client.call_tool.call_args.args[0] == "cancel_run"
    assert (await collect(service))[0].state == "cancelled"


@pytest.mark.parametrize("error", [AuthenticationError(), ProtocolError()])
async def test_no_blind_retry(service, client, error):
    client.call_tool.reset_mock()
    client.call_tool.side_effect = error
    with pytest.raises(type(error)):
        await service.submit(REQUEST)
    client.call_tool.assert_awaited_once()


async def test_no_video_in_agent_reply(service, client):
    client.call_tool.side_effect = [
        snapshot("succeeded", result_refs=[{"kind": "text", "id": "r", "text": "ready"}])
    ]
    await service.submit(REQUEST)
    with pytest.raises(GenerationError, match="without a video"):
        await collect(service)


async def test_urls_and_expiry():
    assert ResultRef(**ASSET).download_url is None
    url = "https://example.org/private.mp4"
    expired = ResultRef(**ASSET, url=url, url_expires_at="2001-06-01T12:00:00Z")
    assert expired.download_url is None
    assert url not in repr(expired)
    assert ResultRef(**ASSET, url=url).download_url == url


async def test_transport_checks_tools_and_sanitizes_error():
    client = LudyteClient(Settings(_env_file=None))
    sdk = MagicMock()
    client._client = sdk
    sdk.list_tools = AsyncMock(return_value=[Tool(name="get_run", input_schema={"type": "object"})])
    sdk.call_tool = AsyncMock(
        return_value=CallToolResult(
            content=[],
            meta=None,
            is_error=True,
            structured_content={
                "error": {"code": "rate_limited", "message": "private", "retry_after_seconds": 12}
            },
        )
    )
    with pytest.raises(ProtocolError):
        await client.call_tool("unknown", {})
    sdk.call_tool.assert_not_called()
    with pytest.raises(ProviderError) as caught:
        await client.call_tool("get_run", {})
    assert caught.value.retry_after == 12
    assert "private" not in str(caught.value)


async def test_resume_with_existing_ids_never_resubmits(client):
    service = GenerationService(client)
    await service.discover()
    client.call_tool.side_effect = [
        SESSION,
        snapshot("succeeded", session_id="session", child_runs=["child"]),
        event(snapshot("succeeded", "child", result_refs=[ASSET]), action="present_results"),
    ]
    await service.resume("session", "parent")
    assert (await collect(service))[-1].video.id == "ref"
    assert [c.args[0] for c in client.call_tool.await_args_list] == [
        "get_session",
        "get_run",
        "wait_for_generations",
    ]


async def test_refresh_revision_for_explicit_followup(service, client):
    client.call_tool.side_effect = [
        snapshot("waiting_for_input", session_revision=6),
        {**SESSION, "revision": 8},
        snapshot("queued", "followup", capability_id=TASK, session_revision=9),
    ]
    await service.submit(REQUEST)
    await service.send_instructions("Please use the supplied wording.")
    args = client.call_tool.call_args.args[1]
    assert args["expected_revision"] == 8
    assert args["message"] == {"text": "Please use the supplied wording."}
    assert service.revision == 9


async def test_unexpected_state_is_sanitized(service, client):
    client.call_tool.side_effect = [snapshot("something-private")]
    with pytest.raises(ProtocolError) as exc:
        await service.submit(REQUEST)
    assert "something-private" not in str(exc.value)


async def test_sibling_runs_settle_before_completion(service, client):
    parent = snapshot("succeeded", child_runs=["helper", "child"])
    auxiliary = snapshot("succeeded", "helper", capability_id=TASK)
    child = snapshot("succeeded", "child", result_refs=[ASSET])
    client.call_tool.side_effect = [
        parent,
        event(parent, auxiliary, child, action="present_results"),
    ]
    await service.submit(REQUEST)
    assert (await collect(service))[-1].run_id == "child"


async def test_download_keeps_url_out_of_filename_and_rejects_html(tmp_path, monkeypatch):
    import httpx2

    monkeypatch.chdir(tmp_path)
    url = "https://example.org/private.mp4?key=private"
    video = ResultRef(**ASSET, url=url)
    response = httpx2.Response(200, headers={"Content-Type": "text/html"}, content=b"html")
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda req: response))
    with (
        patch.object(cli.httpx2, "AsyncClient", return_value=http),
        pytest.raises(GenerationError) as caught,
    ):
        await cli.download(video)
    assert "private" not in str(caught.value)
    assert not list((tmp_path / "outputs").iterdir())


async def test_cli_one_confirmed_request_and_save_prompt(client, monkeypatch, capsys):
    original = client.call_tool.side_effect
    calls = []

    def fake(name, args):
        calls.append(name)
        if name == "wait_for_generations":
            return event(
                snapshot("succeeded", child_runs=["child"]),
                snapshot(
                    "succeeded",
                    "child",
                    result_refs=[{**ASSET, "url": "https://example.org/secret.mp4"}],
                ),
                action="present_results",
            )
        return original(name, args)

    client.call_tool.side_effect = fake
    answers = iter(["GENERATE", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert (
        await cli.run(GenerationService(client), argparse.Namespace(resume=None, cancel=None)) == 0
    )
    assert calls.count("create_session") == calls.count("send_message") == 1
    assert calls[-1] == "wait_for_generations"
    output = capsys.readouterr().out
    assert "completed" in output and "secret.mp4" not in output
