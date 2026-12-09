"""Server-side, app-only Microsoft Graph access for private product assets."""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import msal  # type: ignore[import-untyped]
import requests


class OneDriveConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True)
class OneDriveItem:
    drive_id: str
    item_id: str
    name: str
    etag: str
    size: int
    parent_id: str = ""
    is_folder: bool = False


class OneDriveAssetClient:
    """Uses client credentials; never exposes Graph tokens to browser clients."""

    def __init__(self, *, tenant_id: str, client_id: str, client_secret: str, root_item_id: str = "") -> None:
        self.tenant_id, self.client_id, self.client_secret = tenant_id.strip(), client_id.strip(), client_secret.strip()
        self.root_item_id = root_item_id.strip()
        if not all((self.tenant_id, self.client_id, self.client_secret, self.root_item_id)):
            raise OneDriveConfigurationError("OneDrive server access is not configured")
        if "\\" in self.root_item_id or ":" not in self.root_item_id:
            raise OneDriveConfigurationError("XW_ONEDRIVE_ROOT must be drive_id:item_id")
        self.root_drive_id, self.root_item_id = self.root_item_id.split(":", 1)
        if not self.root_drive_id or not self.root_item_id:
            raise OneDriveConfigurationError("XW_ONEDRIVE_ROOT must be drive_id:item_id")
        self._app = msal.ConfidentialClientApplication(self.client_id, authority=f"https://login.microsoftonline.com/{self.tenant_id}", client_credential=self.client_secret)

    @classmethod
    def from_environment(cls) -> "OneDriveAssetClient":
        return cls(tenant_id=os.getenv("MS_GRAPH_TENANT_ID", ""), client_id=os.getenv("MS_GRAPH_CLIENT_ID", ""), client_secret=os.getenv("MS_GRAPH_CLIENT_SECRET", ""), root_item_id=os.getenv("XW_ONEDRIVE_ROOT", ""))

    def _headers(self) -> dict[str, str]:
        result = self._app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
        token = str(result.get("access_token") or "")
        if not token:
            raise OneDriveConfigurationError("Microsoft Graph token acquisition failed")
        return {"Authorization": f"Bearer {token}"}

    def get_item(self, drive_id: str, item_id: str) -> OneDriveItem:
        response = requests.get(f"https://graph.microsoft.com/v1.0/drives/{drive_id}/items/{item_id}", headers=self._headers(), timeout=30)
        response.raise_for_status()
        return self._item_from_payload(drive_id, response.json())

    @staticmethod
    def _item_from_payload(drive_id: str, payload: dict[str, object]) -> OneDriveItem:
        parent = payload.get("parentReference")
        parent_id = str(parent.get("id") or "") if isinstance(parent, dict) else ""
        raw_size = payload.get("size")
        size = int(raw_size) if isinstance(raw_size, (int, float, str)) else 0
        return OneDriveItem(
            drive_id=drive_id,
            item_id=str(payload.get("id") or ""),
            name=str(payload.get("name") or ""),
            etag=str(payload.get("eTag") or ""),
            size=size,
            parent_id=parent_id,
            is_folder=isinstance(payload.get("folder"), dict),
        )

    def get_root(self) -> OneDriveItem:
        return self.get_item(self.root_drive_id, self.root_item_id)

    def resolve_relative_folder(self, relative_path: str) -> OneDriveItem:
        """Resolve a human-maintained path below the approved root to one stable ID.

        Paths are a deployment convenience only: all later reads still use the
        opaque item ID and are checked against the configured root.  This keeps
        Windows sync paths out of server configuration while allowing a folder
        selected in OneDrive to be named naturally.
        """
        parts = [part.strip() for part in relative_path.replace("\\", "/").split("/")]
        if not parts or any(not part or part in {".", ".."} for part in parts):
            raise OneDriveConfigurationError("OneDrive relative folder path is invalid")
        encoded_path = "/".join(quote(part, safe="") for part in parts)
        response = requests.get(
            f"https://graph.microsoft.com/v1.0/drives/{self.root_drive_id}/items/{self.root_item_id}:/{encoded_path}",
            headers=self._headers(),
            params={"$select": "id,name,eTag,size,folder,parentReference"},
            timeout=30,
        )
        response.raise_for_status()
        item = self._item_from_payload(self.root_drive_id, response.json())
        if not item.item_id or not item.is_folder:
            raise OneDriveConfigurationError("Configured OneDrive path is not a folder")
        self.assert_within_root(item.drive_id, item.item_id)
        return item

    def list_children(self, item_id: str | None = None, *, limit: int = 100) -> list[OneDriveItem]:
        """List immediate children of the configured root only."""
        parent_id = item_id or self.root_item_id
        self.assert_within_root(self.root_drive_id, parent_id)
        params: dict[str, str | int] = {
            "$select": "id,name,eTag,size,folder,parentReference",
            "$top": min(max(limit, 1), 100),
        }
        path = f"/v1.0/drives/{self.root_drive_id}/items/{parent_id}/children"
        url = f"https://graph.microsoft.com{path}"
        seen_links: set[str] = set()
        seen_items: set[str] = set()
        result: list[OneDriveItem] = []
        for _ in range(100):
            if url in seen_links:
                raise OneDriveConfigurationError("Microsoft Graph repeated child listing page")
            seen_links.add(url)
            response = requests.get(url, headers=self._headers(), params=params, timeout=30)
            response.raise_for_status()
            payload = response.json()
            values = payload.get("value", [])
            if not isinstance(values, list):
                raise OneDriveConfigurationError("Microsoft Graph returned an invalid child listing")
            for value in values:
                if not isinstance(value, dict):
                    raise OneDriveConfigurationError("Microsoft Graph returned an invalid child item")
                item = self._item_from_payload(self.root_drive_id, value)
                if not item.item_id or item.item_id in seen_items:
                    raise OneDriveConfigurationError("Microsoft Graph returned duplicate or missing item identity")
                seen_items.add(item.item_id)
                result.append(item)
            next_link = payload.get("@odata.nextLink")
            if not next_link:
                return result
            parsed = urlsplit(str(next_link))
            if parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com" or unquote(parsed.path) != path or parsed.fragment:
                raise OneDriveConfigurationError("Microsoft Graph child pagination is invalid")
            url = str(next_link)
            params = {}
        raise OneDriveConfigurationError("Microsoft Graph child listing exceeds page limit")

    def assert_within_root(self, drive_id: str, item_id: str) -> None:
        """Reject IDs outside the configured subtree before reading their content."""
        if drive_id != self.root_drive_id:
            raise ValueError("The selected item is outside the configured OneDrive drive")
        current_id = item_id
        # Graph item IDs are opaque. Following parent IDs avoids fragile path/name
        # matching and also catches a file moved outside the approved root.
        for _ in range(100):
            if current_id == self.root_item_id:
                return
            current = self.get_item(drive_id, current_id)
            if not current.parent_id:
                break
            current_id = current.parent_id
        raise ValueError("The selected item is outside the configured OneDrive root")

    def download(self, drive_id: str, item_id: str, *, max_bytes: int | None = None) -> bytes:
        if max_bytes is not None:
            with requests.get(f"https://graph.microsoft.com/v1.0/drives/{drive_id}/items/{item_id}/content", headers=self._headers(), timeout=60, stream=True) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise OneDriveConfigurationError("Private source exceeds size limit")
                return bytes(data)
        response = requests.get(f"https://graph.microsoft.com/v1.0/drives/{drive_id}/items/{item_id}/content", headers=self._headers(), timeout=60)
        response.raise_for_status()
        content = response.content
        if not isinstance(content, bytes):
            raise OneDriveConfigurationError("Microsoft Graph returned a non-binary file response")
        return content
