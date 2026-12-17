"""Where a memo lands inside a file people keep by hand.

The live end-to-end run filed a memo *below* a list's own footer
("*Add entries above the line as you go.*") and without a bullet, because
the style guess read the last line of the file and that line was the
footer, not an entry. Both halves are regression-tested here against the
real shapes these lists take.

    python3 -m pytest tests/test_append_placement.py -q
    # or, without pytest:
    python3 tests/test_append_placement.py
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

MEMO = "Brushy Creek Trail is about three hours from theforest"

# The exact shape that broke: frontmatter, a heading entry with bold fields,
# then a footer telling the writer to keep adding above it.
TEMPLATED = """---
list: hiking-spots
updated: 2026-11-19
---

# 🥾 Hiking Spots

## Brushy Creek Trail (Roger Pryor Backcountry, MO)
- **Recommended by:** Michael Uresman (scouts)
- **Status:** unread

*Add entries above the line as you go.*
"""

PLAIN_BULLETS = "- an existing spot\n- another spot\n"
STAR_BULLETS = "* an existing spot\n* another spot\n"
HTML_FOOTER = "- an existing spot\n\n<!-- add new entries above -->\n"


def _notes(contents: str) -> Path:
    """A notes dir outside the Hermes home (the write guard refuses inside it)."""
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
    base = Path(tempfile.mkdtemp(prefix="memo-router-place-", dir=root))
    (base / "hiking-spots.md").write_text(contents)
    return base


def _file(base: Path, contents_check=None) -> list[str]:
    text = (base / "hiking-spots.md").read_text()
    return text.splitlines()


def test_the_memo_goes_above_a_template_footer():
    base = _notes(TEMPLATED)
    result = LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    assert result.ok, result.error
    lines = _file(base)
    memo_at = next(i for i, ln in enumerate(lines) if MEMO in ln)
    footer_at = next(i for i, ln in enumerate(lines) if "above the line" in ln)
    assert memo_at < footer_at, "the file asked for entries above its footer"


def test_the_memo_is_bulleted_like_the_entries_not_the_footer():
    base = _notes(TEMPLATED)
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    line = next(ln for ln in _file(base) if MEMO in ln)
    assert line.startswith("- "), f"expected a bullet, got {line!r}"


def test_the_footer_survives_verbatim():
    base = _notes(TEMPLATED)
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    text = (base / "hiking-spots.md").read_text()
    assert text.count("*Add entries above the line as you go.*") == 1
    assert text.rstrip().endswith("*Add entries above the line as you go.*")


def test_nothing_else_in_the_file_changes():
    base = _notes(TEMPLATED)
    before = (base / "hiking-spots.md").read_text().splitlines()
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    after = [ln for ln in _file(base) if MEMO not in ln]
    assert after == before, "only the memo line may be added"


def test_an_html_comment_footer_is_respected_too():
    base = _notes(HTML_FOOTER)
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    lines = _file(base)
    memo_at = next(i for i, ln in enumerate(lines) if MEMO in ln)
    comment_at = next(i for i, ln in enumerate(lines) if "<!--" in ln)
    assert memo_at < comment_at


def test_a_file_without_a_footer_still_appends_at_the_end():
    base = _notes(PLAIN_BULLETS)
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    lines = [ln for ln in _file(base) if ln.strip()]
    assert lines[-1] == f"- {MEMO}"


def test_the_existing_bullet_character_is_mirrored():
    base = _notes(STAR_BULLETS)
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    line = next(ln for ln in _file(base) if MEMO in ln)
    assert line.startswith("* "), f"expected the file's own bullet, got {line!r}"


def test_an_empty_file_gets_a_plain_bullet():
    base = _notes("")
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    assert [ln for ln in _file(base) if ln.strip()] == [f"- {MEMO}"]


def test_two_memos_in_a_row_both_land_above_the_footer():
    base = _notes(TEMPLATED)
    backend = LocalMarkdownBackend({"base_dir": str(base)})
    backend.route("hiking-spots", MEMO)
    backend.route("hiking-spots", "a second memo")
    lines = _file(base)
    footer_at = next(i for i, ln in enumerate(lines) if "above the line" in ln)
    assert next(i for i, ln in enumerate(lines) if MEMO in ln) < footer_at
    assert next(i for i, ln in enumerate(lines) if "a second memo" in ln) < footer_at


def test_no_temp_file_is_left_behind():
    base = _notes(TEMPLATED)
    LocalMarkdownBackend({"base_dir": str(base)}).route("hiking-spots", MEMO)
    assert list(base.glob("*.tmp")) == []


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
