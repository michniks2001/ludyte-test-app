"""Multiple real application lifespans over one temporary database and a fake MCP server."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient
from test_campaigns import (
    BASE,
    CANCEL,
    CONFIRM,
    LINK,
    TOOLS,
    Provider,
    Tool,
    create,
    event,
    question,
    run,
    start,
    video,
    wait_for,
)

from backend.database.connection import open_database
from backend.main import app
from backend.repositories.campaigns import CampaignRepository
from backend.services.generation import TASK, VIDEO
from backend.services.ludyte import LudyteClient, LudyteConnectionError, OperationTimeout

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


class RestartProvider(Provider):
    def __init__(self):
        super().__init__()
        self.root = run(session_id="s1", child_runs=["child"], status="succeeded")
        self.child = video()
        self.writes = []

    async def call(self, name, args):
        if name in ("create_session", "send_message", "respond_to_interaction", "cancel_run"):
            # Observe a committed checkpoint before permitting this simulated write.
            saved = (await app.state.repository.recoverable())[0]
            assert saved.intent.operation == name
            assert saved.intent.idempotency_key == args["idempotency_key"]
            assert saved.intent.client_message_id == args.get("client_message_id")
            if name == "send_message":
                assert saved.campaign.session_id == args["session_id"]
            self.writes.append(name)
        if name in ("get_session", "get_run"):
            self.calls.append((name, args))
            if name in self.errors:
                raise self.errors[name]
            if name == "get_session":
                return {"session_id": "s1", "revision": 8, "capability_id": TASK}
            return self.root if args["run_id"] == "task" else self.child
        return await super().call(name, args)


@asynccontextmanager
async def server(provider):
    client = AsyncMock(spec=LudyteClient)
    client.settings = type(
        "Limits", (), {"ludyte_wait_timeout": 30, "ludyte_operation_timeout": 35}
    )
    client.connect = provider.connect
    client.list_tools.return_value = [Tool(name=k, input_schema={"type": "object"}) for k in TOOLS]
    client.list_capabilities.return_value = [
        {
            "capability_id": TASK,
            "contract_version": "1.22.0",
            "supported_operations": TOOLS,
            "availability": {"composer_modes": ["direct"], "requested_media": ["video"]},
        },
        {"capability_id": VIDEO, "supported_operations": ["cancel_run"]},
    ]
    client.call_tool = provider.call
    count = len(provider.calls)
    with patch("backend.main.LudyteClient", return_value=client):
        async with app.router.lifespan_context(app):
            assert provider.connections == 0 and len(provider.calls) == count
            client.list_tools.assert_not_called()
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http:
                yield http
        client.close.assert_awaited_once()
        assert not app.state.campaigns._tasks and provider.connections == 0


async def test_draft_survives_reload():
    provider = RestartProvider()
    async with server(provider) as http:
        path = await create(http)
        before = (await http.get(path)).json()
    async with server(provider) as http:
        assert (await http.get(path)).json() == before
        assert (await http.get(BASE)).json() == [before]
        assert (await http.post(path + "/resume")).status_code == 409
    assert not provider.calls


async def test_interrupted_child_completed_remotely_and_refreshed(campaign_database):
    p = RestartProvider()
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        p.events.put_nowait(
            event(p.root, run("child", progress_percent=42, estimated_wait_seconds=81))
        )
        await wait_for(http, path, status="generating", progress_percent=42)
    assert p.writes == ["create_session", "send_message"]
    async with server(p) as http:
        state = (await http.get(path + "/status")).json()
        assert state["monitoring"] == "disconnected"
        assert state["progress_percent"] == 42 and state["estimated_wait_seconds"] == 81
        assert state["session_id"] == "s1" and state["child_run_ids"] == ["child"]
        assert (await http.post(path + "/generate", json=CONFIRM)).status_code == 409
        response = await http.post(path + "/resume")
        assert response.status_code == 202 and response.json()["status"] == "completed"
        metadata = (await http.get(path + "/result")).json()
        assert metadata["asset_id"] == "asset" and metadata["download_url"] == LINK
        assert (await http.post(path + "/resume")).status_code == 409
        assert (await app.state.repository.get(UUID(state["campaign_id"]))).session_revision == 8
    assert b"private.mp4" not in campaign_database.read_bytes()
    async with server(p) as http:
        count = p.count("get_run")
        assert (await http.get(path)).json()["status"] == "completed"
        assert (await http.post(path + "/generate", json=CONFIRM)).status_code == 409
        p.child = video(url="https://example.org/new.mp4")
        for _ in range(2):
            result = (await http.get(path + "/result")).json()
            assert result["download_url"] == "https://example.org/new.mp4"
        assert p.count("get_run") == count + 1
    async with server(p) as http:
        p.errors["get_run"] = LudyteConnectionError("sensitive")
        result = await http.get(path + "/result")
        assert result.status_code == 503 and result.json()["asset_id"] == "asset"
        assert "sensitive" not in result.text
        assert (await http.get(path)).json()["status"] == "completed"
    assert p.writes == ["create_session", "send_message"]


async def test_resume_running_then_cancel_explicitly():
    p = RestartProvider()
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        await wait_for(http, path, status="planning")
    p.child = run("child")
    async with server(p) as http:
        responses = await asyncio.gather(*(http.post(path + "/resume") for _ in range(2)))
        assert sorted(r.status_code for r in responses) == [202, 409]
        await wait_for(http, path, status="generating")
        assert (await http.post(path + "/resume")).status_code == 409
        p.cancelled = run("child", "cancelled")
        assert (await http.post(path + "/cancel", json=CANCEL)).status_code == 202
        await wait_for(http, path, status="cancelled")
    async with server(p) as http:
        assert (await http.get(path)).json()["status"] == "cancelled"
        assert (await http.post(path + "/resume")).status_code == 409
    assert p.writes == ["create_session", "send_message", "cancel_run"]


async def test_refresh_interaction_after_restart(campaign_database):
    p = RestartProvider()
    p.initial = question()
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        await wait_for(http, path, status="awaiting_input")
    assert b"private.mp4" not in campaign_database.read_bytes()
    p.root = question()
    p.root["session_id"] = "s1"
    p.root["interactions"][0]["revision"] = 5
    body = {"interaction_id": "i1", "revision": 3, "answer": {"decision": "approve"}}
    async with server(p) as http:
        state = (await http.get(path)).json()
        assert state["pending_interaction"]["revision"] == 3 and "secret" not in str(state)
        assert (await http.post(path + "/respond", json=body)).status_code == 409
        state = (await http.post(path + "/resume")).json()
        assert state["pending_interaction"]["revision"] == 5
        assert (await http.post(path + "/respond", json=body)).status_code == 409
        body["revision"] = 5
        assert (await http.post(path + "/respond", json=body)).status_code == 202
        await wait_for(http, path, task_run_id="next")
    assert p.writes == ["create_session", "send_message", "respond_to_interaction"]


@pytest.mark.parametrize("operation", ["create_session", "send_message"])
async def test_uncertain_submission_never_replayed(operation):
    p = RestartProvider()
    p.errors[operation] = OperationTimeout("private")
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        state = await wait_for(http, path, monitoring="uncertain")
        before = (await app.state.repository.recoverable())[0].intent
        assert before.operation == operation
        assert bool(before.client_message_id) == (operation == "send_message")
    async with server(p) as http:
        assert (await http.get(path + "/status")).json() == state
        assert (await http.post(path + "/generate", json=CONFIRM)).status_code == 409
        assert (await http.post(path + "/resume")).status_code == 409
        assert (await app.state.repository.recoverable())[0].intent == before
    assert p.count(operation) == 1


async def test_shutdown_in_flight_preserves_write_intent():
    p = RestartProvider()
    entered = asyncio.Event()
    original = p.call

    async def block(name, args):
        if name == "send_message":
            entered.set()
            await asyncio.Event().wait()
        return await original(name, args)

    p.call = block
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        await asyncio.wait_for(entered.wait(), 3)
    async with server(p) as http:
        state = (await http.get(path)).json()
        assert state["session_id"] == "s1" and state["monitoring"] == "uncertain"
        assert (await http.post(path + "/resume")).status_code == 409
        assert (await app.state.repository.recoverable())[0].intent.client_message_id


async def test_resume_unavailable_keeps_recovery_ids():
    p = RestartProvider()
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        await wait_for(http, path, status="planning")
    async with server(p) as http:
        p.errors["get_session"] = LudyteConnectionError("secret")
        response = await http.post(path + "/resume")
        assert response.status_code == 503 and "secret" not in response.text
        data = (await http.get(path)).json()
        assert data["monitoring"] == "disconnected" and data["task_run_id"] == "task"
        p.errors.clear()
        assert (await http.post(path + "/resume")).json()["status"] == "completed"
    assert p.writes == ["create_session", "send_message"]


async def test_pending_answer_uncertain_cannot_be_reissued(campaign_database):
    p = RestartProvider()
    p.root = p.initial = {**question(), "session_id": "s1"}
    p.errors["respond_to_interaction"] = OperationTimeout("private")
    body = {"interaction_id": "i1", "revision": 3, "answer": {"decision": "approve"}}
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        await wait_for(http, path, status="awaiting_input")
        assert (await http.post(path + "/respond", json=body)).status_code == 202
        await wait_for(http, path, monitoring="uncertain")
        intent = (await app.state.repository.recoverable())[0].intent
        assert intent.interaction_id == "i1" and intent.expected_revision == 3
        assert "answer" not in intent.model_dump()
    async with server(p) as http:
        assert (await http.post(path + "/resume")).status_code == 409
        assert (await http.post(path + "/respond", json=body)).status_code == 409
    assert p.count("respond_to_interaction") == 1


async def test_timeout_recovery_follows_stored_child_even_if_parent_omits_it():
    p = RestartProvider()
    p.initial = p.root
    p.errors["wait_for_generations"] = OperationTimeout("timeout")
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        before = await wait_for(http, path, monitoring="timed_out")
        assert before["child_run_ids"] == ["child"]
    p.root = run(session_id="s1", status="succeeded")
    p.errors.clear()
    async with server(p) as http:
        assert (await http.get(path + "/status")).json() == before
        result = await http.post(path + "/resume")
        assert result.status_code == 202
        assert result.json()["status"] == "completed"
        assert result.json()["current_run_id"] == "child"
    assert p.writes == ["create_session", "send_message"]


async def test_crash_during_cancellation_reconciles_without_replaying(campaign_database):
    p = RestartProvider()
    p.errors["cancel_run"] = OperationTimeout("lost response")
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        await wait_for(http, path, status="planning")
        assert (await http.post(path + "/cancel", json=CANCEL)).status_code == 202
        await wait_for(http, path, monitoring="uncertain")
    # Simulate an exit after the checkpoint but before the timeout was handled.
    async with open_database(campaign_database) as db:
        repo = CampaignRepository(db)
        saved = (await repo.recoverable())[0]
        assert saved.intent.operation == "cancel_run"
        saved.campaign.monitoring = "cancelling"
        saved.campaign.error = None
        await repo.save(saved)
    p.root = run(session_id="s1", status="cancelled")
    async with server(p) as http:
        assert (await http.get(path + "/status")).json()["monitoring"] == "uncertain"
        assert (await app.state.repository.recoverable())[0].intent == saved.intent
        assert (await http.post(path + "/cancel", json=CANCEL)).status_code == 409
        assert (await http.post(path + "/resume")).json()["status"] == "cancelled"
        assert (await app.state.repository.get(saved.campaign.campaign_id)).intent is None
    assert p.writes == ["create_session", "send_message", "cancel_run"]


async def test_crash_checkpoint_and_unchanged_observations(campaign_database):
    p = RestartProvider()
    async with server(p) as http:
        path = await create(http)
        await start(http, path)
        before = await wait_for(http, path, status="planning")
        p.events.put_nowait(event(run()))
        async with asyncio.timeout(3):
            while p.count("wait_for_generations") < 2:
                await asyncio.sleep(0)
        assert (await http.get(path + "/status")).json()["updated_at"] == before["updated_at"]

    # Restore the last pre-shutdown state to simulate an unclean process exit.
    async with open_database(campaign_database) as db:
        repo = CampaignRepository(db)
        snapshot = await repo.get(UUID(before["campaign_id"]))
        snapshot.campaign.monitoring = "monitoring"
        snapshot.campaign.error = None
        await repo.save(snapshot)
    async with server(p) as http:
        state = (await http.get(path)).json()
        assert state["monitoring"] == "disconnected"
        assert state["task_run_id"] == before["task_run_id"]
        assert (await http.post(path + "/generate", json=CONFIRM)).status_code == 409
    assert p.writes == ["create_session", "send_message"]
