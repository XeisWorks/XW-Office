"""Pointers and review state for incoming mail concerning an order."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from xw_office.models.base import Base


class OrderMail(Base):
    __tablename__ = "order_mail"
    __table_args__ = (
        Index("ix_order_mail_wix", "mailbox", "wix_number", "reviewed_at"),
        Index("ix_order_mail_invoice", "mailbox", "invoice_number", "reviewed_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mailbox: Mapped[str] = mapped_column(String(254))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sender: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(512))
    preview: Mapped[str] = mapped_column(Text)
    outlook_url: Mapped[str] = mapped_column(Text)
    wix_number: Mapped[str] = mapped_column(String(32))
    invoice_number: Mapped[str] = mapped_column(String(32))
    wix_id: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text)
    revision: Mapped[int]
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
