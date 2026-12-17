"""Verify the local signed preview path with synthetic requests."""
from dataclasses import replace
from http.client import HTTPConnection
import json
import secrets

import pytest

from xw_office.services.xw_copilot.dry_run import XWCopilotDryRunService
from xw_office.services.xw_copilot.ingress import XWCopilotIngress
from xw_office.services.xw_copilot.security import generate_hmac_signature
from xw_office.services.xw_copilot.service import XWCopilotConfig, XWCopilotService


class PreviewConfigService(XWCopilotService):
    config = XWCopilotConfig(enabled=True, mode="live")

    def load_config(self) -> XWCopilotConfig:
        return self.config


def test_ingress_requires_signature_and_returns_only_preview(qtbot) -> None:
    config = PreviewConfigService()
    ingress = XWCopilotIngress(XWCopilotDryRunService(), config)
    with pytest.raises(ValueError, match="HMAC"):
        ingress.start(port=0)

    secret = secrets.token_hex()
    ingress.update_secret(secret)
    ingress.start(port=0)

    def post(body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        connection = HTTPConnection("127.0.0.1", ingress.port, timeout=5)
        try:
            connection.request("POST", "/api/xw-copilot", body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    body = b'{"tenant":"example","mailbox":"demo@example.test","action":"crm.lookup_contact"}'
    signed = {"X-XW-Signature": generate_hmac_signature(body, secret)}
    try:
        assert post(body, {})[0] == 401
        config.config = replace(config.config, allowed_ips="192.0.2.1")
        assert post(body, signed)[0] == 403
        config.config = replace(config.config, allowed_ips="127.0.0.1", enabled=False)
        assert post(body, signed)[0] == 403
        config.config = replace(config.config, enabled=True)
        status, response = post(body, signed)
        assert status == 200
        payload = json.loads(response)
        assert payload["mode"] == "dry_run"
        assert "dry_run_note" in payload["preview"]
    finally:
        ingress.stop()
        qtbot.waitUntil(lambda: not ingress.is_running)
