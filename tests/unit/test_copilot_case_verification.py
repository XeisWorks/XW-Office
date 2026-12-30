"""Synthetic order flags and duplicate line identities must not create evidence."""

import pytest

from xw_office.web.routers.copilot_case import _validate_fulfillments


def test_duplicate_order_line_is_ambiguous():
    order = {"lineItems": [{"id": "p1", "quantity": 1}, {"id": "p1", "quantity": 2}]}
    with pytest.raises(ValueError, match="duplicated"):
        _validate_fulfillments(order, [])


def test_partial_fulfillment_is_valid_on_its_own_line():
    order = {"lineItems": [{"id": "p1", "quantity": 1}, {"id": "p2", "quantity": 2}]}
    _validate_fulfillments(order, [{"id": "f1", "lineItems": [{"id": "p2", "quantity": 1}]}])
