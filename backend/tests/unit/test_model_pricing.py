"""Published rates drive every dollar the app shows."""
import pytest

from app.core.config import settings
from app.services.model_pricing import cost_usd, rates_for


def test_newer_model_is_not_priced_as_its_prefix():
    """claude-fable-5-2 starts with claude-fable-5 but costs less."""
    assert rates_for("claude-fable-5-2").output == 40.0
    assert rates_for("claude-fable-5").output == 50.0


def test_dated_snapshot_uses_the_base_model_rate():
    assert rates_for("claude-haiku-4-5-20251001") == rates_for("claude-haiku-4-5")


def test_unknown_model_has_no_cost():
    assert cost_usd("claude-unheard-of", 1000, 1000) is None


def test_cache_tokens_use_the_models_own_read_rate():
    assert cost_usd("claude-opus-5-6", cache_read=1_000_000) == pytest.approx(0.20)
    assert cost_usd("claude-opus-4-8", cache_read=1_000_000) == pytest.approx(0.50)


def test_haiku_5_5_long_prompt_rate_card():
    assert cost_usd("claude-haiku-5-5", 100_000) == pytest.approx(0.01)
    assert cost_usd("claude-haiku-5-5", 200_000) == pytest.approx(0.10)


@pytest.mark.parametrize("model", [
    settings.SDK_MODEL_OPUS, settings.SDK_MODEL_SONNET,
    settings.SDK_MODEL_HAIKU, settings.SDK_MODEL_FABLE])
def test_every_configured_model_is_priced(model):
    assert rates_for(model) is not None
