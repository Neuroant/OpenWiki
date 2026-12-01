# 8. Cross-cutting Concepts

> arc42 §8 — Principles and patterns that apply across many building blocks.
> **Status: complete.**

## 8.1 Domain model — the IR

`ParsedDocument` (`models.py`) is the single intermediate representation: `DocumentMetadata`
+ `OutlineItem[]` (the TOC tree) + `Page[]` (each with `text`, `TableData[]`, `ImageRef[]`).
`OutlineItem.level` encodes the hierarchy the wiki's page tree derives from. Every source
type parses **into** this model; every downstream stage reads **only** this model.

## 8.2 The dependency boundary

The single most important structural rule: **only `pdf_parser.py` imports `fitz`; only
`graph/builder.py` and `graph/store.py` import `kuzu`.** Everything else depends on
`models.py` (and numpy/stdlib). This is what lets new parsers and backends slot in without
downstream change, and lets most of the codebase be tested without PyMuPDF/Kuzu installed.

## 8.3 Backend protocols (pluggability)

`Embedder` (`embeddings.py`) and `ChatModel` (`llm.py`) are small Protocols. `OllamaEmbedder`
/ `OllamaChat` implement them; the agent, search, and eval depend on the protocol, never on
Ollama. Tests inject `FakeEmbedder` / `FakeChat` / `ScriptedChat`.

## 8.4 Grounding & provenance

RAG and editing agents are deliberately grounded: the system prompt forbids answering beyond
the provided excerpts. Every retrieval result and graph node carries provenance (page slug,
PDF page range); answers cite `[n]` markers that resolve back to pages. `cited_markers()`
reports which excerpts were used — the basis for the grounding metrics in §10/eval.

## 8.5 Persistence formats

| Artifact | Format | Producer |
|---|---|---|
| Parsed doc | `<stem>.json` (canonical) + `.md` | `ingest` |
| Wiki | `index.md`, `wiki.json`, `pages/*.md` | `build-wiki` |
| Index | `embeddings.npy` + `index.json` | `index` |
| Graph | single-file Kuzu DB (+ `.wal`) | `graph-build` |
| Usage log | `graph.usage.jsonl` (append-only sidecar) | read-path `ask`/MCP (B1) |
| Write-ahead journal | `graph.journal.jsonl` (queued `remember` / `reindex` / agent ops with `retire` ids) | read-only writers: `serve`/`chat`, locked-out captures, MCP `wiki_remember` (ADR-19/33) |
| Hook worker | `.openwiki/capture-*.json` (parked events), `capture-state.json` (per-session watermarks), `capture-<sid>.lock`, `hook.log` | host-hook capture (detached) |
| Session handoff | `handoff/HANDOFF.md` + `handoff.json` + `archive/HANDOFF-<stamp>.md` | `handoff prepare` / `wiki_handoff` (ADR-36) |
| Build state | `.openwiki/state.json` (fingerprints) | `build` |
| Config | `openwiki.toml`, `~/.openwiki/*.toml` | `init` / registry |

The graph has **two tiers**. The **document tier** is a *mirror*: embeddings are copied into
`Chunk` nodes, the NumPy index stays the source of truth, and a rebuild is a pure function of its
inputs (ADR-3). The **remembered tier** (Path B: `Session`/`Assertion`/`SUPERSEDES` + the
`REINFORCES` usage overlay) is *authoritative* — `GraphBuilder` snapshots and restores it across a
rebuild, so it survives re-ingesting sources (ADR-16). See §8.15.

## 8.6 Concurrency

`GraphStore` guards its single Kuzu connection with a re-entrant lock (`RLock`); an upsert
holds it across a batch. The threaded web server shares one connection. Kuzu 0.11 is
**reader-XOR-writer** (measured): a writable connection blocks *all* readers, and readers block a
writer — multiple readers coexist, but there is **no** simultaneous read+write.
**So all writes are decoupled from the lock via a write-ahead journal (B1 / ADR-19):** `serve`/`chat`
open **read-only by default** (readers run concurrently), and writes *queue* to a lock-free JSONL
sidecar rather than contend — reinforce pairs → `graph.usage.jsonl` (ADR-17), and `remember` /
host-`capture` / a chat-edit's graph re-sync → `graph.journal.jsonl` (`queue_remember`/`queue_reindex`).
A writer **folds** the journal (`fold_journal`) at `serve`/`chat` start+shutdown, in `decay`, or on the
next `remember`; writable opens retry-with-backoff for transient contention. `--sync` opts back into a
held-writable connection (live edit-sync, exclusive). **Since v0.100 (ADR-38)** both sides hold the lock as
briefly as possible: long-running readers (MCP server, `serve`, `chat`, `ask`) open the graph per call
(`LazyGraph`), and memory writers plan on a read-only connection and take the write lock only to apply — so writes
land during a session and the journal is the fallback, not the normal path. This is the reachable ceiling under
Kuzu — concurrent reads + short, never-lost writes, not true simultaneity.

## 8.7 Configuration & settings resolution

Unset settings resolve by precedence: **explicit flag > project `openwiki.toml` >
`~/.openwiki/config.toml` > built-in default** (`cli._apply_project`). With no project, the
historical `./output` defaults apply (back-compat).

## 8.8 Internationalization / encoding

The reference corpora are German. All file I/O is UTF-8 with `ensure_ascii=False`; entity
normalization folds umlauts/ß and German inflections; `cli.main()` reconfigures stdin, stdout and
stderr to UTF-8 so non-ASCII renders on Windows code pages — and so the JSON that MCP clients and the
Claude Code hooks pipe in is decoded correctly (v0.96.1; a cp1252 stdin had garbled every umlaut).

## 8.9 Testing strategy

Pure logic (ranking metrics, decay math, community detection, reference/entity resolution,
MCP dispatch) is unit-tested with plain values. I/O-bound layers use fakes; Kuzu-dependent
tests are `pytest.importorskip("kuzu")`-gated. The suite runs fully offline.

## 8.10 Graceful degradation

Optional layers are always-created (possibly empty) tables and best-effort queries
(try/except → empty), so store/agent/UI code works whether or not entities, communities,
reinforcement, or the Path B memory tables (`Session`/`Assertion`/`ASSERTS`/`SUPERSEDES`) exist —
and on graphs built before a layer was added (a lazy `_ensure_memory_schema` `IF NOT EXISTS`
migration upgrades pre-existing graphs).

## 8.11 Error handling (model / network)

Calls to Ollama go through stdlib `urllib`; a `URLError`/`HTTPError` is turned into a
`RuntimeError` carrying a "is Ollama running / is the model pulled?" hint. It surfaces per
entry point (detail in §6.14): CLI → stderr + non-zero exit; web API → HTTP **503**; editing
agent → `WikiTools.dispatch` catches per-tool exceptions and returns an `ERROR: …` string the
model can react to, keeping the loop alive. Table extraction and graph-hiccups during an
agent write are caught and logged, never raised (a failed graph sync must not fail the edit).
This is distinct from §8.10, which is about *optional layers* being absent.

## 8.12 Security posture

The system assumes a **trusted local host** (§3.3, §11 R1):

- **No authentication / authorization** on `serve` (including its *write* paths) or MCP.
  Safe on `127.0.0.1`; exposing beyond localhost requires adding authN/authZ first (§7.4).
- **Path confinement** — `WikiTools` validates slugs against a strict pattern and refuses any
  resolved path outside `pages/` (`_page_path`), so `read/edit/create` can't escape the wiki.
- **MCP reads; memory writes are opt-in** — coding-agent tools never edit the wiki (`edit`/`create` aren't
  exposed); the one write tool, `wiki_remember` (`[memory] agent_writes`), only queues memory facts to the journal.
- **Memory hygiene** — memory is injected into the agent's prompts, so it is a persistence path for injected
  instructions. A **source-independent** policy (ADR-30) drops security-sensitive facts on *every* write path
  (capture, `remember`, the journal, `wiki_remember`), and `sleep` re-applies it to older facts (ADR-32); it matches
  NFKC-normalized text, so full-width or invisible characters can't slip an instruction past it (ADR-37). Session
  search excerpts pass the same policy, sentence by sentence, and the same redaction before an agent sees them (ADR-44).
  Agent writes can be held for a person's approval (`[memory] approve_writes`, ADR-46) — the gate is the host's
  permission prompt or the web UI, since no MCP tool approves.
- **A person's decisions are JSON only** — the POSTs that carry one (switching the served project, approving the
  agent's memory writes, the maintenance panel's actions, the *Welt* tab's acceptances — decision 5) answer **415**
  unless the body is `application/json`, so a page in another tab can't send one with a cross-site form: a JSON body
  from another origin needs a CORS preflight this server never grants (v0.120 for the switch, v0.128 for the rest).
- **`--dry-run`** — edits can be previewed (no file write, no graph sync) before committing.
- **No secrets** — OpenWiki needs no API keys (local Ollama, ADR-2), and a credential pasted into a session is
  redacted before it reaches the capture model, the journal, the graph or a handoff (ADR-37).

## 8.13 Extensibility recipes

The boundaries (§5, §8.2/§8.3) exist so common extensions are local, single-file changes:

| To add… | Do this | Nothing else changes because… |
|---|---|---|
| **A source format** | New parser module with `parse() -> ParsedDocument` (reuse `markdown_parser.sections_to_document` for heading-based formats); add a case to `sources.parse_source` + `source_type`/`is_supported`/`SUPPORTED_SUFFIXES`. | downstream depends only on the IR (ADR-1). |
| **An embedding / chat backend** | Implement the `Embedder` / `ChatModel` protocol; select it via `get_embedder` / config. | search/agent/eval depend on the protocol (ADR-2). |
| **A CLI capability** | Add an argparse subcommand + a `_cmd_*` handler + a `_DISPATCH` entry + an `_apply_project` branch. | capabilities are subcommands, not flags (ADR-13). |
| **An optional graph layer** | Add an always-created (empty) table in `GraphBuilder._create_schema` + best-effort `GraphStore` methods + a lazy `IF NOT EXISTS` migration for old graphs. | store/UI code treats layers as best-effort (ADR-7). |

## 8.14 The project — the organizing unit

A **project** (an `openwiki.toml` in a folder) is OpenWiki's top-level structural concept:
the unit that groups sources, generated artifacts, settings, and build state so several
knowledge bases sit side by side and persist between commands. It mirrors familiar build
tools (full analogy + phase history in `docs/projects.md`):

| Classical tool | OpenWiki |
|---|---|
| `git init` / `cargo new` | `openwiki init` |
| `pyproject.toml` / `Cargo.toml` | `openwiki.toml` (identity + declarative config) |
| `src/` | `sources/` (files copied in; URLs/repos referenced in place) |
| `target/` · `build/` | `output/` (`wiki/`, `index/`, `graph`) — gitignored |
| `Cargo.lock` | `.openwiki/state.json` (build provenance + staleness) |
| `cargo build` / `make` | `openwiki build` (runs the pipeline from the manifest) |
| find `.git` upward | discover `openwiki.toml` upward |
| `conda activate` | `openwiki project use <name>` (registry) |

Its parts and where they live:

- **Discovery & identity** (`project.py`) — find the manifest upward from the CWD (or
  `--project` / `$OPENWIKI_PROJECT`); expose `out_dir` / `wiki_dir` / `index_dir` / `graph_path`.
- **Settings precedence** (§8.7, ADR-10) — flag > manifest > `~/.openwiki/config.toml` > default.
- **Registry** (`userconfig.py`) — a user-global list of named projects + an active pointer; a
  *from-anywhere* fallback used only when you're **not** inside a project (location always wins).
- **Multi-source corpus** (`merge.py`) — several `[[sources]]` (file / URL / repo) merged into one
  `ParsedDocument` (`combine_documents`), with per-source cross-references.
- **Incremental build state** (`pipeline.py`, ADR-11) — the per-stage fingerprint chain in
  `.openwiki/state.json` that drives `build` / `status`.

The pipeline itself stays **project-agnostic**: only `project.py` + `cli.py` know about
projects, every stage still takes explicit paths, and with no manifest the historical `./output`
defaults apply (back-compat). This keeps the project a thin *organizing* layer over an unchanged
pipeline. Deep design + roadmap: `docs/projects.md`; layout on disk: §7.

**Environments (Path C, ADR-53, ADR-54):** a third input class next to sources and sessions — a repository (each code
source is one, since v0.123; more via `[[environments]]`), or a running twin reached by URL on localhost (the twin
client comes with C2.13, v0.130) — feeding a world tier the graph keeps across rebuilds; modes nest (Wiki ⊂ Second
Brain ⊂ World model); twins run as their own processes with OpenWiki as their client (`docs/path-c-world-model.md`
§2.3, §8.22).

## 8.15 The remembered tier (Path B agent memory)

Alongside the document tier, a project in **Second Brain mode** (`[memory] enabled`, ADR-14) grows a
**remembered tier** — the graph accumulating what the agent *learns from experience*, not only what it
*derives from documents*. It is additive (ADR-7) and authoritative (ADR-16); Wiki Mode is literally
"memory tier off." Four concepts span it:

- **Reified facts (ADR-15).** A remembered fact is an `Assertion` node (subject · predicate · object +
  `session_id`, `created_at`, a mirrored embedding, and — B7 — `valid_from`/`valid_to`/`expired_at`/
  `cardinality`) under a `Session`, captured from a transcript by a pure, chat-injected pass
  (`memory.capture_session`). Reification is what makes a fact versionable + provenanced.
- **Merge, not append (B3).** `remember` embeds each fact and **dedups** against the *current*
  assertions by normalized `(subject, predicate, object)` (`_normalize`, ADR-12); re-affirming a fact
  raises its `confidence` (a recall tie-breaker) instead of adding a copy.
- **Fact identity (B9, ADR-29).** The same property phrased differently across sessions ("has version" /
  "is versioned") would never supersede itself, so a new wording is resolved onto an existing attribute key
  (embedding candidates + one LLM choice; an alias map means a wording is resolved once) and the coexistence
  check decides rivalry per pair — measured on the real development memory (stale "current" version facts 23 → 11).
- **Time: bi-temporal validity (ADR-27, refining ADR-18).** Each fact has **valid time** (when it held
  in the world — a stated date, else the session date, else the record time) and **transaction time**
  (when recorded / retracted). The pure `temporal.plan_merge` orders a subject+predicate's history **by
  valid time**, not processing order: a changed value **closes** the old interval, a same-instant clash
  or `--correct` **retracts** it, a backfill lands in history, `"many"` values coexist (confirmed by a
  veto-only LLM *can both be true at once?* check), future-dated facts wait for their date. Nothing is
  deleted (`SUPERSEDES` stays as provenance); "current" = valid now ∧ believed; `recall --as-of` /
  `--known-at` / `--timeline` read the history. In CoALA terms: valid time is a fact's *semantic*
  content, transaction time + session its *episodic* trace — the backfill bug was the learning step
  ordering knowledge by experience instead of by event.
- **Activation + forgetting.** `recall` ranks assertions by cosine × confidence × a **bounded** recency factor
  (`RECENCY_FLOOR` 0.9: recency only breaks ties — measured on LoCoMo, ADR-34 — and only for the kinds of fact that
  go stale, ADR-49; facts from discussed material ×0.75), and
  read-path `record_usage` / `fold_usage` (B1) + `decay` keep the usage overlay at a useful density. *Forgetting
  facts* is by **policy**, not decay (ADR-32): the nightly `sleep` archives one-off session events ("vX was pushed
  and tagged"), commit hashes and tautologies (`forgotten_at` — out of every view, never deleted) — decay had no
  signal to go on (2 of 1,218 facts ever re-affirmed; the junk is recalled *often*).
- **Measured externally (LoCoMo, ADR-34).** The long-conversation benchmark memory systems report on runs as
  `owiki eval --locomo`, capturing and recalling exactly as production does. It set recall recency to a tie-breaker
  (0.6 → 0.9), located the remaining losses in capture, and moved overall J from 50.0 to **60.7 %** with a local 30B via
  paired, adopted changes (relative event dates in capture; an inference-allowing answer prompt and a 20-fact recall
  budget in the harness; hybrid recall, v0.103, 61.6 % — not significant on its own, ADR-40; the question's time window,
  v0.104, 62.9 % — p ≈ 5·10⁻⁵, ADR-41); an episodic capture style
  (~2× facts) was measured and not adopted. A hand audit of 60
  judgments puts the local judge ≈ 7 points generous — paired comparisons stand, absolute numbers carry that caveat
  (`docs/path-b-memory.md` §13.7–13.11). Its more-facts finding reached production only after a measurement on
  the live path itself (ADR-35, §13.12).
- **Hygiene by policy, not model judgment.** Four times the local 30B model was measured as a judge *of* memory
  — a poisoning audit (ADR-30), a forgetting review (ADR-32), a staleness check against the wiki and update-aware
  capture (`docs/path-b-memory.md` §13.4–13.5) — and each time it confused "related" with "invalid" or dropped keep-facts.
  So memory keeps deterministic rules for what never to store / what to forget, and leaves judgments about
  *change* to **the writer that knows**: the coding agent records a new state with **`wiki_remember`** and names
  the facts it `replaces` (exact match; closed, kept as history — ADR-33).
- **Implicit constraints (opt-in, ADR-31).** A stored constraint ("can't stand noisy offices") shares no words
  with the request it should shape; `[memory] probes` spends one call to guess hypothetical user facts, whose
  best hits *about the user* get reserved slots under "Keep in mind".
- **Consolidation — the "sleep" pass (B5).** `openwiki consolidate` (and, nightly, `openwiki sleep` — fold the
  journal → forget → consolidate → decay) clusters the current assertions by embedding similarity (the
  doc-community Louvain, re-targeted, warm-started from the prior themes) and LLM-summarizes each new or changed
  cluster into a **`MemoryConcept`** theme (unchanged themes reuse their summary; `--budget N` caps a run's new
  summaries and leaves the rest *pending* for the next), then folds usage + decays. Like `Community` it's a *derived* view
  (recomputed, not snapshotted), so the consolidated footprint stays **bounded** as raw history grows;
  the theme summaries are the memory's "attractor" tier and support global search over memory.
- **Three-tier context assembly (B6).** `GraphStore.context_for(query, …)` fuses the tiers into one
  session context: **identity** (the project / `[memory] identity`) + **activation** (`recall`) +
  **attractors** (the themes the recalled facts belong to). Read-only + **fail-soft** (any tier may be
  empty). Exposed as the `context` CLI, the MCP `wiki_memory` tool, and — via `claude-code --hooks` —
  **Claude Code host hooks** (installable into any repo via `claude-code --hooks --into DIR`, bound to a
  memory project and pinned to the installing interpreter; capture runs in a detached worker that takes
  the graph lock only for the write — v0.84 — and captures every turn since the session's watermark, in bounded
  windows — v0.97; `UserPromptSubmit`→inject, `SessionEnd`/`PreCompact`→capture, `SessionStart`→resume (the
  last session handoff, ADR-36 — v0.98), through the fail-soft `owiki hook` command), so memory flows automatically. The cross-session eval scores it
  ("assembled" beats raw-log). *Load the concentrate, not the log.* Its size is a per-prompt cost, so it is set
  by measurement: `[memory] context_k` facts (16) within `context_budget` chars (3,000 ≈ 710 tokens on real
  prompts) — facts take the majority share plus whatever the themes don't need (ADR-35). The hook gives a session
  each fact, theme and the identity once per stretch, until a compaction or `/clear` (ADR-43).

The lifecycle is **independent of documents** (ADR-14/16): `graph-build` rebuilds the document tier but
preserves the remembered tier; consolidation touches memory, never documents. The payoff metric — *does
assembled memory make the next session better?* — is the cross-session eval (`eval --cross-session`,
§10). Full design + the staged B0–B6 plan: `docs/path-b-memory.md`.

**Portable memory (ADR-39).** Authoritative for remembered content (ADR-16) on an engine archived upstream (R10), the
remembered tier can leave the graph: as a **COGX** archive (`owiki memory export` — Cognee's exchange format: facts
with their valid time, sessions, themes, the identity; `--full` = a lossless backup that `memory import` restores
into an empty memory, themes included) and as a **Markdown view** (`memory/`, one file per subject, rewritten
deterministically by `sleep` for git). Another system's facts enter through `remember`, like any capture — under the
P0 policy and credential redaction.

**Hybrid recall (ADR-40).** Recall ranks by meaning (cosine × confidence × recency), and BM25 over the facts may swap
facts into the top k from the dense top 2k — on distinctive terms only (not the words in more than 5 % of the facts),
never reordering what stays. A recall aid, not a re-ranker: re-ranking by keywords displaced the facts that answered.
**The question's time window (ADR-41)** works the same way: a date the query names ("in July 2023", "last week")
becomes a window, and facts whose valid time falls in it may enter from the dense top 4k.

## 8.16 Observability (ADR-20)

Every Ollama call already returns latency + prompt/eval token counts; historically they were thrown
away. A pure, stdlib **metrics collector** (`metrics.py` — a thread-safe, bounded ring buffer +
`parse_ollama_stats`) captures them: the LLM/embedding backends record a `chat`/`embed` event per call
(best-effort — a metrics failure never breaks the call), the web layer records per-request `http`
events, and `openwiki build` diffs the collector per stage. It is **always-on, zero-config, no
dependency, and bounded** (so it's safe to leave running). Surfaced four ways: the CLI `ask` `⏱` footer,
the web **System** tab (`/api/metrics` — per-kind p50/p95 + token totals + a live event table), per-turn
`chat()` stats in the agent panel, and per-build-stage **duration + token spend** on the Projekt tab.
The point is honest visibility (it revealed that one agent "turn" is several model calls, and a slow
first answer is mostly cold-model *load* time), not a monitoring stack.

**Beyond the process (v0.121, ADR-55).** The collector lives per process, so a hook, a detached capture worker or a
scheduled `sleep` lost its numbers when it exited. The **run log** (`runlog.py`) keeps one line per such run in
`.openwiki/runs.jsonl` — duration, outcome, trigger, the collector's delta of model calls and tokens, and notes (the
inject hook's characters and facts, a capture's windows and failures). It is a file, not graph tables: hooks are graph
readers (ADR-38), and the log must work when the graph doesn't. `status`, the System tab (`/api/runs`) and `owiki
doctor` read it; Path C measures the inject hook's latency from it (C1.10).

## 8.17 Retrieval strategy — layered, and *measured* (ADR-9/21)

Retrieval is a stack of **opt-in** layers over one baseline, each earning its place through `owiki eval`
rather than assumption:

- **Dense (baseline).** Brute-force cosine over bge-m3 chunk embeddings (`search.py`). Strong on this
  corpus — which is *why* the add-ons below don't beat it here.
- **GraphRAG expansion (ADR-6/22).** Seeds + pages reached along graph edges (references / similar /
  shared-entity / typed **relations** / reinforced), re-ranked by the query. Doesn't lift retrieval
  *recall* on strong-embedder prose, but lifts **answer quality** + enables global search.
- **Hybrid (ADR-21).** BM25 (`lexical.py`) fused with dense via reciprocal rank fusion (`search_hybrid`)
  — catches exact tokens the embedder blurs. Ties dense on prose; **wins decisively on code**.
- **LLM re-rank (ADR-21).** One chat call reorders a wider candidate pool (`rerank.py`). On this corpus
  it *doesn't* help (drops MRR).

The discipline (ADR-9) is the crosscutting concept: **add a retriever as a scored row in `owiki eval`
before trusting it**, and match the technique to where the embedder is weak. Full numbers +
methodology: `docs/RAG-vs-GraphRAG.md`.

## 8.18 The semantic graph layer — entities, relations, resolution (ADR-12/22/23)

Over the structural + vector graph sits an **opt-in, LLM-extracted** semantic layer, built in three
deterministic-where-possible stages:

- **Entities (ADR-12).** One LLM call per page extracts typed named entities against a per-project
  ontology; resolved to a **deterministic** normalized key (`_normalize`) so spelling/plural/word-order
  variants merge without a model. `Entity` nodes + `Page-[:MENTIONS]->Entity`.
- **Typed relations (ADR-22).** A second per-page pass extracts subject–predicate–object triples *among a
  page's entities*, grounded to them and merged across pages into `Entity-[:RELATED_TO {predicate}]->Entity`
  — co-mention becomes a traversable graph, and expansion follows it (§8.17).
- **Resolution (ADR-23).** A corpus-wide pass merges same-concept variants the *deterministic* normalizer
  can't see (spacing, near-synonyms) into **canonical** entities with `aliases` + a `description` —
  embedding candidate clusters (high recall) confirmed by a small per-cluster LLM call (precision). It
  never drops an entity, and aliases make acronyms/synonyms findable.

The whole layer is additive (ADR-7, always-created empty) and derived (rebuilt each `graph-build`, never
snapshotted — unlike the remembered tier, §8.15), so store/agent code degrades gracefully when it's off.

## 8.19 World-model analysis (ADR-25)

OpenWiki holds two representations of the *same* corpus — the symbolic **graph** and the continuous
**semantic space** — plus a memory tier that changes over time. The `analysis/` package (`owiki analyze`)
measures their **structure and organization**; it is to *structure* what the eval harness (§8.17) is to
*retrieval*. All of it is **read-only + additive** (never mutates graph/index, per ADR-3) and **offline**
where possible (it reads the *stored* embeddings — no Ollama). The core is pure NumPy; the heavier bits
(silhouette/ARI, UMAP) sit behind an opt-in `[analysis]` extra and degrade gracefully.

- **Coupling** — the central, OpenWiki-specific idea: *where does the graph agree with the embedding
  geometry (redundant) vs. add non-semantic structure?* Per-edge-type endpoint-cosine **against a
  random-pair null** (the space is anisotropic, so lift-over-null, not raw cosine, is the signal), graph-vs-
  kNN neighbor overlap, community coherence, and the headline **graph reach** — the fraction of non-similarity
  edges the embedder would never rank as neighbors. This quantifies the RAG-vs-GraphRAG finding (≈36%).
- **Semantic map** — a 2-D projection (PCA, or UMAP with the extra) of the pages, coloured by community,
  graph edges overlaid — the Analyse tab makes the reach *visible*.
- **Gaps** — the analysis→improvement loop: ranked missing-cross-reference, near-duplicate, isolated-page,
  and entity-merge candidates (a to-do list, not just a dashboard).
- **Compare** — a coupling **fingerprint** is a compact, *relative*-metric description, so two diff directly
  (across corpora / versions / embedders / settings).
- **Memory dynamics** — over the Path B tier (§8.15): revision (supersession rate), consolidation coverage,
  temperature (hot/cold by decayed weight + confidence), breadth, and growth per session — the *learning*
  tier made legible.

Interpretability rests on **baselines** (the random-pair null, `--compare`), not absolute thresholds — the
same measured-claims discipline as ADR-9.

## 8.20 The web UI — surfacing the backend (ADR-26)

The browser SPA is a **delivery surface**, not a source of truth: it only calls the same read paths the
CLI/MCP use. Direction J (U1–U11) made it **capability-complete** — every major backend feature is now
explorable without the CLI — while holding the **stdlib server + no-build vanilla-JS** constraint (ADR-4):
no framework, no bundler, Markdown via one vendored `marked.min.js`.

- **Ten tabs** map to back-end methods (Projekt/Wiki/Graph/Begriffe/Analyse/Gedächtnis/Evaluation/System +
  the two doc tabs). The **Begriffe** browser surfaces entity resolution + relations (§8.18); the **Analyse**
  tab surfaces the world-model toolkit (§8.19); **provenance** tagging (`source`/`book`) filters a merged
  multi-source corpus (§8.14).
- The chat pane has an **Agent | Ask** split: *Agent* is the multi-turn tool/editing loop (§8.4); *Ask* is
  read-only RAG with interactive retrieval controls (GraphRAG/hybrid/re-rank/global/`k`, §8.17).
- **Streaming (SSE):** Ask answers stream token-by-token — `OllamaChat.chat_stream` → `RAGAgent.stream` →
  `WikiWebApp.ask_stream` → a `text/event-stream` response from the `ThreadingHTTPServer`, consumed by a
  `fetch`+`ReadableStream` client. Crucially the graph lock is held **only around retrieval**, so the long
  generation streams **lock-free** — consistent with the reader-XOR-writer model (§8.6, ADR-19).
- **Reader overlays (ADR-28):** the Wiki view appends a **"Verwandte Seiten"** panel (references,
  backlinks, typed relations, similar pages, shared entities — from `GraphStore.neighborhood`) and
  **auto-links** the first mention of each canonical entity to the Begriffe view — graph connectivity shown
  where people read, computed at read time, the page source untouched. Since v0.83 the text's own
  citations ("Abschnitt 1.6", "Seite 42") link **inline** to the page they resolved to
  (`REFERENCES.labels`, `GraphStore.citations`).
- **Time view (ADR-27):** the Gedächtnis tab reads the bi-temporal memory — *Stand am* (valid time,
  `as_of`) and *Wissensstand vom* (transaction time, `known_at`) pickers, a **Verlauf** timeline per
  subject+predicate, a validity column and überholt / zurückgezogen / geplant / **vergessen** (archived by
  `sleep`, ADR-32) badges, plus a "Material" badge for facts from discussed documents (ADR-30).
- Everything is **read-only + graceful**: a tab whose artifact is absent (no graph, no memory, no entities)
  shows a hint, not an error (ADR-7).

---
## 8.21 The memory theory — the concepts the building blocks share

The remembered tier, the semantic graph, retrieval and the world model are four views of one model; the theory
([`../memory-theory.md`](../memory-theory.md)) names what they share, so a new building block can be checked against
it:

- **A claim carries its indices.** Content, valid time, transaction time, source (and so authority), confidence, scope
  — an `Assertion` has all of them (ADR-15, ADR-27, ADR-30); an observation is a claim of the highest authority
  (ADR-56). A new kind of claim — a decision, a goal, a prediction — needs the same indices and an authority rank
  before it ships (theory §11, P6).
- **The gluing rule decides combination.** Two claims conflict only if they share identity (B9, entity resolution) and
  a one-valued property (cardinality — the membership relations of ADR-63), overlap in valid time (B7) and differ in
  value; authority decides first (ADR-56), then time (ADR-27). `temporal.plan_merge` is its implementation; the
  merge's trail (`graph.merges.jsonl`) records which input decided each closing (theory §5).
- **Evidence is kept; derived layers are caches.** Transcripts stay searchable (ADR-44), sources stay on disk, the
  memory is backed up nightly and exports losslessly (ADR-39, ADR-55); a claim can always be read back against what
  it came from. Forgetting archives (ADR-32); nothing the memory derived replaces its evidence.
- **Similarity selects, never decides truth.** Embeddings and BM25 parse a request onto the model and choose what the
  viewport shows (§8.17); which claims are current is decided by the merge, the ontology and observations — never by
  how close two sentences are in embedding space (theory §4.5).
- **Models propose; people and observations dispose.** A language model extracts, proposes laws, lessons and entity
  merges and checks pairs; acceptance belongs to a person (sensors, laws, approvals — decision 5) or to an observation
  (ADR-51, ADR-56, ADR-58).
- **Five errors, five rates.** False admitted, stale shown, wrongly hidden, missed, noise (theory §6): each mechanism
  fights one of them, and each is measured on the live path (§10.3).

## 8.22 The world model (Path C) — observed state, authority, laws, events

What Path C adds to the remembered tier (`docs/path-c-world-model.md` §2.1; ADR-50 – ADR-62):

- **Sensors and bindings (ADR-53, ADR-54).** A built-in sensor reads one value of an environment (git, a file
  pattern, a constant, a TOML key, a count, Ollama, a local HTTP endpoint, a process, the GPU, the test collection);
  a binding says which fact it writes and which remembered facts it governs, by a pattern over their wording. Nothing
  is written until a person accepts a binding's dry run (`owiki world accept`, decision 5).
- **The authority rule (ADR-56).** An observation outranks a belief in the facts its accepted binding governs: the
  observe pass closes a governed belief that differs, and a belief said against a current observation while it was
  known to hold is stored as a zero-length interval. The **read-time overlay** (ADR-57) applies the same rule to what a prompt is shown before the
  graph has caught up.
- **Laws and variables (ADR-58, ADR-59).** A law is a small whitelisted expression over the sensors' values and the
  built-in variables, proven on a planted violation and accepted by a person; co-change laws watch the git history.
  Laws are proposed from the history, from documents only on request (ADR-61). Every table is declared once in the
  registry (`graph/schema.py`), so a rebuild keeps and the export carries what no rebuild can recompute.
- **Events (ADR-60).** What the world model notices — a discrepancy, a violated law, a drifted decision, a change in no
  commit, a contested value — becomes one open event per key, resolved by the world or by a person.
- **The world slice (ADR-62).** The world's state for what a prompt touches — the variables it names or whose value is
  being changed, the laws on them, their open events — in at most a third of the context budget; off by default until
  measured (C2.11).
- **In the theory's terms**, Path C supplies the authority input of the gluing rule (observations), adds laws to the
  ontology, makes events the dynamics' visible output, and adds the world slice to the semantic layer
  (memory-theory §2, §5).

*Chapter complete. Cross-refs: runtime error paths → §6.14; the memory tier → §8.15 + ADR-14/15/16/18/27;
the theory's shared concepts → §8.21 + `../memory-theory.md`; the world model → §8.22 + ADR-50 – ADR-62 + §6.12 – §6.13;
observability → §8.16 + ADR-20; retrieval → §8.17 + ADR-9/21 + `docs/RAG-vs-GraphRAG.md`; the semantic
graph → §8.18 + ADR-12/22/23; world-model analysis → §8.19 + ADR-25; the web UI → §8.20 + ADR-26/28; the
no-auth risk → §11 R1; the project concept → §5, ADR-10/11, §7; the boundaries these concepts rest on →
§5.1 + ADR-1/2/7/13.*
