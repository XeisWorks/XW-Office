"""Shared shipping records. PDF originals stay in the authorized archive."""
from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from xw_office.models.base import Base


class ShippingDocument(Base):
    __tablename__ = "shipping_document"
    __table_args__ = (
        UniqueConstraint("scope", "version", name="uq_shipping_document_version"),
        UniqueConstraint("scope", "snapshot", name="uq_shipping_document_snapshot"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    scope: Mapped[str] = mapped_column(String(64))
    invoice_id: Mapped[str] = mapped_column(String(128))
    mode: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[str] = mapped_column(String(64))
    archive_key: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[str] = mapped_column(Text)
    shipment_key: Mapped[str | None] = mapped_column(String(64), index=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShippingPrint(Base):
    __tablename__ = "shipping_print"

    claim: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("shipping_document.id"))
    job_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    claimed: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    queued: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ShippingChange(Base):
    __tablename__ = "shipping_change"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    payload: Mapped[str] = mapped_column(Text)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
