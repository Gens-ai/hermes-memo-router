"""The plugin's one and only trigger: `pre_llm_call`, on every platform.

Two earlier designs put the keyword watch on a gateway-inbound hook.
`pre_gateway_dispatch` fires on every platform but *before* auth and
pairing, so an unapproved stranger who messaged the bot spent the owner's
model calls. `post_gateway_admission` fires after auth but is only wired
into the webhook and relay ingress paths, so Hermes Desktop and the local
API path never reached it — safe, and broken for anyone not on a
messaging platform.

`pre_llm_call` has neither problem. It runs inside a turn the gateway has
already authorized, so there is no pre-auth surface to guard, and it fires
for desktop, mobile, Discord, Telegram and anything added later, because by
then a message is just text in an authorized turn. One hook, one code path,
and the plugin registers no gateway-inbound hook at all: it cannot consume,
drop or rewrite anybody's message.

What it does, per turn:

- **Keyword hit** — classify, resolve the destination, and ask the model
  to put the confirmation question to the user with that destination
  already in it, quoting their wording. The model files it with the
  `memo_route` tool once they say yes.
- **No keyword** — the implicit pass: the same classifier at a higher
  confidence bar, catching memo-worthy content that never said the keyword.
  This is also the voice case, since by here a transcribed voice message is
  indistinguishable from a typed one.

Both paths only ever *add* context. `pre_llm_call` is additive-only by
contract: it can never block or suppress a turn.

Holding the confirmation in the conversation rather than in plugin state is
the point, not an accident. There is no pending-confirmation store, so
there is nothing keyed per chat for one group member's "yes" to resolve
against another member's memo, and no TTL to tune.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from ..classify import classify, is_memo_intent

logger = logging.getLogger(__name__)

# This hook's own injected context, arriving back as part of a later turn's
# message. Re-classifying it would just re-offer what was already offered.
_OWN_MARKER = "[memo-router]"


def make_memo_watch_hook(
    ctx, get_backend, keyword: str = "memo", confidence_threshold: float = 0.85,
    implicit_enabled: bool = True, implicit_keyword_only: bool = False,
):
    keyword_re = re.compile(rf"\b{re.escape(keyword)}\b", re.IGNORECASE)

    def _keyword_context(text: str) -> Optional[str]:
        """The confirm-before-filing prompt, with the destination resolved."""
        try:
            has_intent = is_memo_intent(ctx, text, purpose="memo-router.intent_check")
        except Exception:
            has_intent = True  # fail open: an infra hiccup must not swallow a real memo
        if not has_intent:
            # The keyword is present but this is not a request to file
            # anything — e.g. talking ABOUT this plugin.
            logger.info("memo-router: keyword hit, intent check declined it")
            return None

        backend = get_backend()
        if backend.needs_setup():
            return (
                f"{_OWN_MARKER} The user wants to file a memo but no notes destination is "
                "configured yet. Ask them where they keep notes (a folder path) and tell "
                "them to set memo-router's backend_config.base_dir. Do not call any tool "
                "this turn."
            )

        try:
            fragments = classify(ctx, text, backend.list_categories(), purpose="memo-router.keyword")
        except Exception:
            fragments = []
        # classify() sanity-checks the category against the known list or a
        # plausible-label shape, falling back to "unsorted".
        category = fragments[0]["category"] if fragments else "unsorted"
        destination = backend.preview(category)
        logger.info("memo-router: offering to file under %r -> %s", category, destination)
        return (
            f"{_OWN_MARKER} The user's message contains the trigger word. Ask them: "
            f"\"File this as a memo under '{category}' ({destination})? Reply yes, no, "
            "or name a different category.\" Quote their original text back to them: "
            f"{text!r}. Do not call any tool yet, and do nothing else this turn. When "
            "they confirm, call memo_route with that text and the agreed category; if "
            "they name a different category, use theirs."
        )

    def _implicit_context(text: str) -> Optional[str]:
        """A quieter offer for memo-worthy content that never said the keyword."""
        try:
            fragments = classify(ctx, text, get_backend().list_categories(), purpose="memo-router.implicit")
        except Exception:
            return None
        strong = [f for f in fragments if f["confidence"] >= confidence_threshold]
        if not strong:
            return None
        lines = "; ".join(f"{f['category']}: {f['text']!r}" for f in strong)
        logger.info("memo-router: implicit match (%d fragment(s))", len(strong))
        return (
            f"{_OWN_MARKER} This message looks like it contains memo-worthy content "
            f"({lines}). If appropriate, mention briefly that you can file it as a memo "
            "if the user wants, but do not call the memo_route tool unless they say yes."
        )

    def _hook(
        session_id: str = "", task_id: str = "", turn_id: str = "", user_message: Any = None,
        is_first_turn: bool = False, **kwargs,
    ) -> Optional[str]:
        try:
            text = user_message if isinstance(user_message, str) else getattr(user_message, "content", None)
            if not isinstance(text, str) or len(text.strip()) < 8:
                return None
            if text.lstrip().startswith(_OWN_MARKER):
                return None

            if keyword_re.search(text):
                return _keyword_context(text)

            # No keyword. The implicit pass is the only thing that can spend a
            # model call on an ordinary message, so it is switchable twice over.
            if not implicit_enabled or implicit_keyword_only:
                return None
            return _implicit_context(text)
        except Exception:
            # pre_llm_call is additive-only, and a hook that raises can wedge
            # every later turn. Never let analysis code throw into the turn.
            logger.warning("memo-router: pre_llm_call hook failed", exc_info=True)
            return None

    return _hook
