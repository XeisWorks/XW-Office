"""Optional local HTTP ingress for Outlook add-in requests.

Runs a minimal HTTPServer in a BackgroundWorker (QThread) so the UI stays
responsive. The server accepts signed POST requests for dry-run previews.
"""
from __future__ import annotations

import logging
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from xw_office.core.worker import BackgroundWorker
from xw_office.services.xw_copilot.security import is_within_replay_window, verify_hmac_signature

if TYPE_CHECKING:
    from xw_office.services.xw_copilot.dry_run import XWCopilotDryRunService
    from xw_office.services.xw_copilot.service import XWCopilotService

logger = logging.getLogger(__name__)

_PATH = "/api/xw-copilot"
_MAX_BODY = 256 * 1024  # 256 KB
_REPLAY_WINDOW_SECONDS = 300
_MAX_RECENT_REQUESTS = 4096


class XWCopilotIngressSignals(QObject):
    """Qt signals emitted by XWCopilotIngress for cross-thread communication."""

    request_received = Signal(str, str, bool)  # action, correlation_id, accepted


class XWCopilotIngress:
    """Manages lifecycle of the local ingress HTTP server.

    Usage::

        ingress = XWCopilotIngress(dry_run_service, config_service, hmac_secret="…")
        ingress.start(port=8765)
        # later:
        ingress.stop()
    """

    def __init__(
        self,
        dry_run_service: XWCopilotDryRunService,
        config_service: XWCopilotService,
        hmac_secret: str = "",
    ) -> None:
        self._dry_run = dry_run_service
        self._config_service = config_service
        self._hmac_secret = hmac_secret
        self._server: HTTPServer | None = None
        self._worker: BackgroundWorker | None = None
        self._port: int | None = None
        self.signals = XWCopilotIngressSignals()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def port(self) -> int | None:
        return self._port

    def start(self, port: int = 8765) -> None:
        if self.is_running:
            logger.warning("Ingress already running on port %d", self._port)
            return

        dry_run = self._dry_run
        secret = self._hmac_secret
        if not secret.strip():
            raise ValueError("Für den lokalen Eingang ist ein HMAC-Schlüssel erforderlich.")
        signals = self.signals
        get_config = self._config_service.load_config
        recent_signatures: dict[str, float] = {}

        class _Handler(BaseHTTPRequestHandler):
            timeout = 5

            def log_message(self, fmt: str, *args: object) -> None:
                logger.debug("Ingress: " + fmt, *args)

            def do_POST(self) -> None:  # noqa: N802
                if self.path != _PATH:
                    self.send_error(404, "Not found")
                    return

                try:
                    length = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    length = 0
                if length <= 0:
                    self.send_error(400, "Invalid content length")
                    return
                if length > _MAX_BODY:
                    self.send_error(413, "Payload too large")
                    return

                body = self.rfile.read(length)
                if len(body) != length:
                    self.send_error(400, "Incomplete request body")
                    return

                sig = self.headers.get("X-XW-Signature", "")
                timestamp = self.headers.get("X-XW-Timestamp", "")
                if (
                    not timestamp.isascii()
                    or not is_within_replay_window(timestamp, _REPLAY_WINDOW_SECONDS)
                    or not verify_hmac_signature(timestamp.encode() + b"\n" + body, sig, secret)
                ):
                    self.send_error(401, "Invalid signature")
                    return
                config = get_config()
                allowed = {ip.strip() for ip in config.allowed_ips.split(",") if ip.strip()}
                if not config.enabled or (allowed and self.client_address[0] not in allowed):
                    self.send_error(403, "Forbidden")
                    return
                try:
                    raw = body.decode("utf-8")
                except UnicodeDecodeError:
                    self.send_error(400, "Invalid UTF-8")
                    return
                now = time()
                for expired in [key for key, until in recent_signatures.items() if until < now]:
                    del recent_signatures[expired]
                if sig in recent_signatures:
                    self.send_error(409, "Request already processed")
                    return
                if len(recent_signatures) >= _MAX_RECENT_REQUESTS:
                    self.send_error(429, "Too many recent requests")
                    return
                recent_signatures[sig] = float(timestamp) + _REPLAY_WINDOW_SECONDS
                result = dry_run.simulate_raw_request(raw)
                response_json = result.model_dump_json().encode("utf-8")
                self.send_response(200 if result.accepted else 422)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response_json)))
                self.end_headers()
                self.wfile.write(response_json)
                # Emit cross-thread signal so UI can auto-refresh history
                signals.request_received.emit(result.action, result.correlation_id, result.accepted)

        server = HTTPServer(("127.0.0.1", port), _Handler)
        self._server = server
        self._port = server.server_port

        def _serve() -> None:
            logger.info("XW-Copilot ingress listening on 127.0.0.1:%d", port)
            server.serve_forever()

        worker = BackgroundWorker(_serve)
        worker.signals.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()
        logger.info("Ingress worker started")

    def stop(self) -> None:
        if self._server is None:
            return
        logger.info("Stopping XW-Copilot ingress")
        self._server.shutdown()
        # _on_worker_finished clears state once QThread exits

    def update_secret(self, hmac_secret: str) -> None:
        self._hmac_secret = hmac_secret

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _on_worker_finished(self) -> None:
        if self._server is not None:
            self._server.server_close()
        self._server = None
        self._worker = None
        self._port = None
        logger.info("XW-Copilot ingress stopped")
