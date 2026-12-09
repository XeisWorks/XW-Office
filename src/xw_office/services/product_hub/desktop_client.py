"""Authenticated read-only Product Hub client for XW-Office Desktop."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx


class ProductHubDesktopClientError(RuntimeError):
    """Hub is unreachable, rejected the desktop credential, or broke its contract."""


def safe_hub_origin(value: str) -> str:
    """Only an HTTP(S) origin; credentials are never part of navigation URLs."""
    raw = value.strip()
    if not raw or any(char.isspace() or ord(char) < 32 for char in raw):
        return ""
    try:
        parsed = urlsplit(raw)
        if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in {"", "/"} or parsed.port == 0):
            return ""
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}):
            return ""
        return f"{parsed.scheme}://{parsed.netloc}"
    except ValueError:
        return ""


@dataclass(frozen=True)
class DesktopHubSnapshot:
    contract_version: str
    product: dict[str, Any]
    variants: list[dict[str, Any]]
    assets: list[dict[str, Any]]


class ProductHubDesktopClient:
    """Small version-pinned client; it has no write methods by design."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._base_url = safe_hub_origin(base_url)
        self._token = token.strip()
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    def get_product_snapshot(self, product_id: str) -> DesktopHubSnapshot:
        return self._get_snapshot(f"/api/v1/desktop/products/{quote(str(product_id), safe='')}/snapshot")

    def get_product_snapshot_by_sku(self, sku: str) -> DesktopHubSnapshot:
        return self._get_snapshot(f"/api/v1/desktop/products/by-sku/{quote(str(sku), safe='')}/snapshot")

    def get_product_snapshots_by_skus(self, skus: list[str]) -> dict[str, DesktopHubSnapshot]:
        """Fetch authenticated snapshots for up to 100 SKUs per request."""
        clean_skus = list(dict.fromkeys(str(sku or "").strip().upper() for sku in skus))
        clean_skus = [sku for sku in clean_skus if sku]
        if not clean_skus:
            return {}
        snapshots: dict[str, DesktopHubSnapshot] = {}
        for offset in range(0, len(clean_skus), 100):
            chunk = clean_skus[offset:offset + 100]
            payload = self._request_json(
                "/api/v1/desktop/products/snapshots/batch",
                method="POST",
                json_body={"skus": chunk},
            )
            if not isinstance(payload, dict):
                raise ProductHubDesktopClientError("Unvollständiger Product-Hub-Desktop-Batchvertrag.")
            for sku, raw_snapshot in payload.items():
                if not isinstance(sku, str) or not isinstance(raw_snapshot, dict):
                    raise ProductHubDesktopClientError("Ungültiger Product-Hub-Desktop-Batchvertrag.")
                snapshots[sku] = self._parse_snapshot(raw_snapshot)
        return snapshots

    def _get_snapshot(self, path: str) -> DesktopHubSnapshot:
        return self._parse_snapshot(self._request_json(path))

    def _request_json(
        self,
        path: str,
        *,
        method: str = "GET",
        json_body: dict[str, object] | None = None,
    ) -> object:
        if not self._base_url or not self._token:
            raise ProductHubDesktopClientError("Product-Hub-Desktop-API ist nicht konfiguriert.")
        try:
            with httpx.Client(
                base_url=self._base_url,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.request(method, path, json=json_body)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # Do not surface provider response bodies or configured URLs in UI/logs.
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404:
                raise ProductHubDesktopClientError("Keine passende SKU im Product Hub gefunden.") from None
            raise ProductHubDesktopClientError("Product-Hub-Desktop-Lesezugriff fehlgeschlagen.") from None

    @staticmethod
    def _parse_snapshot(payload: object) -> DesktopHubSnapshot:
        if not isinstance(payload, dict) or payload.get("contract_version") != "v1":
            raise ProductHubDesktopClientError("Inkompatibler Product-Hub-Desktop-Vertrag.")
        product = payload.get("product")
        variants = payload.get("variants")
        assets = payload.get("assets")
        if not isinstance(product, dict) or not isinstance(variants, list) or not isinstance(assets, list):
            raise ProductHubDesktopClientError("Unvollständiger Product-Hub-Desktop-Vertrag.")
        return DesktopHubSnapshot("v1", product, variants, assets)
