"""One interactive Ludyte Task and its video runs, owned by the caller."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError

from backend.services.ludyte import (
    LudyteClient,
    LudyteError,
    ProtocolError,
    ProviderError,
)

TASK = "ludyte.task-agent"
VIDEO = "video.generate"
State = Literal[
    "queued", "planning", "awaiting_input", "generating", "completed", "failed", "cancelled"
]


class GenerationError(LudyteError):
    pass


class WaitTimeout(GenerationError):
    """Only local monitoring stopped. The provider may still be working."""


class VideoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str = Field(min_length=1)
    duration_seconds: int = 10
    aspect_ratio: str = "9:16"
    video_count: Literal[1] = 1
    audio_policy: Literal["no_audio", "prompt_only"] = "no_audio"
    composer_mode: Literal["direct", "ask", "auto"] = "direct"
    requested_medium: Literal["video"] = "video"


class Interaction(BaseModel):
    interaction_id: str
    kind: Literal["question", "plan_review", "input_request"]
    revision: int = Field(ge=0)
    status: Literal["open", "answered", "expired", "cancelled"]
    prompt: str
    response_schema: dict
    pending_questions: list[dict] = []
    context: dict = Field(default_factory=dict, repr=False)


class ResultRef(BaseModel):
    id: str
    kind: Literal["asset", "structured", "text"]
    data: Any = Field(default=None, repr=False)
    asset_id: str | None = None
    content_type: str | None = None
    url: HttpUrl | None = Field(default=None, repr=False)
    url_expires_at: datetime | None = None

    @property
    def download_url(self) -> str | None:
        if not self.url or self.url.scheme != "https" or self.url.username or self.url.password:
            return None
        expiry = self.url_expires_at
        if expiry and (expiry.tzinfo is None or expiry <= datetime.now(UTC)):
            return None
        return str(self.url)


class Run(BaseModel):
    run_id: str
    capability_id: str
    status: Literal["queued", "running", "waiting_for_input", "succeeded", "failed", "cancelled"]
    session_id: str | None = None
    session_revision: int | None = Field(default=None, ge=0)
    task_url: HttpUrl | None = Field(default=None, repr=False)
    child_runs: list[str] = []
    interactions: list[Interaction] = []
    requires_user_input: bool
    result_refs: list[ResultRef] = []
    error: dict | None = Field(default=None, repr=False)
    poll_after_seconds: int | None = Field(default=None, ge=0)
    estimated_wait_seconds: int | None = None
    progress_percent: int | None = None
    progress: dict | None = None
    phase: str | None = None

    @property
    def question(self) -> Interaction | None:
        return next((i for i in self.interactions if i.status == "open"), None)

    @property
    def step(self) -> str | None:
        for ref in self.result_refs:
            if isinstance(ref.data, dict) and ref.data.get("type") == "run_progress":
                return ref.data.get("step")
        return (self.progress or {}).get("stage")

    @property
    def video(self) -> ResultRef | None:
        return next(
            (
                r
                for r in self.result_refs
                if r.kind == "asset"
                and (
                    (r.content_type or "").startswith("video/")
                    or (r.content_type is None and self.capability_id == VIDEO)
                )
            ),
            None,
        )


@dataclass
class GenerationResult:
    session_id: str
    run_id: str
    state: State
    run: Run
    video: ResultRef | None = None


@dataclass
class _Mutation:
    name: str
    arguments: dict = field(repr=False)
    key: str = field(default_factory=lambda: str(uuid4()))


class MutationIntent(BaseModel):
    """The only write fields allowed in a persistent recovery checkpoint."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation: Literal["create_session", "send_message", "respond_to_interaction", "cancel_run"]
    idempotency_key: str
    client_message_id: str | None = None
    run_id: str | None = None
    interaction_id: str | None = None
    expected_revision: int | None = None


class GenerationService:
    """Keep revisions, pending writes and event cursors local to one workflow."""

    def __init__(self, client: LudyteClient):
        self.client = client
        self.before_write: Callable[[MutationIntent], Awaitable[None]] | None = None
        self.tools: set[str] = set()
        self.version = ""
        self.session_id = ""
        self.revision = 0
        self.task_url: str | None = None
        self.root_id = ""
        self.runs: dict[str, Run] = {}
        self._pending: _Mutation | None = None
        self._busy = False
        self._validated: VideoRequest | None = None
        self._cancel_supported: set[str] = set()

    async def discover(self, request: VideoRequest | None = None) -> None:
        tools = await self.client.list_tools()
        self.tools = {t.name for t in tools}
        required = {"get_run", "get_session", "respond_to_interaction"}
        if request:
            required |= {
                "create_session",
                "send_message",
                "get_capability_contract",
                "get_capability_options",
            }
        if required - self.tools:
            raise GenerationError("Missing tools: " + ", ".join(sorted(required - self.tools)))
        catalog = await self.client.list_capabilities(tools)
        caps = {c["capability_id"]: c for c in catalog or [] if "capability_id" in c}
        self._cancel_supported = {
            k for k, v in caps.items() if "cancel_run" in v.get("supported_operations", [])
        }
        if request is None:
            return
        self._validated = None
        task = caps.get(TASK, {})
        if not {"create_session", "send_message"} <= set(task.get("supported_operations", [])):
            raise GenerationError("New Task video requests are unavailable.")
        self.version = task.get("contract_version")
        if not self.version:
            raise ProtocolError("Task contract version is missing.")
        ref = {"capability_id": TASK, "contract_version": self.version}
        contract = await self.client.call_tool("get_capability_contract", ref)
        schema = contract.get("message_input_schema") or {}
        if not request.model_dump().keys() <= schema.get("properties", {}).keys():
            raise GenerationError("Task no longer advertises the required message fields.")
        availability = task.get("availability") or {}
        for name, value in (
            ("composer_modes", request.composer_mode),
            ("requested_media", request.requested_medium),
        ):
            if value not in availability.get(name, []):
                raise GenerationError(f"Available {name}: {availability.get(name, [])}")
        for name in ("duration_seconds", "aspect_ratio", "video_count", "audio_policy"):
            choices = []
            args = {**ref, "field": name}
            seen = set()
            while True:
                page = await self.client.call_tool("get_capability_options", args)
                if not isinstance(page.get("items"), list):
                    raise ProtocolError("Missing capability options.")
                choices.extend(i["id"] for i in page["items"] if i.get("available") is True)
                cursor = page.get("next_cursor")
                if not cursor:
                    break
                if not isinstance(cursor, str) or cursor in seen or len(seen) >= 249:
                    raise ProtocolError("Invalid options cursor.")
                seen.add(cursor)
                args = {**args, "cursor": cursor}
            if str(getattr(request, name)) not in choices:
                raise GenerationError(f"Unsupported {name}. Available options: {choices}")
        if not Draft202012Validator(schema).is_valid(request.model_dump()):
            raise GenerationError("Message does not match the current Task contract.")
        self._validated = request

    async def _write(self, name: str, arguments: dict) -> dict:
        if self._busy:
            raise GenerationError("A submission is already in progress.")
        if self._pending is None:
            self._pending = _Mutation(name, arguments)
        pending = self._pending
        if (name, arguments) != (pending.name, pending.arguments):
            raise GenerationError("Resolve the uncertain operation before any other write.")
        self._busy = True
        try:
            if self.before_write:
                await self.before_write(
                    MutationIntent(
                        operation=name,
                        idempotency_key=pending.key,
                        client_message_id=arguments.get("client_message_id"),
                        run_id=arguments.get("run_id"),
                        interaction_id=arguments.get("interaction_id"),
                        expected_revision=arguments.get("expected_revision"),
                    )
                )
            return await self.client.call_tool(name, {**arguments, "idempotency_key": pending.key})
        except ProviderError as exc:
            if exc.code == "revision_conflict":
                self._pending = None
                if name == "send_message" and isinstance(exc.current_revision, int):
                    self.revision = max(self.revision, exc.current_revision)
            raise
        finally:
            self._busy = False

    def _session(self, data: dict) -> None:
        sid, revision = data.get("session_id"), data.get("revision")
        if (
            not isinstance(sid, str)
            or not sid
            or (self.session_id and sid != self.session_id)
            or not isinstance(revision, int)
            or revision < 0
            or data.get("capability_id") != TASK
        ):
            raise ProtocolError("Invalid Task session.")
        self.session_id = sid
        self.revision = max(self.revision, revision)
        self.task_url = data.get("task_url") or self.task_url

    async def create_session(self) -> str:
        if not self._validated:
            raise GenerationError("Validate a video request before creating a session.")
        if not self.session_id:
            self._session(
                await self._write(
                    "create_session",
                    {"capability_id": TASK, "contract_version": self.version, "input": {}},
                )
            )
            self._pending = None
        return self.session_id

    def _record(self, data: dict, expected: str | None = None) -> Run:
        try:
            run = Run.model_validate(data)
        except ValidationError:
            raise ProtocolError("Invalid run snapshot or unknown run status.") from None
        if (expected and run.run_id != expected) or (
            run.session_id and run.session_id != self.session_id
        ):
            raise ProtocolError("Unexpected run or session identifier.")
        if run.session_revision is not None:
            self.revision = max(self.revision, run.session_revision)
        if run.task_url:
            self.task_url = str(run.task_url)
        self.runs[run.run_id] = run
        return run

    async def submit(self, request: VideoRequest) -> Run:
        if not self.session_id or request != self._validated or self.root_id:
            raise GenerationError("A validated request and an unused session are required.")
        return await self._send_message(request.model_dump())

    async def send_instructions(self, text: str) -> Run:
        """Explicit follow-up only for a turn awaiting free text, never a plan."""
        current = self._status()
        if (
            current.state != "awaiting_input"
            or current.run.question
            or current.run_id != self.root_id
            or not text.strip()
        ):
            raise GenerationError("No pending free-text request for this Task.")
        if not self._pending:
            self._session(
                await self.client.call_tool("get_session", {"session_id": self.session_id})
            )
        return await self._send_message({"text": text})

    async def _send_message(self, message: dict) -> Run:
        message_id = self._pending.arguments.get("client_message_id") if self._pending else None
        data = await self._write(
            "send_message",
            {
                "session_id": self.session_id,
                "expected_revision": self.revision,
                "client_message_id": message_id or str(uuid4()),
                "message": message,
            },
        )
        return self._new_turn(data)

    def _new_turn(self, data: dict) -> Run:
        run = self._record(data)
        self.root_id = run.run_id
        self._pending = None
        return run

    async def resume(self, session_id: str, run_id: str) -> Run:
        self._session(await self.client.call_tool("get_session", {"session_id": session_id}))
        if self.session_id != session_id:
            raise ProtocolError("Session identifier mismatch.")
        run = await self.refresh(run_id)
        if run.session_id != session_id:
            raise ProtocolError("Resume with the Task message run and its session.")
        self.root_id = run_id
        return run

    async def refresh(self, run_id: str) -> Run:
        return self._record(await self.client.call_tool("get_run", {"run_id": run_id}), run_id)

    async def reconcile(
        self, session_id: str, run_id: str, known_children: list[str]
    ) -> GenerationResult:
        """Rebuild a Task tree using reads only, before starting a fresh event wait."""
        root = await self.resume(session_id, run_id)
        remaining = [*root.child_runs, *known_children]
        while remaining:
            child_id = remaining.pop()
            if child_id not in self.runs:
                child = await self.refresh(child_id)
                remaining.extend(child.child_runs)
        # Stored IDs are flat. Preserve the provider's tree instead of attaching
        # grandchildren twice when a run has multiple levels of descendants.
        linked = {rid for run in self.runs.values() for rid in run.child_runs}
        root.child_runs.extend(rid for rid in known_children if rid not in linked)
        return self._status()

    def validate_answer(self, run_id: str, interaction: Interaction, answer: dict) -> None:
        run = self.runs.get(run_id)
        if not run or self._status().run_id != run_id or run.question != interaction:
            raise GenerationError("Refresh the pending interaction before answering.")
        if not Draft202012Validator(interaction.response_schema).is_valid(answer):
            raise GenerationError("Answer does not match this interaction's response schema.")
        if interaction.kind == "plan_review" and answer.get("decision") not in (
            "approve",
            "cancel",
        ):
            raise GenerationError("Explicit plan decision required.")

    async def respond(self, run_id: str, interaction: Interaction, answer: dict) -> Run:
        self.validate_answer(run_id, interaction, answer)
        data = await self._write(
            "respond_to_interaction",
            {
                "run_id": run_id,
                "interaction_id": interaction.interaction_id,
                "expected_revision": interaction.revision,
                "answer": answer,
            },
        )
        return self._new_turn(data)

    def can_cancel(self, run_id: str) -> bool:
        run = self.runs.get(run_id)
        return bool(
            run and "cancel_run" in self.tools and run.capability_id in self._cancel_supported
        )

    async def cancel(self, run_id: str) -> Run:
        if not self.can_cancel(run_id):
            raise GenerationError("Cancellation is unavailable for this run.")
        updated = self._record(await self._write("cancel_run", {"run_id": run_id}), run_id)
        self._pending = None
        return updated

    def _status(self) -> GenerationResult:
        # A successful turn is only a handoff until a video asset is observed.
        if not self.root_id:
            raise GenerationError("Submit or resume a Task before monitoring.")
        stack = [(self.root_id, None)]
        seen = set()
        active, failures = [], []
        completed = None
        while stack:
            rid, parent = stack.pop()
            if rid in seen:
                raise ProtocolError("Repeated child run reference.")
            seen.add(rid)
            run = self.runs.get(rid)
            if not run:
                active.append(GenerationResult(self.session_id, rid, "queued", parent))
                continue
            if run.status in ("failed", "cancelled"):
                failures.append(GenerationResult(self.session_id, rid, run.status, run))
            elif run.requires_user_input or run.question or run.status == "waiting_for_input":
                return GenerationResult(self.session_id, rid, "awaiting_input", run)
            elif run.child_runs:
                stack.extend((child, run) for child in reversed(run.child_runs))
            elif run.status == "succeeded":
                if run.video:
                    completed = GenerationResult(self.session_id, rid, "completed", run, run.video)
            else:
                active.append(self._progress(run))
        if active:
            return active[0]
        if completed:
            return completed
        if failures:
            return failures[0]
        raise GenerationError("Turn ended without a video asset or child run. Inspect the Task.")

    def _progress(self, run: Run) -> GenerationResult:
        if run.status == "queued" or run.step in ("queued", "waiting_for_worker"):
            state = "queued"
        elif (
            run.capability_id == VIDEO
            or run.step == "starting_generation"
            or run.phase == "finishing"
        ):
            state = "generating"
        else:
            state = "planning"
        return GenerationResult(self.session_id, run.run_id, state, run)

    async def monitor(self, timeout: float | None = None) -> AsyncIterator[GenerationResult]:
        """Yield snapshots outside timeout contexts so caller input isn't cancelled."""
        loop = asyncio.get_running_loop()
        budget = self.client.settings.ludyte_wait_timeout if timeout is None else timeout
        deadline = loop.time() + budget
        cursor = None
        delay = 0
        target = self.root_id
        events = "wait_for_generations" in self.tools
        while True:
            result = self._status()
            yield result
            if result.state in ("awaiting_input", "failed", "cancelled", "completed"):
                return
            if not events:
                delay = max(delay, result.run.poll_after_seconds or 5)
            try:
                async with asyncio.timeout_at(deadline):
                    await asyncio.sleep(delay)
                    if not events:
                        await self.refresh(result.run_id)
                        delay = 0
                        continue
                    args = {
                        "targets": [{"kind": "run", "id": target}],
                        "timeout_seconds": max(
                            1,
                            min(
                                20,
                                int(deadline - loop.time()),
                                int(self.client.settings.ludyte_operation_timeout) - 3,
                            ),
                        ),
                    }
                    if cursor:
                        args["cursor"] = cursor
                    page = await self.client.call_tool("wait_for_generations", args)
                    if not isinstance(page.get("items"), list) or page.get("next_action") not in (
                        "continue_wait",
                        "ask_user",
                        "report_error",
                        "present_results",
                    ):
                        raise ProtocolError("Invalid generation observations.")
                    for item in page["items"]:
                        if not isinstance(item, dict):
                            raise ProtocolError("Malformed wait item.")
                        if isinstance(item.get("error"), dict):
                            raise ProviderError(item["error"])
                        if item.get("kind") == "run" and item.get("run"):
                            self._record(item["run"], item.get("id"))
                    cursor = page.get("cursor")
                    delay = page.get("retry_after_seconds") or 0
                    if not isinstance(delay, (int, float)) or delay < 0:
                        raise ProtocolError("Invalid wait retry delay.")
                    if page.get("reason") == "unavailable":
                        delay = delay or 5
                    elif page.get("next_action") != "continue_wait":
                        current = self._status()
                        if current.run_id != target:
                            target, cursor = current.run_id, None
                        elif current.state in ("queued", "planning", "generating"):
                            raise ProtocolError("Wait ended without a conclusive run snapshot.")
                    elif not cursor:
                        delay = delay or 2
            except ProviderError as exc:
                if not exc.retryable or not exc.retry_after:
                    raise
                delay = exc.retry_after
            except TimeoutError:
                raise WaitTimeout("Local wait timed out. Remote work was not cancelled.") from None
