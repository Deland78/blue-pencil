"""Tests for ClaudeCliProvider parameter building and chat behavior."""

import json

import pytest
from unittest.mock import patch, MagicMock

from app.services.claude_cli_provider import ClaudeCliProvider


class TestBuildArgs:
    """Tests for _build_args() argument construction."""

    def test_base_args(self):
        provider = ClaudeCliProvider(model="opus", effort="high")
        args = provider._build_args()
        assert "claude" in args
        assert "-p" in args
        assert "--output-format" in args
        idx = args.index("--output-format")
        assert args[idx + 1] == "json"
        assert "--dangerously-skip-permissions" in args
        assert "--no-chrome" in args
        assert "--model" in args
        assert "opus" in args
        assert "--effort" in args
        assert "high" in args
        assert args[-1] == "-"

    def test_base_args_no_workspace(self):
        """The workspace param was removed; verify it doesn't appear."""
        provider = ClaudeCliProvider(model="opus", effort="high")
        # workspace should not be an __init__ parameter anymore
        assert not hasattr(provider, "workspace")

    def test_session_id_first_call(self):
        """First call (resume=False) uses --session-id."""
        provider = ClaudeCliProvider()
        args = provider._build_args(session_id="abc-123")
        assert "--session-id" in args
        assert "abc-123" in args
        assert "--resume" not in args

    def test_session_id_resume_call(self):
        """Subsequent call (resume=True) uses --resume instead of --session-id."""
        provider = ClaudeCliProvider()
        args = provider._build_args(session_id="abc-123", resume=True)
        assert "--resume" in args
        assert "abc-123" in args
        assert "--session-id" not in args

    def test_session_id_resume_without_session_id_ignored(self):
        """resume=True with no session_id has no effect."""
        provider = ClaudeCliProvider()
        args = provider._build_args(resume=True)
        assert "--resume" not in args
        assert "--session-id" not in args

    def test_session_id_omitted_when_none(self):
        provider = ClaudeCliProvider()
        args = provider._build_args()
        assert "--session-id" not in args
        assert "--resume" not in args

    def test_allowed_tools_added(self):
        provider = ClaudeCliProvider()
        args = provider._build_args(allowed_tools=["WebSearch", "WebFetch"])
        assert "--tools" in args
        idx = args.index("--tools")
        assert args[idx + 1] == "WebSearch,WebFetch"

    def test_allowed_tools_empty_string(self):
        """Empty list produces --allowedTools "" to disable all tools."""
        provider = ClaudeCliProvider()
        args = provider._build_args(allowed_tools=[])
        assert "--tools" in args
        idx = args.index("--tools")
        assert args[idx + 1] == ""

    def test_allowed_tools_single(self):
        provider = ClaudeCliProvider()
        args = provider._build_args(allowed_tools=["WebSearch"])
        idx = args.index("--tools")
        assert args[idx + 1] == "WebSearch"

    def test_max_turns_added(self):
        provider = ClaudeCliProvider()
        args = provider._build_args(max_turns=5)
        assert "--max-turns" in args
        idx = args.index("--max-turns")
        assert args[idx + 1] == "5"

    def test_max_turns_omitted_when_none(self):
        provider = ClaudeCliProvider()
        args = provider._build_args()
        assert "--max-turns" not in args

    def test_max_budget_usd_added(self):
        provider = ClaudeCliProvider()
        args = provider._build_args(max_budget_usd=2.50)
        assert "--max-budget-usd" in args
        idx = args.index("--max-budget-usd")
        assert args[idx + 1] == "2.5"

    def test_max_budget_usd_omitted_when_none(self):
        provider = ClaudeCliProvider()
        args = provider._build_args()
        assert "--max-budget-usd" not in args

    def test_system_prompt_added(self):
        provider = ClaudeCliProvider()
        args = provider._build_args(system_prompt="Be a writer")
        assert "--system-prompt" in args
        assert "Be a writer" in args

    def test_system_prompt_omitted_when_none(self):
        provider = ClaudeCliProvider()
        args = provider._build_args()
        assert "--system-prompt" not in args

    def test_all_params_combined(self):
        """All optional params can be used together."""
        provider = ClaudeCliProvider()
        args = provider._build_args(
            system_prompt="Write fiction",
            session_id="sess-1",
            allowed_tools=["WebSearch"],
            max_turns=3,
            max_budget_usd=1.0,
        )
        assert "--system-prompt" in args
        assert "--session-id" in args
        assert "--tools" in args
        assert "--max-turns" in args
        assert "--max-budget-usd" in args
        # stdin marker is always last
        assert args[-1] == "-"


class TestChat:
    """Tests for chat() method including session, tools, and retry logic."""

    def _make_success_stdout(self, result_text="hello"):
        return json.dumps({
            "result": result_text,
            "is_error": False,
            "session_id": "sess-abc",
            "usage": {"input_tokens": 100, "output_tokens": 50},
        })

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_cli_provider_accepts_ledger_kwargs(self, mock_run):
        """Interface parity: the factory may fall back to the CLI provider, so
        the review pipeline passes project_id/job_id AND on_delta
        unconditionally. The CLI provider must accept all of them without a
        TypeError (ids are threaded to the ledger; on_delta is accepted and
        ignored — a subprocess cannot stream deltas)."""
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        chunks = []
        resp = provider.chat(
            "test", project_id="p1", job_id="j1", workflow="review.letter",
            on_delta=chunks.append,
        )
        assert resp.is_error is False
        assert chunks == []  # accept-and-ignore: no streaming from the CLI
        # project_id/job_id are ledger metadata, never CLI flags
        call_args = mock_run.call_args[0][0]
        assert "p1" not in call_args
        assert "j1" not in call_args

    def test_chat_accepts_cache_prefix_param(self):
        """Signature parity with the SDK provider (GW3.2 Component 1a): chat()
        must accept a cache_prefix kwarg without raising TypeError."""
        import inspect
        assert "cache_prefix" in inspect.signature(ClaudeCliProvider.chat).parameters

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_folds_cache_prefix_into_system_prompt(self, mock_run):
        """GW3.2 review fix: call sites now pass system_prompt=TAIL (persona) and
        the whole per-project substrate (rules/canon/anchors) as cache_prefix.
        The CLI rollback path has no caching seam, so it must FOLD the prefix
        back into the system prompt — ignoring it would silently run every
        persona call with no substrate on AI_PROVIDER=cli (or the missing-key
        provider_factory fallback)."""
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test", system_prompt="TAIL", cache_prefix="SUBSTRATE")
        call_args = mock_run.call_args[0][0]
        idx = call_args.index("--system-prompt")
        assert call_args[idx + 1] == "SUBSTRATE\n\nTAIL"

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_cache_prefix_alone_becomes_the_system_prompt(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test", system_prompt=None, cache_prefix="SUBSTRATE")
        call_args = mock_run.call_args[0][0]
        idx = call_args.index("--system-prompt")
        assert call_args[idx + 1] == "SUBSTRATE"

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_passes_session_id(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test", session_id="my-session")
        call_args = mock_run.call_args[0][0]
        assert "--session-id" in call_args
        assert "my-session" in call_args

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_passes_resume_session(self, mock_run):
        """When resume=True, chat passes --resume instead of --session-id."""
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test", session_id="my-session", resume=True)
        call_args = mock_run.call_args[0][0]
        assert "--resume" in call_args
        assert "my-session" in call_args
        assert "--session-id" not in call_args

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_passes_allowed_tools(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test", allowed_tools=["WebSearch"])
        call_args = mock_run.call_args[0][0]
        assert "--tools" in call_args

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_passes_max_turns(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test", max_turns=5)
        call_args = mock_run.call_args[0][0]
        assert "--max-turns" in call_args
        assert "5" in call_args

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_passes_max_budget_usd(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test", max_budget_usd=2.50)
        call_args = mock_run.call_args[0][0]
        assert "--max-budget-usd" in call_args
        assert "2.5" in call_args

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_retry_on_error(self, mock_run):
        """Retries on non-zero exit code, succeeds on second attempt."""
        error_response = MagicMock(
            returncode=1, stdout="", stderr="rate limited"
        )
        success_response = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout("ok"),
            stderr="",
        )
        mock_run.side_effect = [error_response, success_response]
        provider = ClaudeCliProvider()
        result = provider.chat("test", max_retries=1, retry_backoff=[0])
        assert result.content == "ok"
        assert not result.is_error
        assert mock_run.call_count == 2

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_retry_exhausted(self, mock_run):
        """Returns error after all retries exhausted."""
        error_response = MagicMock(
            returncode=1, stdout="", stderr="persistent error"
        )
        mock_run.side_effect = [error_response, error_response, error_response]
        provider = ClaudeCliProvider()
        result = provider.chat("test", max_retries=2, retry_backoff=[0, 0])
        assert result.is_error
        assert "persistent error" in result.content
        assert mock_run.call_count == 3  # 1 initial + 2 retries

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_retry_preserves_session_id(self, mock_run):
        """Session ID is preserved across retries."""
        error_response = MagicMock(
            returncode=1, stdout="", stderr="transient error"
        )
        success_response = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout("ok"),
            stderr="",
        )
        mock_run.side_effect = [error_response, success_response]
        provider = ClaudeCliProvider()
        provider.chat("test", session_id="keep-me", max_retries=1, retry_backoff=[0])
        # Both calls should have the same session_id
        for call in mock_run.call_args_list:
            call_args = call[0][0]
            assert "--session-id" in call_args
            assert "keep-me" in call_args

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_no_retry_on_timeout(self, mock_run):
        """Timeout exceptions should not be retried."""
        import subprocess
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="claude", timeout=300)
        provider = ClaudeCliProvider()
        result = provider.chat("test", max_retries=2, retry_backoff=[0, 0])
        assert result.is_error
        assert "timed out" in result.content.lower()
        assert mock_run.call_count == 1

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_no_retry_on_not_found(self, mock_run):
        """FileNotFoundError should not be retried."""
        mock_run.side_effect = FileNotFoundError()
        provider = ClaudeCliProvider()
        result = provider.chat("test", max_retries=2, retry_backoff=[0, 0])
        assert result.is_error
        assert "not found" in result.content.lower()
        assert mock_run.call_count == 1

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_default_no_retries(self, mock_run):
        """Default max_retries=0 means no retries."""
        error_response = MagicMock(
            returncode=1, stdout="", stderr="error"
        )
        mock_run.return_value = error_response
        provider = ClaudeCliProvider()
        result = provider.chat("test")
        assert result.is_error
        assert mock_run.call_count == 1

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_chat_no_cwd_after_workspace_removal(self, mock_run):
        """After removing workspace, cwd should not be passed to subprocess."""
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        provider = ClaudeCliProvider()
        provider.chat("test")
        call_kwargs = mock_run.call_args[1]
        assert call_kwargs.get("cwd") is None


class TestLedgerEffort:
    """_record_ledger must thread the provider's configured effort through to
    record_ai_call, on every terminal branch of chat()."""

    def _make_success_stdout(self, result_text="hello"):
        return json.dumps({
            "result": result_text,
            "is_error": False,
            "session_id": "sess-abc",
            "usage": {"input_tokens": 100, "output_tokens": 50},
        })

    def _capture(self, monkeypatch):
        captured = {}

        def _spy(*, response, **kwargs):
            captured.update(kwargs)
            captured["response"] = response
            return "ledger-id"

        monkeypatch.setattr("app.services.ledger.record_ai_call", _spy)
        return captured

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_effort_recorded_on_success_path(self, mock_run, monkeypatch):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=self._make_success_stdout(),
            stderr="",
        )
        captured = self._capture(monkeypatch)
        provider = ClaudeCliProvider(effort="max")
        provider.chat("test")
        assert captured["effort"] == "max"

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_effort_recorded_on_timeout_path(self, mock_run, monkeypatch):
        import subprocess
        mock_run.side_effect = subprocess.TimeoutExpired(cmd="claude", timeout=300)
        captured = self._capture(monkeypatch)
        provider = ClaudeCliProvider(effort="max")
        provider.chat("test")
        assert captured["effort"] == "max"

    @patch("app.services.claude_cli_provider.subprocess.run")
    def test_effort_recorded_on_retry_exhausted_path(self, mock_run, monkeypatch):
        error_response = MagicMock(returncode=1, stdout="", stderr="persistent error")
        mock_run.side_effect = [error_response, error_response, error_response]
        captured = self._capture(monkeypatch)
        provider = ClaudeCliProvider(effort="max")
        provider.chat("test", max_retries=2, retry_backoff=[0, 0])
        assert captured["effort"] == "max"


class TestExtractJson:
    """Tests for static extract_json() method."""

    def test_direct_json(self):
        data = ClaudeCliProvider.extract_json('{"key": "value"}')
        assert data == {"key": "value"}

    def test_fenced_json(self):
        text = 'Here is the result:\n```json\n{"key": "value"}\n```'
        data = ClaudeCliProvider.extract_json(text)
        assert data == {"key": "value"}

    def test_embedded_json(self):
        text = 'Some text {"key": "value"} more text'
        data = ClaudeCliProvider.extract_json(text)
        assert data == {"key": "value"}

    def test_no_json_raises(self):
        with pytest.raises(ValueError):
            ClaudeCliProvider.extract_json("no json here")

    def test_nested_json(self):
        text = '{"outer": {"inner": "value"}}'
        data = ClaudeCliProvider.extract_json(text)
        assert data == {"outer": {"inner": "value"}}

    def test_json_with_array(self):
        text = '{"items": [1, 2, 3]}'
        data = ClaudeCliProvider.extract_json(text)
        assert data == {"items": [1, 2, 3]}


class TestParseResponse:
    """Tests for _parse_response() output parsing."""

    def test_parses_successful_response(self):
        provider = ClaudeCliProvider()
        stdout = json.dumps({
            "result": "hello world",
            "is_error": False,
            "session_id": "sess-123",
            "total_cost_usd": 0.05,
            "duration_ms": 1500,
            "num_turns": 1,
            "usage": {"input_tokens": 100, "output_tokens": 50},
        })
        resp = provider._parse_response(stdout)
        assert resp.content == "hello world"
        assert not resp.is_error
        assert resp.session_id == "sess-123"
        assert resp.total_cost_usd == 0.05
        assert resp.duration_ms == 1500
        assert resp.num_turns == 1
        assert resp.input_tokens == 100
        assert resp.output_tokens == 50

    def test_parses_error_response(self):
        provider = ClaudeCliProvider()
        stdout = json.dumps({
            "result": "Something went wrong",
            "is_error": True,
            "usage": {},
        })
        resp = provider._parse_response(stdout)
        assert resp.is_error
        assert "Something went wrong" in resp.content

    def test_handles_invalid_json(self):
        provider = ClaudeCliProvider()
        resp = provider._parse_response("not json at all")
        assert resp.is_error
