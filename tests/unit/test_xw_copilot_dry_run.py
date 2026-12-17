"""Tests for XW-Copilot dry-run request contract execution."""
from __future__ import annotations

from xw_office.services.xw_copilot.dry_run import XWCopilotDryRunService


def test_dry_run_accepts_supported_action() -> None:
    svc = XWCopilotDryRunService()
    response = svc.simulate_raw_request(
        """
        {
          "tenant": "xeisworks",
          "mailbox": "info@xeisworks.at",
          "action": "crm.lookup_contact",
          "payload_version": "1.0",
          "payload": {"query": "Muster"}
        }
        """
    )

    assert response.accepted is True
    assert response.action == "crm.lookup_contact"
    assert response.preview["service"] == "crm"
    assert response.errors == []


def test_dry_run_normalizes_start_preflight_quantity() -> None:
    svc = XWCopilotDryRunService()
    response = svc.simulate_raw_request(
        """
        {
          "tenant": "xeisworks",
          "mailbox": "info@xeisworks.at",
          "action": "inventory.start_preflight",
          "payload_version": "1.0",
          "payload": {"sku": "SKU-1", "quantity": "4"}
        }
        """
    )

    assert response.accepted is True
    assert response.preview["quantity"] == 4


def test_dry_run_rejects_invalid_json() -> None:
    svc = XWCopilotDryRunService()
    response = svc.simulate_raw_request("{invalid")

    assert response.accepted is False
    assert response.action == "invalid_json"
    assert response.errors[0].code == "invalid_json"


def test_dry_run_rejects_unsupported_action() -> None:
    svc = XWCopilotDryRunService()
    response = svc.simulate_raw_request(
        """
        {
          "tenant": "xeisworks",
          "mailbox": "info@xeisworks.at",
          "action": "foo.bar",
          "payload_version": "1.0",
          "payload": {}
        }
        """
    )

    assert response.accepted is False
    assert response.mode == "dry_run"
    assert response.errors[0].code == "unsupported_action"


def test_dry_run_rejects_missing_required_fields() -> None:
    svc = XWCopilotDryRunService()
    response = svc.simulate_raw_request('{"action": "crm.lookup_contact"}')

    assert response.accepted is False
    assert response.errors[0].code == "validation_error"


def test_dry_run_rejects_unknown_version_without_echoing_input() -> None:
    response = XWCopilotDryRunService().simulate_raw_request(
        '{"tenant":"example","mailbox":"demo@example.test",'
        '"action":"crm.lookup_contact","payload_version":"next-version"}'
    )
    assert not response.accepted
    assert response.errors[0].code == "validation_error"
    assert "next-version" not in response.errors[0].hint
