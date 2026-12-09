"""sevDesk Part API client for product sync comparisons."""
from __future__ import annotations

from datetime import datetime, timezone
import logging
from threading import RLock
from typing import Any

from pydantic import BaseModel, ConfigDict

from xw_office.core.performance_metrics import performance_metrics
from xw_office.services.http_client import SevdeskConnection

logger = logging.getLogger(__name__)

_PAGE_SIZE = 100


class SevdeskPart(BaseModel):
    """Minimal product/article row from sevDesk."""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    sku: str = ""
    name: str = ""
    price_eur: str = ""
    stock_qty: int = 0
    # False => digital product (stockEnabled:false in sevDesk) — show ∞ in UI
    stock_enabled: bool = True
    text: str = ""
    tax_rate: float | None = None
    category_id: str = ""
    category_name: str = ""
    unity: dict[str, Any] = {}
    internal_comment: str = ""


def _to_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _parse_part(raw: dict[str, Any]) -> SevdeskPart:
    pid = str(raw.get("id") or "")
    sku = str(
        raw.get("partNumber")
        or raw.get("partnumber")
        or raw.get("sku")
        or raw.get("code")
        or ""
    )
    name = str(raw.get("name") or raw.get("text") or "")
    price = str(
        raw.get("price")
        or raw.get("priceNet")
        or raw.get("priceGross")
        or ""
    )
    stock = _to_int(raw.get("stock") or raw.get("quantity") or raw.get("stockAmount") or 0)
    stock_enabled_raw = raw.get("stockEnabled")
    # sevDesk returns "1"/1/True for enabled, "0"/0/False for disabled
    if isinstance(stock_enabled_raw, bool):
        stock_enabled = stock_enabled_raw
    elif isinstance(stock_enabled_raw, (int, float)):
        stock_enabled = bool(int(stock_enabled_raw))
    elif isinstance(stock_enabled_raw, str):
        stock_enabled = stock_enabled_raw.strip() not in ("0", "false", "")
    else:
        stock_enabled = True  # default: assume physical
    raw_category = raw.get("category")
    category: dict[str, object] = raw_category if isinstance(raw_category, dict) else {}
    raw_unity = raw.get("unity")
    unity: dict[str, object] = raw_unity if isinstance(raw_unity, dict) else {}
    tax_rate_raw = raw.get("taxRate")
    try:
        tax_rate = (
            float(tax_rate_raw)
            if tax_rate_raw is not None and tax_rate_raw != ""
            else None
        )
    except (TypeError, ValueError):
        tax_rate = None
    return SevdeskPart(
        id=pid, sku=sku, name=name, price_eur=price,
        stock_qty=max(0, stock), stock_enabled=stock_enabled,
        text=str(raw.get("text") or raw.get("description") or ""),
        tax_rate=tax_rate,
        category_id=str(category.get("id") or ""),
        category_name=str(category.get("name") or category.get("displayName") or ""),
        unity=dict(unity) if unity else {},
        internal_comment=str(
            raw.get("internalComment")
            or raw.get("internalNote")
            or raw.get("internal_comment")
            or ""
        ),
    )


class PartClient:
    """Read sevDesk products for cross-system sync checks."""

    def __init__(self, connection: SevdeskConnection) -> None:
        self._conn = connection
        self._parts_cache: list[SevdeskPart] = []
        self._parts_by_id: dict[str, SevdeskPart] = {}
        self._parts_by_sku: dict[str, SevdeskPart] = {}
        self._parts_cache_updated_at: datetime | None = None
        self._cache_lock = RLock()

    @property
    def parts_cache_updated_at(self) -> datetime | None:
        with self._cache_lock:
            return self._parts_cache_updated_at

    def list_parts(self, *, max_pages: int = 20, refresh_cache: bool = False) -> list[SevdeskPart]:
        """Return sevDesk parts.

        - ``refresh_cache=True`` fetches from API and updates in-memory cache.
        - default returns cache when available.
        - when cache is empty and refresh is False, data is fetched but cache remains untouched.
        """
        with self._cache_lock:
            if not refresh_cache and self._parts_cache:
                return list(self._parts_cache)
        rows = self._fetch_parts(max_pages=max_pages)
        if refresh_cache:
            self._replace_parts_cache(rows)
        return rows

    def ensure_parts_cache(self, *, max_pages: int = 20) -> list[SevdeskPart]:
        """Populate the shared part snapshot once, returning the current snapshot.

        Callers that need many stock values should use this bulk endpoint before
        reading individual products.  It deliberately does not refresh a warm
        snapshot: row selection must not turn into a live stock poll.
        """
        with self._cache_lock:
            if self._parts_cache:
                performance_metrics.increment("sevdesk.stock_snapshot.hit")
                return list(self._parts_cache)
        performance_metrics.increment("sevdesk.stock_snapshot.bulk_refresh")
        rows = self._fetch_parts(max_pages=max_pages)
        self._replace_parts_cache(rows)
        return rows

    def get_cached_part_by_id(self, part_id: str) -> SevdeskPart | None:
        """Return a part from the in-memory bulk snapshot without I/O."""
        key = str(part_id or "").strip()
        if not key:
            return None
        with self._cache_lock:
            return self._parts_by_id.get(key)

    def get_cached_part_by_sku(self, sku: str) -> SevdeskPart | None:
        """Return a part from the in-memory bulk snapshot without I/O."""
        key = str(sku or "").strip().upper()
        if not key:
            return None
        with self._cache_lock:
            return self._parts_by_sku.get(key)

    def get_cached_part_stock(self, part_id: str) -> int | None:
        """Return a stock value from the snapshot, or ``None`` when unknown."""
        part = self.get_cached_part_by_id(part_id)
        return part.stock_qty if part is not None else None

    def _replace_parts_cache(self, rows: list[SevdeskPart]) -> None:
        by_id = {part.id.strip(): part for part in rows if part.id.strip()}
        by_sku = {part.sku.strip().upper(): part for part in rows if part.sku.strip()}
        with self._cache_lock:
            self._parts_cache = list(rows)
            self._parts_by_id = by_id
            self._parts_by_sku = by_sku
            self._parts_cache_updated_at = datetime.now(timezone.utc)

    def _fetch_parts(self, *, max_pages: int = 20) -> list[SevdeskPart]:
        rows: list[SevdeskPart] = []
        offset = 0
        for _ in range(max_pages):
            params = {"limit": _PAGE_SIZE, "offset": offset, "embed": "category,unity"}
            try:
                response = self._conn.get("/Part", params=params)
            except Exception as exc:  # noqa: BLE001
                logger.warning("PartClient.list_parts failed at offset %s: %s", offset, exc)
                break
            payload = response.json()
            objects = payload.get("objects") if isinstance(payload, dict) else None
            if not isinstance(objects, list):
                break
            for raw in objects:
                if isinstance(raw, dict):
                    rows.append(_parse_part(raw))
            if len(objects) < _PAGE_SIZE:
                break
            offset += _PAGE_SIZE
        logger.info("PartClient: fetched %s parts", len(rows))
        return rows

    def fetch_parts_raw(self, *, max_pages: int = 20) -> list[dict[str, Any]]:
        """Return raw, unparsed sevDesk Part payloads (Product Hub staging, PR04).

        Mirrors ``_fetch_parts``'s pagination exactly but keeps the full original
        payload instead of only the fields ``SevdeskPart`` parses, so a staging row can
        retain ``raw_payload``/``payload_hash`` provenance. Deliberately independent of
        ``_fetch_parts``/``list_parts``/``ensure_parts_cache`` so this addition cannot
        change their existing, widely-used behavior.
        """
        rows: list[dict[str, Any]] = []
        offset = 0
        for _ in range(max_pages):
            params = {"limit": _PAGE_SIZE, "offset": offset, "embed": "category,unity"}
            try:
                response = self._conn.get("/Part", params=params)
            except Exception as exc:  # noqa: BLE001
                logger.warning("PartClient.fetch_parts_raw failed at offset %s: %s", offset, exc)
                break
            payload = response.json()
            objects = payload.get("objects") if isinstance(payload, dict) else None
            if not isinstance(objects, list):
                break
            rows.extend(raw for raw in objects if isinstance(raw, dict))
            if len(objects) < _PAGE_SIZE:
                break
            offset += _PAGE_SIZE
        logger.info("PartClient: fetched %s raw parts", len(rows))
        return rows

    def fetch_parts_complete(self, *, max_pages: int = 100) -> list[dict[str, Any]]:
        """Fresh, complete inventory for projection and candidate review.

        Unlike legacy list/cache methods, incomplete responses are errors, never
        evidence that an article disappeared. Does not alter the stock cache.
        """
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(max_pages):
            payload = self._conn.get("/Part", params={
                "limit": _PAGE_SIZE, "offset": page * _PAGE_SIZE,
                "embed": "category,unity",
            }).json()
            objects = payload.get("objects") if isinstance(payload, dict) else None
            if not isinstance(objects, list) or len(objects) > _PAGE_SIZE:
                raise RuntimeError("Incomplete sevDesk article inventory")
            for raw in objects:
                identity = str(raw.get("id") or "") if isinstance(raw, dict) else ""
                if not identity or identity in seen:
                    raise RuntimeError("Invalid or duplicate sevDesk article identity")
                seen.add(identity)
                rows.append(raw)
            if len(objects) < _PAGE_SIZE:
                return rows
        raise RuntimeError("sevDesk article inventory page limit reached")

    def get_part_raw_strict(self, part_id: str) -> dict[str, Any]:
        """Read exactly the addressed article or fail; never return cached data."""
        if not part_id.isdecimal():
            raise ValueError("Invalid sevDesk article ID")
        payload = self._conn.get(f"/Part/{part_id}", params={"embed": "category,unity"}).json()
        rows = payload.get("objects") if isinstance(payload, dict) else None
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise RuntimeError("sevDesk article readback unavailable")
        if str(rows[0].get("id")) != part_id:
            raise RuntimeError("sevDesk article identity mismatch")
        return rows[0]

    def fetch_part_usage_positions(self, resource: str, *, max_pages: int = 1000) -> list[dict[str, Any]]:
        """All document positions, including drafts; no time/status filter.

        Require a complete paginated response and explicit part references (or
        null for free-text positions). Do not infer non-use from truncated data.
        """
        if resource not in {"InvoicePos", "CreditNotePos", "OrderPos"}:
            raise ValueError("Unsupported document position resource")
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(max_pages):
            payload = self._conn.get(f"/{resource}", params={
                "limit": _PAGE_SIZE, "offset": page * _PAGE_SIZE, "embed": "part",
            }).json()
            objects = payload.get("objects") if isinstance(payload, dict) else None
            if not isinstance(objects, list) or len(objects) > _PAGE_SIZE:
                raise RuntimeError("Incomplete document position inventory")
            for raw in objects:
                identity = str(raw.get("id") or "") if isinstance(raw, dict) else ""
                if not identity or identity in seen or "part" not in raw:
                    raise RuntimeError("Invalid document position identity or missing part reference")
                part = raw["part"]
                if part is not None and (not isinstance(part, dict) or not str(part.get("id") or "").isdecimal()):
                    raise RuntimeError("Invalid document part reference")
                seen.add(identity)
                rows.append(raw)
            if len(objects) < _PAGE_SIZE:
                return rows
        raise RuntimeError("Document position inventory page limit reached")

    def update_reviewed_master_fields(self, part_id: str, fields: dict[str, Any]) -> None:
        """One exact PUT, exclusively for reviewed article master fields.

        Stock, status, cost and internal comments remain outside this
        operation. Tax/unit/category require an explicit reviewed contract in
        the caller and are never inferred by this client.
        """
        if not part_id.isdecimal() or not fields or not set(fields) <= {"name", "text", "priceGross", "taxRate", "category", "unity"}:
            raise ValueError("Invalid sevDesk master field update")
        self._conn.put(f"/Part/{part_id}", json=fields)

    def find_part_by_sku(self, sku: str, *, strict: bool = False) -> SevdeskPart | None:
        """Look up a single Part by its partNumber/SKU via GET /Part?partNumber=…."""
        cached = self.get_cached_part_by_sku(sku)
        if cached is not None:
            return cached
        try:
            response = self._conn.get("/Part", params={"partNumber": sku, "embed": "category,unity"})
            payload = response.json()
            objects = payload.get("objects") if isinstance(payload, dict) else []
            if not isinstance(objects, list) or not objects:
                return None
            for raw in objects:
                if isinstance(raw, dict):
                    return _parse_part(raw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("find_part_by_sku(%r) failed: %s", sku, exc)
            if strict:
                raise
        return None

    def find_unique_part_by_sku(self, sku: str) -> SevdeskPart | None:
        """Fresh, exhaustive exact lookup; never infer uniqueness from a cache."""
        needle = sku.strip().casefold()
        if not needle:
            raise ValueError("SKU fehlt.")
        matches: list[SevdeskPart] = []
        seen: set[str] = set()
        for page in range(50):
            response = self._conn.get("/Part", params={
                "partNumber": sku, "embed": "category,unity",
                "limit": _PAGE_SIZE, "offset": page * _PAGE_SIZE,
            })
            payload = response.json()
            rows = payload.get("objects") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                raise RuntimeError("sevDesk-Artikelsuche unvollstaendig.")
            for raw in rows:
                if not isinstance(raw, dict):
                    raise RuntimeError("sevDesk-Artikeldaten ungueltig.")
                part = _parse_part(raw)
                if not part.id or part.id in seen:
                    raise RuntimeError("sevDesk-Artikelsuche nicht eindeutig.")
                seen.add(part.id)
                if part.sku.strip().casefold() == needle:
                    matches.append(part)
            if len(matches) > 1:
                raise RuntimeError("Mehrere sevDesk-Artikel mit derselben SKU.")
            if len(rows) < _PAGE_SIZE:
                return matches[0] if matches else None
        raise RuntimeError("sevDesk-Artikelsuche unvollstaendig.")

    def get_part_by_id(self, part_id: str) -> SevdeskPart | None:
        """Fetch one sevDesk part by id."""
        try:
            response = self._conn.get(f"/Part/{str(part_id).strip()}", params={"embed": "category,unity"})
            payload = response.json()
            objects = payload.get("objects") if isinstance(payload, dict) else []
            raw: dict[str, Any] | None = None
            if isinstance(objects, list) and objects and isinstance(objects[0], dict):
                raw = objects[0]
            elif isinstance(objects, dict):
                raw = objects
            elif isinstance(payload, dict):
                raw = payload
            if isinstance(raw, dict):
                return _parse_part(raw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("get_part_by_id(%r) failed: %s", part_id, exc)
        return None

    def create_part(self, payload: dict[str, Any]) -> SevdeskPart:
        """Create a new sevDesk part/article."""
        response = self._conn.post("/Part", json=payload)
        raw_payload = response.json() if response.content else {}
        objects = raw_payload.get("objects") if isinstance(raw_payload, dict) else []
        raw: dict[str, Any] | None = None
        if isinstance(objects, list) and objects and isinstance(objects[0], dict):
            raw = objects[0]
        elif isinstance(objects, dict):
            raw = objects
        elif isinstance(raw_payload, dict):
            raw = raw_payload
        if not isinstance(raw, dict):
            raise RuntimeError("sevDesk-Part konnte nicht erstellt werden.")
        created = _parse_part(raw)
        if not created.id.strip():
            raise RuntimeError("sevDesk-Part wurde erstellt, aber ohne ID zurueckgegeben.")
        with self._cache_lock:
            if self._parts_cache:
                self._parts_cache = [
                    part
                    for part in self._parts_cache
                    if part.id.strip() != created.id.strip()
                    and part.sku.strip().upper() != created.sku.strip().upper()
                ]
                self._parts_cache.append(created)
                self._parts_by_id[created.id.strip()] = created
                if created.sku.strip():
                    self._parts_by_sku[created.sku.strip().upper()] = created
                self._parts_cache_updated_at = datetime.now(timezone.utc)
        logger.info("PartClient: created part %s for SKU %s", created.id, created.sku)
        return created

    def verify_onboarding_scope(self, *, expected_tenant: str, unity_id: str, category_id: str) -> str:
        """Verify configured tenant and unit using fresh article evidence.

        The Part contract documents category lookup but does not establish a
        universal Unity ID. Require an existing article in this tenant with the
        configured unit before creating another. Empty inventory fails closed.
        Return the current category name only after complete category lookup.
        """
        if not all(value.isdecimal() for value in (expected_tenant, unity_id, category_id)):
            raise ValueError("Invalid sevDesk tenant, unit or category identity")
        rows = self.fetch_parts_complete()
        if not rows or any(
            not isinstance(row.get("sevClient"), dict)
            or str(row["sevClient"].get("id")) != expected_tenant for row in rows
        ):
            raise ValueError("sevDesk tenant not confirmed by article inventory")
        if not any(isinstance(row.get("unity"), dict) and str(row["unity"].get("id")) == unity_id for row in rows):
            raise ValueError("Configured sevDesk unit not confirmed by article inventory")
        categories: dict[str, str] = {}
        for page in range(100):
            payload = self._conn.get("/Category", params={"objectType": "Part", "limit": _PAGE_SIZE,
                "offset": page * _PAGE_SIZE}).json()
            items = payload.get("objects") if isinstance(payload, dict) else None
            if not isinstance(items, list) or len(items) > _PAGE_SIZE:
                raise RuntimeError("Incomplete sevDesk category inventory")
            for item in items:
                identity = str(item.get("id") or "") if isinstance(item, dict) else ""
                name = str(item.get("name") or item.get("displayName") or item.get("categoryName") or "").strip() if isinstance(item, dict) else ""
                if not identity or not name or identity in categories:
                    raise RuntimeError("Invalid sevDesk category inventory")
                categories[identity] = name
            if len(items) < _PAGE_SIZE:
                if category_id not in categories:
                    raise ValueError("Configured sevDesk category not found")
                return categories[category_id]
        raise RuntimeError("sevDesk category inventory page limit reached")

    def list_part_categories(self) -> list[dict[str, str]]:
        """Return sevDesk part categories for ``/Category?objectType=Part``."""
        try:
            response = self._conn.get("/Category", params={"objectType": "Part", "limit": 1000, "offset": 0})
            payload = response.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("PartClient.list_part_categories failed: %s", exc)
            return []

        objects = payload.get("objects") if isinstance(payload, dict) else []
        if not isinstance(objects, list):
            return []

        categories: list[dict[str, str]] = []
        for raw in objects:
            if not isinstance(raw, dict):
                continue
            cat_id = str(raw.get("id") or "").strip()
            name = str(raw.get("name") or raw.get("displayName") or raw.get("categoryName") or "").strip()
            if cat_id and name:
                categories.append({"id": cat_id, "name": name})
        return categories

    def get_part_stock(self, part_id: str, *, strict: bool = False) -> int:
        """Return current stock for a single sevDesk Part.

        Uses GET /Part/{partId}/getStock which returns {"objects": <number>}.
        Falls back to full Part fetch if the dedicated endpoint is unavailable.

        ``strict=True`` is intended for reconciliation: a failed or malformed
        read must be reported to the caller, never misrepresented as stock zero.
        The default retains the legacy print-planning behaviour.
        """
        try:
            response = self._conn.get(f"/Part/{part_id}/getStock")
            payload = response.json()
            raw_stock = payload.get("objects") if isinstance(payload, dict) else None
            if raw_stock is not None:
                return max(0, int(float(raw_stock)))
        except Exception as exc:  # noqa: BLE001
            logger.warning("get_part_stock via /getStock failed for %s: %s", part_id, exc)
        # Fallback: full Part fetch
        try:
            response = self._conn.get(f"/Part/{part_id}")
            payload = response.json()
            objects = payload.get("objects") if isinstance(payload, dict) else []
            if isinstance(objects, list) and objects:
                raw = objects[0]
            elif isinstance(objects, dict):
                raw = objects
            else:
                if strict:
                    raise ValueError(f"sevDesk Part {part_id} returned no stock payload")
                return 0
            return max(0, int(float(raw.get("stock") or 0)))
        except Exception as exc:  # noqa: BLE001
            logger.warning("get_part_stock fallback failed for %s: %s", part_id, exc)
            if strict:
                raise RuntimeError(f"sevDesk stock could not be read for Part {part_id}") from exc
            return 0

    def set_part_stock(self, part_id: str, new_stock: int) -> None:
        """Write a new stock value to sevDesk via PUT /Part/{partId}.

        sevDesk accepts partial updates — only `stock` is sent.
        """
        try:
            self._conn.put(f"/Part/{part_id}", json={"stock": float(new_stock)})
            key = str(part_id or "").strip()
            with self._cache_lock:
                cached = self._parts_by_id.get(key)
                if cached is not None:
                    updated = cached.model_copy(update={"stock_qty": max(0, int(new_stock))})
                    self._parts_by_id[key] = updated
                    if updated.sku.strip():
                        self._parts_by_sku[updated.sku.strip().upper()] = updated
                    self._parts_cache = [
                        updated if part.id.strip() == key else part for part in self._parts_cache
                    ]
            logger.info("sevDesk Part %s stock set to %d", part_id, new_stock)
        except Exception as exc:  # noqa: BLE001
            logger.error("set_part_stock failed for Part %s: %s", part_id, exc)
            raise
