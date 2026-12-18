"""Offline Wix error and Post local-time fixtures."""

import sys
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests" / "unit"))

from test_copilot_case_router import fixture, read  # noqa: E402

from xw_office.models.plc_shipment import PlcTrackingEvent  # noqa: E402
from xw_office.web.routers.copilot_case import CasePackage, _read_post_acceptance  # noqa: E402

client, wix, *_ = fixture()
for status_code in (401, 429):
    request = httpx.Request("POST", "https://wix.example.test/orders")
    wix.search_exact_orders.side_effect = httpx.HTTPStatusError(
        "synthetic",
        request=request,
        response=httpx.Response(status_code, request=request),
    )
    result = read(client).json()
    assert result["state"] == "unavailable" and not result["articles"]
    print("PASS Wix", status_code, "unavailable without case disclosure")

engine = create_engine("sqlite:///:memory:")
PlcTrackingEvent.__table__.create(engine)
with Session(engine) as session:
    for code, when in (("WINTER", "2026-12-01T10:00:00"), ("OVERLAP", "2026-10-25T02:30:00")):
        session.add(
            PlcTrackingEvent(
                tracking_code=code,
                event_id="test",
                event_type="ANA",
                event_reason="AO",
                occurred_at=datetime.fromisoformat(when),
                source_sha256="a" * 64,
            )
        )
    session.commit()
    for code, expected in (
        ("WINTER", "2026-12-01T10:00:00+01:00"),
        ("OVERLAP", "2026-10-25T02:30:00"),
    ):
        package = CasePackage(
            id=code,
            recorded_at=None,
            tracking_number=code,
            carrier="Post",
            tracking_url="https://www.post.at/v2/tnt/sendungssuche?snr=" + code,
        )
        assert _read_post_acceptance(session, package, "2026-09-01T00:00:00Z") == expected
    print("PASS winter time and DST overlap without fabricated offset")
