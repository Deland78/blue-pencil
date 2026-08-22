"""GW3 P0 review fix A: `total_cost_usd=None` (honest-unknown, unpriced model)
must never crash or silently discard work in downstream consumers.

`ClaudeCliResponse.cost_for_totals()` is the single coercion point (None -> 0.0)
for aggregation/assignment sites; honest-None survives on the response itself
for ledger display. Consumers under test:

- orchestrator._log_cli_costs: summed raw values -> TypeError -> 500 after paid
  calls (legacy but mounted).
- retrospective_service.run_retrospective: None -> Pydantic ValidationError on
  RetrospectiveResult.cost_usd (float), swallowed by the broad except -> the
  PAID result was silently discarded.
- claude_cli_provider._parse_response: an explicit JSON null slipped past the
  .get(..., 0.0) default.
"""

import pytest

from app.services.claude_cli_provider import ClaudeCliProvider, ClaudeCliResponse


def _resp(cost, content="x"):
    return ClaudeCliResponse(
        content=content, is_error=False, session_id="s",
        total_cost_usd=cost, duration_ms=10, num_turns=1,
        input_tokens=100, output_tokens=50,
    )


# --- the accessor itself ------------------------------------------------------

def test_cost_for_totals_coerces_none_to_zero():
    assert _resp(None).cost_for_totals() == 0.0


def test_cost_for_totals_passes_real_cost_through():
    assert _resp(0.42).cost_for_totals() == pytest.approx(0.42)
    assert _resp(0.0).cost_for_totals() == 0.0


# --- retrospective_service ----------------------------------------------------

def test_retrospective_result_not_discarded_on_none_cost(monkeypatch):
    from app.services import retrospective_service as rs

    monkeypatch.setattr(rs.memory_service, "get_rolling_summary",
                        lambda *a, **k: "summary")
    monkeypatch.setattr(rs.memory_service, "get_entity_registry",
                        lambda *a, **k: [])
    monkeypatch.setattr(rs.memory_service, "get_foreshadowing_registry",
                        lambda *a, **k: [])
    monkeypatch.setattr(rs.memory_service, "get_character_moments",
                        lambda *a, **k: [])

    payload = ('{"scores": [], "overall_assessment": "solid",'
               ' "top_recommendations": []}')

    class FakeProvider:
        def chat(self, *a, **k):
            return _resp(None, content=payload)

    monkeypatch.setattr(rs, "get_provider", lambda *a, **k: FakeProvider())

    result = rs.run_retrospective(project_id="p", chapter_range=[1, 3])

    assert result is not None            # the paid result must NOT be discarded
    assert result.cost_usd == 0.0        # coerced for the float field
    assert result.overall_assessment == "solid"


# --- CLI provider JSON parsing (explicit null) ---------------------------------

def test_parse_response_normalizes_explicit_json_null_cost():
    provider = ClaudeCliProvider()
    stdout = ('{"type": "result", "result": "ok", "session_id": "s",'
              ' "total_cost_usd": null, "duration_ms": 5, "num_turns": 1,'
              ' "usage": {"input_tokens": 1, "output_tokens": 1}}')
    resp = provider._parse_response(stdout)
    assert resp.total_cost_usd == 0.0    # CLI contract: always priced; null -> 0.0
