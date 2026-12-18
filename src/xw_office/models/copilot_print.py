"""Remote print catalog heartbeats and durable station-scoped jobs."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from xw_office.models.base import Base


class CopilotPrintStation(Base):
    __tablename__ = "copilot_print_stations"

    station_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    catalog: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False)
    profiles: Mapped[list[str]] = mapped_column(JSON, nullable=False)


class CopilotPrintJob(Base):
    __tablename__ = "copilot_print_jobs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    request_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    owner: Mapped[str] = mapped_column(String(254), nullable=False)
    station_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    article_id: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    copies: Mapped[int] = mapped_column(Integer, nullable=False)
    profiles: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    receipt_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
