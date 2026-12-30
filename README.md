# AI Ad Campaign Generator

This local FastAPI backend turns structured campaign briefs into single-video Ludyte Tasks. The campaign API, read-only connection diagnostic and standalone generation script use the same FastMCP client implementation and desktop OAuth flow. The REST API keeps campaign history in a local SQLite database. Campaign Studio is the local React interface. Only the backend connects to Ludyte MCP.

## Start the application

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and use Python 3.12 or newer. From the project root, run

```sh
uv sync --locked
uv run fastapi dev
```

Leave FastAPI running. In a second terminal at the project root, start the frontend using npm and Node.js 20.19+ on the 20.x line or 22.12 and newer. The local checks used Node 24.

```sh
cd frontend
npm install
npm run dev
```

Open [Campaign Studio](http://127.0.0.1:5173/). Use the local URL printed by Vite if the default port is occupied. You can also use `npm ci` for a clean install from the lockfile. Keep both development servers on loopback. There is no application login. Use one FastAPI worker and one local Ludyte account.

The project uses FastAPI 0.170.4 with the `standard` and `mcp` extras, FastMCP 4.2.12 pulled in by FastAPI, Pydantic Settings, SQLite via aiosqlite, OS keyring storage, and pytest. The lockfile records the resolved versions. There is no separately installed MCP SDK.

Visit [Swagger UI](http://127.0.0.1:8000/docs) or inspect the [OpenAPI schema](http://127.0.0.1:8000/openapi.json). In another terminal, check the server with

```sh
curl -i http://127.0.0.1:8000/api/health
```

Expect HTTP 200 and `{"status":"ok"}`. The [application lifespan](https://fastapi.tiangolo.com/advanced/events/) creates the service and closes it on shutdown. The service defers keyring access and network connections until a provider operation is needed. Health checks require neither Ludyte access nor browser consent.

## Campaign Studio

### Routes and workflow

| Route | What you can do |
| --- | --- |
| `/` | Search persistent history by campaign or brand, filter by status, and play the latest completed video |
| `/campaigns/new` | Enter the campaign, audience, objective and creative direction. Choose delivery and audio settings. |
| `/campaigns/:campaignId` | Review the saved brief, start or follow generation, answer questions, resume an existing Task and open the result |

1. Choose **New campaign**. The default is a 10-second vertical Instagram Reel with audio. Choose **Silent video** for `no_audio` or **Generate with audio** for `prompt_only`. Optional audio instructions can request original music or narration. Durations and aspect ratios come from the previously observed account options below. FastAPI validates current availability before submission.
2. Choose **Save draft**. The workspace shows the backend-generated creative brief and settings. Saving makes no generation request. The API currently has no draft editing or regeneration operation.
3. Choose **Generate video**, review the credit warning and confirm only if you want to start a real generation. The workspace checks cached status every four seconds during active work. Each check finishes before the next delay begins. Navigating away stops browser polling. FastAPI can continue monitoring independently.
4. For **Needs input**, review the supplied instructions and respond explicitly. Simple fields use form controls. For complex schemas, supply an answer as a JSON object matching the displayed schema. The backend validates the ID, revision and answer. For editor-only requests, follow **Ludyte Task**, complete the step and choose **Check for updates**.
5. **Resume monitoring** checks the original generation after a restart, timeout or disconnection. It cannot replay a submission. When a write is uncertain and IDs are missing, inspect Ludyte before doing anything else. See the recovery section below. **Cancel generation** requires confirmation. The API checks whether cancellation is supported for a known run and may return 409. Only a confirmed provider status shows as cancelled.
6. Play a completed video in the native player or choose **Open video** to use its authorized URL. The browser may offer saving from that tab. Signed links are temporary. The player requests a new result on expiry and offers **Refresh link** if playback fails. Saved details and the Task link remain available when supplied by the backend. Keep signed URLs private.

### Frontend implementation

The React and TypeScript application lives in `frontend/`. React Router handles direct navigation and refreshes through Vite’s SPA fallback. The development proxy in `vite.config.ts` forwards relative `/api` requests to `http://127.0.0.1:8000`. No browser MCP credentials or CORS changes are needed. The production build is a static bundle and requires an equivalent API route and SPA fallback if served separately.

- `src/App.tsx` contains the responsive navigation and route definitions. `src/pages/` contains the library, builder and workspace.
- `src/types/campaign.ts` and `src/lib/api.ts` model the existing FastAPI responses and operations. `src/hooks/useCampaignStatus.ts` coordinates status reads and explicit actions.
- `src/components/` contains the native player, confirmation dialog, status displays and schema-driven response form. The app keeps signed links in component memory and requests API data with caching disabled. Media loads directly from the authorized URL. The API provides no thumbnails or caption tracks. History rows use aspect-ratio outlines. The unfiltered library requests just one featured video, which may require backend OAuth to refresh its link.
- [The design system](frontend/DESIGN.md) documents the graphite surfaces, lime accent, Geist typography, focus states and responsive layout. Tailwind CSS and `src/index.css` supply styles. Lucide provides the interface icons.

### Frontend checks

From `frontend/`, run

```sh
npm run typecheck
npm run lint
npm test
npm run build
```

Vitest and Testing Library mock API traffic. The browser checks used an existing completed Builders NYC video for playback, a separate temporary FastAPI database for draft creation and mocked responses for recovery and plan review. No new live generation was submitted during frontend validation.

## Campaign REST API

Run `uv run fastapi dev` on the same desktop as the authenticated browser and open [Swagger UI](http://127.0.0.1:8000/docs). Keep the server on loopback with **one worker**. Anyone who can reach this unauthenticated API can use the local Ludyte account, spend credits, and read campaign data.

**Campaigns survive restarts and development reloads. Local monitoring stops, and remote Ludyte work may continue.** Use the original campaign’s `/resume` endpoint to check an interrupted Task. Creating and confirming a second campaign can incur another charge.

### Try it in Swagger UI

1. Expand **Campaigns → POST /api/campaigns**, choose **Try it out**, and use the example below. Execute it and copy the returned `campaign_id`. This creates a draft without contacting Ludyte.
2. Use **GET /api/campaigns/{campaign_id}** to check the stored `brief`, generated `prompt`, and UTC timestamps. The same UUID identifies the campaign across restarts using the same database.
3. Only when ready to spend credits, execute **POST /api/campaigns/{campaign_id}/generate** with `{"confirm_generation": true}`. A 202 acknowledges local scheduling. Live capability checks happen before the provider session and message writes.
4. Execute **GET /api/campaigns/{campaign_id}/status** every few seconds. It returns a cached snapshot. Watch `status`, `monitoring`, `progress_percent`, `estimated_wait_seconds`, and `error`. Provider estimates can be absent or change.
5. For `awaiting_input`, read `pending_interaction` and its `response_schema`. Pass the exact ID and revision with your own answer to **POST /api/campaigns/{campaign_id}/respond**. If the interaction requires the Task editor, follow `task_url` and check the Task there. The API never chooses a response for you.
6. When `status` is `completed`, execute **GET /api/campaigns/{campaign_id}/result**. Open the returned HTTPS link privately. It can expire. Do not copy signed URLs into logs, issues, or source control.

### Example requests

The draft body contains the campaign's creative and delivery settings. All fields except `audio_instructions` and `additional_instructions` are required. Text is trimmed and bounded. Supply duration as an integer number of seconds and aspect ratio as a positive width-to-height pair.

```json
{
  "campaign_name": "Builders NYC Promotional Campaign",
  "brand_name": "Builders NYC",
  "product_description": "A community for developers and technology enthusiasts in New York City.",
  "target_audience": "Software developers, students, and aspiring founders",
  "platform": "Instagram Reels",
  "objective": "Increase event registrations",
  "tone": "Energetic and welcoming",
  "visual_style": "Cinematic",
  "duration_seconds": 10,
  "aspect_ratio": "9:16",
  "call_to_action": "Build. Connect. Create.",
  "audio_policy": "prompt_only",
  "audio_instructions": "Friendly, energetic voiceover introducing the community.",
  "additional_instructions": "Show people collaborating on laptops and presenting projects."
}
```

The deterministic prompt builder uses the creative fields and includes the exact brand name and call to action. `campaign_name` is an internal label. The service passes duration, ratio, one video, Direct mode, video medium and audio policy as typed settings. It checks the current Task contract and account options before submission. `no_audio` enforces silence and ignores separate voiceover instructions. `prompt_only` permits requested audio but does not guarantee a particular voice or soundtrack. Any music must be original.

An example response to a plan review follows. Replace the ID and revision with the current values. Only choose `approve` after reviewing the plan. Use `cancel` to reject a plan if listed in its schema. Other questions may require different answer fields.

```json
{
  "interaction_id": "replace-with-current-id",
  "revision": 3,
  "answer": {"decision": "approve"}
}
```

### Endpoints

All paths below are relative to `/api/campaigns`. Replace `{id}` with the local campaign UUID.

| Method | Path | Success | Behavior |
| --- | --- | --- | --- |
| POST | collection root | 201 | Create a draft from the campaign brief |
| GET | collection root | 200 | List stored campaigns, prompts and statuses, newest first |
| GET | `/{id}` | 200 | Read one campaign |
| POST | `/{id}/generate` | 202 | Schedule the first generation with `{"confirm_generation":true}` |
| GET | `/{id}/status` | 200 | Retrieve cached progress, provider IDs, interaction and safe error details |
| POST | `/{id}/resume` | 202 | Check the existing Task and restart local monitoring if needed. No request body. |
| POST | `/{id}/respond` | 202 | Schedule a validated answer and resume monitoring |
| GET | `/{id}/result` | 200 | Return the result, run, asset and content type, plus optional link, expiration and Task page |
| POST | `/{id}/cancel` | 202 | Request cancellation of a known cancellable run with `{"confirm_cancellation":true}` |

Missing campaigns and unavailable results return 404. Conflicting starts or resumes, stale interactions and unavailable cancellation return 409. Invalid bodies, missing confirmations, malformed UUIDs and incompatible answers return 422. A provider error during recovery or result refresh returns 502. Connectivity and authorization failures return 503.

### Campaign lifecycle

The application lifespan opens SQLite and creates a repository, a campaign service and a shared lazy OAuth/MCP client. Each active campaign has its own `GenerationService`, lock and local task. A confirmed start commits the transition out of `draft` before scheduling the task. Only one generation is accepted per campaign. Shutdown stops local tasks, saves interrupted state, then closes the MCP client and database. It never asks Ludyte to cancel remote work.

The normal sequence is `draft → queued → planning or generating → completed`. Direct requests may skip planning. Monitoring follows child runs and pauses for `awaiting_input`. Responses use the interaction revision and follow any returned replacement run. Cancellation is best effort and becomes `cancelled` only on a provider snapshot. A failed start or confirmed provider failure has status `failed` and a safe error code.

### SQLite storage

Set `CAMPAIGN_DB_PATH` in the environment or `.env`. The default is `data/campaigns.sqlite3` relative to the working directory. Start from the project root or use an absolute path. The first launch creates the parent directory and tables. Each launch enables foreign keys, sets a five-second busy timeout, requests WAL mode where supported and checks schema version 1 via `PRAGMA user_version`. An unknown version stops startup to protect the data.

| Table | Persistent data |
| --- | --- |
| `campaigns` | UUID, validated brief JSON, prompt, status, monitoring, UTC timestamps and safe error |
| `generations` | One row per started campaign with session and run IDs, revision, children, Task page, progress, estimate, sanitized interaction and pending write checkpoint |
| `video_results` | One completed result per campaign with result, run and asset IDs, content type and local recording time |

The repository commits related changes in one transaction and validates loaded records with Pydantic. Unchanged progress snapshots leave the timestamp alone. SQLite stores private briefs in plain text. Keep the directory and backups private. The database excludes OAuth credentials, signed download links, raw provider responses and media files. Avoid entering secrets in a brief. The default directory and SQLite sidecars are ignored by Git.

### Recover an existing generation

1. Start the server with the same database. Startup marks interrupted tracking as `disconnected` or a pending write as `uncertain`. It preserves local timeouts and terminal states. It does not authenticate, resume monitoring or submit anything.
2. Find the UUID in **GET /api/campaigns**. Read **GET /api/campaigns/{id}/status** for the last committed state. These reads never contact Ludyte. For a completed video, go directly to `/result`.
3. For `disconnected`, `timed_out` or `uncertain` tracking, use **POST /api/campaigns/{id}/resume** in Swagger or the command below. Use the same Ludyte account. This call may prompt for OAuth and waits for the initial provider reads.
4. A 202 returns the observed state. The service checks the session and Task run with `get_session` and `get_run`, follows child runs and saves any completed result. Active work resumes asynchronously. For `awaiting_input`, review the refreshed interaction before using `/respond`. After a restart, stale answers are blocked until this check. To cancel, refresh the run first and explicitly confirm `/cancel`.
5. A second resume during monitoring, a draft or terminal campaign, or missing session or Task run IDs returns 409. On a temporary outage, keep the campaign and retry `/resume` when access returns.

```sh
id=replace-with-campaign-uuid
curl -X POST "http://127.0.0.1:8000/api/campaigns/$id/resume"
curl "http://127.0.0.1:8000/api/campaigns/$id/status"
```

**If a write is uncertain**, check the existing Task via `task_url` or your Ludyte account before taking further action. Before each provider mutation the service commits the operation, idempotency key and applicable client message ID, run, interaction and revision. It records session and Task run IDs as soon as they return. A lost response may mean the remote request succeeded. Recovery never replays the write, creates a session or resends the brief. Without both IDs the service cannot reliably associate a lost submission with a run. An unconfirmed answer still open at the same revision is also blocked. Inspect that Task in Ludyte instead of submitting a duplicate.

### Completed video access

`GET /api/campaigns/{id}/result` uses the stored video run ID to request a fresh link via `get_run` after a restart or when a link expires. Usable links stay in memory. Refresh attempts are spaced at least 30 seconds apart per process and respect longer provider retry delays. If no usable link is available, use the returned asset metadata and Task page. A successful lookup can return 200 with a null link. A failed refresh includes the saved metadata with the 502 or 503 error. Neither outcome removes the completed record. The API never downloads the video automatically.

### Verify persistence or reset locally

Create a draft in Swagger and save the response. Stop the server with Ctrl+C, run `uv run fastapi dev` again, then retrieve the same UUID. Compare the brief, prompt and timestamps. To check recovery without spending credits, use an existing interrupted campaign with both IDs and follow the steps above. Do not call `/generate` for a recovery test.

To start with an empty history, stop all processes using the database and set `CAMPAIGN_DB_PATH` to a new unused file. Restart the server. Restore the old path to return to the previous history. If moving or backing up the closed database, keep any matching `-wal`, `-shm` and `-journal` files with it. Resetting local history cannot stop remote work or prevent charges for a new submission.

### Phase 4 verification

The Swagger restart test preserved the entire draft response, including its UUID and timestamps. For live recovery, an earlier monitoring snapshot of the Phase 3 Builders NYC Task was restored locally after the remote video had already completed. The resume endpoint returned 202 and found the same completed child run and MP4 asset. After another server restart, the result endpoint returned 200 with the same asset and a later link expiration. This simulated the local interruption. Recovery of work still running remotely and pending questions was tested with mocks. No new video was submitted.

### Phase 3 verification

The local Swagger test created the example draft (201), read its prompt and list entry (200), then scheduled one confirmed generation (202). The cached status moved from `queued` to `generating` and tracked a separate child run before reaching `completed`. The result endpoint returned 404 during generation and 200 with an expiring MP4 link after completion. The downloaded file was 10 seconds long, 540 × 960 at 24 fps, with a non-silent AAC audio track. Sampled frames showed the brand and closing call to action.

That live Direct run required no further input. A separate Swagger test against a mocked provider paused for a question, accepted the example tone at the supplied revision (202), resumed and returned a mock result (200). Cancellation, plan review, error recovery and expired links were tested offline.

## Configuration

The defaults work on a desktop with an unlocked OS keyring. To override them, copy `.env.example` to `.env` in the project root. Environment variables take precedence over the file.

| Setting | Default | Purpose |
| --- | --- | --- |
| `LUDYTE_MCP_URL` | `https://mcp.ludyte.com/mcp` | Trusted HTTPS MCP endpoint. Credentials, query strings, and fragments are rejected. |
| `CAMPAIGN_DB_PATH` | `data/campaigns.sqlite3` | Local campaign database path |
| `APP_ENV` | `development` | Environment name |
| `LOG_LEVEL` | `INFO` | Backend log level. SDK and HTTP traces are suppressed to protect OAuth data. |
| `LUDYTE_CALLBACK_PORT` | `8765` | Local browser callback port between 1024 and 65535 |
| `LUDYTE_TOKEN_STORAGE` | `keyring` | Use the secure OS keyring or choose `memory` for one process only. |
| `LUDYTE_OPERATION_TIMEOUT` | `35` | Timeout in seconds for each generation tool call |
| `LUDYTE_WAIT_TIMEOUT` | `1200` | Overall seconds to monitor a turn before pausing locally |

Keep credentials out of the source tree and `.env`. Use a secure OS keyring backend. On Linux, the live check used Secret Service in the desktop login session.

## Connect to Ludyte

Run the diagnostic from a desktop terminal. The FastAPI server can be stopped.

```sh
uv run python -m scripts.test_connection
```

1. Unlock the desktop keyring if prompted. On first use, FastMCP dynamically registers a public client and opens the browser.
2. Sign in to Ludyte in the browser and approve access for **AI Ad Campaign Generator**. The application never asks for a password. Complete consent within five minutes.
3. Wait for the browser to return to `http://127.0.0.1:8765/callback` and show success. Keep the terminal running and the callback URL private.
4. Inspect the terminal output. Each tool has a name, description, and JSON input schema. If advertised, `list_capabilities` is the only tool called. Its catalog includes video availability. The diagnostic never starts a creative session, submits a prompt, or generates media.

Exit codes are 0 for success, 1 for a discovery or connection failure, 2 for invalid settings, and 130 for interruption.

### Verified authorization behavior

The live endpoint returned HTTP 401 with a Bearer challenge pointing to [Ludyte's protected resource metadata](https://mcp.ludyte.com/.well-known/oauth-protected-resource/mcp). The [authorization server metadata](https://mcp.ludyte.com/.well-known/oauth-authorization-server) advertises dynamic registration, authorization code with S256 PKCE, public client authentication method `none`, and refresh tokens. The requested scope is `mcp:tools`. No pre-issued client ID or client secret was needed.

Unmodified [FastMCP OAuth](https://gofastmcp.com/clients/auth/oauth) rejected the trailing slash in the advertised authorization server URL. Ludyte publishes `https://mcp.ludyte.com/` in the resource document and `https://mcp.ludyte.com` as the issuer. For this exact MCP endpoint, the service selects the published issuer only when the resource document advertises that host at its root. The SDK still validates the issuer, resource, and OAuth state and handles PKCE and the token exchange. The selection hook is private to the SDK. Recheck it when upgrading dependencies or if Ludyte changes its metadata.

Interactive authorization succeeded. A separate process retrieved the catalog again without another prompt. FastMCP manages refresh, but token expiry and refresh were not exercised. The default keyring service is `ai-ad-generator.ludyte.8765`. The suffix follows the port because the client registration includes the redirect URI. To discard the local login, remove that service's entries in the OS keyring. This removes the local cache only.

### Live discovery results

The verified account returned **40 tools and 8 capabilities**. The catalog can change by account, environment, and release.

- `list_capabilities`, `get_capability_contract`, and `get_capability_options` expose discovery information.
- `video.generate` version 2 describes reruns of a prompt already confirmed READY on the Ludyte website. It lists `start_run`, `get_run`, and `cancel_run`.
- `ludyte.task-agent` version 1.22.0 describes new video requests through `create_session` and `send_message`. The account reported MiniMax H3 and MiniMax H3 (motion control) as available, with text, image, video, and audio inputs and durations of 5–15 seconds in whole seconds or 30 seconds. The tool list also included `open_video_motion`.
- The connection diagnostic remains read-only. Generation is isolated in the separate script below.

### Troubleshooting

- If the keyring is unavailable, run `LUDYTE_TOKEN_STORAGE=memory uv run python -m scripts.test_connection`. This requires browser authorization on each invocation. The keyring adapter may warn that its API is unstable. The locked version passed the persistence check.
- If the browser cannot reach the callback, use a browser on the same machine, free the callback port or change it, and retry. A port change requires a fresh registration. Headless login and multi-user authorization are outside Phase 1.
- If consent is denied or times out, rerun the diagnostic. For network errors, verify DNS, HTTPS access, and the endpoint. Do not share callback URLs, token values, or keyring contents.

## Generate one Builders NYC ad

Run this command from a desktop terminal with your Ludyte account available. It can consume credits after confirmation.

```sh
uv run python -m scripts.test_generation
```

1. Review the brief and settings after live discovery. The script requests one silent 10-second video in 9:16. Instagram Reels and the cinematic technology style are instructions in the text. Neither is an MCP parameter.
2. Type `GENERATE` to create the Task and submit the brief. Any other input stops before the first write. Direct mode can start generation immediately.
3. Keep the printed session ID and Task run ID. The script shows status changes and prints a resume command. Closing the terminal stops monitoring only.
4. If Ludyte asks a question, read its prompt, context, pending questions and response schema. Supply your own JSON object matching that schema. For plan review, type `approve` or `cancel` explicitly. Press Enter to pause. If the provider requires its visual editor, open the Task in Ludyte, finish the step there and resume.
5. When a video asset is returned, the script prints the run ID, result reference, available asset ID, content type and link expiration. Answer `y` to save an available MP4 in the ignored `outputs/` directory. The signed URL stays in memory. If the link is missing or expired, recheck the run or open the returned Task page while signed in to the same account. A Task page is separate from a media link.

To resume, substitute the identifiers printed by the script. Use the latest Task message run as the second argument. Resume reads existing state and does not submit the initial brief again.

```sh
uv run python -m scripts.test_generation --resume SESSION_ID TASK_RUN_ID
```

To request cancellation of the Task run or its direct video child, add `--cancel RUN_ID` to the resume command and type `CANCEL` at the prompt. Cancellation is best effort. Check for an actual `cancelled` state. A local timeout, an interrupted connection, or a cancellation request leaves the outcome uncertain. Check the existing Task before considering any new request.

### Service and live contracts

`backend/services/ludyte.py` owns the authenticated FastMCP connection, checks advertised tool names and input schemas, and translates errors into safe diagnostics. `backend/services/generation.py` owns the typed request, Task revision, active runs, interactive responses and monitoring. `scripts/test_generation.py` handles terminal confirmation, progress and optional file saving. The standalone script keeps its workflow in memory and does not write to the campaign database.

The Phase 2 preflight read both live capability contracts. New briefs use `ludyte.task-agent` (observed version 1.22.0). The separate `video.generate` contract (version 2) requires an existing prepared prompt for direct reruns. A Task may create a child with this capability. No direct `start_run` is issued.

| Tool | Verified contract and use |
| --- | --- |
| `list_capabilities`, `get_capability_contract`, `get_capability_options` | Discover the current Task version and validate the message schema, mode, medium and available account choices before creating a session. |
| `create_session` | Supply capability ID, version, an empty input and a unique idempotency key. Read `session_id` and `revision`. |
| `send_message` | Supply the session, client message UUID, idempotency key, expected session revision and typed message. Observe `session_revision` on subsequent Task runs. |
| `get_session`, `get_run` | Read the session and run by ID. Follow child IDs and inspect `result_refs` for an actual video asset. |
| `respond_to_interaction` | Supply the run ID, interaction ID, interaction revision, idempotency key and explicit answer. Follow the returned run ID even if it changes. |
| `wait_for_generations` | Wait for server events using run targets and the returned cursor. The script waits up to 20 seconds per call. Timeout observations continue monitoring. If unavailable in the tool catalog, poll `get_run` using the supplied interval or five seconds. |
| `cancel_run` | Use only on explicit request with a run ID and a unique idempotency key. |

Account options returned durations 5 through 15 seconds and 30 seconds, ratios 21:9, 9:16, 16:9, 3:4, 4:3 and 1:1, and counts 1 through 5. This service limits requests to one video. The Task contract supports Direct, Ask and Auto. Ask retains plan review. Direct and Auto can still require input. The typed audio choices are `no_audio` and `prompt_only`. The example uses `no_audio` because prompt wording alone does not enforce silence. Live options are checked on every new request. If they change, the script stops and reports available options without choosing a substitute.

A queued run maps to `queued`. Running Task work maps to `planning` and video work to `generating`, including the finishing phase. Open questions and required input take precedence over a successful turn. A successful turn without a video or child is inconclusive. Only a successful video asset completes the workflow. Provider failures and cancellations remain distinct from local wait timeouts.

Writes never retry automatically. Within the same service instance, repeating an uncertain operation with the same payload reuses its key and message ID. A reported revision conflict requires reviewing the updated state before explicitly retrying with a fresh key. The CLI does not persist retry keys. If the process exits before a run ID is returned, inspect the existing Task in Ludyte before starting anything new. Rate limits with retry delays are honored while monitoring. The CLI returns 3 for pending input and 4 for local timeouts.

### Phase 2 standalone verification

After explicit confirmation, the standalone script created one Task at revision 0 and sent one Builders NYC brief. Direct mode required no further questions or plan approval on this run. The Task reported `starting_generation`, then `wait_for_generations` returned a separate video run in inference. The script followed that child to a successful `video/mp4` asset with an asset ID and expiring download URL. It saved the file under `outputs/`. The URL expiration was approximately 24 hours after completion for this result. Check each result's own expiration.

The downloaded file decoded successfully. It contained 240 H.264 frames at 24 fps, 540 × 960 pixels (9:16), exactly 10 seconds and no audio stream. The closing line read “Build. Connect. Create.” Review generated footage before publication. The sampled frames did not show the Builders NYC name, and a laptop appeared to carry a brand mark despite the brief. Plan review, cancellation and failure recovery were exercised in offline tests.

## Offline tests

```sh
uv run pytest
```

The suite uses temporary SQLite files, in-process ASGI requests and mocked discovery, generation, interactions, waits, and downloads. The campaign tests cover validation, prompt construction, confirmation, isolation, duplicate prevention, provider errors, cancellation, result refresh and shutdown. Restart tests reopen the same temporary database across application lifespans and check transaction rollback, uncertain writes, pending interactions and duplicate prevention. It needs no Ludyte account, network access, or keyring credentials. Use the diagnostic separately for live verification.

For implementation details, see [FastAPI's MCP extra](https://fastapi.tiangolo.com/tutorial/mcp/) and the [MCP authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization).
