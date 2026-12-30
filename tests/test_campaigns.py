"""Exercise real ASGI routes and GenerationService with only the MCP boundary mocked."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx2 import ASGITransport, AsyncClient
from mcp.types import Tool

from backend.main import app
from backend.schemas.campaign import CampaignCreate
from backend.services.generation import TASK, VIDEO, VideoRequest, WaitTimeout
from backend.services.ludyte import (
    AuthenticationError,
    LudyteConnectionError,
    OperationTimeout,
    ProtocolError,
)

pytestmark = pytest.mark.anyio
BRIEF = CampaignCreate.model_json_schema()["examples"][0]
BASE = "/api/campaigns"
CONFIRM = {"confirm_generation": True}
CANCEL = {"confirm_cancellation": True}
TOOLS = [
    "create_session",
    "send_message",
    "get_session",
    "get_run",
    "wait_for_generations",
    "respond_to_interaction",
    "cancel_run",
    "get_capability_contract",
    "get_capability_options",
]
LINK = "https://example.org/private.mp4?key=secret"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def run(run_id="task", status="running", **values):
    return {
        "run_id": run_id,
        "capability_id": VIDEO if run_id == "child" else TASK,
        "status": status,
        "requires_user_input": False,
        **values,
    }


def event(*runs, action="continue_wait"):
    return {
        "items": [{"kind": "run", "id": r["run_id"], "run": r} for r in runs],
        "cursor": "10-1",
        "next_action": action,
    }


def video(url=LINK, expires=None):
    return run(
        "child",
        "succeeded",
        result_refs=[
            {
                "id": "result",
                "asset_id": "asset",
                "kind": "asset",
                "content_type": "video/mp4",
                "url": url,
                "url_expires_at": expires,
            }
        ],
    )


def question(kind="plan_review"):
    return run(
        status="succeeded",
        requires_user_input=True,
        interactions=[
            {
                "interaction_id": "i1",
                "kind": kind,
                "status": "open",
                "revision": 3,
                "prompt": "Approve this plan?",
                "context": {"token": "secret", "preview": LINK},
                "response_schema": {
                    "type": "object",
                    "properties": {"decision": {"enum": ["approve", "cancel"]}},
                    "required": ["decision"],
                    "additionalProperties": False,
                },
            }
        ],
    )


class Provider:
    def __init__(self):
        self.calls = []
        self.events = asyncio.Queue()
        self.errors = {}
        self.initial = run()
        self.refreshed = video()
        self.cancelled = run(status="cancelled")
        self.sessions = 0
        self.connections = 0

    @asynccontextmanager
    async def connect(self):
        self.connections += 1
        try:
            yield self
        finally:
            self.connections -= 1

    async def call(self, name, args):
        self.calls.append((name, args))
        if name in self.errors:
            raise self.errors[name]
        if name == "get_capability_contract":
            return {"message_input_schema": VideoRequest.model_json_schema()}
        if name == "get_capability_options":
            return {
                "items": [
                    {"id": str(v), "available": True}
                    for v in (10, "9:16", "prompt_only", "no_audio", 1)
                ]
            }
        if name == "create_session":
            self.sessions += 1
            return {"session_id": f"s{self.sessions}", "revision": 2, "capability_id": TASK}
        if name == "send_message":
            return self.initial
        if name == "wait_for_generations":
            return await self.events.get()
        if name == "respond_to_interaction":
            return run("next", "running", session_revision=7)
        if name == "get_run":
            return self.refreshed
        if name == "cancel_run":
            return self.cancelled
        raise AssertionError(name)

    def count(self, name):
        return sum(n == name for n, _ in self.calls)


@pytest.fixture
async def api(monkeypatch):
    p = Provider()
    async with app.router.lifespan_context(app):
        client = app.state.ludyte
        monkeypatch.setattr(client, "connect", p.connect)
        monkeypatch.setattr(client, "call_tool", p.call)
        monkeypatch.setattr(
            client,
            "list_tools",
            AsyncMock(
                return_value=[Tool(name=name, input_schema={"type": "object"}) for name in TOOLS]
            ),
        )
        monkeypatch.setattr(
            client,
            "list_capabilities",
            AsyncMock(
                return_value=[
                    {
                        "capability_id": TASK,
                        "contract_version": "1.22.0",
                        "supported_operations": TOOLS,
                        "availability": {
                            "composer_modes": ["direct"],
                            "requested_media": ["video"],
                        },
                    },
                    {"capability_id": VIDEO, "supported_operations": ["cancel_run"]},
                ]
            ),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http, p
    assert not app.state.campaigns._tasks
    assert p.connections == 0


async def create(http, **fields):
    response = await http.post(BASE, json={**BRIEF, **fields})
    assert response.status_code == 201
    return BASE + "/" + response.json()["campaign_id"]


async def start(http, path):
    response = await http.post(path + "/generate", json=CONFIRM)
    assert response.status_code == 202
    assert response.json()["status"] == "queued"


async def wait_for(http, path, **expected):
    async with asyncio.timeout(3):
        while True:
            await asyncio.sleep(0)
            data = (await http.get(path + "/status")).json()
            if all(data.get(k) == v for k, v in expected.items()):
                return data


async def test_draft_list_get_and_missing(api):
    http, p = api
    path = await create(http)
    draft = (await http.get(path)).json()
    assert draft["status"] == "draft" and draft["brief"] == BRIEF
    assert draft["created_at"] == draft["updated_at"]
    assert BRIEF["brand_name"] in draft["prompt"]
    assert (await http.get(BASE)).json() == [draft]
    assert (await http.get(path + "/result")).status_code == 404
    assert (await http.get(f"{BASE}/{uuid4()}")).status_code == 404
    assert (await http.get(BASE + "/bad-id")).status_code == 422
    assert p.calls == [] and p.connections == 0


@pytest.mark.parametrize(
    "fields",
    [
        {"brand_name": "  "},
        {"product_description": "x" * 2001},
        {"campaign_name": None},
        {"aspect_ratio": "wide"},
        {"duration_seconds": True},
        {"duration_seconds": -1},
        {"audio_policy": "unknown"},
        {"unexpected": 1},
    ],
)
async def test_validation(api, fields):
    http, p = api
    assert (await http.post(BASE, json={**BRIEF, **fields})).status_code == 422
    assert (await http.post(BASE, json={})).status_code == 422
    assert not p.calls


async def test_strict_confirmations(api):
    http, p = api
    path = await create(http)
    for op, key in [("generate", "confirm_generation"), ("cancel", "confirm_cancellation")]:
        for payload in [{}, {key: False}, {key: 1}, {key: "true"}]:
            assert (await http.post(path + "/" + op, json=payload)).status_code == 422
    assert p.calls == []


async def test_concurrent_starts_and_status_do_not_duplicate_work(api):
    http, p = api
    path = await create(http)
    responses = await asyncio.gather(
        *[http.post(path + "/generate", json=CONFIRM) for _ in range(5)]
    )
    assert sorted(r.status_code for r in responses) == [202, 409, 409, 409, 409]
    await wait_for(http, path, status="planning")
    assert p.count("send_message") == p.count("create_session") == 1
    args = next(args for name, args in p.calls if name == "send_message")
    assert args["message"]["audio_policy"] == "prompt_only"
    assert args["message"]["text"] == (await http.get(path)).json()["prompt"]
    assert args["expected_revision"] == 2
    await asyncio.sleep(0)
    count = len(p.calls)
    for _ in range(5):
        status = (await http.get(path + "/status")).json()
        assert "brief" not in status and "prompt" not in status
    assert len(p.calls) == count
    assert (await http.get("/api/health")).json() == {"status": "ok"}


async def test_isolation_and_shutdown(api):
    http, p = api
    paths = [await create(http, campaign_name=n) for n in ("A", "B")]
    await asyncio.gather(*(start(http, path) for path in paths))
    statuses = [await wait_for(http, path, status="planning") for path in paths]
    assert {s["session_id"] for s in statuses} == {"s1", "s2"}
    assert p.connections == 2
    await app.state.campaigns.close()
    assert not app.state.campaigns._tasks and not p.connections
    assert not p.count("cancel_run")


async def test_progress_and_completed_asset(api):
    http, p = api
    path = await create(http)
    await start(http, path)
    parent = run(status="succeeded", child_runs=["child"])
    p.events.put_nowait(event(parent, run("child", progress_percent=31, estimated_wait_seconds=84)))
    status = await wait_for(http, path, status="generating")
    assert status["progress_percent"] == 31 and status["estimated_wait_seconds"] == 84
    assert status["child_run_ids"] == ["child"] and status["task_run_id"] == "task"
    p.events.put_nowait(event(parent, video(), action="present_results"))
    await wait_for(http, path, status="completed")
    assert "secret" not in (await http.get(path)).text
    result = await http.get(path + "/result")
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert result.json()["download_url"] == LINK and result.json()["asset_id"] == "asset"
    assert not p.count("get_run")
    assert (await http.post(path + "/generate", json=CONFIRM)).status_code == 409


async def test_interactions_and_duplicate_approval(api):
    http, p = api
    p.initial = question()
    path = await create(http)
    await start(http, path)
    status = await wait_for(http, path, status="awaiting_input")
    assert status["pending_interaction"]["revision"] == 3 and "secret" not in str(status)
    assert not p.count("respond_to_interaction")
    body = {"interaction_id": "i1", "revision": 3, "answer": {"decision": "approve"}}
    for patch, code in [
        ({"revision": 1}, 409),
        ({"interaction_id": "other"}, 409),
        ({"answer": {}}, 422),
        ({"answer": {"decision": "yes"}}, 422),
    ]:
        assert (await http.post(path + "/respond", json={**body, **patch})).status_code == code
    responses = await asyncio.gather(*(http.post(path + "/respond", json=body) for _ in range(2)))
    assert sorted(r.status_code for r in responses) == [202, 409]
    status = await wait_for(http, path, task_run_id="next")
    assert status["pending_interaction"] is None and p.count("respond_to_interaction") == 1
    assert next(a for n, a in p.calls if n == "respond_to_interaction")["expected_revision"] == 3


async def test_cancel_waits_for_provider(api):
    http, p = api
    path = await create(http)
    p.cancelled = run()
    await start(http, path)
    await wait_for(http, path, monitoring="monitoring")
    result = await http.post(path + "/cancel", json=CANCEL)
    assert result.status_code == 202 and result.json()["status"] != "cancelled"
    await wait_for(http, path, monitoring="monitoring")
    assert p.count("cancel_run") == 1
    p.events.put_nowait(event(run(status="cancelled"), action="report_error"))
    await wait_for(http, path, status="cancelled")
    assert (await http.post(path + "/cancel", json=CANCEL)).status_code == 409


@pytest.mark.parametrize(
    "tool,exception,status,monitoring,code",
    [
        ("get_capability_contract", AuthenticationError, "failed", "idle", "authentication"),
        ("send_message", OperationTimeout, "queued", "uncertain", "uncertain"),
        ("wait_for_generations", WaitTimeout, "planning", "timed_out", "timed_out"),
        ("wait_for_generations", LudyteConnectionError, "planning", "disconnected", "disconnected"),
        ("wait_for_generations", RuntimeError, "planning", "disconnected", "disconnected"),
    ],
)
async def test_safe_background_failure(api, tool, exception, status, monitoring, code):
    http, p = api
    p.errors[tool] = exception("private token and stack trace")
    path = await create(http)
    await start(http, path)
    data = await wait_for(http, path, status=status, monitoring=monitoring)
    assert "private" not in str(data) and data["error"]["code"] == code
    if tool == "wait_for_generations":
        assert data["task_run_id"] == "task" and data["session_id"] == "s1"
    assert (await http.post(path + "/generate", json=CONFIRM)).status_code == 409


async def test_provider_failure(api):
    http, p = api
    p.initial = run(status="failed", error={"message": LINK})
    path = await create(http)
    await start(http, path)
    status = await wait_for(http, path, status="failed")
    assert status["error"]["code"] == "provider_failed" and "secret" not in str(status)


async def test_live_option_rejection_before_submission(api):
    http, p = api
    path = await create(http, duration_seconds=22)
    await start(http, path)
    data = await wait_for(http, path, status="failed")
    assert data["error"]["code"] == "unsupported_settings"
    assert not p.count("create_session")


@pytest.mark.parametrize(
    "error,expected", [(None, 200), (AuthenticationError, 503), (ProtocolError, 502)]
)
async def test_result_refresh_and_safe_errors(api, error, expected):
    http, p = api
    path = await create(http)
    await start(http, path)
    parent = run(status="succeeded", child_runs=["child"])
    p.events.put_nowait(
        event(parent, video(expires="2000-01-01T00:00:00Z"), action="present_results")
    )
    await wait_for(http, path, status="completed")
    if error:
        p.errors["get_run"] = error("raw private message")
    else:
        p.refreshed = video(url=None)
    result = await http.get(path + "/result")
    assert result.status_code == expected and "private" not in result.text
    if not error:
        assert result.json()["download_url"] is None and result.json()["asset_id"] == "asset"
        await http.get(path + "/result")
    assert p.count("get_run") == 1
