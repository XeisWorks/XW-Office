"""Immutable local packing versions and durable print claims."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from typing import Callable
from uuid import uuid4

from xw_office.services.shipping.integrity import digest as digest, verify as verify
from xw_office.services.plc.packing_list import PackingListContext, PackingListService


@dataclass(frozen=True)
class Document:
    path: Path
    sha256: str
    version: int
    claim: Path

    def queue(self, submit: Callable[[Path], str]) -> str:
        verify(self.path, self.sha256)
        try:
            self.claim.touch(exist_ok=False)
        except FileExistsError:
            if not self.claim.stat().st_size:
                raise ValueError("Druckausgang unklar · Warteschlange prüfen") from None
            return self.claim.read_text(encoding="utf-8")
        job = submit(self.path)
        if not job:
            raise ValueError("Druckausgang unklar · Warteschlange prüfen")
        self.claim.write_text(job, encoding="utf-8")
        return job


def archived_job(path: Path, request_key: str, submit: Callable[[Path], str]) -> str:
    """A missing job ID after claiming is deliberately ambiguous."""
    key = sha256(f"{request_key}:{path.name}".encode()).hexdigest()
    claim = path.parent / f".{key}.job"
    return Document(path, digest(path), 1, claim).queue(submit)


def _version_directory(root: Path, invoice_id: str) -> Path:
    directory = root / ".versions" / sha256(invoice_id.encode()).hexdigest()
    if os.name != "nt":
        return directory
    # The two SHA-256 names can exceed MAX_PATH in a nested TEST archive.
    absolute = str(directory.absolute())
    if absolute.startswith("\\\\?\\"):
        return directory
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def checksums(root: Path, invoice_id: str) -> dict[str, str]:
    directory = _version_directory(root, invoice_id)
    result = {}
    for metadata in directory.glob("*.json"):
        record = json.loads(metadata.read_text(encoding="utf-8"))
        if record["invoice_id"] == invoice_id:
            result[record["file"]] = record["sha256"]
    return result


def _metadata(root: Path, invoice_id: str, contexts: tuple[PackingListContext, ...]) -> Path:
    snapshot = [asdict(context) for context in contexts]
    key = sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return _version_directory(root, invoice_id) / f"{key}.json"


def existing(root: Path, invoice_id: str, contexts: tuple[PackingListContext, ...]) -> Document | None:
    metadata = _metadata(root, invoice_id, contexts)
    if not metadata.exists():
        return None
    record = json.loads(metadata.read_text(encoding="utf-8"))
    path = verify(root / record["file"], record["sha256"])
    return Document(path, record["sha256"], record["version"], metadata.with_suffix(".job"))


def version(root: Path, invoice_id: str, contexts: tuple[PackingListContext, ...]) -> Document:
    if not invoice_id:
        raise ValueError("Rechnungs-ID fehlt")
    snapshot = [asdict(context) for context in contexts]
    metadata = _metadata(root, invoice_id, contexts)
    directory = metadata.parent
    directory.mkdir(parents=True, exist_ok=True)
    claim = metadata.with_suffix(".job")
    cached = existing(root, invoice_id, contexts)
    if cached:
        return cached

    lock = directory / "creating"
    lock.touch(exist_ok=False)
    try:
        if metadata.exists():
            return version(root, invoice_id, contexts)
        service = PackingListService()
        path = service.generate_pdf(contexts, output_dir=root)
        checksum = digest(path)
        number = len(list(directory.glob("*.json"))) + 1
        pages = [
            {"package": section[0].package_number, "page": index // 2 + 1, "half": index % 2 + 1}
            for index, section in enumerate(service._sections(contexts))
        ]
        record = {
            "id": str(uuid4()), "invoice_id": invoice_id, "kind": "packing_list",
            "created": datetime.now(timezone.utc).isoformat(), "version": number,
            "file": path.name, "sha256": checksum, "contents": snapshot, "pages": pages,
        }
        with metadata.open("x", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False)
        return Document(path, checksum, number, claim)
    finally:
        lock.unlink()


def preview(contexts: tuple[PackingListContext, ...]) -> bytes:
    with TemporaryDirectory() as directory:
        return PackingListService().generate_pdf(contexts, output_dir=Path(directory)).read_bytes()
