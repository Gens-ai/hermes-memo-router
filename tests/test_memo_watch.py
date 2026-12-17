"""The single trigger: one `pre_llm_call` hook, both paths, every platform.

Catalog review of 46e78a19 raised three things about the old gateway-side
keyword watch: it ran before gateway auth, its pending confirmations were
keyed per chat so a bystander could answer someone else's, and it swallowed
`/memo`. All three are answered structurally here rather than guarded:

- this hook runs inside a turn the gateway already authorized, so there is
  no pre-auth path to reach it
- the confirmation lives in the conversation, so there is no shared pending
  state for one group member's "yes" to resolve against another's memo
- a slash command is dispatched without starting a turn, so `pre_llm_call`
  never sees `/memo`

    python3 -m pytest tests/test_memo_watch.py -q
    # or, without pytest:
    python3 tests/test_memo_watch.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _bootstrap import import_submodule  # noqa: E402

watch = import_submodule("hooks.memo_watch")


class FakeBackend:
    def __init__(self, configured=True):
        self.configured = configured

    def needs_setup(self):
        return not self.configured

    def list_categories(self):
        return ["fishing-spots", "bookmarks"]

    def preview(self, category):
        return f"~/notes/{category}.md"


def _hook(*, intent=True, category="fishing-spots", confidence=1.0, configured=True, **kw):
    """The hook with the two model calls stubbed, recording what was asked."""
    calls: list[str] = []

    def fake_classify(ctx, text, categories, purpose=""):
        calls.append(purpose)
        return [{"text": text, "category": category, "confidence": confidence}]

    def fake_intent(ctx, text, purpose=""):
        calls.append(purpose)
        return intent

    watch.classify = fake_classify          # type: ignore[assignment]
    watch.is_memo_intent = fake_intent      # type: ignore[assignment]
    hook = watch.make_memo_watch_hook(object(), lambda: FakeBackend(configured), **kw)
    return hook, calls


def _call(hook, text, platform="desktop"):
    return hook(session_id="s", task_id="t", turn_id="1", user_message=text,
                is_first_turn=False, platform=platform)


def test_the_keyword_asks_before_filing_and_names_the_destination():
    hook, _ = _hook()
    out = _call(hook, "memo - the gravel bar below the second bridge")
    assert out and "fishing-spots" in out and "~/notes/fishing-spots.md" in out
    assert "Reply yes, no, or name a different category" in out
    assert "Do not call any tool yet" in out
    # The user's own wording has to reach the model for filing.
    assert "gravel bar below the second bridge" in out


def test_the_keyword_path_runs_on_every_platform():
    """The whole point of this hook: no platform is special."""
    for platform in ("desktop", "local", "telegram", "discord", "api_server", "whatsapp", ""):
        hook, _ = _hook()
        out = _call(hook, "memo - the gravel bar below the second bridge", platform=platform)
        assert out, f"the keyword path must fire on platform={platform!r}"


def test_the_intent_check_can_decline_a_keyword_message():
    hook, calls = _hook(intent=False)
    assert _call(hook, "the memo router plugin keeps misfiring on me") is None
    assert "memo-router.intent_check" in calls
    assert "memo-router.keyword" not in calls, "a declined message must not pay for classification"


def test_an_unconfigured_backend_asks_for_setup_instead_of_filing():
    hook, _ = _hook(configured=False)
    out = _call(hook, "memo - the gravel bar below the second bridge")
    assert out and "backend_config.base_dir" in out
    assert "Do not call any tool" in out


def test_its_own_injected_context_is_not_reclassified():
    hook, calls = _hook()
    echoed = "[memo-router] This message looks like it contains memo-worthy content (x: 'y')."
    assert _call(hook, echoed) is None
    assert calls == [], "no model call may be spent on the plugin's own output"


def test_short_and_empty_messages_are_ignored():
    hook, calls = _hook()
    for text in ("", "   ", "memo", "ok", None, 12345):
        assert _call(hook, text) is None
    assert calls == []


def test_the_implicit_pass_offers_without_the_keyword():
    hook, calls = _hook()
    out = _call(hook, "the gravel bar below the second bridge was good today")
    assert out and "memo-worthy" in out
    assert "do not call the memo_route tool unless they say yes" in out
    assert calls == ["memo-router.implicit"]


def test_the_implicit_pass_stays_silent_below_the_threshold():
    hook, _ = _hook(confidence=0.4, confidence_threshold=0.85)
    assert _call(hook, "the gravel bar below the second bridge was good today") is None


def test_implicit_enabled_false_spends_nothing_on_ordinary_messages():
    hook, calls = _hook(implicit_enabled=False)
    assert _call(hook, "what time is sunset tomorrow?") is None
    assert calls == []


def test_implicit_keyword_only_skips_messages_without_the_keyword():
    hook, calls = _hook(implicit_keyword_only=True)
    assert _call(hook, "the gravel bar below the second bridge was good today") is None
    assert calls == []
    # ...and the keyword path still works, which is the setting's whole point.
    hook, calls = _hook(implicit_keyword_only=True)
    assert _call(hook, "memo - the gravel bar below the second bridge")
    assert "memo-router.keyword" in calls


def test_a_configured_keyword_replaces_the_default():
    hook, _ = _hook(keyword="jot")
    assert _call(hook, "jot - the gravel bar below the second bridge")
    hook, calls = _hook(keyword="jot", implicit_keyword_only=True)
    assert _call(hook, "memo - the gravel bar below the second bridge") is None


def test_the_hook_never_raises_into_the_turn():
    """A hook that throws can wedge every later turn.

    Both model calls failing is not silence: the intent check fails OPEN and
    classification falls back to `unsorted`, so a message that said the
    keyword still gets an offer. Losing a memo to a provider hiccup is worse
    than filing it somewhere plain.
    """
    def exploding(*a, **kw):
        raise RuntimeError("boom")

    watch.classify = exploding           # type: ignore[assignment]
    watch.is_memo_intent = exploding     # type: ignore[assignment]
    hook = watch.make_memo_watch_hook(object(), lambda: FakeBackend())

    keyword_out = _call(hook, "memo - the gravel bar below the second bridge")
    assert isinstance(keyword_out, str) and "unsorted" in keyword_out
    # An ordinary message has nothing to fall back to, so it stays quiet.
    assert _call(hook, "an ordinary message with no trigger word at all") is None


def test_a_backend_that_raises_does_not_reach_the_turn():
    class Exploding(FakeBackend):
        def needs_setup(self):
            raise RuntimeError("boom")

    watch.classify = lambda *a, **kw: []          # type: ignore[assignment]
    watch.is_memo_intent = lambda *a, **kw: True  # type: ignore[assignment]
    hook = watch.make_memo_watch_hook(object(), lambda: Exploding())
    assert _call(hook, "memo - the gravel bar below the second bridge") is None


def test_it_only_ever_returns_context_or_nothing():
    """pre_llm_call is additive-only: never a dict, never a veto."""
    hook, _ = _hook()
    for text in ("memo - the gravel bar below the second bridge",
                 "the gravel bar below the second bridge was good today"):
        out = _call(hook, text)
        assert out is None or isinstance(out, str)


if __name__ == "__main__":
    passed = failed = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            fn()
            passed += 1
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
