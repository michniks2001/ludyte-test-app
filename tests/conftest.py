import pytest


@pytest.fixture(autouse=True)
def campaign_database(tmp_path, monkeypatch):
    """Never open the user's campaigns during a test lifespan."""
    path = tmp_path / "data" / "campaigns.sqlite3"
    monkeypatch.setenv("CAMPAIGN_DB_PATH", str(path))
    return path
