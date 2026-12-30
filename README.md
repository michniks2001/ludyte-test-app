# AI Ad Campaign Generator

Phase 1 provides a FastAPI health endpoint and a local, read-only diagnostic for Ludyte's remote MCP server. The diagnostic signs in through a browser, lists tool definitions and input schemas, and reads the capability catalog. There is no generation endpoint, frontend, database, or MCP server.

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
- Generation operations were inspected through their definitions only. Their execution and output quality remain untested.

### Troubleshooting

- If the keyring is unavailable, run `LUDYTE_TOKEN_STORAGE=memory uv run python -m scripts.test_connection`. This requires browser authorization on each invocation. The keyring adapter may warn that its API is unstable. The locked version passed the persistence check.
- If the browser cannot reach the callback, use a browser on the same machine, free the callback port or change it, and retry. A port change requires a fresh registration. Headless login and multi-user authorization are outside Phase 1.
- If consent is denied or times out, rerun the diagnostic. For network errors, verify DNS, HTTPS access, and the endpoint. Do not share callback URLs, token values, or keyring contents.

## Offline tests

```sh
uv run pytest
```

The suite uses in-process ASGI requests and mocked discovery. It needs no Ludyte account, network access, or keyring credentials. Use the diagnostic separately for live verification.

For implementation details, see [FastAPI's MCP extra](https://fastapi.tiangolo.com/tutorial/mcp/) and the [MCP authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization).
