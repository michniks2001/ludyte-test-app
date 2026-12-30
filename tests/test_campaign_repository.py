import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from backend.database.connection import open_database
from backend.repositories.campaigns import CampaignRepository, Snapshot, StoredVideo
from backend.schemas.campaign import Campaign, CampaignCreate
from backend.services.generation import MutationIntent

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def draft(when):
    brief = CampaignCreate(**CampaignCreate.model_json_schema()["examples"][0])
    return Campaign(
        campaign_id=uuid4(),
        brief=brief,
        prompt="It's a 'test'; SELECT 1",
        created_at=when,
        updated_at=when,
    )


async def test_history_survives_reopen_newest_first(campaign_database):
    now = datetime.now(UTC)
    first, second = draft(now), draft(now + timedelta(seconds=1))
    async with open_database(campaign_database) as db:
        repo = CampaignRepository(db)
        await repo.create(second)
        await repo.create(first)
        assert await repo.get(uuid4()) is None
        assert not await repo.recoverable()
    async with open_database(campaign_database) as db:
        repo = CampaignRepository(db)
        assert await repo.list_campaigns() == [second, first]
        assert (await repo.get(first.campaign_id)).campaign == first


async def test_generation_and_atomic_result(campaign_database):
    campaign = draft(datetime.now(UTC))
    async with open_database(campaign_database) as db:
        repo = CampaignRepository(db)
        await repo.create(campaign)
        data = campaign.model_copy(
            update={
                "status": "queued",
                "monitoring": "submitting",
                "session_id": "session",
                "updated_at": datetime.now(UTC),
            }
        )
        intent = MutationIntent(
            operation="send_message",
            idempotency_key="unique",
            client_message_id="message",
            expected_revision=3,
        )
        snapshot = Snapshot(campaign=data, session_revision=3, intent=intent)
        await repo.save(snapshot)
        assert await repo.recoverable() == [snapshot]
        completed = data.model_copy(
            update={
                "status": "completed",
                "monitoring": "idle",
                "current_run_id": "child",
                "progress_percent": 100,
                "child_run_ids": ["child"],
                "task_run_id": "task",
            }
        )
        stored = StoredVideo(
            result_id="asset-ref", run_id="child", asset_id="asset", content_type="video/mp4"
        )
        final = Snapshot(campaign=completed, session_revision=4, video=stored)
        await db.execute("""CREATE TEMP TRIGGER reject_video BEFORE INSERT ON video_results
                            BEGIN SELECT RAISE(ABORT, 'simulated disk failure'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            await repo.save(final)
        assert await repo.get(campaign.campaign_id) == snapshot
        await db.execute("DROP TRIGGER reject_video")
        await repo.save(final)
        assert not await repo.recoverable()
    async with open_database(campaign_database) as db:
        assert await CampaignRepository(db).get(campaign.campaign_id) == final
