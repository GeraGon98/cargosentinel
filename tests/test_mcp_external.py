"""`scripts/mcp_smoke_client.py` contra el server real por stdio, con PostgreSQL sembrado."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from cargosentinel.core.config import get_settings
from cargosentinel.ingestion.base import FetchedEvent
from cargosentinel.repositories.db import make_engine, make_session_factory
from cargosentinel.repositories.seed import seed_demo_data
from cargosentinel.repositories.shipments import list_active_shipments
from cargosentinel.services.ingestion import ingest_events

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "mcp_smoke_client.py"

pytestmark = pytest.mark.integration


@pytest.fixture
def seeded_database():
    session_factory = make_session_factory(make_engine(get_settings().database_url))
    try:
        with session_factory.begin() as session:
            demo = seed_demo_data(session)
            shipments = list_active_shipments(session)
            item = FetchedEvent(event=demo, raw_payload=demo.model_dump(mode="json"))
            ingest_events(session, [item], shipments)
    except (OperationalError, ValueError) as e:
        pytest.skip(f"PostgreSQL no disponible: {e}")


@pytest.mark.usefixtures("seeded_database")
def test_external_client_validates_the_server():
    command = [sys.executable, str(SCRIPT), "--command", sys.executable, "--cwd", str(ROOT)]
    command += ["--arg=-m", "--arg=cargosentinel.mcp_layer.server"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120, cwd=ROOT)

    assert result.returncode == 0, result.stderr
    assert "propose_reroute: pending_approval" in result.stdout
    assert result.stdout.strip().endswith("OK")
