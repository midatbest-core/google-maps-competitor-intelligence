"""The fixed labels of an analysis: new answers are held to them, old ones are only joined."""
import pytest

from app.schemas.analysis import AIAnalysisResult
from app.schemas.categories import as_read
from app.schemas.post import PostAnalysis


@pytest.mark.parametrize("field, answer, label", [
    ("content_type", "PROMOTION", "promotion"),
    ("content_type", "Product", "product/service"),
    ("content_type", "haiku", "other"),
    ("content_type", "unknown", None),
    ("content_type", None, None),
    ("cta_type", "book now", "Book now"),
    ("cta_type", "Order online", "Other"),
    ("cta_type", "no call to action", "None"),
    ("cta_type", "", None),
    ("offer_or_promotion", "20% off", "discount"),
    ("offer_or_promotion", "Discount", "discount"),
    ("offer_or_promotion", "No offer mentioned", "no offer"),
    ("offer_or_promotion", "No joining fee", "other"),
    ("offer_or_promotion", "Free coffee", "other"),
    ("offer_or_promotion", 7, "other"),
])
def test_an_odd_label_never_costs_the_answer(field, answer, label):
    assert getattr(AIAnalysisResult.model_validate({"topic": "Coffee", field: answer}), field) == label


def test_the_ai_is_told_which_labels_exist():
    schema = AIAnalysisResult.model_json_schema()["properties"]
    assert "Other" in schema["cta_type"]["anyOf"][0]["enum"]
    assert "20% off" not in str(schema)


def test_stored_labels_are_joined_when_known_and_otherwise_left_alone():
    assert as_read("offer_or_promotion", "20% OFF") == "discount"
    assert as_read("offer_or_promotion", "Live music") == "Live music"
    old = PostAnalysis(topic="Coffee", content_type="Promo", cta_type="Order online", offer_or_promotion="none")
    assert (old.content_type, old.cta_type, old.offer_or_promotion) == ("promotion", "Order online", "no offer")
