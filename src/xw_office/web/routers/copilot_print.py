"""Station-scoped HTTPS queue for CoPilot catalogue printing."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import secrets
from typing import Annotated, Any, Literal, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.engine import CursorResult

from xw_office.models.copilot_print import CopilotPrintJob, CopilotPrintStation
from xw_office.models.pc_registry import PcRegistry

_HEARTBEAT_AGE = timedelta(seconds=90)
_CLAIM_LEASE = timedelta(seconds=45)
_DISPATCH_WINDOW = timedelta(minutes=10)


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CatalogArticle(StrictInput):
    id: str = Field(min_length=1, max_length=128)
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(min_length=1, max_length=300)
    sku: str = Field(max_length=100)
    profiles: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(min_length=1, max_length=20)


class Heartbeat(StrictInput):
    profiles: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(max_length=100)
    catalog: list[CatalogArticle] | None = Field(default=None, max_length=10000)


class CatalogSearch(StrictInput):
    query: str = Field(max_length=200)
    station_id: str = Field(default="", max_length=128)


class CreateJob(StrictInput):
    owner: str = Field(min_length=3, max_length=254)
    request_id: UUID
    station_id: str = Field(min_length=1, max_length=128)
    article_id: str = Field(min_length=1, max_length=128)
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    copies: int = Field(ge=1, le=999, strict=True)
    allow_offline: bool = False


class JobReference(StrictInput):
    owner: str = Field(min_length=3, max_length=254)
    job_id: UUID


class RequestReference(StrictInput):
    owner: str = Field(min_length=3, max_length=254)
    request_id: UUID


class StationClaim(StrictInput):
    job_id: UUID
    lease_id: UUID


class StationResult(StationClaim):
    status: Literal["submitted", "failed", "unknown"]
    receipt_ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]] = Field(max_length=20000)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _fresh(station: CopilotPrintStation) -> bool:
    return _now() - _aware(station.heartbeat_at) <= _HEARTBEAT_AGE


def _article(station: CopilotPrintStation, article_id: str) -> CatalogArticle | None:
    return next((CatalogArticle.model_validate(item) for item in station.catalog if item.get("id") == article_id), None)


def _job_data(job: CopilotPrintJob) -> dict[str, Any]:
    status = job.status
    if status in {"queued", "claimed"} and _aware(job.expires_at) <= _now():
        status = "expired"
    if status == "submitting" and job.lease_until and _aware(job.lease_until) <= _now():
        status = "unknown"
    return {"id": str(job.id), "station_id": job.station_id, "article_id": job.article_id,
            "version": job.version, "copies": job.copies, "profiles": job.profiles, "status": status,
            "receipt_ids": job.receipt_ids, "expires_at": _aware(job.expires_at).isoformat()}


def build_copilot_print_router(
    sessions: sessionmaker[Session] | None, *, enabled: bool, user_token: str, station_tokens: dict[str, str],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/copilot-print", tags=["copilot-print"])

    def authorize(token: str, authorization: str, *, writing: bool = False) -> None:
        if sessions is None or len(token) < 32 or writing and not enabled:
            raise HTTPException(503, "Remote-Druck nicht eingerichtet oder deaktiviert.")
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Druckzugriff nicht autorisiert.")

    def registered(db: Session, station_id: str) -> PcRegistry:
        pc = db.scalar(select(PcRegistry).where(PcRegistry.machine_id == station_id, PcRegistry.is_print_station.is_(True)))
        if pc is None or station_id not in station_tokens:
            raise HTTPException(403, "Druckstation nicht freigegeben.")
        return pc

    def station_auth(station_id: str, authorization: str, *, writing: bool = False) -> None:
        authorize(station_tokens.get(station_id, ""), authorization, writing=writing)

    @router.post("/catalog")
    def catalog(payload: CatalogSearch, authorization: str = Header(default="")) -> dict[str, Any]:
        authorize(user_token, authorization)
        assert sessions is not None
        with sessions() as db:
            station_rows = db.scalars(select(CopilotPrintStation)).all()
            result = []
            stations = []
            needle = payload.query.strip().casefold()
            for station in station_rows:
                try:
                    pc = registered(db, station.station_id)
                except HTTPException:
                    continue
                fresh = _fresh(station)
                stations.append({"id": station.station_id, "name": pc.display_name or station.station_id, "online": fresh})
                if station.station_id != payload.station_id or not needle:
                    continue
                for raw in station.catalog:
                    article = CatalogArticle.model_validate(raw)
                    if needle in f"{article.name} {article.sku}".casefold():
                        result.append({**article.model_dump(), "ready": enabled and fresh and set(article.profiles) <= set(station.profiles)})
                        if len(result) >= 50:
                            break
            return {"enabled": enabled, "stations": stations, "articles": result}

    @router.post("/jobs")
    def create_job(payload: CreateJob, authorization: str = Header(default="")) -> dict[str, Any]:
        authorize(user_token, authorization, writing=True)
        assert sessions is not None
        request_key = sha256(f"{payload.owner}\n{payload.request_id}".encode()).hexdigest()
        with sessions() as db:
            previous = db.scalar(select(CopilotPrintJob).where(CopilotPrintJob.request_key == request_key))
            if previous is not None:
                if (previous.station_id, previous.article_id, previous.version, previous.copies) != (
                    payload.station_id, payload.article_id, payload.version, payload.copies,
                ):
                    raise HTTPException(409, "Auftragsschlüssel bereits mit anderen Angaben verwendet.")
                return _job_data(previous)
            registered(db, payload.station_id)
            station = db.get(CopilotPrintStation, payload.station_id)
            article = _article(station, payload.article_id) if station else None
            if station is None or article is None or article.version != payload.version:
                raise HTTPException(409, "Katalog wurde geändert oder ist nicht verfügbar.")
            ready = _fresh(station) and set(article.profiles) <= set(station.profiles)
            if not ready and not payload.allow_offline:
                raise HTTPException(409, "Druckstation oder Druckprofil nicht bereit.")
            job = CopilotPrintJob(request_key=request_key, owner=payload.owner, station_id=payload.station_id,
                                  article_id=article.id, version=article.version, copies=payload.copies,
                                  profiles=article.profiles, status="queued", expires_at=_now() + timedelta(minutes=15),
                                  receipt_ids=[])
            db.add(job)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                previous = db.scalar(select(CopilotPrintJob).where(CopilotPrintJob.request_key == request_key))
                if previous is not None and (previous.station_id, previous.article_id, previous.version, previous.copies) == (
                    payload.station_id, payload.article_id, payload.version, payload.copies,
                ):
                    return _job_data(previous)
                raise HTTPException(409, "Anderer Auftrag mit demselben Schlüssel gespeichert.") from None
            return _job_data(job)

    @router.post("/jobs/status")
    def status(payload: JobReference, authorization: str = Header(default="")) -> dict[str, Any]:
        authorize(user_token, authorization)
        assert sessions is not None
        with sessions() as db:
            job = db.get(CopilotPrintJob, payload.job_id)
            if job is None or job.owner != payload.owner:
                raise HTTPException(404)
            return _job_data(job)

    @router.post("/jobs/by-request")
    def by_request(payload: RequestReference, authorization: str = Header(default="")) -> dict[str, Any]:
        authorize(user_token, authorization)
        assert sessions is not None
        key = sha256(f"{payload.owner}\n{payload.request_id}".encode()).hexdigest()
        with sessions() as db:
            job = db.scalar(select(CopilotPrintJob).where(CopilotPrintJob.request_key == key, CopilotPrintJob.owner == payload.owner))
            if job is None:
                raise HTTPException(404)
            return _job_data(job)

    @router.post("/jobs/cancel")
    def cancel(payload: JobReference, authorization: str = Header(default="")) -> dict[str, Any]:
        authorize(user_token, authorization)
        assert sessions is not None
        with sessions() as db:
            changed = db.execute(update(CopilotPrintJob).where(CopilotPrintJob.id == payload.job_id,
                CopilotPrintJob.owner == payload.owner, CopilotPrintJob.status.in_(["queued", "claimed"]))
                .values(status="cancelled"))
            db.commit()
            if cast(CursorResult[Any], changed).rowcount != 1:
                raise HTTPException(409, "Auftrag ist nicht mehr abbrechbar.")
            return {"status": "cancelled"}

    @router.post("/stations/{station_id}/heartbeat")
    def heartbeat(station_id: str, payload: Heartbeat, authorization: str = Header(default="")) -> dict[str, Any]:
        station_auth(station_id, authorization)
        assert sessions is not None
        with sessions() as db:
            pc = registered(db, station_id)
            station = db.get(CopilotPrintStation, station_id)
            if payload.catalog is not None and len({item.id for item in payload.catalog}) != len(payload.catalog):
                raise HTTPException(422, "Katalog enthält doppelte Artikel-IDs.")
            if station is None:
                if payload.catalog is None:
                    raise HTTPException(409, "Katalog erforderlich.")
                station = CopilotPrintStation(station_id=station_id, catalog=[], profiles=[], heartbeat_at=_now())
                db.add(station)
            if payload.catalog is not None:
                station.catalog = [item.model_dump() for item in payload.catalog]
            station.profiles = payload.profiles
            station.heartbeat_at = _now()
            pc.last_seen_at = station.heartbeat_at
            db.commit()
            return {"enabled": enabled}

    @router.post("/stations/{station_id}/claim")
    def claim(station_id: str, authorization: str = Header(default="")) -> dict[str, Any] | None:
        station_auth(station_id, authorization, writing=True)
        assert sessions is not None
        with sessions() as db:
            registered(db, station_id)
            station = db.get(CopilotPrintStation, station_id)
            if station is None or not _fresh(station):
                return None
            now = _now()
            available = or_(CopilotPrintJob.status == "queued", (CopilotPrintJob.status == "claimed") & (CopilotPrintJob.lease_until < now))
            candidates = db.scalars(select(CopilotPrintJob).where(CopilotPrintJob.station_id == station_id,
                CopilotPrintJob.expires_at > now, available).order_by(CopilotPrintJob.expires_at).limit(20)).all()
            for job in candidates:
                article = _article(station, job.article_id)
                if article is None or article.version != job.version:
                    db.execute(update(CopilotPrintJob).where(CopilotPrintJob.id == job.id, available).values(status="failed"))
                    continue
                if not set(job.profiles) <= set(station.profiles):
                    continue
                lease = str(uuid4())
                changed = db.execute(update(CopilotPrintJob).where(CopilotPrintJob.id == job.id, available)
                                     .values(status="claimed", lease_id=lease, lease_until=now + _CLAIM_LEASE))
                if cast(CursorResult[Any], changed).rowcount == 1:
                    db.commit()
                    return {**_job_data(job), "lease_id": lease}
            db.commit()
            return None

    @router.post("/stations/{station_id}/begin")
    def begin(station_id: str, payload: StationClaim, authorization: str = Header(default="")) -> dict[str, Any]:
        station_auth(station_id, authorization, writing=True)
        assert sessions is not None
        with sessions() as db:
            registered(db, station_id)
            now = _now()
            changed = db.execute(update(CopilotPrintJob).where(CopilotPrintJob.id == payload.job_id,
                CopilotPrintJob.station_id == station_id, CopilotPrintJob.lease_id == str(payload.lease_id),
                CopilotPrintJob.status == "claimed", CopilotPrintJob.lease_until > now, CopilotPrintJob.expires_at > now)
                .values(status="submitting", lease_until=now + _DISPATCH_WINDOW))
            db.commit()
            if cast(CursorResult[Any], changed).rowcount != 1:
                raise HTTPException(409, "Druckauftrag oder Lease abgelaufen.")
            return {"status": "submitting"}

    @router.post("/stations/{station_id}/result")
    def result(station_id: str, payload: StationResult, authorization: str = Header(default="")) -> dict[str, Any]:
        station_auth(station_id, authorization)
        assert sessions is not None
        with sessions() as db:
            registered(db, station_id)
            job = db.get(CopilotPrintJob, payload.job_id)
            if job is None or job.station_id != station_id or job.lease_id != str(payload.lease_id):
                raise HTTPException(403)
            if job.status == payload.status and job.receipt_ids == payload.receipt_ids:
                return _job_data(job)
            valid = job.status == "submitting" or (job.status == "claimed" and payload.status == "failed")
            if not valid or (payload.status == "submitted" and not payload.receipt_ids):
                raise HTTPException(409, "Unzulässiger Druckstatus.")
            job.status = payload.status
            job.receipt_ids = payload.receipt_ids
            db.commit()
            return _job_data(job)

    return router
