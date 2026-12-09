import pytest

from xw_office.services.wix.media_edit import gallery, plan_gallery, verify_gallery


def source():
    return {"media": {"itemsInfo": {"items": [
        {"id": "cover.jpg", "altText": "Cover", "image": {"url": "https://example.invalid/cover"}},
        {"id": "video.mp4", "video": {"url": "https://example.invalid/video"}},
    ]}}, "options": [], "variantsInfo": {"variants": [
        {"id": "variant", "visible": False, "choices": [], "price": {"actualPrice": {"amount": "12.00"}}}
    ]}}


def test_gallery_reorder_preserves_identity_and_non_media_fields():
    raw = source()
    plan = plan_gallery(raw, ["video.mp4", "cover.jpg"])
    assert plan["after"] == [{"id": "video.mp4"}, {"id": "cover.jpg", "altText": "Cover"}]
    assert not verify_gallery(raw, plan)
    raw["media"]["itemsInfo"]["items"].reverse()
    assert verify_gallery(raw, plan)
    raw["variantsInfo"]["variants"][0]["visible"] = True
    assert not verify_gallery(raw, plan)


def test_gallery_rejects_unknown_duplicate_and_incomplete_identity():
    raw = source()
    for ids in [["unknown"], ["cover.jpg", "cover.jpg"]]:
        with pytest.raises(ValueError):
            plan_gallery(raw, ids)
    raw["media"]["itemsInfo"]["items"][0].pop("id")
    with pytest.raises(ValueError):
        gallery(raw)


def test_gallery_protects_modifier_media():
    raw = source()
    raw["modifiers"] = [{"choicesSettings": {"choices": [{"media": {"items": [{"mediaId": "cover.jpg"}]}}]}}]
    with pytest.raises(ValueError, match="Detach choice"):
        plan_gallery(raw, ["video.mp4"])


def test_choice_media_changes_only_target_and_preserves_variant_matrix():
    raw = source()
    raw["options"] = [{"id": "option", "name": "Besetzung", "optionRenderType": "TEXT_CHOICES",
        "choicesSettings": {"choices": [
            {"choiceId": "a", "name": "Quartett", "choiceType": "CHOICE_TEXT",
             "media": {"items": [{"mediaId": "cover.jpg"}]}},
            {"choiceId": "b", "name": "Quintett", "choiceType": "CHOICE_TEXT",
             "media": {"items": [{"mediaId": "video.mp4"}]}},
        ]}}]
    raw["variantsInfo"]["variants"] = [
        {"id": "va", "sku": "A", "visible": False, "price": {"actualPrice": {"amount": "12"}},
         "choices": [{"optionChoiceIds": {"optionId": "option", "choiceId": "a"}}]},
        {"id": "vb", "sku": "B", "visible": True, "price": {"actualPrice": {"amount": "15"}},
         "choices": [{"optionChoiceIds": {"optionId": "option", "choiceId": "b"}}]},
    ]
    choices = [{"option_id": "option", "choice_id": "a", "media_ids": ["video.mp4"]}]
    plan = plan_gallery(raw, ["cover.jpg", "video.mp4"], choices)
    assert [v["id"] for v in plan["variants"]] == ["va", "vb"]
    assert plan["options"][0]["choicesSettings"]["choices"][1] == plan["old_options"][0]["choicesSettings"]["choices"][1]
    assert not verify_gallery(raw, plan)
    raw["options"] = plan["options"]
    assert verify_gallery(raw, plan)
    with pytest.raises(ValueError, match="Invalid option"):
        plan_gallery(raw, ["cover.jpg", "video.mp4"], [{"option_id": "option", "choice_id": "x", "media_ids": []}])
