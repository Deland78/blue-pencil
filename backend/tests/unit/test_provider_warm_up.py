"""Loading the SDK at startup must never cost money or stop the app starting."""
from app.core.config import settings
from app.services import anthropic_sdk_provider, provider_factory


def _boom(*_a, **_k):
    raise RuntimeError("no")


def test_failure_is_swallowed(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "sdk")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "fake")
    monkeypatch.setattr(anthropic_sdk_provider, "AnthropicSdkProvider", _boom)
    provider_factory.warm_up()


def test_does_nothing_without_a_key(monkeypatch):
    monkeypatch.setattr(provider_factory, "_sdk_credentials_available", lambda: False)
    monkeypatch.setattr(anthropic_sdk_provider, "AnthropicSdkProvider", _boom)
    monkeypatch.setattr(provider_factory.logger, "warning", _boom)
    provider_factory.warm_up()


def test_makes_no_request(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "sdk")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "fake")
    monkeypatch.setattr("httpx.Client.send", _boom)
    monkeypatch.setattr(provider_factory.logger, "warning", _boom)
    provider_factory.warm_up()
