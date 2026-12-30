# AI Ad Campaign Generator

This Python backend provides a FastAPI health endpoint, a read-only MCP diagnostic and an interactive single-video generation script. The diagnostic signs in through a browser, lists tool definitions and input schemas, and reads the capability catalog. There is no generation endpoint, frontend, database, or MCP server.

## Local setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and use Python 3.12 or newer. From the project root, run

```sh
uv sync --locked
uv run fastapi dev
```

The project uses FastAPI 0.170.4 with the `standard` and `mcp` extras, FastMCP 4.2.12 pulled in by FastAPI, Pydantic Settings, OS keyring storage, and pytest. The lockfile records the resolved versions. There is no separately installed MCP SDK.

Visit [Swagger UI](http://127.0.0.1:8000/docs) or inspect the [OpenAPI schema](http://127.0.0.1:8000/openapi.json). In another terminal, check the server with

```sh
curl -i http://127.0.0.1:8000/api/health
```

Expect HTTP 200 and `{"status":"ok"}`. The [application lifespan](https://fastapi.tiangolo.com/advanced/events/) creates the service and closes it on shutdown. The service defers keyring access and network connections until discovery. Health checks require neither Ludyte access nor browser consent.

## Configuration

The defaults work on a desktop with an unlocked OS keyring. To override them, copy `.env.example` to `.env` in the project root. Environment variables take precedence over the file.

| Setting | Default | Purpose |
| --- | --- | --- |
| `LUDYTE_MCP_URL` | `https://mcp.ludyte.com/mcp` | Trusted HTTPS MCP endpoint. Credentials, query strings, and fragments are rejected. |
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

`backend/services/ludyte.py` owns the authenticated FastMCP connection, checks advertised tool names and input schemas, and translates errors into safe diagnostics. `backend/services/generation.py` owns the typed request, Task revision, active runs, interactive responses and monitoring. `scripts/test_generation.py` handles terminal confirmation, progress and optional file saving. All workflow state is in memory.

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

## Offline tests

```sh
uv run pytest
```

The suite uses in-process ASGI requests and mocked discovery, generation, interactions, waits, and downloads. It needs no Ludyte account, network access, or keyring credentials. Use the diagnostic separately for live verification.

For implementation details, see [FastAPI's MCP extra](https://fastapi.tiangolo.com/tutorial/mcp/) and the [MCP authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization).
