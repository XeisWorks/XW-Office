"""Bounded Wix TUS uploads, with offset reconciliation within one session."""
from __future__ import annotations

import base64
from urllib.parse import quote, urljoin, urlsplit

import httpx

SINGLE_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_SALES_UPLOAD_BYTES = 80 * 1024 * 1024
_CHUNK = 4 * 1024 * 1024
# The real V3 provider issues signed TUS tokens longer than 2 KiB.
_MAX_UPLOAD_TOKEN = 8192


def _upload_url(value: str) -> str:
    url = urlsplit(value)
    if (url.scheme != "https" or url.hostname != "upload.wixmp.com"
            or url.username or url.password or url.port or url.fragment):
        raise ValueError("Unexpected Wix upload host")
    return url.geturl()


def upload_tus(client: httpx.Client, *, endpoint: str, token: str, content: bytes,
               filename: str, mime_type: str) -> str:
    """Resume interrupted chunks in-memory; never recreate or blindly finalize."""
    endpoint = _upload_url(endpoint)
    if urlsplit(endpoint).query or not token or len(token) > _MAX_UPLOAD_TOKEN:
        raise ValueError("Invalid Wix TUS session")
    metadata = ",".join(f"{key} {base64.b64encode(value.encode()).decode()}" for key, value in
                        (("filename", filename), ("contentType", mime_type), ("token", token)))
    common = {"Tus-Resumable": "1.0.0"}
    created = client.post(endpoint, headers={**common, "Upload-Length": str(len(content)),
                                             "Upload-Metadata": metadata})
    if created.status_code != 201 or not created.headers.get("Location"):
        raise RuntimeError("Wix TUS creation not confirmed")
    location = _upload_url(urljoin(endpoint, created.headers["Location"]))
    offset = 0
    retries = 0
    while offset < len(content):
        end = min(offset + _CHUNK, len(content))
        try:
            response = client.patch(location, headers={**common, "Upload-Offset": str(offset),
                "Content-Type": "application/offset+octet-stream"}, content=content[offset:end])
            if response.status_code != 204:
                if response.status_code not in {409, 429, 500, 502, 503, 504}:
                    raise RuntimeError("Wix TUS chunk rejected")
                raise httpx.TransportError("Wix TUS chunk outcome uncertain")
            actual = int(response.headers["Upload-Offset"])
            if actual != end:
                raise RuntimeError("Unexpected Wix TUS offset")
            offset = actual
            retries = 0
        except httpx.TransportError:
            retries += 1
            if retries > 3:
                raise RuntimeError("Wix TUS retries exhausted") from None
            observed = client.head(location, headers=common)
            if observed.status_code not in {200, 204}:
                raise RuntimeError("Wix TUS offset unavailable")
            actual = int(observed.headers["Upload-Offset"])
            if int(observed.headers["Upload-Length"]) != len(content) or not offset <= actual <= end:
                raise RuntimeError("Unexpected Wix TUS session offset")
            offset = actual
    # Finalization consumes the token; never retry an ambiguous outcome.
    response = client.put(endpoint.rstrip("/") + "/" + quote(token, safe=""), params={"filename": filename})
    response.raise_for_status()
    file = response.json().get("file")
    identity = file.get("id") if isinstance(file, dict) else None
    if not isinstance(identity, str) or not identity:
        raise ValueError("Wix upload identity unavailable")
    return identity
