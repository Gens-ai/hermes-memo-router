"""The gateway trigger: who may fire it, and whose "yes" counts.

These are the three things catalog review caught at 46e78a19, written as
tests so they cannot come back:

1. the flow ran on `pre_gateway_dispatch`, which fires BEFORE gateway auth,
   so an unapproved stranger's "memo" spent the owner's model calls
2. pending confirmations were keyed per chat, so one group member could
   confirm or cancel another member's memo
3. the keyword matched inside `/memo <text>`, swallowing the registered
   slash command before the gateway could dispatch it

    python3 -m pytest tests/test_admission_watch.py -q
    # or, without pytest:
    python3 tests/test_admission_watch.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _bootstrap import import_submodule  # noqa: E402

make_hook = import_submodule("hooks.admission_watch").make_admission_watch_hook
PendingStore = import_submodule("pending_store").PendingStore


class FakeBackend:
    """Enough backend to drive the hook, with every write recorded."""

    def __init__(self):
        self.filed: list[tuple[str, str]] = []

    def needs_setup(self):
        return False

    def list_categories(self):
        return ["fishing-spots", "bookmarks"]

    def preview(self, category):
        return f"~/notes/{category}.md"


def _store():
    return PendingStore(Path(tempfile.mkdtemp(prefix="memo-router-admission-")), ttl_seconds=300)


def _hook(backend=None, filed=None, classified="fishing-spots"):
    """The hook with its LLM calls stubbed and its filing recorded."""
    backend = backend or FakeBackend()
    filed = filed if filed is not None else []

    classify_mod = import_submodule("classify")
    classify_mod.classify = lambda *a, **kw: [  # type: ignore[assignment]
        {"text": a[1] if len(a) > 1 else "", "category": classified, "confidence": 1.0}
    ]
    classify_mod.is_memo_intent = lambda *a, **kw: True  # type: ignore[assignment]
    watch = import_submodule("hooks.admission_watch")
    watch.classify = classify_mod.classify  # type: ignore[attr-defined]
    watch.is_memo_intent = classify_mod.is_memo_intent  # type: ignore[attr-defined]

    def route_memo(args, **kw):
        filed.append((args.get("category"), args.get("text")))
        return json.dumps({
            "success": True,
            "filed": [{"category": args.get("category"), "destination": "~/notes/x.md",
                       "ok": True, "error": None, "new_destination": False}],
        })

    return make_hook("memo", _store(), object(), lambda: backend, route_memo), filed


def _call(hook, text, user_id="owner", session_key="telegram:chat-1"):
    source = {"user_id": user_id, "chat_id": "chat-1"}
    return asyncio.run(hook(session_key=session_key, platform="telegram",
                            source=source, message_id="m1", text=text))


def test_a_slash_command_is_left_to_the_gateway():
    """`/memo ...` contains the keyword; the registered command must still run."""
    hook, filed = _hook()
    assert _call(hook, "/memo the gravel bar below the second bridge") is None
    assert filed == []


def test_a_message_with_no_sender_cannot_trigger_or_confirm():
    """No identifiable sender means no pending state and no model spend."""
    hook, filed = _hook()
    source_without_user = {"chat_id": "chat-1"}
    out = asyncio.run(hook(session_key="telegram:chat-1", platform="telegram",
                           source=source_without_user, message_id="m1",
                           text="memo - the gravel bar"))
    assert out is None
    assert filed == []


def test_the_keyword_asks_before_filing_and_shows_the_destination():
    hook, filed = _hook()
    out = _call(hook, "memo - the gravel bar below the second bridge")
    assert out and out["action"] == "handled"
    assert "fishing-spots" in out["reply"] and "~/notes/fishing-spots.md" in out["reply"]
    assert filed == [], "nothing may be written before the user confirms"


def test_yes_from_the_author_files_it():
    hook, filed = _hook()
    _call(hook, "memo - the gravel bar below the second bridge")
    out = _call(hook, "yes")
    assert out and out["action"] == "handled"
    assert out["reply"].startswith("Filed under")
    assert len(filed) == 1 and filed[0][0] == "fishing-spots"


def test_another_group_member_cannot_confirm_someone_elses_memo():
    """The pending key carries the sender, not just the chat."""
    hook, filed = _hook()
    _call(hook, "memo - the gravel bar below the second bridge", user_id="owner")
    out = _call(hook, "yes", user_id="stranger")     # same chat, different person
    assert out is None, "a bystander's 'yes' must not be treated as an answer"
    assert filed == [], "and must not file the other person's memo"
    # The author's own confirmation still works afterwards.
    assert _call(hook, "yes", user_id="owner")["action"] == "handled"
    assert len(filed) == 1


def test_another_group_member_cannot_cancel_someone_elses_memo():
    hook, filed = _hook()
    _call(hook, "memo - the gravel bar below the second bridge", user_id="owner")
    assert _call(hook, "no", user_id="stranger") is None
    assert _call(hook, "yes", user_id="owner")["action"] == "handled"
    assert len(filed) == 1


def test_no_declines_without_writing():
    hook, filed = _hook()
    _call(hook, "memo - the gravel bar")
    out = _call(hook, "no")
    assert out and "not filed" in out["reply"].lower()
    assert filed == []


def test_a_category_reply_overrides_and_files_immediately():
    hook, filed = _hook()
    _call(hook, "memo - https://example.com for later")
    out = _call(hook, "bookmarks")
    assert out and out["action"] == "handled"
    assert filed and filed[0][0] == "bookmarks"


def test_an_unrelated_reply_drops_the_prompt_and_runs_a_normal_turn():
    hook, filed = _hook()
    _call(hook, "memo - the gravel bar")
    assert _call(hook, "actually what time is sunset tomorrow?") is None
    assert filed == []


def test_an_unconfigured_backend_answers_instead_of_filing():
    class Unconfigured(FakeBackend):
        def needs_setup(self):
            return True

    hook, filed = _hook(backend=Unconfigured())
    out = _call(hook, "memo - the gravel bar")
    assert out and "base_dir" in out["reply"]
    assert filed == []


def test_the_hook_fails_open_on_an_internal_error():
    """A bug in here must never blackhole a profile's traffic."""
    class Exploding(FakeBackend):
        def list_categories(self):
            raise RuntimeError("boom")

        def preview(self, category):
            raise RuntimeError("boom")

    hook, filed = _hook(backend=Exploding())
    assert _call(hook, "memo - the gravel bar") is None
    assert filed == []


def test_no_keyword_is_not_our_business():
    hook, filed = _hook()
    assert _call(hook, "what's the weather like tomorrow?") is None
    assert filed == []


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
