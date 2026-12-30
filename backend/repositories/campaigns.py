"""Atomic campaign snapshots. No raw MCP objects or media URLs cross this boundary."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from sqlite3 import Row
from uuid import UUID

import aiosqlite
from pydantic import BaseModel, Field

from backend.schemas.campaign import Campaign
from backend.services.generation import MutationIntent


class StoredVideo(BaseModel):
    result_id: str
    run_id: str
    asset_id: str | None
    content_type: str | None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Snapshot(BaseModel):
    campaign: Campaign
    session_revision: int = Field(default=0, ge=0)
    intent: MutationIntent | None = None
    video: StoredVideo | None = None


_SELECT = """
SELECT c.*, g.session_id, g.task_run_id, g.current_run_id, g.session_revision,
       g.child_run_ids_json, g.task_url, g.progress_percent, g.estimated_wait_seconds,
       g.pending_interaction_json, g.recovery_metadata_json,
       v.result_id, v.run_id, v.asset_id, v.content_type, v.created_at AS video_created
FROM campaigns c
LEFT JOIN generations g ON g.campaign_id = c.id
LEFT JOIN video_results v ON v.campaign_id = c.id
"""


def _load(row: Row) -> Snapshot:
    campaign = Campaign(
        campaign_id=row["id"],
        brief=json.loads(row["brief_json"]),
        prompt=row["prompt"],
        status=row["status"],
        monitoring=row["monitoring"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        error=json.loads(row["error_json"] or "null"),
        session_id=row["session_id"],
        task_run_id=row["task_run_id"],
        current_run_id=row["current_run_id"],
        task_url=row["task_url"],
        child_run_ids=json.loads(row["child_run_ids_json"] or "[]"),
        progress_percent=row["progress_percent"],
        estimated_wait_seconds=row["estimated_wait_seconds"],
        pending_interaction=json.loads(row["pending_interaction_json"] or "null"),
    )
    video = None
    if row["result_id"] is not None:
        video = StoredVideo(
            result_id=row["result_id"],
            run_id=row["run_id"],
            asset_id=row["asset_id"],
            content_type=row["content_type"],
            created_at=row["video_created"],
        )
    return Snapshot(
        campaign=campaign,
        session_revision=row["session_revision"] or 0,
        intent=json.loads(row["recovery_metadata_json"] or "null"),
        video=video,
    )


class CampaignRepository:
    def __init__(self, db: aiosqlite.Connection):
        self.db = db
        # aiosqlite serializes statements, not multi-statement transactions.
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        async with self._lock:
            try:
                await self.db.execute("BEGIN IMMEDIATE")
                yield
                await self.db.commit()
            except BaseException:
                await self.db.rollback()
                raise

    async def create(self, campaign: Campaign) -> None:
        async with self._transaction():
            await self.db.execute(
                """INSERT INTO campaigns
                   (id, brief_json, prompt, status, monitoring, created_at, updated_at, error_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(campaign.campaign_id),
                    campaign.brief.model_dump_json(),
                    campaign.prompt,
                    campaign.status,
                    campaign.monitoring,
                    campaign.created_at.isoformat(),
                    campaign.updated_at.isoformat(),
                    campaign.error.model_dump_json() if campaign.error else None,
                ),
            )

    async def get(self, campaign_id: UUID) -> Snapshot | None:
        async with self._lock:
            rows = await self.db.execute_fetchall(_SELECT + " WHERE c.id = ?", (str(campaign_id),))
        return _load(rows[0]) if rows else None

    async def list_campaigns(self) -> list[Campaign]:
        async with self._lock:
            rows = await self.db.execute_fetchall(
                _SELECT + " ORDER BY c.created_at DESC, c.rowid DESC"
            )
        return [_load(row).campaign for row in rows]

    async def recoverable(self) -> list[Snapshot]:
        async with self._lock:
            rows = await self.db.execute_fetchall(
                _SELECT + " WHERE c.status IN (?, ?, ?, ?)",
                ("queued", "planning", "generating", "awaiting_input"),
            )
        return [_load(row) for row in rows]

    async def save(self, snapshot: Snapshot) -> None:
        """Commit state, provider identifiers, pending write and completed asset together."""
        c = snapshot.campaign
        cid = str(c.campaign_id)
        async with self._transaction():
            cursor = await self.db.execute(
                """UPDATE campaigns SET status=?, monitoring=?, updated_at=?, error_json=?
                   WHERE id=?""",
                (
                    c.status,
                    c.monitoring,
                    c.updated_at.isoformat(),
                    c.error.model_dump_json() if c.error else None,
                    cid,
                ),
            )
            if cursor.rowcount != 1:
                raise LookupError("Campaign does not exist.")
            await self.db.execute(
                """INSERT INTO generations
                   (campaign_id, session_id, task_run_id, current_run_id, session_revision,
                    child_run_ids_json, task_url, progress_percent, estimated_wait_seconds,
                    pending_interaction_json, recovery_metadata_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(campaign_id) DO UPDATE SET
                    session_id=excluded.session_id, task_run_id=excluded.task_run_id,
                    current_run_id=excluded.current_run_id, session_revision=excluded.session_revision,
                    child_run_ids_json=excluded.child_run_ids_json, task_url=excluded.task_url,
                    progress_percent=excluded.progress_percent,
                    estimated_wait_seconds=excluded.estimated_wait_seconds,
                    pending_interaction_json=excluded.pending_interaction_json,
                    recovery_metadata_json=excluded.recovery_metadata_json""",
                (
                    cid,
                    c.session_id,
                    c.task_run_id,
                    c.current_run_id,
                    snapshot.session_revision,
                    json.dumps(c.child_run_ids),
                    str(c.task_url) if c.task_url else None,
                    c.progress_percent,
                    c.estimated_wait_seconds,
                    c.pending_interaction.model_dump_json() if c.pending_interaction else None,
                    snapshot.intent.model_dump_json(exclude_none=True) if snapshot.intent else None,
                ),
            )
            if snapshot.video:
                v = snapshot.video
                await self.db.execute(
                    """INSERT INTO video_results
                       (campaign_id, result_id, run_id, asset_id, content_type, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(campaign_id) DO UPDATE SET
                        result_id=excluded.result_id, run_id=excluded.run_id,
                        asset_id=excluded.asset_id, content_type=excluded.content_type""",
                    (
                        cid,
                        v.result_id,
                        v.run_id,
                        v.asset_id,
                        v.content_type,
                        v.created_at.isoformat(),
                    ),
                )
