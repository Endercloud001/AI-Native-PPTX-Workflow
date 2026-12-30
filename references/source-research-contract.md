# Stage 1 Source Research Contract (Harness-Agnostic)

Use sections 1 and 6 on every deck. For topic-only requests or gaps in evidence, also follow
sections 2–5 to register web research. The Researcher gathers evidence and writes the anchor sheet.
`scripts/ingest.py` assigns source IDs and has no search provider dependency.

## 1. Directory contract

```text
decks/<project-slug>/01_sources/
├── manifest.json        # authoritative source index (written only by ingest.py)
├── S01_<slug>.md        # one UTF-8 Markdown file per source, with YAML frontmatter
└── KEY_FACTS_ANCHOR.md  # Researcher's derived review sheet, outside the manifest
```

For local sources, pass the directory so PowerShell 5.1 never parses curly quotes in filenames.
Keep research notes for registration outside `00_raw/` to avoid ingesting them twice.

```powershell
.\.venv\Scripts\python.exe scripts\ingest.py "decks\<slug>\00_raw" --deck "decks\<slug>"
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

Write a UTF-8 Markdown note in the target deck's `.tmp/` directory. The CLI registers it in `01_sources/`.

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
.\.venv\Scripts\python.exe scripts\ingest.py "decks\<project-slug>\00_raw" `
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

- Use bare IDs in `02_outline.json`, e.g. `"source_refs": ["S01"]`. In prose and
  speaker notes cite `[S01]`, `[S02]`, ... using the same manifest IDs.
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

## 6. Required `01_sources/KEY_FACTS_ANCHOR.md`

After ingestion, write this UTF-8 sheet by hand for **every deck**, including local-only
work. Never feed it to `ingest.py`, assign it an SNN or cite it in `source_refs`.
Select every indispensable quantitative finding or literature claim. Five to ten is an example. Cite exact product versions and limitations at the relevant passage. A homepage alone leaves an unresolved difference.
Retain units, denominator, period, population and uncertainty where applicable.
For a literature claim, preserve the authors' scope and the exact finding. If evidence
is thin, verify primary sources within the user's scope and report remaining gaps to
the Coordinator. Never invent numbers or split one claim into filler rows to reach five.

```markdown
# Key facts — <deck title>

## Must retain (one row per claim)
| ID | Exact value or finding | Unit, scope, period, qualifications | Source and locator | Intended section |
| --- | --- | --- | --- | --- |
| K01 | <value and metric> | <unit, denominator, population, dates> | [S01] p. <page>, table <n> | <section> |
| K02 | <literature finding> | <study scope and limits> | [S02] section <heading> | <section> |

## Metaphors and terminology
| Term in the source | Actual subject and evidence | Search for or depict | Avoid |
| --- | --- | --- | --- |
| 养龙虾 | OpenClaw [S01] <section> | OpenClaw product UI or official screenshot | Real lobsters, aquariums, seafood |
```

Replace all examples, IDs and locators with verified entries. If there are no ambiguous
terms, keep the second heading and say so. Confirm the subject in context before searching
for imagery. Provide first-party screenshot URLs and attribution to the Art Director.

## 7. Gate 1 source comparison

Give each indispensable assertion its own K-ID. Put the ID in the first table cell,
the value or finding in the next cell and the source ID in a later cell. Use one
physical line per fact. Keep page numbers and table references in the source cell.
For example, a pair of source rows with the same percentage needs two separate decisions.

```markdown
| 分组 | 进度 | 范围 |
| --- | --- | --- |
| 甲组 | 已完成 50% | 首周，仍须人工授权 |
| 乙组 | 已完成 50% | 对照样本 |
```

The anchor sheet retains the finding for 甲组.

```markdown
| K01 | 甲组已完成 50% | 首周，仍须人工授权 | [S01] 进度表 | 项目进展 |
```

Put this entry in the original page's `required_claims` array in `02_outline.json`.
Include `S01` in that page's `source_refs`. Use the exact excerpt from the ingested
Markdown body for `locator`. If a phrase repeats, include enough adjacent text to
identify one occurrence. Preserve the sign, decimal precision and percent symbol.
Use `numbers: []` for a qualitative claim and repeat its statement in the anchor row.

```json
{
  "claim_id": "K01",
  "source_id": "S01",
  "locator": "| 甲组 | 已完成 50% | 首周，仍须人工授权 |",
  "statement": "甲组已完成 50%",
  "numbers": ["50%"],
  "unit": "%",
  "time_range": "首周",
  "limitations": ["仍须人工授权"]
}
```

For 1.3, separate research labels from [visible conditions](claim-evidence.md) before Gate 1. Keep the original `limitations` and put labels in `category_tags`. If `visible_conditions` is absent, the visibility check uses `limitations`. Agree on the scope and placement of shared conditions before selecting pilots.

Record exclusions in the outline's top-level `source_decisions` array. Include each
omitted data row, including text-only rows, and any unselected numbers from a partly
retained row, heading or paragraph. A reason cannot validate a number absent from
the cited excerpt. Use one excerpt containing all omitted values on that line.

```json
[
  {
    "source_id": "S01",
    "locator": "| 乙组 | 已完成 50% | 对照样本 |",
    "reason": "本次只汇报甲组，乙组作为对照样本另行分析。"
  }
]
```

Run `.\.venv\Scripts\python.exe scripts\approvals.py show-1 "decks\<slug>"`.
Resolve source and anchor errors before presentation. Show the outline and
`source_audit.differences` together, including each recorded reason. Stop after
presentation for the user's explicit reply. The snapshot binds the cited Markdown
files and anchor sheet by their actual bytes. An edit requires a fresh presentation.

The comparison identifies literal excerpts, Markdown table rows and numeric tokens.
Check paraphrases, scope, units, populations and limitations against the originals.
For example, identical percentages in two populations do not establish that the
populations are comparable. Carry each approved claim into the intended slide's
`blocks[].content` for the Critic to inspect against the anchor sheet.

Use an independent Locator or 位置 column for section numbers. Keep factual numbers in Fact, Unit, Scope, Period or Limitations. Put the source ID in Source. Escape literal pipes as \|.
