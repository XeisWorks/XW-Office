"""Local service setup for invoice view tests, including their background workers."""
from __future__ import annotations

import httpx

from xw_office.bootstrap import register_default_services
from xw_office.core.container import Container
from xw_office.services.http_client import SevdeskConnection


def _empty_sevdesk_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"objects": [], "total": 0}, request=request)


def register_invoice_test_services(container: Container) -> None:
    register_default_services(container)
    container.register(
        SevdeskConnection,
        lambda c: SevdeskConnection(
            client=httpx.Client(
                base_url="https://sevdesk.invalid/api/v1/",
                transport=httpx.MockTransport(_empty_sevdesk_response),
            ),
            config=c.config,
        ),
    )
