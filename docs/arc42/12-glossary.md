# 12. Glossary

> arc42 §12 — Domain and technical terms, so everyone means the same thing. **Status: complete.**

## 12.1 Domain terms

| Term | Definition |
|---|---|
| **Agentic wiki** | A knowledge base a pipeline builds from sources and that both humans and AI agents can query, explore, and edit. |
| **IR (Intermediate Representation)** | `ParsedDocument`: the format-neutral model (metadata + outline + pages) every source parses into and every downstream stage reads. |
| **Outline** | The document's TOC tree (`OutlineItem`, with a `level`); the wiki's page hierarchy derives from it. |
| **Wiki / WikiPage** | The split output: a tree of linked Markdown pages (`index.md`, `pages/*.md`, `wiki.json`). |
| **Chunk** | An overlapping word-window slice of a page's clean text, carrying provenance (page slug, PDF pages) — the unit of retrieval. |
| **Slug** | A filesystem-safe page id (e.g. `037-datenstrukturen`); the join key across wiki/index/graph. |
| **Project** | A folder with `openwiki.toml` grouping sources + built artifacts + settings so state persists. |
| **Community** | A cluster of topically related pages (Louvain over the page graph) with an LLM summary; the unit of **global search**. |

## 12.2 Retrieval & agents

| Term | Definition |
|---|---|
| **RAG** | Retrieval-Augmented Generation: retrieve top chunks → grounded prompt → cited answer. |
| **GraphRAG** | RAG plus graph expansion: seed pages' graph neighbors (incl. typed **relations**) are pulled in and re-ranked by the query. |
| **Hybrid retrieval** | Fusing dense (cosine) with lexical (**BM25**) rankings via **RRF** (`--hybrid`); catches exact tokens the embedder blurs. Ties dense on prose, wins on code (ADR-21). |
| **BM25** | The classic lexical relevance score (term frequency × inverse document frequency, length-normalized); the lexical half of hybrid retrieval (`lexical.py`, pure). |
| **RRF (Reciprocal Rank Fusion)** | Scale-free blend of two rankings: an item's score is Σ 1/(k+rank). Fuses dense + BM25 without reconciling score scales. |
| **Re-ranking** | An optional LLM pass (`--rerank`) that reorders a wider candidate pool by relevance (one chat call, `rerank.py`); measured, opt-in (ADR-21). |
| **Global search** | Answering a whole-corpus/thematic question from the community summaries (not chunk retrieval). |
| **Grounding** | The constraint (and metric) that answers use/cite only the provided excerpts. |
| **Provenance** | The source trail carried by chunks/answers (page slug, PDF page range) enabling citations. |
| **Embedder / ChatModel** | The pluggable backend protocols (implemented by `OllamaEmbedder` / `OllamaChat`). |

## 12.3 Graph & memory

| Term | Definition |
|---|---|
| **GraphStore / GraphBuilder** | The Kuzu read (query) and write (build) sides of the graph layer. |
| **SIMILAR_TO / REFERENCES / MENTIONS / RELATED_TO** | Vector-similarity, cross-reference, page→entity, and typed entity→entity edges. |
| **Entity layer** | Opt-in LLM-extracted typed entities (`Entity` + `MENTIONS`), normalized to merge surface variants — optionally enriched with typed **relations** (ADR-22) and **resolution** (ADR-23). |
| **Typed relation (`RELATED_TO`)** | An LLM-extracted subject–predicate–object edge between two entities (`{predicate, weight, pages}`); co-mention becomes a traversable graph, and GraphRAG expansion follows it (ADR-22). |
| **Entity resolution / canonical entity / alias** | The corpus-wide pass merging same-concept surface variants into one **canonical** `Entity` with an `aliases` list + an LLM `description` (embedding candidates + LLM verify, ADR-23). |
| **REINFORCES** | A usage-memory edge (weight + last_seen) strengthened when a connection is used and decayed over time. |
| **Reinforcement / decay** | Hebbian "strengthen on use" (`reinforce`) and time-based "forget" (`decay`, exponential half-life). |
| **Remembered tier** | The authoritative Path B memory subgraph (`Session`/`Assertion` + `SUPERSEDES`, plus the `REINFORCES` overlay); additive, preserved across doc rebuilds (ADR-16); active only in Second Brain mode. |
| **Session / Assertion** | A captured "day" of experience (`Session`) and a reified subject·predicate·object fact under it (`Assertion`, with a mirrored embedding) — the memory data model (ADR-15). |
| **SUPERSEDES / supersession** | A newer `Assertion` supersedes an older one (same normalized subject+predicate, different object); nothing deleted, so history stays queryable (ADR-18). Since B7 the edge is *provenance* (closer → closed); "current" is decided by the validity columns (ADR-27). |
| **Valid time / transaction time (bi-temporal)** | A fact's two time axes (ADR-27): **valid time** `valid_from`/`valid_to` = when it held in the world (its *semantic* content); **transaction time** `created_at`/`expired_at` = when OpenWiki recorded it / stopped believing it (its *episodic* trace). "Current" = valid now ∧ believed. |
| **As-of / known-at** | Point-in-time memory queries: `recall --as-of D` = what was *true* at D (valid time); `--known-at K` = what OpenWiki *believed* at K (transaction time) — e.g. before a later correction. The web's *Stand am* / *Wissensstand vom* pickers. |
| **Backfill / closed / retracted / planned** | A **backfill** = an older session remembered after newer ones; it lands *in* history instead of overwriting the present. A **closed** fact's interval ended (the world changed — *überholt*); a **retracted** one was never true (a correction, `remember --correct` — *zurückgezogen*); a **planned** one is valid only from a future date (*geplant*). |
| **Memory poisoning / security-sensitive memory policy (P0)** | An instruction hidden in pasted material (email, web page, log) that would come back as trusted memory in every later prompt. OpenWiki never persists instructions to AI assistants, security weakening, secrets/payments directed somewhere or standing authorizations — regardless of the fact's `source` tag, which injections launder (ADR-30); the policy matches Unicode-normalized text (ADR-37). |
| **Credential redaction** | Credentials — provider keys and tokens, private keys, JWTs, URL passwords, bearer tokens, `api_key = …` assignments — replaced by `[REDACTED]` wherever text enters memory: the transcript before capture, `remember()`, the journal, `wiki_remember`, the handoff note; `sleep` rewrites older facts (ADR-37). |
| **Provenance (`source`)** | Who put a fact into the conversation: `user` · `assistant` · `material` (discussed documents). A *soft* signal only — "Material" marker, ×0.75 recall weight (ADR-30). |
| **`wiki_remember` / replaces** | The opt-in MCP tool through which the host agent records facts — above all a **new state** when it makes a change — and names the remembered facts it makes outdated (`replaces`, matched exactly); queued to the journal, the fold closes the replaced facts (history kept). The fix for stale state the local model can't infer (ADR-33). |
| **Sleep / forgotten** | `openwiki sleep` — the nightly, schedulable memory maintenance pass: fold queued writes, **forget**, re-consolidate themes, decay usage edges. A **forgotten** fact (*vergessen*) was archived by policy — a one-off session event ("vX was pushed and tagged"), a commit hash, a tautology, or a P0-unsafe fact: out of recall and context, kept in the graph, visible to earlier `known_at` views (ADR-32). A **pending** theme was clustered but not yet summarized because a `--budget` run ran out; readers skip it and the next run summarizes it. |
| **Capture style / answer style** | Capture: **durable** (stable project facts, no session trivia — every production path) vs. **episodic** (every concrete detail of a conversation between people; a benchmark option, measured and not adopted). Answer (LoCoMo harness only): **infer** (default — best inference from the memories for "would / likely" questions) vs. **strict** (only what they say). |
| **LoCoMo / J score** | The public long-conversation memory benchmark (10 conversations, 1,986 questions: multi-hop, temporal, open-domain, single-hop, adversarial) memory systems report on; `owiki eval --locomo`. **J** = the share of answers an LLM judge accepts as matching the gold answer (Mem0-style generous matching), reported next to token F1 (ADR-34). Audited by hand (60 answers): the local judge never rejects a right answer and accepts ~8 % wrong ones (dates off by days), so J reads ≈ 7 points high. |
| **Host hooks / backfill (Claude Code)** | The Second-Brain wiring into a coding agent: `UserPromptSubmit` → `owiki hook inject` puts the assembled memory context into each prompt (a **chore prompt** — "push", "push and tag v1.2", a slash command, a later bare "ok" — gets none, v0.101; each fact once per **stretch** — until the next compaction or `/clear` — v0.107); `SessionEnd` / `PreCompact` → `owiki hook capture` captures every turn since the session's watermark, in bounded windows, in a detached worker; `SessionStart` → `owiki hook resume` injects the last session handoff. Installed with `claude-code --hooks [--into DIR]` (bound to a memory project, interpreter-pinned); always exit 0 so a hook never blocks a prompt. **`backfill`** imports existing Claude Code history as one dated session per day (§6.8). |
| **Approval step (staged write)** | With `[memory] approve_writes`, an agent's `wiki_remember` write waits in `graph.staged.jsonl` until a person approves it (`openwiki memory approve`, the Gedächtnis tab) — then valid from when it was staged, recorded when approved — or rejects it into an audit log (ADR-46). |
| **Co-change edge (`CO_CHANGED`)** | Two pages of a code corpus whose files changed together in git commits (count, weight, last), the use signal for code (ADR-48); shown as "changed together (git)" / "Oft zusammen geändert", refreshed by `openwiki cochange`. |
| **Lesson (from failures)** | A one-line "when …, … (because …)" distilled from a tool failure that was then fixed (`sessions.distill_lesson`); listed by `owiki sessions lessons` only when the same lesson was learned on two or more days (ADR-47). |
| **Volatile kind** | A fact of a kind that goes stale on its own — a plan, a count, a gap, a current version, a running state (`memory.volatile_kind`, ADR-45). Listed for review by `analyze memory --review`; not marked in the context (25 % of such facts were stale on blind labels). Since v0.113 the only facts recall's recency applies to (ADR-49). |
| **Session search** | The raw transcripts of earlier sessions, searched by full text (ADR-44): BM25 over every user and assistant turn, returned as verbatim, dated excerpts (`wiki_sessions`, `owiki sessions`), redacted and screened — the detail the remembered facts leave out. |
| **Session handoff** | What a session hands the next (ADR-36): `owiki handoff prepare` merges the agent's note (Next (start here), Summary, Decisions, Open threads, Ready-to-use prompts) with derived state — repository, memory, environment — into the memory project's `handoff/HANDOFF.md`; `resume`, and the `SessionStart` hook automatically, read it back with what changed since. `wiki_handoff` (MCP) and `/session-restart prepare \| resume` (a skill) drive it. |
| **Cue-trigger recall / constraint probe (P1)** | Recalling a constraint the user mentioned in passing ("can't stand noisy offices") for a later request that shares no words with it ("book a venue"). A **constraint probe** is a hypothetical user fact ("user cannot stand noise") one chat call guesses for the request; it reserves a recall slot for a fact *about the user*, shown first under "Keep in mind". Opt-in via `[memory] probes` (ADR-31). |
| **Attribute key / fact identity (B9)** | The canonical key a fact is merged under (`Assertion.attr`, normalized subject ␟ predicate): paraphrases across sessions ("has version" / "is versioned") are resolved onto one key by embedding candidates + one LLM choice, so the valid-time merge can order them (ADR-29). |
| **Cardinality / coexistence check** | Whether a predicate holds one value at a time (`one`: a port, a default) or several (`many`: the tools a project uses). The capture model tags it, but noisily, so before an invalidation a **veto-only** LLM check asks *"can both be true at the same moment?"* (`memory.facts_coexist`, ADR-27). |
| **MemoryConcept / consolidation** | A theme over a cluster of related current facts, with an LLM summary (`CONSOLIDATES` edges to its members) — the "sleep" pass (`openwiki consolidate`, B5). A *derived* view (recomputed, not snapshotted), like `Community`; supports global search over memory. |
| **Context assembly / `context_for`** | The B6 payoff: assemble a session's context from the three memory tiers — **identity** + **activation** (`recall`) + **attractors** (relevant `MemoryConcept`s) — into one block (`openwiki context` / MCP `wiki_memory`), sized by `[memory] context_k` (16 facts) and `context_budget` (3,000 chars ≈ 710 tokens per prompt, ADR-35). "Load the concentrate, not the log." |
| **Usage log** | The append-only `graph.usage.jsonl` sidecar a read-only `ask`/MCP writes to; the next writer folds it into `REINFORCES` edges — read-path reinforcement without the write lock (B1/ADR-17). |
| **Episode** | One dated narrative of a session (`memory.narrate_session`: 3–6 sentences, relative dates resolved), shown next to a query's facts — measured on LoCoMo (ADR-42), not yet in the live path. Distinct from COGX's `episode` record, which carries a session's turns. |
| **Time-window recall** | The question's time window (ADR-41): a date in a query ("on May 3, 2023", "in summer 2021", "last week") becomes a window (`temporal.question_window`), and facts whose valid time starts in it may enter recall from the dense top 4k (`[memory] temporal_weight`). |
| **Hybrid recall** | Memory recall with two signals: the embedding ranks the facts, and BM25 over their texts may swap facts into the top k from the dense top 2k — on distinctive terms (not the words in more than 5 % of the facts), the dense order kept (`[memory] lexical_weight`, ADR-40). |
| **COGX / portable memory** | Cognee's memory exchange format (v0.1: `manifest.json` + one JSONL file per record kind — facts, episodes, entities, memories, memory blocks), which Cognee's importers connect to Mem0, Zep / Graphiti, Letta and LangMem. `owiki memory export` writes the remembered tier as COGX (facts with their valid time; `--full` = a lossless backup), `memory import` restores it or remembers another system's facts (ADR-39). |
| **Memory view** | The readable Markdown mirror of the remembered tier — `memory/README.md` + one file per subject with its current facts and history — that `sleep` rewrites deterministically, so git shows what the memory learned (`[memory] markdown_dir`, ADR-39). |
| **Two-phase write / lazy graph** | How writes land during a session under Kuzu's reader-XOR-writer lock (ADR-38): a memory writer first **plans** on a read-only connection — the full merge with memoized model checks and cached embeddings (`dry_run`) — then takes the write lock only to **apply** it from the cache. Long-running readers use a **lazy graph** (`LazyGraph`): the graph is opened per call and closed again. |
| **Write-ahead journal** | The lock-free `graph.journal.jsonl` sidecar holding queued `remember`/`reindex` ops when the graph is read-only; a later writer folds it in (`fold_journal`) — the concurrency mechanism (ADR-19). |
| **Mode (Wiki / Second Brain)** | A per-project policy (`[memory] enabled`): Wiki = document tier only (default); Second Brain = document + remembered tiers (ADR-14). |
| **Path A / Path B** | A = the consolidation layer (communities / global search, done); B = agent-memory — **complete (B0–B6)**: authoritative graph (B0), read-path reinforcement (B1), contradiction versioning (B4), sleep consolidation (B5), and three-tier context assembly (B6). **Path B+** = the Second-Brain refinements: B7 bi-temporal assertions (landed, ADR-27); A2 hierarchical communities and B8 priming (next). |

## 12.4 Platform & tooling

| Term | Definition |
|---|---|
| **Ollama** | The local LLM/embedding server (`localhost:11434`) providing all inference. |
| **Kuzu** | The embedded graph + vector database (single file); pins the project to Python ≤3.13 on Windows. |
| **LadybugDB** | The actively developed community fork of Kuzu (R10). A spike ran OpenWiki on it (v0.102): a migration is mechanical (`EXPORT` / `IMPORT DATABASE`, or a rebuild + `memory import`), after three changes — the vector extension, the statement cache after DDL, an OpenWiki reader/writer lock (ADR-39). |
| **MCP** | Model Context Protocol — the stdio JSON-RPC interface exposing read-only `wiki_*` tools to coding agents. |
| **SPA** | The no-build vanilla-JS single-page app served by the stdlib web server. |
| **Fingerprint chain** | Per-stage input+param hashes in `.openwiki/state.json` enabling incremental builds; each stage also records **duration + token spend** (observability). |
| **Observability / metrics collector** | The in-process, bounded ring buffer (`metrics.py`, `COLLECTOR`) capturing per-call latency + tokens Ollama returns; surfaced in the CLI `ask` footer, the **System** tab (`/api/metrics`), chat turns, and per-build-stage on Projekt (ADR-20). |
| **owiki (distribution)** | The PyPI distribution name (the *import* package stays `openwiki`; `openwiki` is taken on PyPI). Ships a wheel/sdist + a Docker image; publishing is license-gated (ADR-24). |
| **bge-m3 / qwen3** | Default embedding / chat models (multilingual, strong on the German corpora). |
| **World-model analysis (`owiki analyze`)** | The read-only, offline `analysis/` toolkit measuring the *structure* of the knowledge — coupling, gaps, compare, memory dynamics (ADR-25, §8.19). To *structure* what eval is to *retrieval*; enriched by the `[analysis]` extra. |
| **Graph↔semantic coupling / graph reach** | How the symbolic graph agrees with vs. adds to the embedding geometry; **graph reach** = the fraction of non-similarity edges the embedder would never rank as neighbors (≈36% on NAUTILUS) — the graph's non-semantic structure, quantified. |
| **Coupling fingerprint** | The compact, *relative*-metric dict `analyze_coupling` returns; two diff directly via `analyze --compare` (across corpora / versions / embedders / settings). |
| **Semantic map** | The 2-D projection (PCA, or UMAP via the extra) of pages in the Analyse tab — coloured by community, graph edges overlaid. |
| **Gap-mining** | The analysis→improvement loop (`analyze gaps`): ranked missing-cross-reference, near-duplicate, isolated-page, and entity-merge candidates. |
| **Memory-tier dynamics** | `analyze memory` over the Path B tier: revision (supersession rate), consolidation coverage, temperature (hot/cold), breadth, growth — the *learning* tier made legible. |
| **Ask mode** | The chat pane's read-only RAG mode (vs. the *Agent* tool/editing mode): interactive retrieval controls (GraphRAG/hybrid/re-rank/global/`k`) + **streamed**, cited answers (ADR-26). |
| **SSE streaming** | Server-Sent Events (`text/event-stream`) from the stdlib server: Ask answers stream token-by-token (`/api/ask/stream` → `ask_stream` → `RAGAgent.stream` → `chat_stream`), the graph lock held only around retrieval (ADR-26). |
| **Begriffe browser** | The web UI's canonical-entity explorer (name · type · aliases · description · mention pages · typed relations you can walk entity→entity) — surfaces resolution + relations (ADR-26, §8.20). |
| **Provenance (source / book)** | Each page's origin after a multi-source merge: its top-level-ancestor file (`source`) + the `sources/` subfolder (`book`); drives the sidebar filter over nav + search (ADR-26). |
| **Verwandte Seiten (related-pages panel)** | The reader overlay under each wiki page (`/api/related/{slug}`): *Verweise* (references), *Erwähnt in* (backlinks), *Verwandte Themen* (typed relations), *Ähnliche Seiten* (`SIMILAR_TO`), *Gemeinsame Begriffe* (shared entities) — graph connectivity shown where people read (ADR-28). |
| **Inline citation link** | A cross-reference phrase in the prose ("Abschnitt 1.6", "Seite 42") turned into a link to the page the graph resolved it to — every occurrence, from `REFERENCES.labels`; `openwiki references` adds the labels to an older graph in place (ADR-28, v0.83). |
| **Entity auto-link** | The first whole-word mention of each canonical entity (or alias) in a rendered page, linked to its Begriffe entry client-side — the page source stays verbatim (ADR-28). |
| **Temporal eval** | `examples/eval_temporal.jsonl` — 13 cross-session scenarios in 8 kinds (backfill, point-in-time, change-date, correction, known-at, multi-valued, planned, control) scoring B7; 7/13 (v0.80) → 13/13 (v0.82). |

## 12.5 The memory theory (`docs/memory-theory.md`)

| Term | Definition |
|---|---|
| **Maintained model** | The theory's view of a long-term memory: a model kept from evidence by rules, governed by an ontology, shown through a viewport, judged by the decisions it improves — not a store of records. |
| **Evidence (L0)** | The record a memory is built from — transcripts, documents, code, sensor readings; kept, never replaced by what is derived from it. |
| **Claim (L1)** | A statement extracted from evidence, with its indices: valid time, transaction time, source and authority, confidence, scope. An `Assertion` is OpenWiki's claim. |
| **Knowledge** | A claim with a warrant (provenance and checks), an interval and a standing (proposed · accepted · current · past · retracted · forgotten) that survived the merge. |
| **Authority order** | The order in which conflicting claims are decided: observed > decided by a person > said > inferred (ADR-56). |
| **Taxonomy** | A hierarchy of kinds, nothing more. The *memory taxonomy* (episode, fact, observation, decision, law, theme, event …) is the theory's; the *domain taxonomy* (entity types) a project's, accepted by a person. |
| **Ontology (meta / domain)** | The taxonomy plus properties, cardinality, identity criteria and laws — what can be true together and what replaces what. The *meta-ontology* is fixed (the table registry, ADR-59); the *domain ontology* grows by proposal and acceptance. |
| **Cardinality / membership relation** | Whether a property holds one value at a time or many; a bare membership verb ("uses", "includes", "has") is many-valued within one capture (ADR-63). |
| **Knowledge graph** | The model's state and trajectory stored symbolically — reified (claims as nodes) and bi-temporal (ADR-15, ADR-27). |
| **Semantic layer** | The interface between language and the model: *parse* (words → nodes) and *project* (nodes → words). Similarity selects; it never decides truth. The wiki is its projection for people, the injected context its projection for agents. |
| **Viewport** | The part of the model shown for one decision — the context window filled anew per prompt within a budget. |
| **Gluing rule** | The rule for combining claims: they conflict only if identity, one-valued cardinality, overlapping valid time and differing values all hold; authority decides first, then time. Every measured memory bug was a wrong input to it. |
| **Merge trail** | `graph.merges.jsonl`: each verdict the merge acted on and what decided it (ADR-63). |
| **Memory scorecard** | Five error rates measured on the live path: false admitted, stale shown, wrongly hidden, missed, noise (theory §6, §10.3). |
| **Wrongly hidden** | A claim closed or forgotten while it still holds — the error the merge audit fights (ADR-63). |

## 12.6 Acronyms

| Acronym | Expansion |
|---|---|
| **ADR** | Architecture Decision Record (see §9) |
| **AGPL** | Affero General Public License (PyMuPDF's license; §2 LC1) |
| **ANN** | Approximate Nearest Neighbor (search — a scale option, §11 D3) |
| **arc42** | The architecture-documentation template these docs follow |
| **BM25** | Best Matching 25 — the lexical relevance function (hybrid retrieval, ADR-21) |
| **CI** | Continuous Integration (GitHub Actions runs the offline suite + Docker build, ADR-24) |
| **OIDC** | OpenID Connect (PyPI *trusted publishing* — token-less publish, ADR-24) |
| **PyPI** | The Python Package Index (distribution `owiki`, ADR-24) |
| **PCA / UMAP** | Principal Component Analysis / Uniform Manifold Approximation — the 2-D semantic-map projectors (PCA pure, UMAP via the `[analysis]` extra, ADR-25) |
| **ARI** | Adjusted Rand Index — community-vs-k-means agreement in the coupling analysis (needs the `[analysis]` extra, ADR-25) |
| **RRF** | Reciprocal Rank Fusion (blends dense + BM25 rankings, ADR-21) |
| **SSE** | Server-Sent Events (`text/event-stream`) — the web UI's token-streaming Ask answers (ADR-26) |
| **HNSW** | Hierarchical Navigable Small World (Kuzu's vector index; mirrored, not used for retrieval) |
| **HTTP / JSON** | HyperText Transfer Protocol / JavaScript Object Notation (the web API) |
| **IR** | Intermediate Representation (`ParsedDocument`) |
| **JSON-RPC** | JSON Remote Procedure Call (the MCP wire protocol, over stdio) |
| **KB** | Knowledge Base (a built wiki + index + graph) |
| **MCP** | Model Context Protocol (coding-agent tool interface) |
| **MoE** | Mixture of Experts (the default chat model's architecture) |
| **RAG / GraphRAG** | Retrieval-Augmented Generation / its graph-expanded variant |
| **SPA** | Single-Page Application (the no-build browser UI) |
| **TOML** | Tom's Obvious Minimal Language (`openwiki.toml`, config files) |

---
*Chapter complete. Path B terms landed (ADR-14–18); later terms cover the deepened graph (typed
relations, entity resolution — ADR-22/23), retrieval variants (hybrid, BM25, RRF, re-ranking — ADR-21),
observability (ADR-20), shipping (owiki, CI, OIDC — ADR-24), world-model analysis (coupling, graph
reach, fingerprint, semantic map, PCA/UMAP/ARI — ADR-25), the web UI (Ask mode, SSE streaming,
Begriffe browser, provenance — ADR-26; related-pages panel, entity auto-links — ADR-28), and bi-temporal
memory (valid / transaction time, as-of / known-at, backfill, retracted, coexistence check, temporal eval
— ADR-27), memory hygiene (poisoning, provenance — ADR-30), cue-trigger recall (constraint probes — ADR-31) forgetting (sleep, forgotten — ADR-32) and agent-recorded state (wiki_remember — ADR-33).*
