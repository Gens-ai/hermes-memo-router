"""Default v1 backend: plain markdown files in a user-configured directory.

Deliberately NOT opinionated about the user's topic taxonomy or note
format (see the README for the reasoning):

- Categories are DISCOVERED from whatever .md files already exist under
  base_dir, not a fixed enum shipped by the plugin.
- Note append format mirrors whatever that file's existing last lines
  look like (bullet, plain line, dated entry) instead of imposing a
  schema, unless the user set an explicit note_template override.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from .base import Backend, RouteResult
from ..path_guard import guard_write


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "unsorted"


_FOOTER_HINTS = ("above the line", "add entries", "add new entries", "keep this last")
_SEPARATORS = ("---", "***", "___")


def _is_separator_line(line: str) -> bool:
    """A horizontal rule CLOSES the entry above it; it is not a footer.

    Treating it as part of the trailing footer block put a new memo above
    the separator, i.e. inside the previous entry, where it read as one more
    field of that entry instead of a new item.
    """
    return line.strip() in _SEPARATORS


def _is_footer_line(line: str) -> bool:
    """A template's closing instruction, not one of its entries.

    Lists people keep by hand often end with a note to themselves — an
    italic "*Add entries above the line as you go.*", an HTML comment.
    Appending blindly puts the memo after it, which both ignores what the
    file asked for and makes the style guess read a footer as if it were an
    entry.
    """
    stripped = line.strip()
    if not stripped or _is_separator_line(stripped):
        return False
    if stripped.startswith("<!--"):
        return True
    lowered = stripped.lower()
    if any(hint in lowered for hint in _FOOTER_HINTS):
        return True
    # Wrapped in emphasis and not a bullet: "*note to self*", "_note_".
    return (
        len(stripped) > 2
        and not stripped.startswith(("- ", "* ", "+ "))
        and ((stripped.startswith("*") and stripped.endswith("*"))
             or (stripped.startswith("_") and stripped.endswith("_")))
    )


def _entry_lines(existing_text: str) -> List[str]:
    """Non-empty lines with the trailing footer and separators removed.

    Used only to pick the append STYLE, so both have to go: the last line
    that tells you how entries look is neither the footer nor the rule above
    it.
    """
    lines = [ln for ln in existing_text.splitlines() if ln.strip()]
    while lines and (_is_footer_line(lines[-1]) or _is_separator_line(lines[-1])):
        lines.pop()
    return lines


def _guess_line_style(existing_text: str) -> str:
    """Look at the last real entry in a file and guess how new entries
    should be appended. Falls back to a plain "- " bullet for an empty/new
    file, which is the most common markdown list style.

    Footer lines are skipped first: a file whose last line is "*Add entries
    above the line*" is still a bulleted list, and reading that line as the
    pattern produced unbulleted memos stuck under the footer.
    """
    lines = _entry_lines(existing_text)
    if not lines:
        return "- {text}"
    last = lines[-1]
    if last.lstrip().startswith(("- ", "* ", "+ ")):
        prefix = last[: len(last) - len(last.lstrip())]
        bullet = last.lstrip()[0]
        return f"{prefix}{bullet} " + "{text}"
    if re.match(r"^\d+\.\s", last.lstrip()):
        return "{text}"  # numbered lists are awkward to append to safely; just append the raw line
    if last.lstrip().startswith("#"):
        # A heading-structured file (## Entry / - **Field:** ...). Bulleting
        # the memo keeps it readable without inventing a heading for it.
        return "- {text}"
    return "{text}"


def _insert_with_footer(existing: str, line: str) -> str:
    """`existing` with `line` added, placed ABOVE any trailing footer block."""
    if not existing.strip():
        return line + "\n"
    kept = existing.splitlines()
    tail: List[str] = []
    # Peel the trailing footer block (and the blank lines around it) off the end.
    while kept:
        candidate = kept[-1]
        if not candidate.strip() or _is_footer_line(candidate):
            tail.insert(0, kept.pop())
            continue
        break
    if not tail:
        return existing + ("" if existing.endswith("\n") else "\n") + line + "\n"
    body = "\n".join(kept)
    return body + "\n" + line + "\n" + "\n".join(tail) + "\n"


class LocalMarkdownBackend(Backend):
    name = "local_markdown"

    def __init__(self, config: dict):
        self.config = config or {}
        base_dir = self.config.get("base_dir")
        self.base_dir: Optional[Path] = Path(base_dir).expanduser() if base_dir else None
        self.category_overrides: dict = self.config.get("category_overrides", {})
        self.unsorted_file: str = self.config.get("unsorted_file", "unsorted-memos.md")

    def needs_setup(self) -> bool:
        return self.base_dir is None

    def list_categories(self) -> List[str]:
        if self.base_dir is None or not self.base_dir.exists():
            return list(self.category_overrides.keys())
        found = set(self.category_overrides.keys())
        for path in self.base_dir.rglob("*.md"):
            found.add(_slugify(path.stem))
        return sorted(found)

    def _resolve_path(self, category: str) -> Path:
        assert self.base_dir is not None
        if category in self.category_overrides:
            return self.base_dir / self.category_overrides[category]
        slug = _slugify(category)
        for path in self.base_dir.rglob("*.md"):
            if _slugify(path.stem) == slug:
                return path
        return self.base_dir / self.unsorted_file

    def preview(self, category: str) -> str:
        if self.base_dir is None:
            return category
        return str(self._resolve_path(category))

    def route(self, category: str, text: str) -> RouteResult:
        if self.base_dir is None:
            return RouteResult(ok=False, category=category, destination="", error="base_dir not configured")
        try:
            target = self._resolve_path(category)
            allowed, error, _checks = guard_write(target, self.base_dir)
            if not allowed:
                return RouteResult(ok=False, category=category, destination="", error=error)
            created_new = not target.exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            existing = target.read_text() if target.exists() else ""
            style = self.config.get("note_templates", {}).get(category) or _guess_line_style(existing)
            try:
                line = style.format(text=text.strip())
            except (KeyError, IndexError, ValueError):
                # A hand-written note_templates entry with a stray placeholder
                # must not cost the user their memo.
                line = text.strip()
            # Rewrite rather than append: the memo goes above any trailing
            # footer the file asked us to keep last. Write to a sibling temp
            # file and replace, so an interrupted write cannot truncate a
            # list the user has been keeping by hand for years.
            updated = _insert_with_footer(existing, line.rstrip("\n"))
            tmp = target.with_name(target.name + ".memo-router.tmp")
            # The temp file is a write too: same gates, no exceptions.
            allowed, error, _checks = guard_write(tmp, self.base_dir)
            if not allowed:
                return RouteResult(ok=False, category=category, destination="", error=error)
            try:
                tmp.write_text(updated)
                tmp.replace(target)
            finally:
                if tmp.exists():
                    tmp.unlink()
            return RouteResult(ok=True, category=category, destination=str(target), created_new_destination=created_new)
        except Exception as exc:
            # route() runs inside hook callbacks that swallow exceptions, so a
            # raise here would be an invisible failure. Report it instead.
            return RouteResult(ok=False, category=category, destination="", error=str(exc))
