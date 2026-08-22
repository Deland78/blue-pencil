"""Tests for ClaudeCliProvider._build_args() with a nullable ``effort``.

GW3 Phase-5 introduced nullable effort routes (e.g. a haiku route seeded as
("haiku", None)). ``_build_args`` previously appended ``"--effort",
self.effort`` unconditionally, which put a literal ``None`` into the
subprocess argv when ``self.effort`` was None -> TypeError at run time. This
mirrors the guard already applied to the SDK provider
(``anthropic_sdk_provider.py``): only send ``--effort`` when it's truthy.

No subprocess spawns and no network calls here -- only ``_build_args()`` is
exercised, which is a pure function over the provider's attributes.
"""

from app.services.claude_cli_provider import ClaudeCliProvider


class TestBuildArgsEffort:
    """Tests for how _build_args() handles self.effort."""

    def test_none_effort_omits_flag_and_has_no_none_element(self):
        """effort=None must not add --effort, and must not put None in argv."""
        provider = ClaudeCliProvider(model="haiku", effort=None)
        args = provider._build_args()

        assert "--effort" not in args
        assert None not in args

    def test_explicit_effort_adds_flag_immediately_followed_by_value(self):
        """effort='xhigh' must add --effort followed immediately by 'xhigh'."""
        provider = ClaudeCliProvider(model="opus", effort="xhigh")
        args = provider._build_args()

        assert "--effort" in args
        idx = args.index("--effort")
        assert args[idx + 1] == "xhigh"
