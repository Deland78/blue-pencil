"""Tests for AnthropicSdkProvider — the Anthropic SDK-backed provider that
mirrors ClaudeCliProvider's interface (Phase 0 of the redesign roadmap).

The SDK client is always injected as a fake; no network calls, no API key.
"""

import logging

import pytest

from app.services.claude_cli_provider import ClaudeCliProvider, ClaudeCliResponse


# ---------------------------------------------------------------------------
# Fakes for the anthropic SDK surface we use (client.messages.stream(...))
# ---------------------------------------------------------------------------

class FakeTextBlock:
    type = "text"

    def __init__(self, text):
        self.text = text


class FakeUsage:
    def __init__(self, input_tokens=1000, output_tokens=500,
                 cache_read_input_tokens=0, cache_creation_input_tokens=0):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cache_read_input_tokens = cache_read_input_tokens
        self.cache_creation_input_tokens = cache_creation_input_tokens


class FakeMessage:
    def __init__(self, text="Hello from Claude", usage=None, model="claude-opus-4-8",
                 stop_reason="end_turn"):
        self.content = [FakeTextBlock(text)]
        self.usage = usage or FakeUsage()
        self.model = model
        self.stop_reason = stop_reason


class TextEvent:
    """The SDK stream's accumulated-text event (``event.type == "text"``)."""
    type = "text"

    def __init__(self, text):
        self.text = text


class FakeStreamCM:
    """Mimics the context manager returned by client.messages.stream()."""

    def __init__(self, message, deltas=None):
        self._message = message
        self._deltas = deltas if deltas is not None else [message.content[0].text]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __iter__(self):
        return iter([TextEvent(d) for d in self._deltas])

    def get_final_message(self):
        return self._message


class FakeMessages:
    """Records stream() kwargs; pops queued results (or raises queued errors)."""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class FakeClient:
    def __init__(self, results):
        self.messages = FakeMessages(results)


class ErrorAfterDeltasCM:
    """Streams some deltas (which Anthropic bills as they arrive), then raises.

    Exposes NO ``current_message_snapshot`` (accessing it raises), so it forces
    the provider's char//4 estimate fallback for streamed-but-untracked output.
    """

    def __init__(self, deltas, exc, raise_in="final"):
        self._deltas = deltas
        self._exc = exc
        self._raise_in = raise_in

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __iter__(self):
        for d in self._deltas:
            yield TextEvent(d)
        if self._raise_in == "stream":
            raise self._exc

    def get_final_message(self):
        raise self._exc


class SnapshotStreamCM(ErrorAfterDeltasCM):
    """Like ErrorAfterDeltasCM but exposes the SDK's partial-usage snapshot.

    Mirrors anthropic's MessageStream.current_message_snapshot, whose usage
    carries the input tokens (from message_start) and the cumulative output
    tokens (updated on every message_delta) — i.e. what has already been billed.
    """

    def __init__(self, deltas, exc, usage, model="claude-opus-4-8", raise_in="final"):
        super().__init__(deltas, exc, raise_in=raise_in)
        self._usage = usage
        self._model = model

    @property
    def current_message_snapshot(self):
        import types
        return types.SimpleNamespace(usage=self._usage, model=self._model)


def capture_ledger(monkeypatch):
    """Patch the ledger sink and return a list that collects the recorded
    ClaudeCliResponse for each AI call."""
    recorded = []

    def _spy(*, response, **kwargs):
        recorded.append(response)
        return "ledger-id"

    monkeypatch.setattr("app.services.ledger.record_ai_call", _spy)
    return recorded


def make_provider(results=None, **kwargs):
    from app.services.anthropic_sdk_provider import AnthropicSdkProvider
    client = FakeClient(results if results is not None else [FakeStreamCM(FakeMessage())])
    provider = AnthropicSdkProvider(client=client, **kwargs)
    return provider, client


@pytest.fixture(autouse=True)
def clear_sessions():
    from app.services.anthropic_sdk_provider import AnthropicSdkProvider
    AnthropicSdkProvider.reset_sessions()
    yield
    AnthropicSdkProvider.reset_sessions()


# ---------------------------------------------------------------------------
# Response contract
# ---------------------------------------------------------------------------

class TestResponseContract:
    def test_chat_returns_cli_compatible_response(self):
        provider, client = make_provider()
        resp = provider.chat("Write a story concept")
        assert isinstance(resp, ClaudeCliResponse)
        assert resp.content == "Hello from Claude"
        assert resp.is_error is False
        assert resp.input_tokens == 1000
        assert resp.output_tokens == 500
        assert resp.duration_ms >= 0

    def test_system_prompt_passed_to_sdk(self):
        provider, client = make_provider()
        provider.chat("prompt", system_prompt="You are a fiction editor")
        assert client.messages.calls[0]["system"] == "You are a fiction editor"

    def test_no_system_prompt_omits_kwarg(self):
        provider, client = make_provider()
        provider.chat("prompt")
        assert "system" not in client.messages.calls[0]

    def test_effort_passed_in_output_config(self):
        provider, client = make_provider(effort="high")
        provider.chat("prompt")
        assert client.messages.calls[0]["output_config"] == {"effort": "high"}

    def test_haiku_gets_no_effort_or_thinking_params(self):
        # Haiku 4.5 rejects `effort` and adaptive thinking — must be omitted.
        provider, client = make_provider(model="haiku", effort="low")
        provider.chat("prompt")
        call = client.messages.calls[0]
        assert "output_config" not in call
        assert "thinking" not in call

    def test_opus_gets_adaptive_thinking(self):
        provider, client = make_provider(model="opus")
        provider.chat("prompt")
        assert client.messages.calls[0]["thinking"] == {"type": "adaptive"}

    def test_fable_gets_effort_and_thinking(self):
        provider, client = make_provider(model="fable", effort="xhigh")
        provider.chat("prompt")
        call = client.messages.calls[0]
        assert call["output_config"] == {"effort": "xhigh"}
        assert call["thinking"] == {"type": "adaptive"}

    def test_none_effort_omits_output_config_even_on_effort_model(self):
        # A nullable route (Binding 7): effort=None must NOT send
        # output_config={"effort": None} — omit it, let the API default.
        provider, client = make_provider(model="opus", effort=None)
        provider.chat("prompt")
        call = client.messages.calls[0]
        assert "output_config" not in call
        assert "thinking" not in call

    def test_multiple_text_blocks_joined(self):
        msg = FakeMessage()
        msg.content = [FakeTextBlock("part one"), FakeTextBlock(" and two")]
        provider, _ = make_provider([FakeStreamCM(msg)])
        resp = provider.chat("prompt")
        assert resp.content == "part one and two"

    def test_to_response_carries_cache_tokens(self):
        # Component 4: _to_response already reads cache_read/cache_creation from
        # usage for _compute_cost — it must also carry them onto the response so
        # the ledger can persist them.
        provider, _ = make_provider()
        usage = FakeUsage(input_tokens=1000, output_tokens=500,
                          cache_read_input_tokens=1200,
                          cache_creation_input_tokens=800)
        msg = FakeMessage(usage=usage)
        resp = provider._to_response(msg, "sess-1", 10)
        assert resp.cache_read_tokens == 1200
        assert resp.cache_write_tokens == 800


# ---------------------------------------------------------------------------
# Structured-outputs shaping (GW3.2 Component 2a) — a per-workflow JSON schema
# merges into output_config.format REGARDLESS of effort, including when effort
# is None/absent (Haiku, or a nullable-effort route). The schema registry ships
# empty in Task 6, so these tests monkeypatch a fake schema to exercise the
# mechanism.
# ---------------------------------------------------------------------------

FAKE_SCHEMA = {
    "type": "object",
    "properties": {"x": {"type": "string"}},
    "required": ["x"],
    "additionalProperties": False,
}


class TestOutputConfigSchema:
    def test_output_config_attaches_schema_regardless_of_effort(self, monkeypatch):
        from app.prompts import response_schemas
        monkeypatch.setitem(response_schemas.RESPONSE_SCHEMAS, "test.schema", FAKE_SCHEMA)
        provider, _ = make_provider(model="opus", effort="high")
        model_id = provider._resolve_model()
        # effort-capable + effort present + schema -> both keys
        assert provider._output_config("test.schema", "high", model_id) == {
            "effort": "high",
            "format": {"type": "json_schema", "schema": FAKE_SCHEMA},
        }
        # effort absent (nullable route) + schema -> format ONLY (effort-gate fix)
        assert provider._output_config("test.schema", None, model_id) == {
            "format": {"type": "json_schema", "schema": FAKE_SCHEMA},
        }
        # no schema, no effort -> empty (call site omits output_config entirely)
        assert provider._output_config("unregistered.workflow", None, model_id) == {}
        # no schema, effort present -> effort only (today's behaviour)
        assert provider._output_config("unregistered.workflow", "high", model_id) == {"effort": "high"}

    def test_haiku_attaches_schema_without_effort(self, monkeypatch):
        # Haiku isn't effort-capable, so no effort key — but the schema STILL
        # attaches. This is the core effort-gate fix.
        from app.prompts import response_schemas
        monkeypatch.setitem(response_schemas.RESPONSE_SCHEMAS, "test.schema", FAKE_SCHEMA)
        provider, _ = make_provider(model="haiku", effort="low")
        assert provider._output_config("test.schema", "low",
                                       provider._resolve_model()) == {
            "format": {"type": "json_schema", "schema": FAKE_SCHEMA},
        }

    def test_chat_sends_output_config_format_for_registered_workflow(self, monkeypatch):
        from app.prompts import response_schemas
        monkeypatch.setitem(response_schemas.RESPONSE_SCHEMAS, "test.schema", FAKE_SCHEMA)
        provider, client = make_provider(model="opus", effort="high")
        provider.chat("p", workflow="test.schema")
        output_config = client.messages.calls[0]["output_config"]
        assert output_config["format"] == {"type": "json_schema", "schema": FAKE_SCHEMA}
        assert output_config["effort"] == "high"


# ---------------------------------------------------------------------------
# Prompt-caching shaping (GW3.2 Component 1a) — a cache_prefix builds a
# two-block system with cache_control on the prefix; without it, behaviour is
# byte-identical to today (bare-string system).
# ---------------------------------------------------------------------------

class TestCachePrefix:
    def test_cache_prefix_builds_two_block_system(self):
        provider, _ = make_provider()
        assert provider._build_system(system_prompt="TAIL", cache_prefix="SUBSTRATE") == [
            {"type": "text", "text": "SUBSTRATE", "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "TAIL"},
        ]

    def test_no_cache_prefix_is_bare_string(self):
        provider, _ = make_provider()
        assert provider._build_system(system_prompt="S", cache_prefix=None) == "S"

    def test_chat_with_cache_prefix_sends_two_block_system(self):
        provider, client = make_provider()
        provider.chat("prompt", system_prompt="TAIL", cache_prefix="SUB")
        assert client.messages.calls[0]["system"] == [
            {"type": "text", "text": "SUB", "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "TAIL"},
        ]

    def test_chat_without_cache_prefix_sends_bare_string_system(self):
        provider, client = make_provider()
        provider.chat("prompt", system_prompt="You are an editor")
        assert client.messages.calls[0]["system"] == "You are an editor"

    def test_cache_prefix_alone_sends_single_block_system(self):
        """GW3.2 review fix: a truthy prefix with a falsy tail must still send
        its system content (prefix-only block list), never silently drop it."""
        provider, client = make_provider()
        provider.chat("prompt", cache_prefix="SUB")
        assert client.messages.calls[0]["system"] == [
            {"type": "text", "text": "SUB", "cache_control": {"type": "ephemeral"}},
        ]


# ---------------------------------------------------------------------------
# Model alias mapping
# ---------------------------------------------------------------------------

class TestModelMapping:
    @pytest.mark.parametrize("alias,expected", [
        ("opus", "claude-opus-4-8"),
        ("sonnet", "claude-sonnet-5"),
        ("haiku", "claude-haiku-4-5"),
        ("fable", "claude-fable-5"),
    ])
    def test_alias_maps_to_full_model_id(self, alias, expected):
        provider, client = make_provider(model=alias)
        provider.chat("prompt")
        assert client.messages.calls[0]["model"] == expected

    def test_full_model_id_passes_through(self):
        provider, client = make_provider(model="claude-sonnet-4-6")
        provider.chat("prompt")
        assert client.messages.calls[0]["model"] == "claude-sonnet-4-6"


# ---------------------------------------------------------------------------
# Cost calculation
# ---------------------------------------------------------------------------

class TestCost:
    def test_cost_computed_from_usage_opus(self):
        # opus 4.8: $5/M input, $25/M output
        provider, _ = make_provider(
            [FakeStreamCM(FakeMessage(usage=FakeUsage(1000, 500)))], model="opus")
        resp = provider.chat("prompt")
        assert resp.total_cost_usd == pytest.approx(1000 * 5 / 1e6 + 500 * 25 / 1e6)

    def test_cost_includes_cache_tokens(self):
        # cache read = 0.1x input rate; cache write = 1.25x input rate
        usage = FakeUsage(1000, 500, cache_read_input_tokens=10_000,
                          cache_creation_input_tokens=2_000)
        provider, _ = make_provider([FakeStreamCM(FakeMessage(usage=usage))], model="opus")
        resp = provider.chat("prompt")
        expected = (1000 * 5 + 500 * 25 + 10_000 * 0.5 + 2_000 * 6.25) / 1e6
        assert resp.total_cost_usd == pytest.approx(expected)

    def test_dated_snapshot_model_id_still_priced(self):
        # The API reports dated IDs (claude-haiku-4-5-20251001); pricing must
        # match by prefix. Found live during Phase 0 verification.
        usage = FakeUsage(16, 9)
        msg = FakeMessage(model="claude-haiku-4-5-20251001", usage=usage)
        provider, _ = make_provider([FakeStreamCM(msg)], model="haiku")
        resp = provider.chat("prompt")
        assert resp.total_cost_usd == pytest.approx((16 * 1.0 + 9 * 5.0) / 1e6)

    def test_unknown_model_cost_is_none_not_silent_zero(self, caplog):
        # GW3 P0: an unknown served model must record cost_usd=None (honest
        # "unknown" — UI shows "—"), never a silent $0 that hides untracked
        # spend behind a real dollar figure.
        msg = FakeMessage(model="some-future-model")
        provider, _ = make_provider([FakeStreamCM(msg)], model="some-future-model")
        with caplog.at_level(logging.WARNING):
            resp = provider.chat("prompt")
        assert resp.total_cost_usd is None
        assert "some-future-model" in caplog.text

    def test_compute_cost_unknown_model_returns_none(self):
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        assert AnthropicSdkProvider._compute_cost("nope-model", 1000, 500) is None

    def test_compute_cost_known_model_zero_usage_is_honest_zero(self):
        # A KNOWN model with genuinely zero usage is $0.00 — not "unknown".
        # (Assertion (b) — a streamed-then-errored KNOWN-model call bills its
        # recovered partial usage — is already locked in by the TestErrorHandling
        # partial-usage tests, e.g. test_error_prefers_sdk_partial_usage_snapshot.)
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        assert AnthropicSdkProvider._compute_cost("claude-opus-4-8", 0, 0) == 0.0

    def test_fable_is_a_real_priced_row_not_silent_zero(self):
        # Binding 8: claude-fable-5 has a REAL priced row so its spend is a float,
        # never silent $0/None.
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        cost = AnthropicSdkProvider._compute_cost("claude-fable-5", 1000, 500)
        assert cost == pytest.approx((1000 * 10 + 500 * 50) / 1e6)

    def test_supports_effort_fable_true_haiku_false(self):
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        assert AnthropicSdkProvider._supports_effort("claude-fable-5") is True
        assert AnthropicSdkProvider._supports_effort("claude-haiku-4-5") is False


# ---------------------------------------------------------------------------
# Per-workflow max_tokens (GW3.2 Component 3) — the provider resolves the
# max_tokens ceiling from the workflow it already receives; a mapped workflow
# shrinks, an unmapped/None workflow uses settings.SDK_MAX_TOKENS.
# ---------------------------------------------------------------------------

class TestMaxTokens:
    def test_mapped_workflow_uses_shrunk_max_tokens(self):
        provider, client = make_provider(model="haiku")
        provider.chat("prompt", workflow="table.categorize")
        assert client.messages.calls[0]["max_tokens"] == 256

    def test_thinking_model_never_gets_a_tiny_ceiling(self):
        """Thinking counts against max_tokens, so 256 would truncate the reply."""
        provider, client = make_provider(model="claude-haiku-5-5", effort="low")
        provider.chat("prompt", workflow="table.categorize")
        assert client.messages.calls[0]["max_tokens"] == 8192

    def test_unmapped_workflow_uses_default_max_tokens(self):
        from app.core.config import settings
        provider, client = make_provider()
        provider.chat("prompt", workflow="totally.unmapped.workflow")
        assert client.messages.calls[0]["max_tokens"] == settings.SDK_MAX_TOKENS

    def test_none_workflow_uses_default_max_tokens(self):
        from app.core.config import settings
        provider, client = make_provider()
        provider.chat("prompt")  # workflow=None
        assert client.messages.calls[0]["max_tokens"] == settings.SDK_MAX_TOKENS


# ---------------------------------------------------------------------------
# Session continuity (app-owned history replaces CLI --resume)
# ---------------------------------------------------------------------------

class TestSessions:
    def test_session_id_echoed_in_response(self):
        provider, _ = make_provider()
        resp = provider.chat("prompt", session_id="sess-1")
        assert resp.session_id == "sess-1"

    def test_resume_includes_prior_turns(self):
        first = FakeStreamCM(FakeMessage(text="FLAMINGO noted"))
        second = FakeStreamCM(FakeMessage(text="The word was FLAMINGO"))
        provider, client = make_provider([first, second])

        provider.chat("Remember FLAMINGO", session_id="sess-1")
        provider.chat("What was the word?", session_id="sess-1", resume=True)

        messages = client.messages.calls[1]["messages"]
        assert messages[0] == {"role": "user", "content": "Remember FLAMINGO"}
        assert messages[1] == {"role": "assistant", "content": "FLAMINGO noted"}
        assert messages[2] == {"role": "user", "content": "What was the word?"}

    def test_fresh_session_has_single_message(self):
        provider, client = make_provider([FakeStreamCM(FakeMessage()), FakeStreamCM(FakeMessage())])
        provider.chat("first", session_id="sess-1")
        provider.chat("unrelated", session_id="sess-2")
        assert len(client.messages.calls[1]["messages"]) == 1

    def test_resume_unknown_session_starts_fresh(self):
        provider, client = make_provider()
        resp = provider.chat("hello", session_id="ghost", resume=True)
        assert resp.is_error is False
        assert len(client.messages.calls[0]["messages"]) == 1


# ---------------------------------------------------------------------------
# Errors and retries
# ---------------------------------------------------------------------------

class TestErrors:
    def test_sdk_exception_returns_error_response(self):
        provider, _ = make_provider([RuntimeError("api blew up")])
        resp = provider.chat("prompt")
        assert resp.is_error is True
        assert "api blew up" in resp.content

    def test_retry_recovers_after_error(self):
        provider, client = make_provider(
            [RuntimeError("transient"), FakeStreamCM(FakeMessage(text="recovered"))])
        resp = provider.chat("prompt", max_retries=1, retry_backoff=[0])
        assert resp.is_error is False
        assert resp.content == "recovered"
        assert len(client.messages.calls) == 2

    def test_no_retry_by_default(self):
        provider, client = make_provider([RuntimeError("boom"), FakeStreamCM(FakeMessage())])
        resp = provider.chat("prompt")
        assert resp.is_error is True
        assert len(client.messages.calls) == 1


# ---------------------------------------------------------------------------
# Streamed-then-errored calls must not log billed output as $0
# (regression: on_delta emits/bills output, then a mid-stream error recorded a
#  ledger row with output_tokens=0 / cost=0 — billed-but-untracked spend).
# ---------------------------------------------------------------------------

class TestStreamedThenErroredBilling:
    def test_error_after_deltas_records_estimated_output_when_no_snapshot(self, monkeypatch):
        recorded = capture_ledger(monkeypatch)
        # 400 streamed chars -> ~100 output tokens via the char//4 floor.
        deltas = ["x" * 200, "y" * 200]
        provider, _ = make_provider(
            [ErrorAfterDeltasCM(deltas, RuntimeError("stream died"))], model="opus")

        chunks = []
        resp = provider.chat("prompt", on_delta=chunks.append)

        assert resp.is_error is True
        assert "stream died" in resp.content
        # The streamed (and billed) output must be reflected, not zero.
        assert resp.output_tokens == 400 // 4
        assert resp.total_cost_usd > 0
        # And exactly that response is what hit the ledger.
        assert len(recorded) == 1
        assert recorded[0].output_tokens == 400 // 4
        assert recorded[0].total_cost_usd > 0

    def test_error_during_stream_iteration_still_bills_streamed_output(self, monkeypatch):
        recorded = capture_ledger(monkeypatch)
        deltas = ["a" * 100, "b" * 100]  # 200 chars streamed before the raise
        provider, _ = make_provider(
            [ErrorAfterDeltasCM(deltas, RuntimeError("iter died"), raise_in="stream")],
            model="opus")

        resp = provider.chat("prompt", on_delta=lambda c: None)

        assert resp.is_error is True
        assert resp.output_tokens == 200 // 4
        assert resp.total_cost_usd > 0
        assert recorded and recorded[0].output_tokens == 200 // 4

    def test_error_prefers_sdk_partial_usage_snapshot(self, monkeypatch):
        recorded = capture_ledger(monkeypatch)
        # SDK snapshot reports exact billed partial usage: 1000 in / 500 out.
        usage = FakeUsage(input_tokens=1000, output_tokens=500)
        provider, _ = make_provider(
            [SnapshotStreamCM(["hello "], RuntimeError("boom"), usage)], model="opus")

        resp = provider.chat("prompt", on_delta=lambda c: None)

        assert resp.is_error is True
        # Exact snapshot tokens, not the char estimate.
        assert resp.input_tokens == 1000
        assert resp.output_tokens == 500
        # opus 4.8: $5/M in, $25/M out
        expected = (1000 * 5 + 500 * 25) / 1e6
        assert resp.total_cost_usd == pytest.approx(expected)
        assert recorded[0].output_tokens == 500

    def test_snapshot_used_even_without_on_delta(self, monkeypatch):
        # crystallize/expand may call without on_delta; the API still streams
        # and bills under the hood, and get_final_message() can still raise.
        recorded = capture_ledger(monkeypatch)
        usage = FakeUsage(input_tokens=800, output_tokens=250)
        provider, _ = make_provider(
            [SnapshotStreamCM([], RuntimeError("late failure"), usage)], model="opus")

        resp = provider.chat("prompt")  # no on_delta

        assert resp.is_error is True
        assert resp.output_tokens == 250
        assert resp.total_cost_usd > 0
        assert recorded[0].output_tokens == 250

    def test_error_char_estimate_includes_cache_prefix(self, monkeypatch):
        """GW3.2 review fix: with the substrate split, system_prompt is only the
        TAIL — the char-based fallback estimate must cover the FULL system text
        (prefix + tail), or an errored cached call under-records input by the
        entire substrate (the 'untracked money' class)."""
        recorded = capture_ledger(monkeypatch)
        deltas = ["x" * 400]
        provider, _ = make_provider(
            [ErrorAfterDeltasCM(deltas, RuntimeError("iter died"), raise_in="stream")],
            model="opus")

        resp = provider.chat("p" * 400, system_prompt="t" * 400,
                             cache_prefix="s" * 4000, on_delta=lambda c: None)

        assert resp.is_error is True
        # prompt(400) + prefix(4000) + "\n\n"(2) + tail(400) chars // 4
        assert resp.input_tokens == (400 + 4000 + 2 + 400) // 4
        assert recorded[0].input_tokens == (400 + 4000 + 2 + 400) // 4

    def test_error_before_any_stream_still_records_zero(self, monkeypatch):
        # stream() raising before anything streamed => nothing billed => 0 is
        # correct (no snapshot, no streamed text).
        recorded = capture_ledger(monkeypatch)
        provider, _ = make_provider([RuntimeError("connect failed")], model="opus")

        resp = provider.chat("prompt", on_delta=lambda c: None)

        assert resp.is_error is True
        assert resp.output_tokens == 0
        assert resp.total_cost_usd == 0.0
        assert recorded[0].output_tokens == 0


# ---------------------------------------------------------------------------
# Ledger effort threading (record_ai_call must receive the provider's
# configured effort, on both the success path and the error path).
# ---------------------------------------------------------------------------

def capture_ledger_kwargs(monkeypatch):
    """Patch the ledger sink and return a dict of the kwargs from the last
    (or only) recorded call, including ``effort``."""
    captured = {}

    def _spy(*, response, **kwargs):
        captured.update(kwargs)
        captured["response"] = response
        return "ledger-id"

    monkeypatch.setattr("app.services.ledger.record_ai_call", _spy)
    return captured


class TestLedgerEffort:
    def test_effort_recorded_on_success_path(self, monkeypatch):
        captured = capture_ledger_kwargs(monkeypatch)
        provider, _ = make_provider(effort="max")
        provider.chat("prompt")
        assert captured["effort"] == "max"

    def test_effort_recorded_on_error_path(self, monkeypatch):
        captured = capture_ledger_kwargs(monkeypatch)
        provider, _ = make_provider([RuntimeError("boom")], effort="max")
        provider.chat("prompt")
        assert captured["effort"] == "max"


# ---------------------------------------------------------------------------
# Ledger fidelity with cache_prefix (GW3.2 Component 1b safeguard) — wiring the
# substrate into cache_prefix must NOT drop it from the ledger's stored
# system_prompt: the ledger records the FULL system text (prefix + tail).
# ---------------------------------------------------------------------------

class TestLedgerFullSystemWithCachePrefix:
    def test_ledger_records_full_system_when_cache_prefix_set(self, monkeypatch):
        captured = capture_ledger_kwargs(monkeypatch)
        provider, _ = make_provider()
        provider.chat("p", system_prompt="TAIL", cache_prefix="SUBSTRATE")
        assert captured["system_prompt"] == "SUBSTRATE\n\nTAIL"

    def test_ledger_records_bare_system_when_no_cache_prefix(self, monkeypatch):
        # Unchanged behaviour: no cache_prefix -> system_prompt recorded as-is.
        captured = capture_ledger_kwargs(monkeypatch)
        provider, _ = make_provider()
        provider.chat("p", system_prompt="S")
        assert captured["system_prompt"] == "S"

    def test_ledger_records_full_system_on_error_path_too(self, monkeypatch):
        captured = capture_ledger_kwargs(monkeypatch)
        provider, _ = make_provider([RuntimeError("boom")])
        provider.chat("p", system_prompt="TAIL", cache_prefix="SUBSTRATE")
        assert captured["system_prompt"] == "SUBSTRATE\n\nTAIL"


# ---------------------------------------------------------------------------
# Streaming callback
# ---------------------------------------------------------------------------

class TestStreaming:
    def test_on_delta_receives_chunks(self):
        msg = FakeMessage(text="one two three")
        provider, _ = make_provider([FakeStreamCM(msg, deltas=["one ", "two ", "three"])])
        chunks = []
        resp = provider.chat("prompt", on_delta=chunks.append)
        assert chunks == ["one ", "two ", "three"]
        assert resp.content == "one two three"


# ---------------------------------------------------------------------------
# JSON extraction parity
# ---------------------------------------------------------------------------

class TestExtractJson:
    def test_extract_json_matches_cli_provider(self):
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        text = 'Here you go:\n```json\n{"a": 1}\n```'
        assert AnthropicSdkProvider.extract_json(text) == ClaudeCliProvider.extract_json(text)


# ---------------------------------------------------------------------------
# Provider factory + config flag
# ---------------------------------------------------------------------------

class TestFactory:
    def test_factory_returns_cli_provider_when_flag_cli(self, monkeypatch):
        from app.core.config import settings
        from app.services.provider_factory import get_provider
        monkeypatch.setattr(settings, "AI_PROVIDER", "cli")
        provider = get_provider(model="opus", effort="high")
        assert isinstance(provider, ClaudeCliProvider)

    def test_factory_returns_sdk_provider_when_flag_sdk(self, monkeypatch):
        from app.core.config import settings
        from app.services.provider_factory import get_provider
        from app.services.anthropic_sdk_provider import AnthropicSdkProvider
        monkeypatch.setattr(settings, "AI_PROVIDER", "sdk")
        monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
        provider = get_provider(model="sonnet", effort="high")
        assert isinstance(provider, AnthropicSdkProvider)
        assert provider.model == "sonnet"

    def test_factory_falls_back_to_cli_when_sdk_has_no_credentials(self, monkeypatch):
        from app.core.config import settings
        from app.services.provider_factory import get_provider
        monkeypatch.setattr(settings, "AI_PROVIDER", "sdk")
        monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", None)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        provider = get_provider(model="opus", effort="high")
        assert isinstance(provider, ClaudeCliProvider)

    def test_factory_passes_timeout_to_cli_provider(self, monkeypatch):
        from app.core.config import settings
        from app.services.provider_factory import get_provider
        monkeypatch.setattr(settings, "AI_PROVIDER", "cli")
        provider = get_provider(model="sonnet", effort="high", timeout=120)
        assert provider.timeout == 120


# ---------------------------------------------------------------------------
# Provider signature parity (GW3.2 review fix): every kwarg the SDK provider
# accepts, the CLI rollback provider must also accept — call sites are written
# against the SDK signature, and a missing parity param only detonates the day
# someone flips AI_PROVIDER=cli (or the key goes missing and the factory falls
# back). This structural test replaces per-param one-offs.
# ---------------------------------------------------------------------------


def test_cli_provider_accepts_every_sdk_chat_param():
    import inspect
    from app.services.anthropic_sdk_provider import AnthropicSdkProvider
    sdk = set(inspect.signature(AnthropicSdkProvider.chat).parameters)
    cli = set(inspect.signature(ClaudeCliProvider.chat).parameters)
    missing = sdk - cli
    assert not missing, (
        f"ClaudeCliProvider.chat is missing SDK parity params: {missing} — "
        "add accept-and-ignore (or fold) params so the rollback path can't "
        "TypeError on production call sites.")

class TestUnusableReplies:
    """An HTTP 200 with no usable reply must not be delivered as an empty turn."""

    @pytest.mark.parametrize("stop", ["refusal", "schema_enforcement_failed"])
    def test_reported_as_error_and_still_billed(self, monkeypatch, stop):
        recorded = capture_ledger(monkeypatch)
        provider, _ = make_provider([FakeStreamCM(FakeMessage(text="", stop_reason=stop))])
        resp = provider.chat("prompt", workflow="table.editor")
        assert resp.is_error and resp.stop_reason == stop
        assert recorded[0].total_cost_usd > 0

    def test_refusal_reads_as_a_refusal_to_the_writer(self):
        from app.services.user_errors import to_user_message
        provider, _ = make_provider([FakeStreamCM(FakeMessage(text="", stop_reason="refusal"))])
        resp = provider.chat("prompt")
        assert "declined" in to_user_message(RuntimeError(resp.content))

    def test_truncated_prose_is_still_delivered(self):
        provider, _ = make_provider(
            [FakeStreamCM(FakeMessage(text="Half a thou", stop_reason="max_tokens"))])
        resp = provider.chat("prompt")
        assert not resp.is_error and resp.content == "Half a thou"


class TestCancellation:
    def test_cancel_mid_stream_stops_and_bills_what_streamed(self, monkeypatch):
        import contextvars
        import threading
        from app.services import cancellation

        recorded = capture_ledger(monkeypatch)
        flag = threading.Event()
        seen = []

        def on_delta(text):
            seen.append(text)
            flag.set()  # the writer presses Cancel after the first words

        provider, client = make_provider(
            [SnapshotStreamCM(["one ", "two ", "three"], None,
                              FakeUsage(input_tokens=1000, output_tokens=7))],
            )

        def run():
            cancellation.bind(flag)
            with pytest.raises(cancellation.JobCanceled):
                provider.chat("prompt", on_delta=on_delta, max_retries=3)

        contextvars.copy_context().run(run)
        assert seen == ["one "]
        assert len(client.messages.calls) == 1  # a cancel is never retried
        assert recorded[0].is_error and recorded[0].output_tokens == 7


def test_providers_share_one_sdk_client():
    from app.services.anthropic_sdk_provider import AnthropicSdkProvider
    a = AnthropicSdkProvider(model="opus")._get_client()
    assert AnthropicSdkProvider(model="haiku")._get_client() is a
    assert AnthropicSdkProvider(model="opus", timeout=5)._get_client() is not a
