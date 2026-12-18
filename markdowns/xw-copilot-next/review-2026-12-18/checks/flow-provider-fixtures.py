"""Offline provider failure and attachment-contract checks for CoPilot."""

import base64
import os
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "XW-Flow" / "backend"))
os.environ["XW_DATABASE_URL"] = "sqlite:///:memory:"

from app.core.config import Settings  # noqa: E402
from app.integrations.microsoft_graph import adapter  # noqa: E402
from app.integrations.microsoft_graph.client import (
    BoundMessage,
    GraphAttachment,
    InternalOrderSource,
)  # noqa: E402
from app.integrations.microsoft_graph.errors import GraphRejectedError  # noqa: E402
from app.mail_assistant.translation import translate_text  # noqa: E402

settings = Settings(
    _env_file=None, openai_api_key="", gemini_api_key="", deepl_api_key="synthetic-test"
)
request = httpx.Request("POST", "https://example.test/translate")
for failure in (
    httpx.HTTPStatusError(
        "synthetic 429", request=request, response=httpx.Response(429, request=request)
    ),
    httpx.ReadTimeout("synthetic timeout", request=request),
):
    with patch.object(httpx.Client, "post", side_effect=failure):
        result = translate_text(
            text="Guten Tag",
            source_language="de",
            target_language="fr",
            settings=settings,
        )
        assert not result.translated and result.translated_text == "Guten Tag"
        print("PASS translation fallback blocked:", type(failure).__name__)

mailbox = "office@example.test"
pdf = b"%PDF-1.7\nSynthetic"
source = InternalOrderSource(
    BoundMessage("immutable", "<demo@example.test>", "customer@example.test", True),
    "Synthetic request",
    "Synthetic body",
    (GraphAttachment("pdf-1", "synthetic.pdf", "application/pdf", len(pdf), False),),
)
with (
    Session() as db,
    patch.object(adapter, "_authorized_access_token", return_value="synthetic"),
    patch.object(adapter, "get_me_mail_address", return_value=mailbox),
    patch.object(adapter, "get_attachment_bytes", return_value=pdf) as download,
    patch.object(adapter, "send_new_message") as send,
):

    def dispatch():
        return adapter.dispatch_internal_order(
            db,
            settings,
            mailbox,
            source,
            recipient="shipping@example.test",
            subject="[XWC:synthetic] Test",
            selected_ids={"pdf-1"},
        )

    assert dispatch().value == "forwarded"
    payload = send.call_args.kwargs
    assert payload["recipient"] == "shipping@example.test"
    assert payload["body_text"].startswith("Original-Absender: customer@example.test\n\n")
    assert len(payload["attachments"]) == 1
    assert base64.b64decode(payload["attachments"][0]["contentBytes"]) == pdf
    send.reset_mock()
    download.return_value = b"NOT A PDF"
    assert dispatch().value == "failed"
    send.assert_not_called()
    download.return_value = pdf
    send.side_effect = GraphRejectedError(status_code=403, error_code="ErrorAccessDenied")
    assert dispatch().value == "rejected"
    print(
        "PASS selected PDF and source sender, invalid PDF blocked, missing Graph permission rejected"
    )
