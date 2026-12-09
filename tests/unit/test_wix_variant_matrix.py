from copy import deepcopy
from decimal import Decimal

import pytest

from xw_office.services.wix.variant_matrix import plan_add_variant, verify_add_plan


def test_variant_matrix_preserves_existing_ids_and_fields():
    raw = {"id": "p", "revision": "8", "visible": False, "currency": "EUR", "productType": "PHYSICAL",
           "physicalProperties": {"weightMeasurementUnitInfo": {"weightMeasurementUnit": "LB"}},
           "options": [{"id": "o", "name": "Besetzung", "optionRenderType": "TEXT_CHOICES",
                        "choicesSettings": {"choices": [{"choiceId": "c", "name": "Standard",
                        "choiceType": "CHOICE_TEXT", "media": {"items": [{"mediaId": "m"}]}}]}}],
           "variantsInfo": {"variants": [{"id": "v", "sku": "STANDARD", "visible": False,
                "barcode": "123", "choices": [{"optionChoiceIds": {"optionId": "o", "choiceId": "c"}}],
                "price": {"actualPrice": {"amount": "19.90", "formattedAmount": "19,90"},
                          "compareAtPrice": {"amount": "24.90"}},
                "physicalProperties": {"weight": 1.2}, "revenueDetails": {"cost": {"amount": "5"}},
                "inventoryStatus": {"inStock": True}}]}}
    original = deepcopy(raw)
    plan = plan_add_variant(raw, option_name="Besetzung", option_value="KB", default_choice="Standard",
                            default_sku="STANDARD", sku="NEW", price=Decimal("29.90"), weight_grams=Decimal(100))
    assert raw == original
    assert plan["options"][0]["choicesSettings"]["choices"][0] == raw["options"][0]["choicesSettings"]["choices"][0]
    old, new = plan["variants"]
    assert old["id"] == "v" and not old["visible"] and old["barcode"] == "123"
    assert old["price"] == {"actualPrice": {"amount": "19.9"}, "compareAtPrice": {"amount": "24.9"}}
    assert old["revenueDetails"] == {"cost": {"amount": "5"}} and "inventoryStatus" not in old
    assert new["physicalProperties"]["weight"] == 0.2205
    readback = deepcopy(raw)
    readback["options"] = deepcopy(plan["options"])
    readback["options"][0]["choicesSettings"]["choices"][1]["choiceId"] = "c2"
    readback["variantsInfo"]["variants"] = deepcopy(plan["variants"])
    readback["variantsInfo"]["variants"][1]["id"] = "v2"
    assert verify_add_plan(readback, plan) == {"standard": "v", "new": "v2"}
    readback["variantsInfo"]["variants"][0]["price"]["actualPrice"]["amount"] = "0"
    with pytest.raises(ValueError, match="price"):
        verify_add_plan(readback, plan)
