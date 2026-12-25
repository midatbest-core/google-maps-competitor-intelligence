from .base import AIProvider
from app.schemas.analysis import AIAnalysisResult, CombinedIntelligenceOutput
import json
import re

class FakeAIProvider(AIProvider):
    """A deterministic fake AI provider for testing."""
    
    def __init__(self, mock_response: AIAnalysisResult = None, should_fail: bool = False):
        self._mock_response = mock_response or AIAnalysisResult(
            topic="Test Topic",
            subtopic="Test Subtopic",
            keywords=["fake", "test"],
            content_type="other",
            cta_type="Learn more",
            offer_or_promotion="no offer",
            sentiment="neutral",
            summary="A test summary",
            confidence=0.99
        )
        self.should_fail = should_fail
        
    @property
    def provider_name(self) -> str:
        return "fake_provider"
        
    @property
    def model_name(self) -> str:
        return "fake_model"

    async def analyze_post(self, prompt: str, text: str) -> tuple[AIAnalysisResult, dict]:
        if self.should_fail:
            raise ValueError("Fake provider failure simulated.")
            
        raw = self._mock_response.model_dump()
        return self._mock_response, raw

    async def generate_content(self, prompt: str) -> tuple[str, dict]:
        if self.should_fail:
            raise ValueError("Fake provider failure simulated.")
            
        # Try to parse if it asks for JSON array (ideas) or object (full content)
        if "generate {count} unique content ideas" in prompt or "ideas" in prompt.lower():
            # mock array
            mock_res = [{
                "topic": "Fake Topic",
                "title": "Fake Title",
                "body": "Fake body",
                "keywords": ["fake"],
                "cta": "Fake CTA",
                "offer": None,
                "image_concept": "Fake Image",
                "content_type": "Update",
                "rationale": "Fake rationale"
            }]
            return json.dumps(mock_res), {"raw": "fake"}
            
        # mock object
        mock_res = {
            "topic": "Fake Topic",
            "title": "Fake Title",
            "body": "Fake body",
            "keywords": ["fake"],
            "cta": "Fake CTA",
            "offer": None,
            "image_concept": "Fake Image",
            "content_type": "Update",
            "rationale": "Fake rationale"
        }
        return json.dumps(mock_res), {"raw": "fake"}

    async def analyze_reviews(self, prompt: str, reviews_text: str):
        from app.schemas.analysis import AIReviewAnalysisResult, SentimentBreakdown
        res = AIReviewAnalysisResult(
            overall_sentiment="Positive",
            sentiment_breakdown=SentimentBreakdown(positive=80.0, neutral=10.0, negative=10.0),
            praise_themes=["Great service", "Friendly staff"],
            complaint_themes=["Long wait times"],
            pain_points=["Hard to find parking"],
            customer_needs=["Faster delivery"],
            frequently_mentioned_services=["Coffee", "Pastries"],
            strengths=["Quality of food"],
            weaknesses=["Expensive"],
            business_opportunities=["Catering"],
            recommended_actions=["Add more seating"]
        )
        return res, {"raw": "{}"}

    async def generate_combined_intelligence(self, prompt: str):
        """Cites the numbered items of the prompt, so the checks behind it can be tested."""
        if self.should_fail:
            raise ValueError("Fake provider failure simulated.")
        items = re.findall(r'^\[([PR]\d+)\] \{"business": "((?:[^"\\]|\\.)*)"', prompt, re.M)
        cited = {}
        for ref, business in items:
            cited.setdefault(json.loads(f'"{business}"'), []).append(ref)
        every = [ref for ref, _ in items][:3]
        output = CombinedIntelligenceOutput(
            competitor_insights=[
                dict(competitor_name=name, strengths=["Sample strength"], weaknesses=[],
                     recurring_complaints=["Sample complaint"], marketing_patterns=["Sample pattern"],
                     positioning="Sample positioning", evidence=refs)
                for name, refs in cited.items()
            ],
            strategic_disconnects=[
                dict(competitor_name=name, advertised_promise="Sample promise", customer_reality="Sample reality",
                     opportunity="Sample opportunity", recommended_action="Sample action", evidence=refs)
                for name, refs in cited.items()
            ],
            business_opportunities=[dict(opportunity="Sample opportunity", evidence=every)],
            actionable_recommendations=[
                dict(title="Sample recommendation", description="Sample", category="marketing",
                     rationale="Sample", priority="HIGH", evidence=every)
            ],
            content_ideas=[
                dict(title="Sample idea", hook="Sample", angle="Sample", suggested_format="Image with caption",
                     target_audience="Sample", evidence_backed_reason="Sample", evidence=every)
            ],
        )
        return output, {"raw": "{}"}
