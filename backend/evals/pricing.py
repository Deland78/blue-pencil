"""Rates used by the spend meter. Re-exports the app's own table so the meter
and the ledger can never disagree about what a call costs."""
from app.services.model_pricing import cost_usd, rates_for

__all__ = ["cost_usd", "rates_for"]
