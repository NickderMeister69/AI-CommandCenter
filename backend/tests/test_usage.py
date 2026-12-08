from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aicc.adapters.base import Measured
from aicc.domain.enums import MeasurementQuality as Q
from aicc.models import UsageRecord
from aicc.services import usage
from tests.conftest import make_agent


def _rec(session: Session, agent_id: str, tokens: Measured, cost: Measured, currency: str | None) -> None:
    usage.record_usage(
        session,
        agent_id=agent_id,
        task_id=None,
        source="test",
        model="m",
        input_tokens=tokens,
        output_tokens=tokens,
        cost=cost,
        currency=currency,
        duration_ms=Measured(1000, Q.MEASURED),
    )


def test_measured_requires_consistent_quality() -> None:
    with pytest.raises(ValueError, match="unavailable"):
        Measured(None, Q.MEASURED)
    with pytest.raises(ValueError, match="unavailable"):
        Measured(5, Q.UNAVAILABLE)


def test_summary_uses_weakest_quality_and_counts_missing(client: TestClient, session: Session) -> None:
    a = make_agent(client)
    _rec(session, a["id"], Measured(100, Q.PROVIDER_REPORTED), Measured(0.5, Q.CALCULATED), "EUR")
    _rec(session, a["id"], Measured(50, Q.ESTIMATED), Measured.unavailable(), None)
    _rec(session, a["id"], Measured.unavailable(), Measured.unavailable(), None)
    row = client.get("/api/usage/summary").json()[0]
    assert row["records"] == 3
    assert row["input_tokens"] == {"value": 150.0, "quality": "estimated", "missing_records": 1}
    assert row["cost"] == {"value": 0.5, "quality": "calculated", "missing_records": 2}
    assert row["currency"] == "EUR"


def test_all_unavailable_stays_unavailable(client: TestClient, session: Session) -> None:
    a = make_agent(client)
    _rec(session, a["id"], Measured.unavailable(), Measured.unavailable(), None)
    row = client.get("/api/usage/summary").json()[0]
    assert row["input_tokens"]["value"] is None
    assert row["input_tokens"]["quality"] == "unavailable"


def test_mixed_currencies_not_summed(client: TestClient, session: Session) -> None:
    a = make_agent(client)
    _rec(session, a["id"], Measured(1, Q.MEASURED), Measured(1.0, Q.PROVIDER_REPORTED), "EUR")
    _rec(session, a["id"], Measured(1, Q.MEASURED), Measured(1.0, Q.PROVIDER_REPORTED), "USD")
    row = client.get("/api/usage/summary").json()[0]
    assert row["cost"]["value"] is None
    assert row["currency"] is None


def test_db_rejects_value_with_unavailable_quality(client: TestClient, session: Session) -> None:
    a = make_agent(client)
    session.add(
        UsageRecord(
            agent_id=a["id"],
            source="x",
            input_tokens=10,
            output_tokens=10,
            tokens_quality=Q.UNAVAILABLE,
            cost_quality=Q.UNAVAILABLE,
            duration_quality=Q.UNAVAILABLE,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
