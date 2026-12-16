"""Manual file import through the normal connector/pipeline contract."""
from __future__ import annotations

from pathlib import Path, PurePosixPath
import shutil
from zipfile import BadZipFile, ZipFile, ZipInfo
from zlib import error as ZipDecompressionError

from xw_office.services.invoice_collection.domain import (
    DocumentCandidate,
    DocumentType,
    DownloadedArtifact,
    ProviderConnection,
)
from xw_office.services.invoice_collection.errors import DocumentValidationError
from xw_office.services.invoice_collection.naming import workspace_download_path
from xw_office.services.invoice_collection.pdf_validation import MAX_PDF_BYTES
from xw_office.services.invoice_collection.ports import CancelToken

_MAX_ZIP_BYTES = 512 * 1024 * 1024
_MAX_ZIP_ENTRIES = 5_000
_MAX_ZIP_PDF_BYTES = 1024 * 1024 * 1024
_READ_CHUNK_BYTES = 1024 * 1024


def open_invoice_zip(path: Path) -> ZipFile:
    """Open one local provider export without unpacking it to disk."""
    try:
        if path.stat().st_size > _MAX_ZIP_BYTES:
            raise DocumentValidationError("ZIP-Datei überschreitet die zulässige Größe")
        return ZipFile(path)
    except (OSError, BadZipFile, UnicodeError):
        raise DocumentValidationError("ZIP-Datei konnte nicht gelesen werden") from None


class ManualImportConnector:
    """Treat user-selected files as candidates without writing to the archive."""

    route_key = "manual_import"

    def __init__(
        self,
        *,
        connection: ProviderConnection,
        files: list[Path],
        document_type: DocumentType = DocumentType.UNKNOWN,
        archive: ZipFile | None = None,
        archive_source_id: str | None = None,
    ) -> None:
        self.connection = connection
        self.files = tuple(path.expanduser() for path in files)
        self.document_type = document_type
        self.archive = archive
        self.archive_source_id = archive_source_id

    def discover(self) -> list[DocumentCandidate]:
        if self.archive is None:
            return [self._candidate(str(path.resolve(strict=False)), path.name) for path in self.files]
        entries = self.archive.infolist()
        if len(entries) > _MAX_ZIP_ENTRIES:
            raise DocumentValidationError("ZIP-Datei enthält zu viele Einträge")
        pdfs = [
            (index, entry, name)
            for index, entry in enumerate(entries)
            if not entry.is_dir()
            and (name := PurePosixPath(entry.filename.replace("\\", "/")).name).lower().endswith(".pdf")
        ]
        if not pdfs:
            raise DocumentValidationError("ZIP-Datei enthält keine PDFs")
        pdf_bytes = sum(entry.file_size for _, entry, _ in pdfs if entry.file_size <= MAX_PDF_BYTES)
        if pdf_bytes > _MAX_ZIP_PDF_BYTES:
            raise DocumentValidationError("PDF-Dateien im ZIP überschreiten die zulässige Gesamtgröße")
        return [
            self._candidate(f"{self.archive_source_id or self.archive.filename}#{index}", name)
            for index, _, name in pdfs
        ]

    def _candidate(self, source_id: str, filename: str) -> DocumentCandidate:
        return DocumentCandidate(
            connection=self.connection,
            route_key=self.route_key,
            source_id=source_id,
            external_id=None,
            document_type=self.document_type,
            original_filename=filename,
        )

    def download(
        self,
        candidate: DocumentCandidate,
        workspace: Path,
        cancel: CancelToken | None = None,
    ) -> DownloadedArtifact:
        if cancel is not None and cancel.cancelled:
            raise RuntimeError("Import abgebrochen")
        workspace.mkdir(parents=True, exist_ok=True)
        destination = workspace_download_path(workspace, candidate.original_filename)
        if self.archive is None:
            shutil.copy2(Path(candidate.source_id), destination)
        else:
            entry = self.archive.infolist()[int(candidate.source_id.rsplit("#", 1)[-1])]
            self._copy_zip_pdf(self.archive, entry, destination, cancel)
        return DownloadedArtifact(
            candidate=candidate, path=destination, content_type="application/pdf"
        )

    @staticmethod
    def _copy_zip_pdf(
        archive: ZipFile, entry: ZipInfo, destination: Path, cancel: CancelToken | None
    ) -> None:
        if entry.flag_bits & 1:
            raise DocumentValidationError("PDF im ZIP ist verschlüsselt")
        if entry.file_size > MAX_PDF_BYTES:
            raise DocumentValidationError("PDF im ZIP überschreitet die zulässige Größe")
        written = 0
        try:
            with archive.open(entry) as source, destination.open("wb") as target:
                while chunk := source.read(_READ_CHUNK_BYTES):
                    if cancel is not None and cancel.cancelled:
                        raise RuntimeError("Import abgebrochen")
                    written += len(chunk)
                    if written > MAX_PDF_BYTES:
                        raise DocumentValidationError("PDF im ZIP überschreitet die zulässige Größe")
                    target.write(chunk)
        except (BadZipFile, NotImplementedError, EOFError, ZipDecompressionError):
            raise DocumentValidationError("PDF im ZIP konnte nicht entpackt werden") from None
