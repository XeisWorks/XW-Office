from decimal import Decimal

import pytest

from xw_office.services.finanzonline.tax_followup_models import (
    TaxPayment,
    build_oss_payment_due_date,
    build_oss_payment_reference,
    build_oss_allocation,
    build_transfer_body,
    build_uva_payment_due_date,
    build_uva_payment_reference,
    build_uva_allocation,
    uva_payment,
)


def test_uva_negative_and_zero_never_become_payment() -> None:
    kwargs = {"period": "09/2026", "calculation_hash_value": "abc", "recipient": "BMF", "iban": "AT00", "bic": "", "remittance": "UVA", "due_date": "2026-11-15"}
    assert uva_payment(**kwargs, zahlbetrag="0,00") is None
    assert uva_payment(**kwargs, zahlbetrag="-12,34") is None


def test_transfer_contract_has_stable_labels_and_key() -> None:
    payment = TaxPayment("uva", "09/2026", "abc", "BMF", "AT611904300234573201", "", Decimal("12.34"), "UVA-09/2026", "2026-11-15")
    body = build_transfer_body(payment)
    assert "XW-Payment-Version: 1" in body
    assert "XW-Payment-Key: tax:uva:09/2026:abc" in body
    assert "Empfänger: BMF" in body


def test_payment_rejects_non_eur_or_non_positive() -> None:
    with pytest.raises(ValueError):
        TaxPayment("uva", "09/2026", "abc", "BMF", "AT611904300234573201", "", Decimal(0), "UVA", "2026-11-15")


def test_payment_rejects_invalid_bank_details() -> None:
    with pytest.raises(ValueError, match="IBAN"):
        TaxPayment("uva", "09/2026", "abc", "BMF", "AT123", "", Decimal(1), "UVA", "2026-11-15")


def test_payment_references_follow_historic_uva_and_oss_shapes() -> None:
    assert build_uva_payment_reference(2026, 5, "12 345/6782") == "123456782"
    assert build_oss_payment_reference(2026, 3, "123456782") == "123456782"
    assert build_uva_payment_reference(2026, 5, "old-unknown") == ""
    assert build_uva_payment_due_date(2026, 5) == "2026-07-15"
    assert build_oss_payment_due_date(2026, 3) == "2026-10-31"


def test_uva_transfer_contract_carries_separate_account_period_and_cent_allocation() -> None:
    payment = TaxPayment("uva", "09/2026", "synthetic", "BMF", "AT611904300234573201",
                         "BUNDATWW", Decimal("123.45"), "123456782", "2026-11-15")
    body = build_transfer_body(payment)
    assert "Steuernummer: 123456782" in body
    assert "Meldung: U30" in body
    assert "Abgabenart: U\n" in body
    assert "Abgabenzeitraum: 09/2026" in body
    assert "Verrechnungsweisung: 2609+12345U" in body
    assert "Verwendungszweck: 123456782" in body
    assert build_uva_payment_reference(2026, 9, "123456789") == ""


def test_tax_allocations_use_amount_in_cents_for_month_and_quarter() -> None:
    assert build_uva_allocation(2026, 3, Decimal("12.34")) == "2603+1234U"
    assert build_oss_allocation(2026, 3, Decimal("12.34")) == "2607/09+1234UU"
    assert build_oss_allocation(2027, 1, Decimal("0.01")) == "2701/03+1UU"
    assert build_oss_allocation(2026, 4, Decimal("0")) == ""
    assert build_uva_allocation(2026, 13, Decimal("12.34")) == ""
    payment = TaxPayment("eu_oss", "2026-Q3", "synthetic", "BMF", "AT611904300234573201",
                         "BUNDATWW", Decimal("12.34"), "123456782", "2026-10-31")
    body = build_transfer_body(payment)
    assert "Steuernummer: 123456782" in body
    assert "Meldung: EU-OSS" in body
    assert "Abgabenart: UU" in body
    assert "Abgabenzeitraum: 07/09/2026" in body
    assert "Verrechnungsweisung: 2607/09+1234UU" in body
