"""Verify office@ Graph access without printing or storing a message."""
from __future__ import annotations

import argparse

from xw_office.bootstrap import register_default_services
from xw_office.core.config import load_config
from xw_office.core.container import Container
from xw_office.core.tls import configure_native_tls
from xw_office.services.invoice_processing.order_mail import ORDER_MAILBOX, OrderMailService


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sign-in", action="store_true", help="Bei Bedarf Microsoft-Geräteanmeldung starten.")
    args = parser.parse_args()
    configure_native_tls()
    container = Container(load_config())
    register_default_services(container)
    service = container.resolve(OrderMailService)
    mailbox = service.mailbox() or ORDER_MAILBOX
    try:
        service.graph_client(mailbox).verify_mailbox_access(allow_interactive_auth=args.sign_in)
    except RuntimeError as exc:
        parser.exit(1, f"Postfachprüfung fehlgeschlagen: {exc}\n")
    print("Microsoft Graph: Postfach-Lesezugriff bestätigt.")


if __name__ == "__main__":
    main()
