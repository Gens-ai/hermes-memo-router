"""memo-router: classify memos (voice or text) and file them into the
user's existing notes system via a pluggable backend.

See README.md for the design rationale.
"""

from __future__ import annotations

import logging

from .backends.registry import get_backend
from .hooks.memo_watch import make_memo_watch_hook
from .tools.memo_route import make_memo_route_handler
from .schemas.memo_route import MEMO_ROUTE

logger = logging.getLogger(__name__)


def register(ctx) -> None:
    backend_name = ctx.get_config("backend", "local_markdown")
    backend_config = ctx.get_config("backend_config", {}) or {}
    keyword = ctx.get_config("keyword", "memo")
    implicit_confidence_threshold = float(ctx.get_config("implicit_confidence_threshold", 0.85))
    implicit_enabled = bool(ctx.get_config("implicit_enabled", True))
    implicit_keyword_only = bool(ctx.get_config("implicit_keyword_only", False))

    def _get_backend():
        return get_backend(backend_name, backend_config)

    memo_route_handler = make_memo_route_handler(ctx, _get_backend)

    ctx.register_tool(
        name="memo_route",
        toolset="memo-router",
        schema=MEMO_ROUTE,
        handler=memo_route_handler,
    )

    def _memo_command(raw_args: str) -> str:
        text = raw_args.strip()
        if not text:
            return "Usage: /memo <text>"
        import json as _json
        result = _json.loads(memo_route_handler({"text": text}))
        if not result.get("success"):
            return f"Couldn't file that: {result.get('error', 'unknown error')}"
        lines = [f"- {f['category']} -> {f['destination']}" for f in result["filed"]]
        return "Filed:\n" + "\n".join(lines)

    ctx.register_command(
        name="memo",
        handler=_memo_command,
        description="Classify and file text as a memo (manual/demo entrypoint).",
        args_hint="<text>",
    )

    # The plugin's only hook. No gateway-inbound hook is registered, so it
    # cannot consume, drop or rewrite a message, and nothing runs before the
    # gateway has authorized the sender. See hooks/memo_watch.py for why the
    # two earlier gateway-side designs were wrong.
    ctx.register_hook(
        "pre_llm_call",
        make_memo_watch_hook(
            ctx,
            _get_backend,
            keyword=keyword,
            confidence_threshold=implicit_confidence_threshold,
            implicit_enabled=implicit_enabled,
            implicit_keyword_only=implicit_keyword_only,
        ),
    )

    try:
        from pathlib import Path as _Path
        skill_path = _Path(__file__).parent / "skills" / "memo-router-routing" / "SKILL.md"
        ctx.register_skill(
            "memo-router-routing",
            skill_path,
            description="Category discovery + backend-registry guidance for memo_route.",
        )
    except Exception:
        logger.warning("memo-router: could not register bundled skill", exc_info=True)

    logger.info("memo-router registered (backend=%s, keyword=%s)", backend_name, keyword)
