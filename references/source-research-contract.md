# Stage 1 Source Research Contract (Harness-Agnostic)

This reference defines how a Harness drops researched Markdown notes into `01_sources/` for
**pure-topic inputs** (no local files, or not enough local evidence). It works the same for
Codex, Antigravity, DeepSeek Harness (`dsh`), or any other agent. `scripts/ingest.py` never
calls a search API, never needs an API key, and never depends on one search provider.

## 1. Directory contract

```text
decks/<project-slug>/01_sources/
├── manifest.json        # authoritative source index (written only by ingest.py)
└── S01_<slug>.md        # one UTF-8 Markdown file per source, with YAML frontmatter
```

Rules:

- Every source is a numbered file `S<NN>_<slug>.md` and has exactly one matching entry in
  `manifest.json` (`id`: `S01`, `S02`, ...).
- `SNN` IDs are assigned **only** by `scripts/ingest.py`. Never hand-write, renumber, or
  reuse an ID, and never edit `manifest.json` by hand.
- IDs are stable and append-only: re-ingesting the same content or same canonical source
  reference keeps the existing `SNN`; a new source receives `max(SNN) + 1`.
- One source = one canonical URL (for research) and one `SNN`. If a topic needs several
  URLs, register one note per URL so each claim traces to its own `SNN`.
- Local files (`.pdf`, `.docx`, `.md`, `.txt`, `.html`/`.htm`), `--url` pages, and research
  notes can be mixed in one invocation; IDs are assigned deterministically.

## 2. Pure-topic research drop-in format

### Step 1 — Research note (Harness-authored Markdown)

Write a UTF-8 Markdown note (any working path; it is copied into `01_sources/` by the CLI):

```markdown
# <Short descriptive title>

- <Fact or finding 1> (source: https://example.com/report)
- <Fact or finding 2> (source: https://example.com/report)

> "<Verbatim quote from the source>" — https://example.com/report
```

Requirements for the note:

- UTF-8 Markdown, non-empty, with a single `# ` H1 title (or pass `--title`).
- Every factual claim, number, or quote must be traceable to the note's source URL
  (inline `(source: <url>)` or a Markdown link is enough).
- No fabricated data; record the original wording for direct quotes.
- Do not hardcode an `SNN` in the note body — the CLI assigns it and writes it into the
  frontmatter. To reference already-ingested sources, use their existing IDs from
  `manifest.json` (e.g. `[S01]`).

### Step 2 — Register the note + source URL

```powershell
.\.venv\Scripts\python.exe scripts\ingest.py register-research `
  --note <path\to\note.md> `
  --url https://example.com/report `
  --deck decks\<project-slug> `
  --title "Short descriptive title" `
  --accessed-at 2026-02-14T09:30:00Z `
  --query "research topic keywords"
```

Equivalent forms:

- `--out decks\<project-slug>\01_sources` instead of `--deck ...` (both target `01_sources/`).
- `--register-research` is accepted as an alias for the `register-research` subcommand.
- In the default (ingest) mode, combine local files and one research note in a single run:

```powershell
.\.venv\Scripts\python.exe scripts\ingest.py docs\ deck_notes\ `
  --research-note <path\to\note.md> --source-url https://example.com/report `
  --out decks\<project-slug>\01_sources
```

`--accessed-at` is an ISO-8601 timestamp (UTC recommended, e.g. `2026-02-14T09:30:00Z`).
If omitted, the ingestion time (UTC) is recorded as `accessed_at`. Pass it explicitly when
the Harness knows when the source was accessed.

The CLI prints a JSON summary (`ok`, `added`, `updated`, `skipped`, `sources`, ...) and
writes (or updates) `01_sources/S<NN>_<slug>.md` plus `manifest.json`. The resulting
frontmatter/entry is self-describing:

```markdown
---
source_id: S02
source_type: research
original_ref: 'https://example.com/report'
title: 'Short descriptive title'
ingested_at: 2026-02-14T09:30:05Z
source_url: 'https://example.com/report'
accessed_at: 2026-02-14T09:30:00Z
query: 'research topic keywords'
sha256: 4f1c...e9
char_count: 612
---
```

Required metadata for every research source: `source_id` (`SNN`), `source_url`
(= `original_ref`), `accessed_at`, `ingested_at`, `sha256`, and `char_count`. Re-running
`register-research` with the same note content and URL is idempotent (same `SNN`, no
duplicate); an updated note for the same URL updates the existing `SNN` in place.

## 3. Citation rules

- In `02_outline.json` (`source_refs`), `03_spec.json`, speaker notes, and prose use the
  bracket form `[S01]`, `[S02]`, ... matching the `id` in `manifest.json` exactly
  (`^S[0-9]{2,}$`).
- Every cited ID must exist in `manifest.json`; every `manifest.json` research entry must
  carry its `source_url`. Never cite an unregistered source or invent an ID.
- Prefer citing the specific location inside the source when available: PDF sources have
  `## Page N` markers, DOCX/HTML/Markdown sources keep headings — cite as `[S01]` plus the
  page/section in the sentence (e.g. `[S01, p.2]`) while the machine-readable reference
  stays exactly `S01`.
- If a needed fact has no source, gather it (see §4) and register it with `ingest.py`
  instead of writing without a citation.

## 4. Optional Search MCP slot (provider-agnostic)

Search is an **optional capability slot**, never a hard dependency of Stage 1:

1. **Preferred**: use the current Harness's native web search/browsing to gather facts.
2. **Fallback**: if the Harness has no native search, it may use any available Search MCP
   or CLI (for example Tavily, Exa, or Firecrawl) through its generic tool interface.
   Treat every provider the same: extract facts/quotes, write a Markdown note per source
   URL, then call `scripts/ingest.py register-research` with `--url` and `--accessed-at`.
3. **No search capability at all**: ask the user for local files, URLs, or pasted notes and
   ingest them with `scripts/ingest.py` instead of fabricating content.

Constraints for the slot:

- No provider-specific code, SDK, endpoint, or API key is committed to this repository, and
  no single MCP is required. API keys stay in the local environment / MCP configuration.
- `scripts/ingest.py` does not call search services; it only validates and deterministically
  drops notes into `01_sources/`.
- If an optional MCP is unavailable, rate-limited, or returns errors, degrade to native
  search and then to asking the user — never block the workflow or drop the `SNN` contract.

## 5. Error behavior

- Missing note file, empty note, missing/non-http(s) URL, or invalid `--accessed-at` produce
  a clear `ERROR: ...` line on stderr and a non-zero exit code.
- Errors never corrupt an existing valid `manifest.json`: inputs are validated before any
  write, and `manifest.json` is replaced atomically.
- A malformed existing `manifest.json` is reported and left untouched; fix or remove it
  before re-running.
