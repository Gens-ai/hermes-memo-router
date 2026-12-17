# memo-router

**You say "memo" in a sentence and the thing you said ends up in the note
file you already keep.** One hook watches the messages you send, classifies
them against the markdown files that already exist in your notes directory,
and asks once before writing — with the destination shown up front.

```
you    memo - bookmark https://pine64.org/devices/pinetime/ for an open source smartwatch
agent  File this as a memo under 'bookmarks' (~/notes/bookmarks.md)?
       Reply yes, no, or name a different category.
you    yes
agent  Filed under bookmarks → ~/notes/bookmarks.md
```

What landed in the file is `- https://pine64.org/devices/pinetime/ for an
open source smartwatch`. The word you said to the robot is not part of your
note.

## Install

```bash
hermes plugins install memo-router                   # catalog, at the reviewed pin (after this entry merges)
hermes plugins install Gens-ai/hermes-memo-router    # straight from Git, works today
```

Then point it at the notes you already have — in `~/.hermes/config.yaml`:

```yaml
plugins:
  entries:
    memo-router:
      settings:
        backend: local_markdown
        backend_config:
          base_dir: ~/notes
```

(The Desktop and TUI Plugins hub write the same keys from a settings form.)
That is the whole setup. Categories are **discovered** from the `.md` files
already in that directory — the plugin ships no taxonomy of its own.

## What it registers

| Surface | Name | What it is |
|---|---|---|
| Tool | `memo_route` | Classify text and file it. The model calls this after you confirm. |
| Command | `/memo <text>` | File something directly, without waiting for a trigger. |
| Hook | `pre_llm_call` | The one trigger: keyword watch and implicit pass, on every platform. |
| Skill | `memo-router-routing` | Category-discovery and first-run guidance for the model. |

**No gateway-inbound hook.** The plugin cannot consume, drop or rewrite a
message, and nothing in it runs before the gateway has authorized the
sender. That is a deliberate design constraint, not an omission — see
[How it catches memos](#how-it-catches-memos).

## How it catches memos

One `pre_llm_call` hook does both jobs, which is why it behaves the same on
Hermes Desktop, the mobile app, Discord, Telegram and anything added later:
by the time it runs, a message is just text in a turn the gateway has
already authorized.

- **Keyword watch** — the message contains "memo" (configurable). It first
  asks the model whether this is really a request to file something, so
  talking *about* memos does not trigger it. Then it classifies the text and
  asks you to confirm with the destination already resolved, rather than a
  blind yes/no that only reveals where the memo went afterwards. Reply
  `yes`, `no`, or just name a different category to override it on the spot.
- **Implicit pass** — no keyword, so a higher confidence bar: the same
  classifier, offering quietly when a message looks memo-worthy anyway. This
  is also what covers voice messages, since by this point a transcribed voice
  message is indistinguishable from a typed one.

The confirmation lives in the conversation, not in plugin state. There is no
pending-confirmation store, so in a group chat there is nothing keyed per
room for one member's `yes` to resolve against another member's memo, and no
TTL to tune. The cost of that choice is honest: asking and filing are
ordinary agent turns.

### Why not a gateway hook

Two earlier versions of this plugin put the keyword watch on a
gateway-inbound hook, and both were wrong in ways worth recording:

- `pre_gateway_dispatch` fires on every platform but, per Hermes's own
  source, *before* auth and pairing. An unapproved stranger who messaged the
  bot would spend the owner's model calls before the gateway rejected them.
- `post_gateway_admission` fires after auth, but is only wired into the
  webhook and relay ingress paths. Hermes Desktop and the local API path
  never reach it, so the trigger silently did nothing there.

`pre_llm_call` has neither problem, and needs no allowlist to make it safe.

## What gets written is the memo, not the instruction

`memo - bookmark https://example.com for later` is filed as
`- https://example.com for later`, and a trailing `…, add to bookmarks` goes
too. Only a prefix at the very start or a filing clause at the very end is
removed, never anything mid-sentence, and a strip that would leave nothing
behind is discarded in favour of the original text — so the worst case is a
slightly chatty note rather than a lost one. An ordinary last word that
happens to belong to the filing vocabulary ("buy a new log") is left alone.

## Where it will and will not write

The memo destination comes from your config plus a slugified category, so a
category the model invents cannot carry `../` anywhere. That alone does not
make the write safe, so every backend write passes three gates first, and
each one fails closed:

1. **Containment** — the resolved target must stay inside the notes
   directory you configured. This catches an absolute or climbing
   `category_overrides` value and a note that is a symlink out of the tree.
2. **Hermes home** — nothing inside `~/.hermes`, ever, even if you point
   `base_dir` there. A denylist of known filenames would happily allow a
   *new* file next to them.
3. **Write denylist** — Hermes's own `agent.file_safety` list, the one its
   file tools enforce. A check that errors is a refusal, not a pass.

A refused write is reported back as an error; it is never silently skipped.
What this does **not** protect you from: a `base_dir` that points somewhere
you did not mean but that passes all three gates. The memo lands there, and
it is an append to a markdown file, but it is your directory and the plugin
takes you at your word.

## Disclosures

- **Reads and writes outside the plugin's own data directory.** Both
  backends read the markdown files under the user-configured
  `backend_config.base_dir` (or `vault_dir`) — filenames to discover
  categories, and the last lines of the target file to match its existing
  append style — then append to one of them. That directory is **not** the
  plugin's isolated `plugin_data_dir()`, it is wherever you already keep
  notes. No other filesystem access, and see
  [Where it will and will not write](#where-it-will-and-will-not-write).
- **It injects context into turns.** On a keyword hit or a high-confidence
  implicit match, the `pre_llm_call` hook adds a line to the turn's context
  asking the model to offer to file the content. `pre_llm_call` is
  additive-only by contract: it can never block or suppress a turn, and this
  plugin registers no hook that could.
- **An extra LLM call per classified message.** Classification and the
  intent check go through `ctx.llm.complete_structured()` — host-owned
  credentials, whatever provider and model you already have active, no
  separate API key. The implicit pass runs on every message longer than 8
  characters, so budget one small extra call per turn, including turns
  started by cron jobs. Set `implicit_enabled: false` and that cost goes
  away; the keyword trigger does not need it.
- **It stores nothing.** No database, no state file, nothing in
  `plugin_data_dir()`. The only durable effect the plugin has is the line it
  appends to your own note, after you say yes.
- **No network calls, no subprocesses, no stored credentials, no telemetry.**

## Config

```json
{
  "backend": "local_markdown",
  "backend_config": {
    "base_dir": "~/notes",
    "category_overrides": { "idea": "lists/ideas.md" },
    "unsorted_file": "lists/unsorted-memos.md"
  },
  "keyword": "memo",
  "implicit_confidence_threshold": 0.85,
  "implicit_enabled": true,
  "implicit_keyword_only": false
}
```

`base_dir` is the only thing you need to set for the default backend — point
it at wherever you already keep markdown notes (`~/notes`, `~/my-docs`,
whatever).

### Obsidian backend

```json
{
  "backend": "obsidian",
  "backend_config": {
    "vault_dir": "~/Documents/MyVault",
    "memos_subdir": "Memos",
    "link_from_category": true
  }
}
```

No Obsidian account, sync, or API token needed — a vault is just a folder on
disk; `vault_dir` can point at one Obsidian already has open, or any plain
folder you want to treat as one. Unlike `local_markdown`'s flat append, each
memo becomes its own atomic note under `memos_subdir`, with frontmatter
(`created`, `tags: [memo, <category>]`) — and if an existing vault note
matches the chosen category, a `[[wikilink]]` to the new note gets appended
there too, so it shows up in that note's backlinks and graph like any other
reference. Categories are discovered the same way as `local_markdown`
(existing `.md` files in the vault, excluding `memos_subdir` itself).

## Known limitations

- Classification quality depends entirely on the host LLM. The plugin
  sanity-checks the category it gets back (it must be a known category or a
  short, label-like string) and falls back to `unsorted` rather than file
  under something nonsensical, but it cannot fully correct a bad
  classification. Skim what actually got written, especially right after
  setup.
- Filing depends on the model calling `memo_route` after you confirm. The
  bundled skill tells it how, and the injected context is explicit about it,
  but it is a softer guarantee than a plugin writing the file itself. If a
  confirmation ever goes unanswered, `/memo <text>` files it directly.
- `implicit_confidence_threshold` (default `0.85`) is a knob, not a
  guarantee. If the implicit pass fires too often or too rarely on your
  content, set it as a top-level plugin setting alongside `backend` and
  `keyword` — not inside `backend_config`.
- The implicit pass costs one LLM call per message, and the reply waits for
  it. On a chatty session that is real token spend and a few seconds of
  latency. Set `implicit_keyword_only: true` to run it only on messages that
  contain the keyword, or `implicit_enabled: false` to switch it off
  entirely — the keyword trigger and `/memo` keep working either way.

## Adding a backend

Implement `backends/base.py::Backend` — `list_categories()` and
`route(category, text)` are required, `needs_setup()` and `preview()` are
optional — and add one line to `_REGISTRY` in `backends/registry.py` (plus
the name to `choices:` in `plugin.yaml`, so it shows up in the settings
dropdown). Nothing in `hooks/`, `tools/` or `classify.py` changes; that
separation is the point, and it is why a Notion, Todoist or Google Keep
destination can arrive without touching the classification or trigger logic.

The interface is not file-shaped. `tests/test_backend_seam.py` builds a
backend that writes to SQLite instead of markdown, registers it, and routes
a memo through it — and asserts that the core modules contain no filesystem
calls at all, so the claim above is checked rather than promised.

To be precise about the limit: this is modular, not plugin-loadable. There
is no config key that imports a backend from somewhere else, so adding one
means editing these files in your own copy. A separate Hermes plugin cannot
inject one.

## Tests

No Hermes process and no pytest required:

```bash
python3 tests/test_text_cleanup.py
python3 tests/test_memo_watch.py
python3 tests/test_path_guard.py
python3 tests/test_append_placement.py
python3 tests/test_separator_placement.py
python3 tests/test_backend_seam.py
# or, with pytest installed:
python3 -m pytest tests -q
```

`tests/test_path_guard.py` is the adversarial arm: traversal, absolute
paths, an escaping symlink, a `category_overrides` value pointed out of the
tree, and the Hermes home itself all have to come back refused, with the
ordinary memo still filed. `tests/test_memo_watch.py` covers the trigger:
that the keyword path fires on every platform spelling, that the plugin's
own injected context is never reclassified, that both switches really stop
the model call, and that a failing classifier degrades to an `unsorted`
offer instead of raising into the turn. `test_append_placement.py` and
`test_separator_placement.py` cover where a memo lands in a file somebody
keeps by hand — above the footer, after the rule that closes the previous
entry, bulleted like the entries around it, with nothing else in the file
touched. `tests/test_backend_seam.py` covers the extension point described
above.

## Verified behaviour

Exercised against a live Hermes gateway, not only in unit tests:

- **The full round trip, on real files.** Keyword typed in chat → intent
  check passed it → classified to an existing category → confirmation shown
  with the resolved path *before* answering → `yes` → `memo_route` called →
  line on disk. Done twice, into two different lists, with the result
  checked byte by byte.
- The `pre_llm_call` hook fires on the Hermes Desktop chat, confirmed from
  the gateway log at the hook's own first line. This is the check that
  caught an earlier `post_gateway_admission` design never reaching desktop
  at all.
- The intent check declines a message that merely *mentions* memos — seen
  live, on a message asking whether the intent check still worked.
- `/memo <text>` files to the correct existing category file, or falls back
  to `unsorted_file` when no category matches.
- The `obsidian` backend creates atomic notes with the right frontmatter and
  tags and appends `[[wikilinks]]` to matching category notes, both in unit
  tests and through the live gateway.
- The category sanity check (`classify.looks_like_category`) caught a real
  misclassification live — the model returned something that was neither a
  known category nor a plausible label — and fell back to `unsorted`.

Those live runs are also what found the placement bugs now covered by
`test_append_placement.py` and `test_separator_placement.py`: the first
memo landed *below* a list's "add entries above the line" footer and
unbulleted, and the fix for that then landed the next one *inside* the
previous entry, above the `---` that closes it. Both were invisible to a
seeded fixture and obvious the moment a memo went into a file somebody
actually keeps.
