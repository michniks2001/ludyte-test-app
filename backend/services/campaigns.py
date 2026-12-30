"""Durable campaign transitions and ownership of local monitoring tasks."""

import asyncio
import re
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import HttpUrl

from backend.repositories.campaigns import CampaignRepository, Snapshot, StoredVideo
from backend.schemas.campaign import (
    Campaign,
    CampaignCreate,
    CampaignError,
    InteractionResponse,
    PendingInteraction,
    VideoResult,
)
from backend.services.generation import (
    GenerationError,
    GenerationResult,
    GenerationService,
    Interaction,
    MutationIntent,
    ResultRef,
    WaitTimeout,
)
from backend.services.ludyte import (
    AuthenticationError,
    LudyteClient,
    LudyteConnectionError,
    LudyteError,
    OperationTimeout,
    ProviderError,
)
from backend.services.prompt_builder import build_prompt, build_video_request


class CampaignProblem(Exception):
    def __init__(self, status: int, detail: str, result: VideoResult | None = None):
        self.result = result
        self.status = status
        self.detail = detail
        super().__init__(detail)


@dataclass
class _Record:
    saved: Snapshot
    repository: CampaignRepository
    service: GenerationService
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None
    question: Interaction | None = None
    video: ResultRef | None = None
    refreshed_at: float | None = None

    @property
    def data(self) -> Campaign:
        return self.saved.campaign

    async def update(self, *, intent: MutationIntent | None = None, **changes) -> None:
        campaign = self.data.model_copy(update=changes)
        video = self.saved.video
        if campaign.status == "completed" and self.video and video is None:
            video = StoredVideo(
                result_id=self.video.id,
                run_id=campaign.current_run_id,
                asset_id=self.video.asset_id,
                content_type=self.video.content_type,
            )
        snapshot = Snapshot(
            campaign=campaign,
            session_revision=max(self.saved.session_revision, self.service.revision),
            intent=intent,
            video=video,
        )
        if snapshot == self.saved:
            return
        campaign.updated_at = datetime.now(UTC)
        await self.repository.save(snapshot)
        self.saved = snapshot

    async def checkpoint(self, intent: MutationIntent) -> None:
        async with self.lock:
            await self.update(intent=intent, **self.identifiers())

    def identifiers(self) -> dict:
        service = self.service
        url = service.task_url or (str(self.data.task_url) if self.data.task_url else None)
        if not isinstance(url, str) or not re.fullmatch(
            r"https://(?:[\w-]+\.)*ludyte\.com/tasks/[\w-]+/?", url
        ):
            url = None
        children = dict.fromkeys(self.data.child_run_ids)
        children.update(
            dict.fromkeys(child for run in service.runs.values() for child in run.child_runs)
        )
        return {
            "session_id": service.session_id or self.data.session_id,
            "task_run_id": service.root_id or self.data.task_run_id,
            "child_run_ids": list(children),
            "task_url": HttpUrl(url) if url else None,
        }

    async def observe(self, result: GenerationResult) -> None:
        run = result.run
        self.question = run.question if result.state == "awaiting_input" else None
        pending = None
        if self.question:
            pending = PendingInteraction.model_validate(
                _public_context(self.question.model_dump(exclude={"status"}))
            )
        self.video = result.video
        active = result.state in ("queued", "planning", "generating")
        await self.update(
            **self.identifiers(),
            current_run_id=result.run_id,
            status=result.state,
            monitoring="monitoring" if active else "idle",
            progress_percent=run.progress_percent,
            estimated_wait_seconds=run.estimated_wait_seconds,
            pending_interaction=pending,
            error=CampaignError(code="provider_failed", message="Ludyte reported a failed run.")
            if result.state == "failed"
            else None,
        )


def _public_context(value):
    """Keep private provider links and credentials out of interaction snapshots."""
    if isinstance(value, dict):
        return {
            k: _public_context(v)
            for k, v in value.items()
            if not re.search(r"token|authorization|password|secret|cookie", k, re.IGNORECASE)
        }
    if isinstance(value, list):
        return [_public_context(v) for v in value]
    if isinstance(value, str):
        return re.sub(r"https?://\S+|Bearer\s+\S+", "[redacted]", value, flags=re.IGNORECASE)
    return value


class CampaignService:
    def __init__(self, client: LudyteClient, repository: CampaignRepository):
        self.repository = repository
        self.client = client
        self._runtime: dict[UUID, _Record] = {}
        self._tasks: set[asyncio.Task] = set()
        self._closing = False

    async def create(self, brief: CampaignCreate) -> Campaign:
        now = datetime.now(UTC)
        data = Campaign(
            campaign_id=uuid4(),
            brief=brief,
            prompt=build_prompt(brief),
            created_at=now,
            updated_at=now,
        )
        await self.repository.create(data)
        return data

    async def mark_interrupted(self) -> None:
        """Called only when there are no running tasks. Never contact the provider."""
        for saved in await self.repository.recoverable():
            data = saved.campaign
            if data.monitoring in ("uncertain", "timed_out", "disconnected"):
                continue
            uncertain = saved.intent is not None
            data.monitoring = "uncertain" if uncertain else "disconnected"
            data.error = CampaignError(
                code=data.monitoring,
                message=(
                    "Provider write may have succeeded. Inspect the Ludyte Task."
                    if uncertain
                    else "Local monitoring stopped. Resume to check the Task."
                    if data.task_run_id
                    else "No Task run was recorded. Check Ludyte before starting again."
                ),
            )
            data.updated_at = datetime.now(UTC)
            await self.repository.save(saved)

    async def _load(self, campaign_id: UUID) -> Snapshot:
        saved = await self.repository.get(campaign_id)
        if saved is None:
            raise CampaignProblem(404, "Campaign not found.")
        return saved

    async def _record(self, campaign_id: UUID) -> _Record:
        # Cache only workflow objects. Public reads always use committed SQLite data.
        if campaign_id not in self._runtime:
            saved = await self._load(campaign_id)
            service = GenerationService(self.client)
            service.revision = saved.session_revision
            service.session_id = saved.campaign.session_id or ""
            service.root_id = saved.campaign.task_run_id or ""
            record = _Record(saved, self.repository, service)
            service.before_write = record.checkpoint
            if saved.video:
                record.video = ResultRef(
                    id=saved.video.result_id,
                    kind="asset",
                    content_type=saved.video.content_type,
                    asset_id=saved.video.asset_id,
                )
            self._runtime.setdefault(campaign_id, record)
        return self._runtime[campaign_id]

    async def list_campaigns(self) -> list[Campaign]:
        return await self.repository.list_campaigns()

    async def get(self, campaign_id: UUID) -> Campaign:
        return (await self._load(campaign_id)).campaign

    async def resume(self, campaign_id: UUID) -> Campaign:
        record = await self._record(campaign_id)
        if record.lock.locked():
            raise CampaignProblem(409, "Another operation is already in progress.")
        async with record.lock:
            data = record.data
            if self._closing:
                raise CampaignProblem(503, "Server is shutting down.")
            if data.status in ("draft", "completed", "cancelled", "failed"):
                raise CampaignProblem(409, "This campaign has no interrupted generation.")
            if record.task or data.monitoring not in (
                "disconnected",
                "timed_out",
                "uncertain",
                "idle",
            ):
                raise CampaignProblem(409, "Monitoring is already active.")
            if not data.session_id or not data.task_run_id:
                raise CampaignProblem(
                    409, "Missing session or Task run ID. Inspect Ludyte. No request was replayed."
                )
            service = GenerationService(self.client)
            service.before_write = record.checkpoint
            service.revision = record.saved.session_revision
            try:
                async with self.client.connect():
                    await service.discover()
                    result = await service.reconcile(
                        data.session_id, data.task_run_id, data.child_run_ids
                    )
            except LudyteError as exc:
                await self._record_error(record, exc, False)
                status = (
                    503 if isinstance(exc, (AuthenticationError, LudyteConnectionError)) else 502
                )
                raise CampaignProblem(
                    status, "Could not verify the existing Task. No request was replayed."
                ) from None
            intent = record.saved.intent
            if (
                intent
                and intent.operation == "respond_to_interaction"
                and result.state == "awaiting_input"
            ):
                question = result.run.question
                if not question or (
                    question.interaction_id == intent.interaction_id
                    and question.revision == intent.expected_revision
                ):
                    raise CampaignProblem(
                        409, "The previous answer is unconfirmed. Inspect the Task in Ludyte."
                    )
            record.service = service
            await record.observe(result)
            if record.data.monitoring == "monitoring":
                return await self._schedule(record, "monitoring")
            return record.data

    async def _schedule(self, record: _Record, action: str, answer: dict | None = None) -> Campaign:
        if self._closing:
            raise CampaignProblem(503, "Server is shutting down.")
        previous = record.task
        if action == "cancelling" and previous and record.data.monitoring == "monitoring":
            # Interrupt only the local read loop, never a provider write.
            previous.cancel()
        changes = {"status": "queued"} if action == "starting" else {}
        await record.update(monitoring=action, error=None, **changes)
        task = asyncio.create_task(self._run(record, action, answer, previous))
        record.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return record.data

    async def start(self, campaign_id: UUID) -> Campaign:
        record = await self._record(campaign_id)
        async with record.lock:
            if record.data.status != "draft":
                raise CampaignProblem(409, "Generation was already scheduled for this campaign.")
            return await self._schedule(record, "starting")

    async def respond(self, campaign_id: UUID, response: InteractionResponse) -> Campaign:
        record = await self._record(campaign_id)
        async with record.lock:
            data, question = record.data, record.question
            if (
                data.status != "awaiting_input"
                or data.monitoring != "idle"
                or not question
                or response.interaction_id != question.interaction_id
                or response.revision != question.revision
            ):
                raise CampaignProblem(409, "No matching open interaction at this revision.")
            try:
                record.service.validate_answer(data.current_run_id, question, response.answer)
            except GenerationError:
                raise CampaignProblem(
                    422, "Answer does not match the pending interaction."
                ) from None
            return await self._schedule(record, "responding", response.answer)

    async def cancel(self, campaign_id: UUID) -> Campaign:
        record = await self._record(campaign_id)
        async with record.lock:
            data = record.data
            if (
                data.status not in ("queued", "planning", "generating", "awaiting_input")
                or data.monitoring not in ("monitoring", "idle", "timed_out", "disconnected")
                or not data.current_run_id
                or not record.service.can_cancel(data.current_run_id)
            ):
                raise CampaignProblem(409, "No cancellable run is available in the current state.")
            return await self._schedule(record, "cancelling")

    async def _run(
        self, record: _Record, action: str, answer: dict | None, previous: asyncio.Task | None
    ) -> None:
        service = record.service
        writing = False
        try:
            if previous and not previous.done():
                await asyncio.gather(previous, return_exceptions=True)
            async with self.client.connect():
                if action == "starting":
                    request = build_video_request(record.data.brief)
                    await service.discover(request)
                    async with record.lock:
                        await record.update(monitoring="submitting")
                    writing = True
                    await service.create_session()
                    async with record.lock:
                        await record.update(**record.identifiers())
                    await service.submit(request)
                elif action == "responding":
                    writing = True
                    await service.respond(record.data.current_run_id, record.question, answer)
                elif action == "cancelling":
                    writing = True
                    await service.cancel(record.data.current_run_id)
                if action in ("starting", "responding"):
                    # A reply may replace the Task run. Checkpoint it even if
                    # interpreting the first monitoring snapshot later fails.
                    async with record.lock:
                        await record.update(
                            **record.identifiers(),
                            current_run_id=service.root_id,
                            pending_interaction=None,
                        )
                writing = False
                async with aclosing(service.monitor()) as stream:
                    async for result in stream:
                        async with record.lock:
                            if record.task is not asyncio.current_task():
                                return
                            await record.observe(result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - never leak provider payloads from a detached task
            async with record.lock:
                if record.task is asyncio.current_task():
                    await self._record_error(record, exc, writing)
        finally:
            if record.task is asyncio.current_task():
                record.task = None

    @staticmethod
    async def _record_error(record: _Record, exc: Exception, writing: bool) -> None:
        data = record.data
        if data.status in ("completed", "cancelled", "failed"):
            return
        status, monitoring = data.status, "disconnected"
        code, message = "disconnected", "Monitoring stopped. Check the existing Ludyte Task."
        if (writing and not isinstance(exc, ProviderError)) or data.monitoring == "uncertain":
            monitoring = code = "uncertain"
            message = "The write outcome is unknown. Check Ludyte before any new submission."
        elif isinstance(exc, (WaitTimeout, OperationTimeout)) and record.service.root_id:
            monitoring = code = "timed_out"
            message = "Local monitoring timed out. Remote work may continue."
        elif not record.service.root_id:
            status, monitoring = "failed", "idle"
            if isinstance(exc, AuthenticationError):
                code, message = "authentication", "Ludyte authorization is required."
            elif isinstance(exc, GenerationError):
                code, message = (
                    "unsupported_settings",
                    "Check the account's available video settings.",
                )
            else:
                code, message = "start_failed", "Could not start the Ludyte generation."
        elif isinstance(exc, ProviderError) and exc.code == "revision_conflict":
            code, message = "revision_conflict", "The Task changed. Check its latest interaction."
        await record.update(
            intent=record.saved.intent if monitoring == "uncertain" else None,
            **record.identifiers(),
            status=status,
            monitoring=monitoring,
            error=CampaignError(code=code, message=message),
        )

    async def result(self, campaign_id: UUID) -> VideoResult:
        record = await self._record(campaign_id)
        async with record.lock:
            data, video, stored = record.data, record.video, record.saved.video
            if data.status != "completed" or not stored or not video:
                raise CampaignProblem(404, "No completed video is available.")
            metadata = VideoResult(
                campaign_id=campaign_id,
                session_id=data.session_id,
                task_run_id=data.task_run_id,
                run_id=stored.run_id,
                result_id=stored.result_id,
                asset_id=stored.asset_id,
                content_type=stored.content_type,
                download_url=None,
                url_expires_at=None,
                task_url=data.task_url,
            )
            now = asyncio.get_running_loop().time()
            if not video.download_url and (
                record.refreshed_at is None or now >= record.refreshed_at
            ):
                record.refreshed_at = now + 30
                try:
                    async with self.client.connect():
                        run = await record.service.refresh(stored.run_id)
                    if run.status == "succeeded" and run.video and run.video.id == stored.result_id:
                        record.video = video = run.video
                except (AuthenticationError, LudyteConnectionError):
                    raise CampaignProblem(
                        503, "Ludyte is unavailable to refresh the link.", metadata
                    ) from None
                except LudyteError as exc:
                    if isinstance(exc, ProviderError) and exc.retry_after:
                        record.refreshed_at = now + max(30, exc.retry_after)
                    raise CampaignProblem(
                        502, "Could not refresh the Ludyte result.", metadata
                    ) from None
            if video.download_url:
                metadata.download_url = video.url
                metadata.url_expires_at = video.url_expires_at
            return metadata

    async def close(self) -> None:
        self._closing = True
        tasks = list(self._tasks)
        for record in list(self._runtime.values()):
            async with record.lock:
                if record.task:
                    record.task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._runtime.clear()
        await self.mark_interrupted()
