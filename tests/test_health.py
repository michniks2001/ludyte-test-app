import asyncio
from unittest.mock import patch

from httpx2 import ASGITransport, AsyncClient

from backend.main import app


def test_health_and_docs_do_not_need_ludyte():
    async def check_routes():
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
        ):
            response = await client.get("/api/health")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
            assert (await client.get("/docs")).status_code == 200
            schema = (await client.get("/openapi.json")).json()
            assert schema["info"]["title"] == "AI Ad Campaign Generator"
            assert schema["info"]["version"] == "0.1.0"
            assert "/api/health" in schema["paths"]
            assert "/api/campaigns" in schema["paths"]
            assert (await client.get("/mcp")).status_code == 404

    with (
        patch("backend.services.ludyte._build_client", side_effect=OSError) as build,
        patch("backend.main.LudyteClient.close", autospec=True) as close,
    ):
        asyncio.run(check_routes())
        build.assert_not_called()
        close.assert_awaited_once_with(app.state.ludyte)
