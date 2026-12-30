"""Interactive, single-video end-to-end test. No writes before confirmation."""

import argparse
import asyncio
import json
import re
import sys
from contextlib import aclosing
from pathlib import Path
from uuid import UUID, uuid4

import httpx2
from pydantic import ValidationError

from backend.config import Settings, configure_logging
from backend.services.generation import (
    GenerationError,
    GenerationService,
    Interaction,
    ResultRef,
    VideoRequest,
    WaitTimeout,
)
from backend.services.ludyte import LudyteClient, LudyteError, OperationTimeout, ProviderError

BRIEF = (
    "Create a short promotional video for Builders NYC, a community for developers, "
    "technology enthusiasts, and aspiring founders in New York City. Show an energetic "
    "environment featuring people collaborating on laptops, brainstorming ideas, "
    "presenting projects, and building connections. Use a modern cinematic visual style "
    'with warm lighting. End with the call to action: "Build. Connect. Create." '
    "Use original visuals, avoid third-party logos, and produce a silent video. "
    "Platform: Instagram Reels. Style: Cinematic technology advertisement."
)


def safe_text(value: str) -> str:
    return re.sub(
        r"https?://\S+", "[private link]", "".join(c for c in value if c.isprintable() or c == "\n")
    )


def show_task(service: GenerationService) -> None:
    url = service.task_url
    if url and re.fullmatch(r"https://[\w.-]+/tasks/[\w-]+/?", url):
        print("Open the Task with the same Ludyte account:", url)
    else:
        print("Open this session in your Ludyte account.")


async def download(video: ResultRef) -> Path:
    url = video.download_url
    if not url:
        raise GenerationError("No current HTTPS download link. Recheck the run or open the Task.")
    folder = Path("outputs")
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / f"builders-nyc-{uuid4().hex[:12]}.mp4"
    partial = path.with_suffix(".part")
    try:
        # Never forward the MCP bearer token or follow redirects to another host.
        async with (
            httpx2.AsyncClient(follow_redirects=False, timeout=60) as http,
            http.stream("GET", url) as response,
        ):
            response.raise_for_status()
            mime = response.headers.get("content-type", "").split(";")[0]
            if mime not in ("video/mp4", "application/octet-stream"):
                raise GenerationError("Unexpected media type. Open the Task instead.")
            with partial.open("xb") as out:
                async for block in response.aiter_bytes():
                    out.write(block)
            with partial.open("rb") as check:
                if check.read(12)[4:8] != b"ftyp":
                    raise GenerationError("The response was not an MP4 file.")
        partial.replace(path)
        return path
    except (httpx2.HTTPError, OSError):
        raise GenerationError("Download failed. Recheck the run or open the Task.") from None
    finally:
        partial.unlink(missing_ok=True)


def read_answer(question: Interaction) -> dict | None:
    print(safe_text(question.prompt))
    print(
        safe_text(
            json.dumps(
                {"context": question.context, "pending_questions": question.pending_questions},
                ensure_ascii=False,
                indent=2,
            )
        )
    )
    if question.kind == "plan_review":
        decision = input("Type approve or cancel, or press Enter to pause: ").strip()
        return {"decision": decision} if decision in ("approve", "cancel") else None
    print(safe_text(json.dumps(question.response_schema, ensure_ascii=False, indent=2)))
    if question.response_schema.get("not") == {}:
        print("Complete this step in the Task editor, then resume.")
        return None
    while True:
        value = input("Enter your answer as a JSON object, or press Enter to pause: ")
        if not value.strip():
            return None
        try:
            answer = json.loads(value)
            if isinstance(answer, dict):
                return answer
        except ValueError:
            pass
        print("Expected a JSON object.")


async def run(service: GenerationService, args: argparse.Namespace) -> int:
    if args.resume:
        await service.discover()
        await service.resume(*map(str, args.resume))
    else:
        request = VideoRequest(text=BRIEF)
        print("Checking Ludyte tools, Task contract, and available account options...", flush=True)
        await service.discover(request)
        print(
            f"\n{request.text}\n\nTask {service.version} · Direct · 1 video · "
            f"{request.duration_seconds}s · {request.aspect_ratio} · silent (no_audio)"
        )
        if (
            input("This may use Ludyte credits. Type GENERATE to submit once: ").strip()
            != "GENERATE"
        ):
            print("No session created or brief submitted.")
            return 0
        await service.create_session()
        print("Session", service.session_id, "revision", service.revision, flush=True)
        await service.submit(request)
    if args.cancel:
        run = await service.refresh(str(args.cancel))
        if (
            run.run_id != service.root_id
            and run.run_id not in service.runs[service.root_id].child_runs
        ):
            raise GenerationError("That run is not part of this Task turn.")
        if input(f"Type CANCEL to request cancellation of {run.run_id}: ") != "CANCEL":
            return 0
        await service.cancel(run.run_id)
    while True:
        print(
            "Resume without resubmitting: uv run python -m scripts.test_generation --resume",
            service.session_id,
            service.root_id,
            flush=True,
        )
        previous = None
        async with aclosing(service.monitor()) as updates:
            async for result in updates:
                run = result.run
                details = [result.state, result.run_id]
                if run.step:
                    details.append(safe_text(str(run.step)))
                    if run.step == "starting_generation":
                        details.append("Starting automatically. No resubmission needed.")
                    elif run.step == "waiting_for_worker":
                        details.append("Waiting for an available worker.")
                if run.progress_percent is not None:
                    details.append(f"{run.progress_percent}%")
                if run.estimated_wait_seconds is not None:
                    details.append(f"estimated wait {run.estimated_wait_seconds}s")
                if details != previous:
                    print(" · ".join(details), flush=True)
                    previous = details
        show_task(service)
        if result.state == "awaiting_input":
            if not run.question:
                print("Review the required input on the Task page.")
                if run.run_id != service.root_id:
                    return 3
                text = input("Additional instructions to send, or Enter to pause: ").strip()
                if not text or input("Type SEND to submit these instructions: ") != "SEND":
                    return 3
                await service.send_instructions(text)
                continue
            answer = read_answer(run.question)
            if answer is None:
                return 3
            await service.respond(run.run_id, run.question, answer)
            continue
        if result.state != "completed":
            if run.error:
                print(ProviderError(run.error))
            return 1
        video = result.video
        print("Session", service.session_id, "video run", run.run_id)
        print(
            "Result",
            safe_text(video.id),
            "asset",
            video.asset_id or "not provided",
            "type",
            video.content_type or "not provided",
        )
        if video.url_expires_at:
            print("Link expires", video.url_expires_at.isoformat())
        if not video.download_url:
            print("No current download URL. Use the Task or recheck this run later.")
        elif input("Save the MP4 to outputs/? [y/N] ").lower() in ("y", "yes"):
            print("Saved", await download(video))
        return 0


async def main(args: argparse.Namespace) -> int:
    settings = Settings()
    configure_logging(settings)
    service = GenerationService(LudyteClient(settings))
    try:
        async with service.client.connect():
            try:
                return await run(service, args)
            except LudyteError:
                if service.session_id:
                    print("Session", service.session_id, "Task run", service.root_id or "unknown")
                    show_task(service)
                    print("Check the existing Task before any new submission.")
                raise
    finally:
        await service.client.close()


def cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", nargs=2, type=UUID, metavar=("SESSION_ID", "TASK_RUN_ID"))
    parser.add_argument(
        "--cancel", type=UUID, metavar="RUN_ID", help="Requires --resume and confirmation"
    )
    args = parser.parse_args()
    if args.cancel and not args.resume:
        parser.error("--cancel requires --resume")
    try:
        return asyncio.run(main(args))
    except (WaitTimeout, OperationTimeout) as exc:
        print(exc, file=sys.stderr)
        return 4
    except LudyteError as exc:
        print(exc, file=sys.stderr)
        if isinstance(exc, ProviderError) and exc.retry_after:
            print(f"Wait at least {exc.retry_after}s before retrying.", file=sys.stderr)
        return 1
    except (ValidationError, OSError):
        print("Check local configuration and file permissions.", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("Stopped locally. No cancellation request sent.")
        return 130


if __name__ == "__main__":
    sys.exit(cli())
