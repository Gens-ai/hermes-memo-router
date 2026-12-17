"""Tests for the `watch-later.md` shape: entries closed by `---`, then a footer.

The live run filed a memo above the separator that closes the previous
entry, so it read as one more field of that entry. A horizontal rule closes
the entry above it; only the footer text (and surrounding blanks) may be
peeled off the end.

    python3 -m pytest tests/test_separator_placement.py -q
    # or, without pytest:
    python3 tests/test_separator_placement.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _bootstrap import import_submodule  # noqa: E402

lm = import_submodule("backends.local_markdown")
LocalMarkdownBackend = lm.LocalMarkdownBackend

MEMO = "watch 'princess bride' with yeshua"

SEPARATED = """---
list: watch-later
---

# 🎬 Watch Later

## Forever Young
- **Recommended by:** —
- **Status:** unread
---
*Add entries above the line as you go.*
"""


def _notes(contents: str) -> Path:
    home = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes")).expanduser().resolve()
    root = None
    for candidate in (Path(tempfile.gettempdir()), Path("/tmp"), Path.home()):
        resolved = candidate.expanduser().resolve()
        try:
            resolved.relative_to(home)
        except ValueError:
            root = resolved
            break
    assert root is not None
    base = Path(tempfile.mkdtemp(prefix="memo-router-sep-", dir=root))
    (base / "watch-later.md").write_text(contents)
    return base


def _lines(base: Path) -> list[str]:
    return (base / "watch-later.md").read_text().splitlines()


def _file_one(base: Path, memo=MEMO):
    return LocalMarkdownBackend({"base_dir": str(base)}).route("watch-later", memo)


def test_the_memo_lands_after_the_separator_not_inside_the_last_entry():
    base = _notes(SEPARATED)
    assert _file_one(base).ok
    lines = _lines(base)
    memo_at = next(i for i, ln in enumerate(lines) if MEMO in ln)
    last_status = max(i for i, ln in enumerate(lines) if "**Status:**" in ln)
    rule_at = max(i for i, ln in enumerate(lines) if ln.strip() == "---" and i > last_status)
    assert memo_at > rule_at, "the rule closes the previous entry; the memo belongs after it"


def test_the_memo_still_lands_above_the_footer():
    base = _notes(SEPARATED)
    _file_one(base)
    lines = _lines(base)
    memo_at = next(i for i, ln in enumerate(lines) if MEMO in ln)
    footer_at = next(i for i, ln in enumerate(lines) if "above the line" in ln)
    assert memo_at < footer_at


def test_the_previous_entry_is_untouched():
    base = _notes(SEPARATED)
    before = _lines(base)
    _file_one(base)
    after = [ln for ln in _lines(base) if MEMO not in ln]
    assert after == before


def test_the_bullet_still_matches_the_entry_fields():
    base = _notes(SEPARATED)
    _file_one(base)
    line = next(ln for ln in _lines(base) if MEMO in ln)
    assert line.startswith("- "), f"expected the file's bullet style, got {line!r}"


def test_frontmatter_delimiters_are_never_mistaken_for_the_tail():
    """The file OPENS with `---` too; only the trailing block may be peeled."""
    base = _notes(SEPARATED)
    _file_one(base)
    lines = _lines(base)
    assert lines[0] == "---" and lines[1].startswith("list:")
    assert MEMO not in "\n".join(lines[:4])


def test_a_file_that_is_only_a_separator_and_footer_still_works():
    base = _notes("---\n*Add entries above the line as you go.*\n")
    assert _file_one(base).ok
    lines = [ln for ln in _lines(base) if ln.strip()]
    assert lines[-1].startswith("*Add entries")
    assert any(MEMO in ln for ln in lines)


def test_two_memos_stack_in_order_between_the_rule_and_the_footer():
    base = _notes(SEPARATED)
    _file_one(base)
    _file_one(base, "watch 'the fall' with mom")
    lines = _lines(base)
    first = next(i for i, ln in enumerate(lines) if MEMO in ln)
    second = next(i for i, ln in enumerate(lines) if "the fall" in ln)
    footer = next(i for i, ln in enumerate(lines) if "above the line" in ln)
    assert first < second < footer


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
