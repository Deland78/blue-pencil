"""ProviderTurnError extraction.

Locks the public import home of the shared provider-error class.
"""
from __future__ import annotations


def test_provider_turn_error_public_and_is_runtimeerror():
    from app.services.provider_errors import ProviderTurnError

    assert issubclass(ProviderTurnError, RuntimeError)
    assert str(ProviderTurnError("boom")) == "boom"
