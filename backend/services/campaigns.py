"""Single-event-loop campaign state and ownership of local monitoring tasks."""

import asyncio
import re
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import HttpUrl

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
    def __init__(self, status: int, detail: str):
        self.status = status
        self.detail = detail
        super().__init__(detail)


@dataclass
class _Record:
    data: Campaign
    service: GenerationService
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None
    question: Interaction | None = None
    video: ResultRef | None = None
    refreshed_at: float | None = None

    def update(self, **changes) -> None:
        # Replace snapshots atomically. Readers never wait on the network.
        self.data = self.data.model_copy(update={**changes, "updated_at": datetime.now(UTC)})

    def identifiers(self) -> dict:
        service = self.service
        url = service.task_url
        if not url or not re.fullmatch(r"https://(?:[\w-]+\.)*ludyte\.com/tasks/[\w-]+/?", url):
            url = None
        children = dict.fromkeys(child for run in service.runs.values() for child in run.child_runs)
        return {
            "session_id": service.session_id or None,
            "task_run_id": service.root_id or None,
            "child_run_ids": list(children),
            "task_url": HttpUrl(url) if url else None,
        }

    def observe(self, result: GenerationResult) -> None:
        run = result.run
        self.question = run.question if result.state == "awaiting_input" else None
        pending = None
        if self.question:
            pending = PendingInteraction.model_validate(
                _public_context(self.question.model_dump(exclude={"status"}))
            )
        self.video = result.video
        active = result.state in ("queued", "planning", "generating")
        self.update(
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
    def __init__(self, client: LudyteClient):
        self.client = client
        self._records: dict[UUID, _Record] = {}
        self._tasks: set[asyncio.Task] = set()
        self._closing = False

    def create(self, brief: CampaignCreate) -> Campaign:
        now = datetime.now(UTC)
        data = Campaign(
            campaign_id=uuid4(),
            brief=brief,
            prompt=build_prompt(brief),
            created_at=now,
            updated_at=now,
        )
        self._records[data.campaign_id] = _Record(data, GenerationService(self.client))
        return data

    def _record(self, campaign_id: UUID) -> _Record:
        if campaign_id not in self._records:
            raise CampaignProblem(404, "Campaign not found.")
        return self._records[campaign_id]

    def list_campaigns(self) -> list[Campaign]:
        return [record.data for record in self._records.values()]

    def get(self, campaign_id: UUID) -> Campaign:
        return self._record(campaign_id).data

    def _schedule(self, record: _Record, action: str, answer: dict | None = None) -> Campaign:
        if self._closing:
            raise CampaignProblem(503, "Server is shutting down.")
        previous = record.task
        if action == "cancelling" and previous and record.data.monitoring == "monitoring":
            # Interrupt only the local read loop, never a provider write.
            previous.cancel()
        changes = {"status": "queued"} if action == "starting" else {}
        record.update(monitoring=action, error=None, **changes)
        task = asyncio.create_task(self._run(record, action, answer, previous))
        record.task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return record.data

    async def start(self, campaign_id: UUID) -> Campaign:
        record = self._record(campaign_id)
        async with record.lock:
            if record.data.status != "draft":
                raise CampaignProblem(409, "Generation was already scheduled for this campaign.")
            return self._schedule(record, "starting")

    async def respond(self, campaign_id: UUID, response: InteractionResponse) -> Campaign:
        record = self._record(campaign_id)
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
            return self._schedule(record, "responding", response.answer)

    async def cancel(self, campaign_id: UUID) -> Campaign:
        record = self._record(campaign_id)
        async with record.lock:
            data = record.data
            if (
                data.status not in ("queued", "planning", "generating", "awaiting_input")
                or data.monitoring not in ("monitoring", "idle", "timed_out", "disconnected")
                or not data.current_run_id
                or not record.service.can_cancel(data.current_run_id)
            ):
                raise CampaignProblem(409, "No cancellable run is available in the current state.")
            return self._schedule(record, "cancelling")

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
                    record.update(monitoring="submitting")
                    writing = True
                    await service.create_session()
                    record.update(**record.identifiers())
                    await service.submit(request)
                elif action == "responding":
                    writing = True
                    await service.respond(record.data.current_run_id, record.question, answer)
                else:
                    writing = True
                    await service.cancel(record.data.current_run_id)
                writing = False
                async with aclosing(service.monitor()) as stream:
                    async for result in stream:
                        if record.task is not asyncio.current_task():
                            return
                        record.observe(result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - never leak provider payloads from a detached task
            if record.task is asyncio.current_task():
                self._record_error(record, exc, writing)
        finally:
            if record.task is asyncio.current_task():
                record.task = None

    @staticmethod
    def _record_error(record: _Record, exc: Exception, writing: bool) -> None:
        data = record.data
        if data.status in ("completed", "cancelled", "failed"):
            return
        status, monitoring = data.status, "disconnected"
        code, message = "disconnected", "Monitoring stopped. Check the existing Ludyte Task."
        if writing and not isinstance(exc, ProviderError):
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
        record.update(
            **record.identifiers(),
            status=status,
            monitoring=monitoring,
            error=CampaignError(code=code, message=message),
        )

    async def result(self, campaign_id: UUID) -> VideoResult:
        record = self._record(campaign_id)
        async with record.lock:
            data, video = record.data, record.video
            if data.status != "completed" or video is None:
                raise CampaignProblem(404, "No completed video is available.")
            # Avoid repeated re-reads when the provider supplies no usable link.
            now = asyncio.get_running_loop().time()
            if not video.download_url and (
                record.refreshed_at is None or now - record.refreshed_at >= 30
            ):
                try:
                    async with self.client.connect():
                        run = await record.service.refresh(data.current_run_id)
                    if run.status == "succeeded" and run.video:
                        record.video = video = run.video
                    record.refreshed_at = now
                except (AuthenticationError, LudyteConnectionError):
                    raise CampaignProblem(
                        503, "Ludyte is unavailable to refresh the link."
                    ) from None
                except LudyteError:
                    raise CampaignProblem(502, "Could not refresh the Ludyte result.") from None
            return VideoResult(
                campaign_id=campaign_id,
                session_id=data.session_id,
                task_run_id=data.task_run_id,
                run_id=data.current_run_id,
                result_id=video.id,
                asset_id=video.asset_id,
                content_type=video.content_type,
                download_url=video.download_url,
                url_expires_at=video.url_expires_at,
                task_url=data.task_url,
            )

    async def close(self) -> None:
        self._closing = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
