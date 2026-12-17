"""Shared START mail review state."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import case, or_, select, update
from sqlalchemy.dialects.postgresql import Insert as PostgresInsert, insert as pg_insert
from sqlalchemy.dialects.sqlite import Insert as SQLiteInsert, insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from xw_office.core.database import session_scope
from xw_office.models.order_mail import OrderMail


class OrderMailRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(session: Session, values: dict[str, Any]) -> PostgresInsert | SQLiteInsert:
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
        return insert(OrderMail).values(revision=1, **values)

    def save_detected(self, messages: list[dict[str, Any]]) -> None:
        if not messages:
            return
        with session_scope(self._sessions) as session:
            for values in sorted(messages, key=lambda message: message["id"]):
                stmt = self._insert(session, values)
                session.execute(stmt.on_conflict_do_update(
                    index_elements=[OrderMail.id],
                    set_={"outlook_url": stmt.excluded.outlook_url},
                    where=(stmt.excluded.outlook_url != "") & (OrderMail.outlook_url != stmt.excluded.outlook_url),
                ))

    def assign(self, values: dict[str, Any]) -> None:
        with session_scope(self._sessions) as session:
            stmt = self._insert(session, values)
            new = stmt.excluded
            changed = or_(
                OrderMail.wix_id != new.wix_id,
                OrderMail.wix_number != new.wix_number,
                OrderMail.invoice_number != "",
                OrderMail.note != new.note,
            )
            session.execute(stmt.on_conflict_do_update(
                index_elements=[OrderMail.id],
                set_={
                    "wix_id": new.wix_id,
                    "wix_number": new.wix_number,
                    "invoice_number": "",
                    "note": new.note,
                    "revision": case((changed, OrderMail.revision + 1), else_=OrderMail.revision),
                    "reviewed_at": case((changed, None), else_=OrderMail.reviewed_at),
                },
            ))

    def assignment_status(self, mailbox: str, message_key: str) -> tuple[str, int, bool] | None:
        with session_scope(self._sessions) as session:
            row = session.execute(
                select(OrderMail.wix_number, OrderMail.revision, OrderMail.reviewed_at)
                .where(OrderMail.mailbox == mailbox, OrderMail.id == message_key, OrderMail.wix_id != "")
            ).one_or_none()
            return (row.wix_number, row.revision, row.reviewed_at is None) if row else None

    def pending(self, mailbox: str, wix_numbers: set[str], invoice_numbers: set[str]) -> list[OrderMail]:
        if not wix_numbers and not invoice_numbers:
            return []
        with session_scope(self._sessions) as session:
            result = session.scalars(
                select(OrderMail).where(
                    OrderMail.mailbox == mailbox,
                    OrderMail.reviewed_at.is_(None),
                    or_(
                        OrderMail.wix_number.in_(wix_numbers),
                        OrderMail.invoice_number.in_(invoice_numbers),
                    ),
                ).order_by(OrderMail.received_at, OrderMail.id)
            ).all()
            for row in result:
                session.expunge(row)
            return list(result)

    def mark_reviewed(self, revisions: set[tuple[str, int]]) -> None:
        if not revisions:
            return
        now = datetime.now(timezone.utc)
        with session_scope(self._sessions) as session:
            for mail_id, revision in sorted(revisions):
                session.execute(
                    update(OrderMail).where(
                        OrderMail.id == mail_id,
                        OrderMail.revision == revision,
                        OrderMail.reviewed_at.is_(None),
                    ).values(reviewed_at=now)
                )
