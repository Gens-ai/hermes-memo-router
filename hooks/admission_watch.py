"""post_gateway_admission hook: catch the keyword on an ADMITTED message.

This runs after the gateway has authorized the sender, admitted the bot,
and dispatched slash commands — so an unapproved stranger who DMs the bot
"memo" never reaches it, and never costs the owner a model call or a write
to the pending store. The earlier `pre_gateway_dispatch` version of this
flow fired *before* auth and had exactly that hole.

The hook consumes the message (`{"action": "handled", "reply": ...}`) and
answers on the gateway's own reply path, so the confirmation round trip
never starts an agent turn: no model call to ask the question, and the
filing is done by calling the backend directly once the user says yes.
Returning anything else lets the ordinary turn proceed, which is also the
failure mode for every error in here — the host treats this hook as
fail-open, and a memo is never worth blackholing someone's traffic for.

Pending confirmations are keyed per SENDER, not per chat, so in a group
one member's "yes" cannot confirm or cancel another member's memo.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Optional

from ..classify import classify, is_memo_intent, looks_like_category

_YES_RE = re.compile(r"^\s*(y|yes|yeah|yep|sure|do it)\s*[.!]?\s*$", re.IGNORECASE)
_NO_RE = re.compile(r"^\s*(n|no|nope|nah|cancel|skip)\s*[.!]?\s*$", re.IGNORECASE)


def _handled(reply: str) -> dict:
    return {"action": "handled", "reply": reply}


def _sender_key(session_key: Any, source: Any) -> Optional[str]:
    """Identify the person, not just the room.

    `session_key` is the conversation; two members of a group share it. The
    pending confirmation belongs to whoever typed the memo, so the sender's
    id is part of the key and a message without one is not eligible to
    answer a pending prompt at all.
    """
    if not isinstance(session_key, str) or not session_key.strip():
        return None
    user_id = None
    if isinstance(source, Mapping):
        user_id = source.get("user_id") or source.get("item_user_id")
    elif source is not None:
        user_id = getattr(source, "user_id", None)
    if user_id is None or str(user_id).strip() == "":
        return None
    return f"{session_key}|{user_id}"


def make_admission_watch_hook(keyword: str, pending_store, ctx, get_backend, route_memo):
    keyword_re = re.compile(rf"\b{re.escape(keyword)}\b", re.IGNORECASE)

    def _file(memo_text: str, category: str) -> str:
        """File through the memo_route handler, not the backend directly.

        The handler is where the filing boilerplate gets stripped and where
        the unconfigured-backend path is answered, so going around it would
        give the gateway flow a second, drifting copy of both.
        """
        try:
            result = json.loads(route_memo({"text": memo_text, "category": category}))
        except Exception as exc:
            return f"Couldn't file that memo: {exc}"
        if not result.get("success"):
            filed = result.get("filed") or []
            error = result.get("error") or next(
                (f.get("error") for f in filed if f.get("error")), "unknown error"
            )
            return f"Couldn't file that memo: {error}"
        lines = [f"{f['category']} → {f['destination']}" for f in result.get("filed", [])]
        return ("Filed under " + "; ".join(lines)) if lines else "Filed."

    async def _hook(
        session_key: str = "", platform: str = "", source: Any = None,
        message_id: Any = None, text: str = "", **kwargs,
    ) -> Optional[dict]:
        try:
            if not isinstance(text, str) or not text.strip():
                return None
            # A slash command is the gateway's to dispatch, not ours: the
            # keyword matches inside `/memo <text>`, which would otherwise
            # swallow the registered command before it ever ran.
            if text.lstrip().startswith("/"):
                return None

            key = _sender_key(session_key, source)
            if key is None:
                return None

            pending = pending_store.peek(key)
            if pending is not None:
                memo_text = pending.get("text") if isinstance(pending, dict) else None
                category = pending.get("category") if isinstance(pending, dict) else None
                if not memo_text or not category:
                    pending_store.pop(key)
                    return None

                if _YES_RE.match(text):
                    pending_store.pop(key)
                    return _handled(_file(memo_text, category))
                if _NO_RE.match(text):
                    pending_store.pop(key)
                    return _handled("Okay, not filed.")
                if looks_like_category(text):
                    # A short, label-like reply is a category override, filed
                    # immediately so "fishing-spots" or "ideas" both just work.
                    pending_store.pop(key)
                    return _handled(_file(memo_text, text.strip()))
                # Not an answer to the prompt — an unrelated message or a new
                # topic. Drop the confirmation and let this be a normal turn
                # rather than misfiling a sentence as a category name.
                pending_store.pop(key)
                return None

            if not keyword_re.search(text):
                return None

            try:
                has_intent = is_memo_intent(ctx, text, purpose="memo-router.intent_check")
            except Exception:
                has_intent = True  # fail open: an infra hiccup must not swallow a real memo
            if not has_intent:
                # The keyword is present but this is not a request to file
                # anything — e.g. talking ABOUT this plugin. Normal turn.
                return None

            backend = get_backend()
            if backend.needs_setup():
                return _handled(
                    "I can file that as a memo, but no notes destination is configured yet. "
                    "Set memo-router's backend_config.base_dir to wherever you keep notes."
                )

            try:
                fragments = classify(ctx, text, backend.list_categories(), purpose="memo-router.keyword_watch")
            except Exception:
                fragments = []
            # classify() sanity-checks the category against the known list or a
            # plausible-label shape, falling back to "unsorted".
            category = fragments[0]["category"] if fragments else "unsorted"
            destination = backend.preview(category)

            pending_store.set(key, {"text": text, "category": category})
            return _handled(
                f"File this as a memo under '{category}' ({destination})? "
                "Reply yes, no, or name a different category."
            )
        except Exception:
            # Fail open, per the hook's contract: the message proceeds to the
            # agent rather than being lost to a bug in here.
            return None

    return _hook
