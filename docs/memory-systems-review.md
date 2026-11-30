# Agent-memory systems — a comparative review

OpenWiki's memory tier (Path B, [`path-b-memory.md`](path-b-memory.md)) compared with other agent-memory
projects, one at a time: what each one does, how it differs from ours, what we can learn from it — and,
where a lesson can be checked cheaply against our own data, the check. Each project is read from its source
code and docs, not its marketing, and measured against the same yardstick.

**The yardstick:** purpose and runtime · store and data model · capture (write path) · retrieval (read
path) · time and contradictions · consolidation · forgetting and hygiene · identity and procedural memory ·
agent writes · surfaces and sharing · evaluation.

**The summary** of the series — all eighteen at a glance, what separates them, where they agree, where OpenWiki
stands, and the plan — is in [`agent-memory-summary.md`](agent-memory-summary.md).

## Contents
1. [waku-agent](#1-waku-agent) (reviewed 2026-10-03)
2. [Zep / Graphiti](#2-zep--graphiti) (reviewed 2026-10-03)
3. [Mem0](#3-mem0) (reviewed 2026-10-03)
4. [Letta (MemGPT)](#4-letta-memgpt) (reviewed 2026-10-03)
5. [Cognee](#5-cognee) (reviewed 2026-10-03)
6. [LangMem](#6-langmem) (reviewed 2026-10-03)
7. [Hindsight](#7-hindsight) (reviewed 2026-10-03 — first of the world-model shortlist)
8. [MIRIX](#8-mirix) (reviewed 2026-10-03)
9. [AriGraph](#9-arigraph) (reviewed 2026-10-03)
10. [Nemori](#10-nemori) (reviewed 2026-10-03)
11. [memory-champ](#11-memory-champ) (reviewed 2026-10-03)
12. [Hermes Agent](#12-hermes-agent) (reviewed 2026-10-04)
13. [A design report: predictive world models through transfer entropy](#13-a-design-report-predictive-world-models-through-transfer-entropy)
    (reviewed 2026-10-04 — a proposal, not a system)
14. [HippoRAG 2](#14-hipporag-2) (reviewed 2026-10-08 — first of the brain-inspired shortlist)
15. [The Missing Knowledge Layer](#15-the-missing-knowledge-layer) (reviewed 2026-10-08)
16. [A human-inspired memory architecture (Microsoft)](#16-a-human-inspired-memory-architecture-microsoft) (reviewed 2026-10-08)
17. [OpenCog Hyperon and Hyperon-MCP](#17-opencog-hyperon-and-hyperon-mcp) (reviewed 2026-10-08)
18. [MemOS](#18-memos) (reviewed 2026-10-08)
19. [Generative Agents](#19-generative-agents) (reviewed 2026-10-09 — the last of the shortlist)
20. [A survey: architectures of agentic second-brain systems](#20-a-survey-architectures-of-agentic-second-brain-systems)
    (reviewed 2026-10-18 — a survey of the field, not a system)
21. [NVIDIA Auto Ontology](#21-nvidia-auto-ontology) (reviewed 2026-11-29 — on request; a semantic layer for text-to-SQL
    with a conversation memory)
22. [agentmemory](#22-agentmemory) (reviewed 2026-11-30 — on request; shared memory for many coding agents)
- [Across the series — what it suggests for OpenWiki](#across-the-series--what-it-suggests-for-openwiki)
- [Candidates — world models and CoALA](#candidates--world-models-and-coala)

---

## 1. waku-agent

*Source: [github.com/ShenSeanChen/waku-agent](https://github.com/ShenSeanChen/waku-agent) at `24b4cbb`
(2026-10-02). MIT, except `hosted/` (Elastic License 2.0). Python ≥ 3.11, `pip install waku-agent`.*

**What it is.** A personal assistant (terminal, a browser dashboard, a voice wake word, Telegram / Discord /
WhatsApp) written as a readable teaching blueprint around four pillars — harness, loop (~95 lines),
memory, eval/LLM-ops. It uses cloud models by default (Anthropic, OpenAI, Gemini, OpenRouter, … one key)
and keeps its state in one SQLite file, `~/.waku/state.db`. A companion hosted service, **Waku Memory**
(waku.one), shares one memory across Claude Code, Codex, Grok Bot and Waku over MCP.

### How its memory works
- **Semantic:** a `facts` table — a subject plus one self-contained sentence — searched with SQLite FTS5
  (BM25 keyword ranking, no embeddings), top 4. A `FactStore` protocol swaps in Supabase pgvector, Mem0,
  Zep or LangMem, all held to one conformance suite.
- **Episodic:** one dated sentence per consolidation ("2026-07-10: planned the Acme demo with Alex"),
  ranked by keyword relevance, then recency.
- **Procedural:** `SKILL.md` files (the Anthropic Agent Skills format), matched by keyword overlap with each
  skill's name and description; a skill's body enters the prompt only on a match. The agent can write new
  skills (`create_skill`), and `waku skill export` carries them to Claude Code and Codex.
- **Identity:** a `SOUL.md` persona plus the current local time in every prompt; `update_soul` lets the
  agent append "learned rules" (append-only for the agent; a human rewrites in the dashboard).
- **Retrieval gate:** before a turn touches memory, a small model answers "does this message need the
  user's memory?" and writes the search query. It fails open (any error → retrieve).
- **Slot gate** (opt-in, an external classifier, Jev): scores each retrieved fact on "how much does leaving
  it out change the answer?" (kept at ≥ 0.5) and each proposed fact on "would a later answer need it?".
- **Consolidation:** every 6 exchanges, one small-model call distills the unconsolidated chat log into facts
  and one episode. Loss-safe: if the call fails, the log stays unconsolidated for next time.
- **Agent edits:** `manage_memory` searches, updates and deletes facts and episodes in place.
- **Mirrors:** `MEMORY.md` is regenerated after every turn, and each fact is also written as its own file
  (Claude Code's memory layout), then synced to Waku Memory under a scope (`global` or `project:…`).
- **Evaluation:** deterministic (0/1) and LLM-judge suites kept strictly apart, and a release gate that needs
  100 % of the first and a threshold on the second; every call's tokens go to a permanent spend ledger.
  Memory-specific evals are still "proposed" (recall across sessions; the gate must *not* fire on an
  unrelated question). A lab runs Mem0, Zep, LangMem and pgvector each on its own terms with three
  sentences, the third contradicting the second ("our launch is in May" → "actually, it moved to June"),
  then asks exactly, paraphrased and in Chinese.

### Side by side

| | waku-agent | OpenWiki (Path B) |
|---|---|---|
| Purpose | a personal assistant (calendar, notes, messages) behind many gateways | the memory under a coding agent (Claude Code), next to a document wiki |
| Models | cloud by default, any provider | local only (Ollama: a 30B chat model + bge-m3) |
| Store | SQLite: facts, episodes, chat log | Kuzu graph: subject–predicate–object assertions under sessions, themes, the wiki graph |
| Capture | every 6 exchanges: facts as sentences + one episode | at session end / compaction, or backfilled: facts with valid-from date, cardinality and source |
| Retrieval | gated; keyword top 4 (+ optional slot gate) | every prompt; embedding similarity × confidence × recency, 16 facts in 3,000 chars |
| Time and contradictions | none in its own store — both launch dates stay retrievable (its docs say Zep and LangMem do better) | valid + transaction time, supersession, as-of / known-at, attribute resolution, a coexistence check |
| Consolidation | chat log → facts (that *is* its capture) | facts → summarized themes, incremental |
| Forgetting and hygiene | deletion by agent or human; no poisoning defense in the memory code | policy-based forgetting (`sleep`), source tags, a source-independent unsafe-instruction policy |
| Identity | `SOUL.md`, rules the agent can append | the project's identity text |
| Procedural memory | `SKILL.md` skills, written by the agent, exportable | out of scope (the host owns skills) |
| Agent writes | in-place update / delete | `wiki_remember`: the new state + the facts it replaces, closed, not deleted |
| Sharing | one hosted memory across agents (MCP), scoped | per project, local |
| Human view | `MEMORY.md`, one file per fact, dashboard tabs | the Gedächtnis tab, Analyse → Dynamik |
| Evaluation | deterministic + judge suites, a release gate; memory evals proposed | cross-session, temporal, poisoning and cue-trigger sets; LoCoMo (overall J 60.7 %) |

### What we learn
1. **A memory gate — skip memory when a turn doesn't need it.** The idea most relevant to us: our hook
   injects ≈ 710 tokens into every prompt, and in the v0.96 data 16 of 80 judged prompts got no helpful fact
   among the top 16 (§13.12). We checked the cheap version offline on those 80 prompts — skip the context
   when the best recall score is below a threshold — and **it does not work**: the top scores of prompts
   with nothing helpful (0.53–0.63) overlap those with helpful facts (from 0.54, median 0.62). At a threshold
   of 0.58 it skips 24 prompts, only 9 of them useless, and loses 64 helpful facts. A per-fact cutoff below
   the top score fares no better: within 0.08 of the top it keeps 70 % of the facts and 74 % of the helpful
   ones. Similarity scores in bge-m3's crowded space can't make this call; it needs a semantic judgment, as
   waku makes with a small model. On our side that is a local LLM call per prompt — the cost that keeps
   constraint probes off by default — or a small dedicated classifier. Open; worth measuring only with a
   small, fast model.
2. **Episodic summaries.** One dated sentence per session gives "what happened when" a home that
   subject–predicate–object facts lack, and LoCoMo's temporal category (45.8 %) is our weakest. Cheap to
   test: one sentence per existing session, added to the assembled context, the temporal questions
   re-answered paired. (Not the same as the D14 episodic *capture style* — more facts per session — which
   was measured and not adopted.)
3. **A readable mirror.** `MEMORY.md` and one file per fact make memory greppable, diffable and portable
   to other agents. An `owiki memory export` (current facts with their validity, plus themes) would be cheap
   and would let the memory travel into git or another agent's memory.
4. **Standing user rules in the identity tier.** `update_soul` keeps a user's standing instructions in the
   persona, which is always in context; ours are ordinary facts that must win recall to appear. A small slot
   for user-stated conventions next to the identity would fix that — but it is exactly the persistence path
   the P0 policy guards (standing authorizations), so it would have to pass the poisoning set first.
5. **The three-sentence contradiction probe.** A compact, vivid check of what B7 does (May → June closes
   May; asked exactly, paraphrased and in another language). Our temporal set covers it more thoroughly; the
   probe makes a good demo.
6. **Eval hygiene.** Deterministic and judged evals kept apart, and a release gate over both: we do this
   informally; a recorded gate (the test suite + the regression sets before a version bump) would make it a
   rule.

### What we would not adopt
- **Keyword-only retrieval as the default.** Its docs name the weakness themselves (paraphrases, other
  languages); dense recall with bge-m3 handles German and paraphrase.
- **In-place edits of facts by the agent.** They lose history; `wiki_remember` closes the old fact instead.
- **A row store without contradiction handling** — the gap waku's own lab demonstrates.
- **Cloud models and a hosted shared memory by default.** OpenWiki stays local-first. Sharing one memory
  across agents is the one capability we lack, and its privacy price is why.
- **Skills inside the memory store** — procedural memory belongs to the host.

**In short.** OpenWiki is further along on time, contradictions and their history, on hygiene against
poisoning, on themes, and on measured results against an external benchmark. waku is further along on
product surface (gateways, voice), on sharing memory across agents, on procedural memory, on the per-turn
memory gate, and on keeping memory types apart (facts, episodes, skills, persona) where we fold everything
into one fact store.


---

## 2. Zep / Graphiti

*Sources: [github.com/getzep/graphiti](https://github.com/getzep/graphiti) at `3c42764` (2026-09-30),
`graphiti-core` 0.30.2, Apache-2.0, Python ≥ 3.10; the paper "Zep: A Temporal Knowledge Graph Architecture for
Agent Memory" (Rasmussen et al., [arXiv 2501.13956](https://arxiv.org/abs/2501.13956), January 2025). Zep is the
managed commercial service built on Graphiti (its own graph engine, users and threads, sub-200 ms retrieval);
Graphiti is the open-source framework reviewed here.*

**What it is.** A framework that builds a temporal "context graph" from a stream of episodes (messages, text,
JSON): entities as nodes with summaries that evolve, facts as edges between two entities with a validity window,
the raw episodes as provenance, and communities. Backends: Neo4j, FalkorDB, Amazon Neptune, and Kuzu
(deprecated, below). It works with any model but is built for models with structured output (OpenAI by default);
Ollama works through an OpenAI-compatible client, with the warning that small models break the JSON schemas.
Usage telemetry is on by default (opt-out).

### How its memory works
- **Episodes:** the raw input, stored verbatim with a reference time (`valid_at`); every derived entity and fact
  lists the episodes it came from. Optional *sagas* chain episodes into threads, each with an incrementally
  merged "knowledge brief" in which newer facts win.
- **Write path, per episode:** several LLM calls. (1) Extract entities, with the last 10 episodes as context and
  optional Pydantic entity types as a prescribed ontology. (2) Resolve them against existing entities — exact and
  MinHash-LSH fuzzy matching on names, an LLM for the rest. (3) Extract facts between entity pairs: a relation
  type, a paraphrased fact sentence, and `valid_at` / `invalid_at` resolved from relative expressions against the
  reference time. (4) **One call per new fact**, shown two candidate lists found by hybrid search — existing facts
  between the same two entities (duplicates?) and the most similar facts anywhere (contradicted?) — returning both
  verdicts. (5) Update the entity summaries.
- **Time:** bi-temporal — `valid_at` / `invalid_at` in the world, `created_at` / `expired_at` in the system. A
  contradicted fact is closed at the new fact's `valid_at`; a new fact older than a contradicting one is closed
  itself, so out-of-order ingestion lands in history. Nothing is deleted.
- **Retrieval:** hybrid search over facts, entities, episodes and communities — cosine + BM25 + breadth-first
  search from given entities — reranked by reciprocal rank fusion, MMR, a cross-encoder, graph distance to a
  center entity, or episode-mention counts; 10 facts by default. All four timestamps can be filtered, but the
  default search does **not** exclude invalidated facts: it returns them with their window, and the context
  template tells the model a fact holds only between its dates.
- **Communities:** label propagation over the entity graph with map-reduce summaries; a new entity joins the
  community most of its neighbors belong to, and a full rebuild re-clusters.
- **Agent access:** an MCP server (`add_memory`, `search_nodes`, `search_memory_facts`, `delete_entity_edge`,
  `delete_episode`, `add_triplet`, `build_communities`, `summarize_saga`, `clear_graph`, …) and a REST service.
- **Evaluation:** a graph-building eval on the LongMemEval oracle set (one episode per message). The paper reports
  DMR 94.8 % vs MemGPT 93.4 %, and on LongMemEval accuracy up to +18.5 % with 90 % lower latency than a
  full-context baseline. LoCoMo is publicly disputed: Zep blogged 84 %; Mem0's CTO showed that adversarial
  questions had been counted in the numerator but not the denominator and recomputed **58.44 % ± 0.20**
  ([zep-papers #5](https://github.com/getzep/zep-papers/issues/5), 2025-05-08, still open); Zep reported
  **75.14 % ± 0.17** J against Mem0's 66.88 % (68.44 % with its graph) and ≈ 73 % for full context, and criticized
  LoCoMo itself — it fits in a context window, tests no knowledge updates, and has data-quality errors
  ([Zep blog](https://www.getzep.com/blog/lies-damn-lies-statistics-is-mem0-really-sota-in-agent-memory/),
  2025-05-06).

### Side by side

| | Graphiti / Zep | OpenWiki (Path B) |
|---|---|---|
| Purpose | a framework (and a managed service) for agent context graphs, partitioned by `group_id` | the memory under a coding agent, next to a document wiki, per project |
| Models | hosted models with structured output by default; Ollama possible, small models fragile | local only (a 30B chat model + bge-m3) |
| Store | Neo4j / FalkorDB / Neptune (Kuzu deprecated): entities, facts as edges, episodes, communities, sagas | Kuzu: reified subject–predicate–object assertions under sessions, themes |
| Unit of memory | a fact *between two entity nodes*, plus per-entity summaries | a self-contained fact; subject and object are strings, not linked entities |
| Capture | per episode (often per message): five or more LLM calls, one per new fact | per session: one capture call + lazy merge checks (attribute resolution, coexistence) |
| Time | bi-temporal; invalidation when an LLM finds a contradiction among similar facts | bi-temporal; invalidation by a valid-time plan within an attribute group, a coexistence check |
| Retrieval | hybrid (cosine + BM25 + graph search), five rerankers; history included, with windows | cosine × confidence × recency; current facts only (as-of / timeline on request); a budgeted three-tier context |
| Consolidation | entity summaries, label-propagation communities, saga briefs | warm-start Louvain themes over facts |
| Forgetting and hygiene | none — facts are invalidated, never forgotten; no injection defense found | policy-based forgetting (`sleep`), source tags, an unsafe-instruction policy, decay |
| Provenance | raw episodes stored; each fact lists its episodes | a session id per fact; transcripts stay outside the graph |
| Ontology | prescribed (Pydantic entity and edge types) or learned | free-form facts (the wiki side has a configurable entity ontology) |
| Agent writes | MCP `add_memory`, `add_triplet`, deletes | `wiki_remember` (closes, never deletes) |
| Evaluation | LongMemEval graph-building eval; DMR + LongMemEval in the paper; LoCoMo disputed (58–84 %) | cross-session sets; LoCoMo 60.7 % J (local judge, audited ≈ 7 points generous) |

### What we learn
1. **Our graph database is archived upstream.** Graphiti deprecates its Kuzu driver because "the upstream Kuzu
   project is no longer maintained": Kùzu Inc. archived the repository on 2025-10-10, and its team later joined
   Apple ([gdotv](https://gdotv.com/blog/kuzu-legacy-embedded-graph-database-landscape/),
   [HN](https://news.ycombinator.com/item?id=45560036)). OpenWiki runs on Kuzu 0.11. It works, but there will be no
   fixes, no security updates and no new wheels — the missing Python 3.14 wheel on Windows fits that picture.
   Successors include **LadybugDB**, a community fork of Kuzu that is actively developed, and **FalkorDBLite**,
   an embedded, Python-first engine of a different lineage. This belongs in the arc42 risk list, with a spike:
   does LadybugDB run our schema and Cypher (the vector index, shortest paths, `list_transform`)?
2. **Show history, not only the present.** Graphiti hands the answering model superseded facts with their
   validity window; we filter to current facts. For time questions ("when did X change", "what did Y use before")
   the history may be exactly what is needed. Cheap to test on LoCoMo's temporal questions (45.8 %, our weakest
   category): re-answer with recall that includes closed facts, marked with their intervals, paired on the same
   graphs — plus the temporal set. On the live path stale facts would be distractors, so perhaps only for
   time-shaped questions.
3. **Keep the specifics in each fact.** Graphiti's extraction prompt is visibly tuned on LoCoMo-style dialogue
   ("Nate plays games on a Gamecube"): never generalize "Gamecube" to "gaming console", keep every proper noun,
   number, brand and color. That is a sharper form of D14's goal that does not double the facts — our durable
   prompt may paraphrase specifics away. A capture-only probe first (do the gold answers survive in the facts?),
   then a paired LoCoMo run.
4. **Entities as first-class nodes.** Every Graphiti fact hangs between two resolved entities, each with a
   summary that evolves, which enables graph search (breadth-first from the entities in a query, reranking by
   graph distance) and "everything about X" in one hop. Our memory facts carry subjects as strings: attribute
   resolution (B9) groups paraphrases of one property and themes group topics, but nothing joins "Kuzu" across
   facts. A larger design step, close to B8 (spreading activation); worth keeping in mind, not starting now.
5. **Contradiction candidates by similarity across all facts.** One call decides duplicates and contradictions
   among the most similar facts anywhere, not only within an attribute key — fewer kinds of calls than our
   resolve-then-coexist path, but exactly the kind of local-model judgment that failed us before; with a 30B it
   would need its own measurement.
6. **A full-context baseline.** Zep reports ≈ 73 % for full context on LoCoMo (GPT-4o-mini) — the reference every
   memory system claims to beat. Our LoCoMo harness has no full-context condition. Adding one (each conversation
   is 16–26 k tokens, so it needs a 32 k context on the local model) would tell whether our memory beats simply
   pasting the conversation, with our model.
7. **Benchmark numbers swing by 15–25 points with harness choices.** The Zep / Mem0 dispute (84 → 58.44 vs
   75.14) came from category handling, prompts and judge setup. Our practice — categories 1–4, paired comparisons,
   a judge audit — is the right one; vendor numbers are not comparable with ours and should never sit next to
   them without that caveat.
8. **Episode threads with merged briefs (sagas)** make two reviewed projects with an episodic summary tier
   (waku: one dated sentence per session), which strengthens the case for testing episode summaries (§1,
   lesson 2).

### What we would not adopt
- **Several LLM calls per message, one per new fact.** Affordable with a hosted model, not with a local 30B on a
  12 GB GPU; one capture call per session with lazy checks is the local-first trade-off.
- **Unfiltered retrieval as the default.** A superseded fact returned without a filter (waku's lab saw exactly
  that with Zep) is a risk in a context injected into every prompt; history on request (as-of, timeline), or
  only for time-shaped questions.
- **A graph server** (Neo4j, FalkorDB): OpenWiki stays embedded. **Telemetry on by default.**
- **No forgetting and no poisoning defense** — both proved necessary on real data (31 % junk in the injected
  context before `sleep`; injections that launder their own provenance).

**In short.** Graphiti is the closest relative of our memory tier: B7 was designed after the same bi-temporal
idea, and both keep history instead of deleting it. Graphiti is further along on the entity graph and its
summaries, on hybrid retrieval with graph search and rerankers, on prescribed ontologies, on provenance back to
raw episodes, and on production scale. OpenWiki is further along on cost per session with a local model, on
forgetting and hygiene against poisoning, on bounded context assembly, and on audited measurement. And its README
surfaced the most urgent finding of this review series so far: Kuzu, our graph database, is archived.


---

## 3. Mem0

*Sources: [github.com/mem0ai/mem0](https://github.com/mem0ai/mem0) at `abb81c8` (2026-10-01), `mem0ai` 2.2.1,
Apache-2.0, Python ≥ 3.10; the paper "Mem0: Building Production-Ready AI Agents with Scalable Long-Term Memory"
(Chhikara et al., [arXiv 2504.19413](https://arxiv.org/abs/2504.19413), April 2025); the
[research page](https://mem0.ai/research) and the [benchmark repository](https://github.com/mem0ai/memory-benchmarks)
for the April 2026 algorithm. Mem0 ships as an open-source library, a self-hosted server and a hosted platform; this
review reads the library and its Claude Code plugin.*

**What it is.** A memory layer for assistants and agents — user, session and agent memories behind `add` and
`search` — with some twenty vector-store backends, a CLI and plugins for Claude Code, Codex, Cursor, OpenCode and
others. It defaults to OpenAI models (`gpt-5-mini`, `text-embedding-3-small`). In April 2026 it replaced its
best-known design — an LLM deciding ADD / UPDATE / DELETE / NONE for each new fact against similar old ones — with
**single-pass, add-only extraction**: "memories accumulate; nothing is overwritten".

### How its memory works
- **Write path, one LLM call:** the new messages, the last 10 messages of the session, the 10 most similar
  existing memories (for deduplication and links) and an *observation date* go into one extraction call. Out come
  **self-contained, contextually rich memories of 15–80 words**: motivations, feelings and who was present kept in;
  relative dates resolved to absolute ones ("the week of May 15, 2023"); numbers exact; facts mentioned in passing
  inside a request extracted too; recommendations the assistant gave; photo descriptions. A change is one memory
  with both states: "User switched from almond milk to oat milk lattes after developing an almond sensitivity". Then
  an MD5 hash drops exact duplicates, each memory is embedded and lemmatized for BM25, a history table logs the ADD,
  and spaCy named entities are linked across memories through an entity store (exact or ≥ 0.95 similar names).
  The pipeline never updates or deletes; an explicit `update` / `delete` API and a per-memory `expiration_date`
  exist.
- **Retrieval:** semantic search over-fetches (max(4 × limit, 60)), BM25 over the lemmatized texts (sigmoid-
  normalized, adapted to query length), and an entity boost for memories linked to entities named in the query
  (≤ 0.5, smaller for entities linked to many memories); the three signals add up, after a threshold on the semantic
  score.
- **Time:** in the open-source library a memory carries only `created_at`. Event time on `add` (`timestamp`), a
  reference date on `search` and search-time decay are **platform-only** — the library raises an error for the
  first two and points to the hosted platform. There are no validity intervals and no supersession: a change lives
  in the wording of a transition memory, and the answering model sorts it out.
- **Procedural memory:** a verbatim summary of an agent's execution history, for long-running agents.
- **Claude Code plugin:** hooks record prompts, answers, changed file paths and failed commands locally without a
  model call; a detached worker sends a batch every 5 exchanges (sooner for large ones, after 5 idle minutes, and
  at session end) to the hosted platform. Extraction sorts memories into **shared project memory** (per repository:
  conventions, decisions, constraints, working commands, failed commands with their fixes) and **personal memory**
  (preferences), with categories (`project_knowledge`, `decisions_and_constraints`, `workflows`,
  `problems_and_fixes`, `results`). **Recall is automatic only on a session's first prompt** (≥ 20 characters, up to
  5 memories); after that Claude searches through an MCP tool (3 results by default, ≤ 4,000 characters).
  Credential-shaped values (bearer tokens, `sk-…` keys, AWS and GitHub tokens, private keys, JSON secrets) are
  redacted before anything is sent. Telemetry goes out under the account's email address.
- **Evaluation:** the 2025 paper reports LoCoMo J 66.88 % (68.44 % with graph memory), a 26 % relative gain over
  OpenAI's memory, and 91 % lower p95 latency and > 90 % fewer tokens than full context. The April 2026 algorithm
  reports **LoCoMo 92.5** (single-hop 94.6, multi-hop 95.4, open-domain 82.3, temporal 92.5; 1,540 questions, i.e.
  categories 1–4) at a top-200 retrieval budget of ~6,900 tokens, LongMemEval 94.4 and BEAM 64.1 (1 M tokens) /
  48.6 (10 M) — with gpt-4o answering and judging and gpt-4o-mini extracting, on the hosted platform, which the
  README says "includes proprietary optimizations not available in the open-source SDK". The benchmark repository
  reports each score at top 10 / 20 / 50 / 200.

### Side by side

| | Mem0 | OpenWiki (Path B) |
|---|---|---|
| Purpose | a memory layer for assistants and agents (library, server, platform), plugins for many coding agents | the memory under a coding agent, next to a document wiki, per project |
| Models | OpenAI by default, any provider | local only (a 30B chat model + bge-m3) |
| Store | any of ~20 vector stores + SQLite history + an entity store | Kuzu: reified subject–predicate–object assertions under sessions, themes |
| Unit of memory | a contextually rich sentence (15–80 words) | an atomic fact with validity interval, cardinality, source |
| Capture | one add-only call per batch of messages, with similar memories as context | one call per session, then a valid-time merge with lazy checks |
| Time | `created_at` only in the library; event time, reference dates and decay are platform features | bi-temporal: valid + transaction time, supersession, as-of / known-at |
| Contradictions | none — transitions are written into the memory text; the reader resolves | an older value is closed when a newer one replaces it (history kept) |
| Retrieval | semantic + BM25 + entity boost, additive | cosine × confidence × recency; BM25 within the dense pool since v0.103 |
| Live injection (Claude Code) | up to 5 memories on a session's first prompt, then agent-driven search | 16 facts (≈ 710 tokens) on every prompt |
| Hygiene | credential redaction in the plugin; no poisoning or forgetting policy in the library | an unsafe-instruction policy, policy-based forgetting, source tags; no credential redaction |
| Scope | shared project memory vs personal memory, categories | one memory per project |
| Evaluation | LoCoMo, LongMemEval, BEAM (open harness, platform numbers, gpt-4o) | cross-session sets; LoCoMo 60.7 % J (local 30B, audited ≈ 7 points generous) |

### What we learn
1. **Inject once per session, then let the agent pull.** Mem0's Claude Code plugin gives up to 5 memories on the
   first prompt and leaves the rest to an on-demand search tool; our hook injects ≈ 710 tokens into every prompt.
   That is a third answer to the same cost, after waku's model-judged gate and the score threshold that failed us
   (§1) — a structural one that needs no judgment. Cheap to offer as a project setting (inject on every prompt, or
   on the first prompt and after compaction, with `wiki_memory` for the rest). The token saving is certain; whether
   the agent pulls memory when it needs it can only be observed in real sessions.
2. **Redact credentials before capture.** The plugin strips credential-shaped values before anything leaves the
   machine. Our capture is local, but a key pasted into a session could become a fact that is injected into every
   later prompt and listed in the Gedächtnis tab: the P0 policy blocks instructions to *send* secrets, not secret
   values themselves. Pure, deterministic and cheap — the same patterns applied to the transcript before capture
   and to facts in `remember()` as the last line of defense. A clear gap.
3. **Add-only extraction, reasoning at read time.** Mem0 dropped its model's UPDATE / DELETE decisions; the README
   credits the new algorithm with +21 points on LoCoMo (alongside other changes). It matches our experience that
   model judgments of memory hurt, yet we still make two at write time (attribute resolution, the coexistence
   check). Testable as an ablation: replay the captured LoCoMo facts we already saved into fresh graphs with every
   fact kept current, re-answer, paired — does our write-time temporal logic help or hurt there?
4. **Rich memories, one transition per memory.** The old state, the new state and the reason in one sentence.
   Our triples are atomic and drop motivations, feelings and who was present — what open-domain questions ask
   (45.8 %). This is *richer* facts, not more of them (more, D14, did not pay off): a capture probe on gold-answer
   coverage, then a paired LoCoMo run.
5. **Hybrid recall.** BM25 and entity matches next to the embedding catch names, titles and exact terms that dense
   recall blurs. Our own wiki search showed it (hybrid wins on identifier-heavy text, `RAG-vs-GraphRAG.md`
   Finding 4), yet memory recall is dense-only. Cheap: `lexical.BM25` over the fact texts fused with the dense ranking;
   testable by re-answering LoCoMo, paired.
6. **Bigger retrieval budgets on the benchmark.** Mem0 reports scores at top 10 / 20 / 50 / 200 and headlines
   top-200. Our k 10 → 20 gave +5.7 points; k 40–50 is a cheap re-answer on LoCoMo (the live path keeps its budget).
7. **Project and personal scope, and categories.** Shared repository memory (conventions, decisions, failed commands
   with their fixes) apart from personal preferences, each memory tagged with a category. "Problems and fixes" is a
   kind of memory our capture may underweight, and categories would let the context put decisions and constraints
   first.
8. **Incremental capture.** A batch every 5 exchanges or after an idle spell, so memory lands during a long session
   and survives a crash; ours waits for session end or compaction.

### What we would not adopt
- **The platform split.** Event time, reference dates, decay and the headline numbers belong to the hosted platform;
  the open library has none of them. Telemetry under the account's email.
- **No validity model at all.** With gpt-4o reading, transition sentences may suffice; with a local 30B and memory
  injected into every prompt, keeping stale states out matters more — but lesson 3 is how to find out.
- **spaCy as a dependency** for entity matching — BM25 over the fact texts first.

**In short.** Mem0 is the most benchmark-driven of the projects reviewed so far: its open-source library is a
deliberately simple add-only vector memory with hybrid retrieval, while its temporal features and headline numbers
live in the hosted platform. Its numbers (gpt-4o answering and judging) are not comparable with ours. What it
teaches is concrete and cheap to test: inject once and let the agent pull, redact credentials, fuse BM25 into
recall, try larger benchmark budgets, write richer facts, and check whether our write-time temporal logic earns its
place.


---

## 4. Letta (MemGPT)

*Sources: [github.com/letta-ai/letta](https://github.com/letta-ai/letta) — now a landing page: the Letta V1 Python
server is retired, unsupported and kept on an `archive` branch; current development is
[github.com/letta-ai/letta-code](https://github.com/letta-ai/letta-code) at `0828add` (2026-10-02),
`@letta-ai/letta-code` 0.34.2, Apache-2.0, TypeScript (Node ≥ 22.19). Background: "MemGPT: Towards LLMs as
Operating Systems" (Packer et al., [arXiv 2310.08560](https://arxiv.org/abs/2310.08560), October 2023);
"Sleep-time Compute" (Lin et al., [arXiv 2504.13171](https://arxiv.org/abs/2504.13171), April 2025); the Letta blog
post ["Benchmarking AI Agent Memory: Is a Filesystem All You Need?"](https://www.letta.com/blog/benchmarking-ai-agent-memory/)
(2025-08-12).*

**What it is.** MemGPT (2023) treated the LLM as an operating system for its own context: a small main context
with editable memory blocks (persona, human), plus external *recall* storage (the conversation history) and
*archival* storage (a vector store) that the agent pages in and out through function calls; it also introduced the
DMR benchmark. Letta, the company behind it, has since turned it into **Letta Code**: a stateful agent harness
(CLI, desktop app, browser, Slack / Telegram / Discord) whose agents keep memory, identity and skills across
sessions and machines, rewrite their own context, and "dream" in the background. It runs against Letta Cloud by
default or a local backend, with the user's own model keys.

### How its memory works
- **MemFS — memory as a git repository of Markdown files.** A root `MEMORY.md` index; *core* files at the root,
  always in the system prompt (each with `name` and `description` frontmatter); *deferred* memory in child
  directories, which the agent sees only as a tree with descriptions and reads on demand; `skills/` as procedural
  memory; `ARCHIVE.md` for retired context with dated entries. The repository can sync to GitHub. A pre-commit
  validator enforces caps per file and for all core memory, a maximum depth, and read-only files.
- **Writes.** The primary agent edits its memory files directly. A background *memory* subagent applies requested
  updates in a private git worktree whose commits the harness merges (conflicts resolved by reading both sides).
  The *reflection* subagent — "dreaming", the successor of sleep-time agents — runs every N steps or at context
  compaction (off by default on native Windows). It reads recent transcripts (or several, with already-reflected
  "replay" slices for cross-session patterns) and ranks learnings: **mistakes and corrections first**, then
  preferences, new facts, contradictions, reusable procedures. It filters out ephemeral details, converts relative
  dates to absolute ones, **fixes a contradicted entry at its source** instead of appending the new version,
  archives retired context, maintains skills (update / extend / deprecate / split / create, preferring "none"),
  and commits with a structured message. Its changes apply automatically, or wait for the agent's review.
- **Retrieval.** No vector recall of facts: core memory is always in context; deferred files and skills are opened
  by the agent from their names and descriptions; a message search covers all conversations, including other
  agents'.
- **Time.** Git history is the record of every memory change; facts themselves carry no validity intervals.
- **Hygiene.** The prompts forbid persisting secrets and ephemeral logs; read-only files protect what must not
  change; a Secrets feature (cloud) hides secret values from the context.
- **Evaluation.** A gpt-4o-mini agent given the raw LoCoMo conversations as files, with `grep`, semantic file
  search, `open` and `close`, searching iteratively, scored **74.0 %** — above Mem0's 68.5 % — from which Letta
  concludes that memory "is more about how agents manage context than the exact retrieval mechanism". The
  sleep-time compute paper reports ~5× less test-time compute at equal accuracy and up to +13 % / +18 % accuracy on
  stateful math benchmarks when a model works through a context before the questions arrive.

### Side by side

| | Letta Code | OpenWiki (Path B) |
|---|---|---|
| Purpose | a stateful agent harness (a coding agent and always-on assistant) whose agent owns its memory | the memory under someone else's coding agent, next to a document wiki |
| Models | the user's models (frontier by default), Letta Cloud or local backend | local only (a 30B chat model + bge-m3) |
| Store | Markdown files in git (core, deferred, skills, archive) | Kuzu: subject–predicate–object assertions under sessions, themes |
| Who curates | the agent itself + a dreaming subagent with shell and edit tools | a capture prompt + deterministic merge and hygiene rules |
| Capture trigger | every N steps or at compaction (+ on request) | session end / compaction (+ backfill, `wiki_remember`) |
| Contradictions | the stale entry is edited at its source; git keeps the old version | the old fact is closed (valid-time interval); the graph keeps it |
| History | git log (who, when, why) | bi-temporal: valid + transaction time, as-of / known-at |
| Retrieval | core always in context; the agent opens deferred files; message search | similarity recall, 16 facts + themes injected per prompt |
| Raw conversations | searchable (recall memory) | not kept in the memory tier |
| Procedural memory | skills maintained by reflection | out of scope |
| Limits | caps enforced by a pre-commit hook | a char budget at context assembly |
| Evaluation | DMR (MemGPT); LoCoMo 74.0 % with an iterative filesystem agent (gpt-4o-mini) | cross-session sets; LoCoMo 60.7 % J (local 30B, audited ≈ 7 points generous) |

### What we learn
1. **Git as the history and export layer.** Letta keeps all memory as Markdown in git: readable, diffable,
   portable, every change a commit with its reason — so a contradiction can be fixed in place, because git keeps
   the old version. For us that is the natural shape of the memory export that risk R10 calls for: render the
   current facts (per theme or subject, with their validity) as Markdown into a git repository at every `sleep`,
   so history and portability stop depending on Kuzu, and a person can review, diff or revert. (waku's
   `MEMORY.md` mirror, §1 lesson 3, is the same idea.)
2. **An index instead of a fixed dose.** Letta's agent always sees a small curated core plus a tree of what else
   exists, and opens the rest itself. That is a fourth answer to the per-prompt cost, after waku's model gate, the
   score threshold that failed us and Mem0's first-prompt injection: inject the identity and the **theme labels as
   a table of contents**, and let the agent call `wiki_memory` for details. Our themes already form that index;
   today their summaries are injected only when recalled facts hit them.
3. **Iterative search beat extracted memory on LoCoMo.** Letta's 74.0 % came from an agent searching the raw
   conversations again and again, not from extracted memories. Two consequences: (a) keep the raw sessions
   searchable, as MemGPT's recall memory and Graphiti's episodes do — a session search tool would let an agent find
   what capture dropped; (b) an *agentic* answer condition in our LoCoMo harness — the local 30B with recall and
   transcript search as tools, a few iterations — would test whether iteration helps a 30B as it helps gpt-4o-mini.
   Our multi-hop and temporal losses are where it should show.
4. **Corrections first.** Letta's reflection ranks mistakes and corrections — user feedback, frustration, failed
   retries — above everything else. Our capture is tuned for durable project facts and decisions, yet corrections
   ("that was wrong because…", "don't do X here") are what a coding agent most needs so as not to repeat a mistake.
   A capture-rule change, measured on the cross-session sets — and checked against P0, so that corrections of the
   assistant's behavior stay distinguishable from injected instructions.
5. **Limits as code.** A pre-commit validator caps core memory and protects read-only files: size and identity
   integrity enforced mechanically, not by prompt. Our context budget is enforced at assembly; that `wiki_remember`
   cannot touch the identity tier is worth keeping that way.
6. **Reviewable memory updates.** Dreaming can stage its changes for review before applying them. Our agent writes
   already wait in the journal until the next fold — a natural review point we don't expose (a command that lists
   pending operations and lets a person drop one).

### What we would not adopt
- **An agent as the curator.** Letta's reflection is a capable agent with shell and edit tools rewriting files;
  it presumes a strong model. With a local 30B we measured four times that model judgments of memory hurt (path-b
  §13), which is why our curation is deterministic.
- **Free-form Markdown as the only store.** No machine-readable validity, no as-of queries, no per-fact
  confidence — we want the export, not a replacement.
- **Cloud by default.** Letta Cloud holds memory, identity and conversations unless the user opts for local; and
  automatic dreaming is off on native Windows, our platform.

**In short.** Letta has moved furthest from "memory as a database": memory is the agent's own context, kept as
files in git, curated by the agent and a dreaming subagent, with git as the history and the agent's own search as
retrieval. OpenWiki sits at the database end — structured facts, validity intervals, an assembled context — built
for a local model that cannot be trusted to curate. The two meet at three cheap ideas: a git-tracked Markdown
export (which also mitigates R10), a context that is an index plus a pull, and raw sessions kept searchable.


---

## 5. Cognee

*Sources: [github.com/topoteretes/cognee](https://github.com/topoteretes/cognee) at `b32d8af` (2026-10-01), `cognee`
1.6.2, Apache-2.0, Python 3.10–3.14; its BEAM evaluation report (`cognee/eval_framework/beam/REPORT.md`); the
[Claude Code plugin](https://github.com/topoteretes/cognee-integrations/tree/main/integrations/claude-code) README;
the paper "Optimizing the Interface Between Knowledge Graphs and LLMs for Complex Reasoning" (Markovic et al.,
[arXiv 2505.24478](https://arxiv.org/abs/2505.24478), 2025).*

**What it is.** A knowledge and memory engine for documents, code, conversations and agent sessions — "a company
brain" — behind four operations: `remember`, `recall`, `improve`, `forget`. It turns text into chunks, an
LLM-extracted entity–relationship graph, summaries and embeddings, and code into a graph of symbols. Its default
stack is embedded: SQLite, LanceDB for vectors, and a graph store that was **Kuzu and is now LadybugDB**. It runs
without an LLM key (local GLiNER extraction and local embeddings), with Ollama, or with hosted models; plugins exist
for Claude Code, Codex and OpenClaw, and an MCP server for other clients.

### How its memory works
- **Permanent memory:** `cognify` chunks each document, extracts entities and relationships with an LLM (optionally
  guided by an ontology), writes summaries, and embeds everything; a *global context index* organizes the local
  summaries into a tree with one root. An optional event graph extracts timestamped events.
- **Sessions:** turns are first stored as session memory. *Candidate lessons* carry a confidence and
  **helpful / harmful counts** from feedback that an LLM detects in later user turns; a lesson is served only while
  it has never been rated harmful and its confidence is ≥ 0.75. At the end, **session distillation** curates the
  session in batches (one curator call each), checks each proposed lesson against prior lessons for novelty, lets a
  writer accept or reject it with a reason ("why learned"), and cognifies the accepted lessons into the graph. The
  curator may not promote a claim that exists only in an assistant answer unless the user or a candidate backs it.
  A watermark makes sure a failed call never marks a session as distilled.
- **Retrieval:** some twenty strategies — chunks, BM25 over chunks, summaries, triplets, graph completion with
  decomposition or chain of thought, Cypher, natural language to Cypher, agentic completion, code, skills — and a
  router. The `TEMPORAL` strategy has an LLM extract the time window a question refers to ("in 2015", "before X",
  "now") and searches events within it.
- **Time:** no validity intervals on facts; time lives in the event graph and in that query-time window.
- **Portability:** **COGX**, a memory exchange format — a manifest plus one JSONL file per record kind: documents,
  episodes (turns with timestamps), entities (type, description, aliases), *facts* (subject, predicate, object,
  `valid_at` / `invalid_at`, confidence, provenance), Mem0-style memories and Letta-style memory blocks. Importers
  exist for Mem0, Zep / Graphiti, Letta and LangMem.
- **Claude Code plugin:** hooks capture prompts, tool traces and answers into session memory; memory is injected on
  **every prompt** (a 12 s budget, ≤ 12,000 characters); **before Claude reads a file, facts about that file are
  injected** (once per session); session-to-graph improvement runs after 60 idle seconds, every 150 tool calls, and
  at session end. Credentials, authorization values, database URLs and private keys are redacted by default, and
  paths such as `.env` are never captured. It runs against a local Cognee server by default.
- **Evaluation:** BEAM — **0.79** at 100 K tokens (one held-out conversation, 20 questions, four rounds) and
  **0.67** at 10 M, explicitly called exploratory because its question-type routing was tuned on the scored
  questions. The report also discusses overfitting to a fully public benchmark and says no ablations were run.
  Earlier HotpotQA comparisons are archived.

### Side by side

| | Cognee | OpenWiki (Path B) |
|---|---|---|
| Purpose | a knowledge + memory engine (documents, code, sessions), a "company brain" | the memory under a coding agent, next to a document wiki |
| Models | none needed (GLiNER + local embeddings), Ollama, or hosted | local only (a 30B chat model + bge-m3) |
| Store | SQLite + LanceDB + **LadybugDB** (formerly Kuzu) | Kuzu 0.11 (archived upstream, R10) |
| Unit of memory | chunks, entities, relationships, summaries; distilled session lessons | subject–predicate–object facts with validity |
| Capture | session turns → curator + writer calls → lessons → cognify | one capture call per session → valid-time merge |
| Time | an optional event graph; query-time windows | bi-temporal facts, as-of / known-at |
| Feedback | helpful / harmful counts per lesson; harmful ones withheld | confidence from re-affirmation; `wiki_remember` replacements |
| Retrieval | ~20 strategies + routing | similarity recall + themes, 16 facts per prompt |
| Live injection | every prompt (≤ 12,000 chars) + facts about each file Claude reads | every prompt (≤ 3,000 chars) |
| Hygiene | credential redaction, denied paths, an assistant-claim grounding rule | the unsafe-instruction policy, forgetting, source tags |
| Portability | COGX export / import, importers from four other systems | COGX export / import and a Markdown view since v0.102 (R10) |
| Evaluation | BEAM 0.79 (100 K, held out) / 0.67 (10 M, exploratory) | cross-session sets; LoCoMo 60.7 % J (local 30B) |

### What we learn
1. **The Kuzu → LadybugDB path, already walked.** Cognee runs `ladybug` 0.19.0 behind a `kuzu` compatibility
   package (`from ladybug import *` — the API is near-identical), reads each database's on-disk storage code
   (Kuzu 0.11.3 writes 39, Ladybug 0.19.0 writes 43), and migrates by running `EXPORT DATABASE` in a venv with the
   old engine and `IMPORT DATABASE` in the new one. The caveats it documents: storage-corruption fixes in 0.18.2 and
   0.19.1; 0.19.1 segfaulting mid-write in its CI (hence the pin on 0.19.0); no JSON extension published for
   0.19.1; Windows wheels that no longer bundle OpenSSL, so a DLL shim is needed or the first open fails with
   "Could not find lbug C API shared library"; macOS ≤ 14 limited to 0.17. **Ladybug publishes Windows wheels for
   Python 3.13 and 3.14** (checked with `pip download`), so the move would also lift our 3.13 ceiling. The R10 spike
   now has a map.
2. **Export in an existing exchange format.** Our assertions map onto COGX facts almost field for field — subject,
   predicate, object, `valid_from` → `valid_at`, `valid_to` → `invalid_at`, confidence, the session as provenance;
   sessions map to episodes, wiki entities to entities, and the rest (cardinality, source, attribute key,
   transaction times, forgotten) goes into metadata. An export to COGX makes the memory R10 needs to protect
   portable not only across engines but across memory systems — paired with the readable git-tracked Markdown view
   (§4).
3. **Memory triggered by the file being read.** Cognee's plugin injects facts about a file at the moment Claude
   reads it. Our dev memory is full of module-level facts ("`context_for` recalls 16 facts by default") that today
   surface only when a prompt's wording happens to match. A hook before file reads that recalls with the file's path
   or module name as the query is a structural trigger — like an index plus pull (§4), it needs no judgment.
4. **Credential redaction is standard among coding-agent plugins** — Mem0 and Cognee both do it (credentials,
   authorization headers, database URLs, private keys, plus denied paths like `.env`). It strengthens §3, lesson 2.
5. **Feedback on served memory.** Cognee withholds a lesson once it has been rated harmful. Our facts gain
   confidence only by being restated. The cheap version for us: `wiki_remember`'s `replaces` already marks a fact as
   wrong; a way for the agent to flag an injected fact as stale or irrelevant could lower its confidence without any
   model judgment.
6. **A grounding rule for assistant claims.** Cognee's curator never promotes a claim that only the assistant made.
   We store assistant-established facts freely (source `assistant`), and some have been wrong — the dev memory once
   held the assistant's mislabel of an arc42 section until `wiki_remember` corrected it. Worth measuring first: how
   many of the dev memory's wrong facts are assistant-only?
7. **Time in the question.** The `TEMPORAL` retriever extracts the window a question refers to; our recall ignores
   times in the query unless a caller passes `as_of`. For LoCoMo's temporal questions (45.8 %), extracting explicit
   dates, months and years from the question (rules first, the local model for the rest) and boosting facts whose
   validity overlaps the window is a cheap paired test.
8. **Honest reporting, and BEAM.** The BEAM report keeps a held-out score apart from an in-sample one and names the
   overfitting risk of a public benchmark — the standard we hold ourselves to. BEAM itself tests knowledge updates,
   contradiction resolution, event ordering, abstention and preference following — what B7 is built for, and what
   LoCoMo lacks (Zep's critique, §2). A candidate for our next external benchmark.

### What we would not adopt
- **The weight.** A relational, vector and graph database with migration chains, access control and a distributed
  mode, in some 2,500 Python modules.
- **A chain of curator and writer calls per session** — several model calls to curate memory, the pattern our local
  measurements argue against.
- **A per-prompt budget of 12,000 characters**, four times ours, measured nowhere in the plugin.

**In short.** Cognee is the most "platform" of the five systems: a knowledge engine over documents, code and
sessions, with a session layer that distills lessons, feedback counts, provenance, an exchange format and a
time-window retriever. For OpenWiki it turns out to be the most practically useful review so far: it has already
taken the Kuzu → LadybugDB path we face (R10), and COGX gives our planned memory export a ready-made target.


---

## 6. LangMem

*Source: [github.com/langchain-ai/langmem](https://github.com/langchain-ai/langmem) at `48e3c11` (2026-10-02),
`langmem` 0.0.30, MIT, Python ≥ 3.10, built on LangChain / LangGraph / trustcall. Recent activity is maintenance:
the last commits are dependency bumps and documentation fixes.*

**What it is.** A toolkit of memory primitives for LangGraph agents rather than a memory system: memory managers
that turn conversations into memories, tools an agent calls to manage and search its memory, prompt optimizers that
rewrite an agent's instructions, and a summarization node for short-term memory. Storage is LangGraph's `BaseStore`
— in process by default (memories are lost on restart) or Postgres — with namespaces such as `("memories",
"{user_id}")`.

### How its memory works
- **Memory types, cleanly framed:** *semantic* memory as a **collection** (many documents, searched at run time) or
  a **profile** (one schema-typed document per user, updated in place, always current); *episodic* memory as stored
  successful interactions; *procedural* memory as the agent's own instructions.
- **Memory manager:** one structured-extraction call sees the conversation plus the current memories and may insert
  new documents, patch existing ones (JSON patch) or delete them, for up to `max_steps` passes ending with a `Done`
  tool. Its default instructions ask it to extract with stated confidence ("p(x)"), consolidate and compress, remove
  incorrect or redundant memories, and draw conclusions by deduction, induction and abduction. A store manager first
  has a model write search queries to fetch the related existing memories (5 by default), and can run *phases* — for
  example extract, then consolidate — with different instructions.
- **Hot path vs background:** the agent can manage memory itself through tools during a conversation, or a
  background manager reflects afterwards. The `ReflectionExecutor` **debounces** per thread: each new submission
  cancels the pending one, so reflection runs once a conversation has been quiet for N seconds.
- **Procedural memory:** prompt optimizers (`gradient`, `metaprompt`, `prompt_memory`) propose a new system prompt
  from conversation trajectories and feedback.
- **Retrieval, time, evaluation:** semantic search and metadata filters through the store; no time model —
  contradictions are resolved by the model rewriting memories (waku's lab, §1: three sentences in, two memories out,
  "launch is scheduled for June (updated from May)"); no evaluation in the repository.

### Side by side

| | LangMem | OpenWiki (Path B) |
|---|---|---|
| Purpose | a toolkit of memory primitives for LangGraph agents | the memory under a coding agent, next to a document wiki |
| Models | hosted by default (OpenAI / Anthropic via LangChain) | local only (a 30B chat model + bge-m3) |
| Store | LangGraph `BaseStore` (in-memory default, Postgres) | Kuzu (archived upstream, R10) |
| Memory shapes | collections, typed profiles, episodes, prompts | facts with validity; themes; an identity string |
| Write path | a model inserts, patches and deletes documents, in several passes | one capture call, a deterministic valid-time merge |
| Contradictions | resolved by rewriting the memory (no history) | the old fact is closed and kept |
| Background | debounced reflection after N quiet seconds | capture at session end / compaction |
| Procedural memory | prompt optimizers rewrite the agent's instructions | out of scope |
| Evaluation | none in the repository | cross-session sets; LoCoMo 60.7 % J (local 30B) |

### What we learn
1. **A profile next to the collection.** A typed profile — one document that is always current and always in
   context — next to the searched collection. waku's learned rules and Letta's core files are the same idea: three
   of the six systems keep a small, curated, always-present core. Ours is only the hand-written identity string;
   user-stated conventions must win recall to appear. An automatically maintained core (user-sourced conventions,
   decisions with high confidence) is the candidate — subject to the poisoning set, as noted in §1.
2. **Debounced background capture.** Reflect once the conversation has been quiet for N seconds, each new message
   pushing it back. Mem0 (every 5 exchanges), Letta (every N steps), Cognee (after 60 idle seconds) and LangMem all
   capture *during* a session; we capture at session end or compaction only. With the detached worker and the
   journal already in place, an idle-triggered capture is mostly plumbing; deduplication absorbs the overlap.
3. **Procedural memory as proposed instruction edits.** LangMem's optimizers rewrite the agent's prompt from
   feedback. For a coding agent the procedural memory is `CLAUDE.md`. A command that *proposes* `CLAUDE.md` edits
   from remembered corrections and conventions would close that loop — proposals only: `CLAUDE.md` is the user's
   file.
4. **Stated uncertainty.** Memories can carry a probability in their text. Our confidence comes only from being
   restated; hedged statements ("we might switch to X") are captured like settled ones. A capture tag for hedged
   facts (lower starting confidence) is cheap — B7 already gives planned facts their own status.

### What we would not adopt
- **Model-driven rewrites and deletes** — the contradiction disappears into a parenthetical; no history, no as-of.
- **An in-process store by default**, and the LangChain / LangGraph / LangSmith stack as a dependency.
- **A library in maintenance mode** as a foundation.

**In short.** LangMem is a toolkit rather than a system — the clearest conceptual framing of the six (semantic
memory as profiles or collections, episodic, procedural; hot path vs background), but with no storage, time model or
evaluation of its own, and little recent development. Its lessons are conceptual: keep a small profile-like core
next to the facts, capture in the background once a conversation goes quiet, and treat `CLAUDE.md` as procedural
memory the system can propose edits to.


---

## 7. Hindsight

*Sources: [github.com/vectorize-io/hindsight](https://github.com/vectorize-io/hindsight) at `f7dd3f4` (2026-10-02),
`hindsight-api` 0.10.2, MIT, Python ≥ 3.11; the paper "Hindsight is 20/20: Building Agent Memory that Retains,
Recalls, and Reflects" (Latimer et al., [arXiv 2512.12818](https://arxiv.org/abs/2512.12818), December 2025); the
README of its coding-agents integration. The first project from the world-model shortlist below.*

**What it is.** An agent memory server — API and UI; Docker, pip, Kubernetes, or embedded in a Python process with
an embedded Postgres — with Python, TypeScript and Go clients, a CLI, an MCP server, integrations for dozens of
frameworks and about twenty coding agents. It works with 25+ model providers, local ones included (Ollama, LM
Studio, llama.cpp); a hosted cloud is optional. Memories live in **banks** — one per user, agent or project — each
with a *mission* (what to track) and *disposition* traits (skepticism, literalism, empathy) that shape how it
reasons.

### How its memory works
- **World facts and experiences, kept apart.** Retain extracts *world* facts (objective facts, including the user's
  preferences, rules and corrections) and *experiences* (what the agent itself did, tried, decided). Each fact
  has *what / when / where / who / why*, a kind — an event with `occurred_start` / `occurred_end`, or an ongoing
  state without dates — and entities (always including "user" when the fact is about the user). References are
  resolved into names ("my roommate" + "Emily" → "Emily (user's roommate)"), relative dates are written as
  absolute ones, and coarse dates span their whole period ("in March 2026" → the entire month). A fact also keeps
  **`mentioned_at`** — when its source said it, which may be long after the event. Facts stay as recorded; entity,
  temporal and causal links connect them.
- **Observations — beliefs in a derived layer.** A background consolidator merges facts into one belief per facet,
  each with its source-fact ids, a proof count and supporting quotes. Its rules read like lessons learned: prefer
  updating an observation over creating a sibling; one facet per observation; match by entity, not by topic; a
  state change updates the observation with its date ("owned a 2019 Honda Civic; sold it on March 15, 2025");
  cascade to every affected observation; preserve history; **never do arithmetic** on counts; every create,
  update and delete carries a reason, which is audited. Belief sets can be scoped per bank, per tag, or per source
  (what the commits say vs. what was decided in conversation).
- **Mental models and knowledge pages.** A mental model is a standing question whose answer the bank rewrites in
  the background; reading it is a database read, with no retrieval and no model call. Knowledge pages are mental
  models organized like a wiki — searchable, and projectable to disk as ordinary Markdown.
- **Recall:** four strategies in parallel — semantic, BM25, graph (entity / temporal / causal links), and a time
  range parsed from the query by a rule-based date parser (no model call) — fused by reciprocal rank fusion,
  reranked by a cross-encoder, trimmed to a token budget.
- **Reflect:** an agentic reasoning loop over the bank, shaped by its disposition, that can also refine or
  retract observations.
- **Hygiene:** *Memory Defense*, opt-in per bank, scans every retain against 45 secret and PII patterns and redacts
  or blocks the match before storage. Facts keep their language and entities their script.
- **Coding agents:** one package wires about twenty CLI agents (for Claude Code: three hooks, an MCP server and a
  skill). Each repository gets a bank built automatically from its **git history** (a commit-message seed, then
  per-commit diffs, newest first) and from past sessions (written back at the end of each turn), plus **five
  knowledge pages** — component map, core concepts, conventions and patterns, key decisions and rationale,
  initiatives — each synthesized only from the facts routed to its tier. One belief set per repository, whichever
  agent wrote. Recall runs on every prompt; a reflect runs once per session, on the first prompt, and is cached.
  The injected context says how many pages exist and how to search them — **not their titles**: measured over 40
  real Claude Code turns, a visible roster made the agent open pages by the copied id and never search (0 searches
  at 3 pages, still 0 at 12). Memory lives in the hosted cloud (the default), on a self-hosted server, or in a local
  daemon whose extraction needs a model (it falls back to the Claude Code CLI).
- **Evaluation:** the paper reports **83.6 % on LongMemEval with a 20B open-source backbone**, against 39 % for full
  context with the same model, and 91.4 % on LongMemEval / 89.61 % on LoCoMo with larger models; independent
  reproduction is claimed for Virginia Tech and The Washington Post, and a live site publishes per-model accuracy,
  latency and cost.

### Side by side

| | Hindsight | OpenWiki (Path B) |
|---|---|---|
| Purpose | an agent memory server; per-repo memory for coding agents | the memory under a coding agent, next to a document wiki |
| Models | 25+ providers, local ones included | local only (a 30B chat model + bge-m3) |
| Store | Postgres + pgvector (embedded or server), Oracle | Kuzu (archived upstream, R10) |
| World vs. agent | world facts apart from the agent's experiences | one fact store; `source` tags user / assistant / material |
| Unit of memory | a 5W fact sentence with entities, event time and mention time | an atomic fact with validity interval, cardinality, source |
| Consolidation | per-facet observations over immutable facts, with evidence and reasons | warm-start Louvain themes over facts |
| Time | event time + mention time; coarse dates as intervals; query-time ranges | valid + transaction time; as-of / known-at |
| Retrieval | semantic + BM25 + graph + time range, fused, cross-encoder reranked | cosine × confidence × recency |
| Live injection | recall every prompt; one cached reflect per session; page count, not titles | 16 facts + themes on every prompt |
| Coding-agent sources | git history + sessions | sessions (hooks, backfill) + `wiki_remember` |
| Synthesized documents | five knowledge pages per repository, projectable to Markdown | none — the wiki is built from documents only |
| Hygiene | opt-in secret / PII redaction (45 patterns) | an unsafe-instruction policy, forgetting; no credential redaction |
| Evaluation | LongMemEval 83.6 % (20B open model) / 91.4 %; LoCoMo 89.61 % | LoCoMo 60.7 % J (local 30B, audited ≈ 7 points generous) |

### What we learn
1. **A model of our size can score far higher.** 83.6 % on LongMemEval with a 20B open model — against 39 % for full
   context with the same model — is the calibration point this series was missing: our 60.7 % LoCoMo J with a local
   30B is not a model ceiling. The benchmarks differ and their judges differ, but the gap is architecture, and most
   of it sits on the retrieval side — four recall strategies with cross-encoder reranking, rich 5W facts with
   resolved references, a belief layer. It makes the measurable experiments on our list (BM25 in recall, the
   question's time window, the add-only ablation) worth running soon.
2. **Don't inject an index of titles.** This answers our own idea (§4) of injecting theme labels as a table of
   contents: a visible roster makes the agent open entries by id and never search. Name the count and the way in,
   not the contents — or, if we try it, measure both variants.
3. **Memory writes the wiki.** Five knowledge pages per repository — component map, core concepts, conventions,
   decisions, initiatives — synthesized from tiered facts and projectable to Markdown. For OpenWiki that is the
   missing bridge between its two halves: the memory tier could *write* wiki pages — a "Decisions" and a
   "Conventions" page regenerated at `sleep` from facts and themes, readable in the Wiki tab and exportable (R10).
   And **git history as a source**: our dev memory ignores 400+ commit messages that record most decisions.
4. **Model curation only in a derived layer.** Raw facts are immutable; the model rewrites only observations, which
   can be rebuilt. That reconciles our two findings — model judgments of memory hurt, so keep them away from the
   facts; consolidation needs judgment, so confine it to a recomputable view (our themes already are one). A
   per-facet belief layer over our facts would be safe by construction.
5. **Capture rules we found missing ourselves.** References resolved into names ("Emily (user's roommate)") is
   exactly the "my dog Bruno" loss from our cue experiments; "always include *user* in a fact about the user" makes
   personal facts detectable without relying on the subject; coarse dates as whole-period intervals avoid
   collapsing "March 2026" onto March 1, as our `YYYY-MM` valid-from does.
6. **A third time per fact — when it was said.** Event time and mention time are kept apart. B7 has valid and
   transaction time; "when it was said" we only approximate through the session date. Hindsight makes it a field and
   uses it for recency.
7. **Query-time dates without a model** — a rule-based date parser, for the time-window experiment (Cognee uses a
   model call).
8. **Secret redaction** — the third project with it (Mem0, Cognee, Hindsight).

### What we would not adopt
- **The stack:** Postgres (embedded or server), a reranker model and a model server are heavier than embedded Kuzu
  and NumPy — though its local daemon mode resembles ours.
- **A reasoning loop at the start of every session.** A reflect call per session is the per-prompt probe cost
  again on a local GPU.
- **Cloud as the default** of the coding-agent integration.

**In short.** Hindsight is the most complete system of the series and the closest to what OpenWiki's memory is for:
a per-repository memory for coding agents built from sessions and git history, world facts kept apart from the
agent's own experiences, evidence-backed beliefs in a derived layer, wiki-like knowledge pages — and strong results
with an open 20B model. It is also the most direct challenge to our own numbers: the distance between our 60.7 % and
what it reports with a model of our size is architecture, and much of it is retrieval.


---

## 8. MIRIX

*Sources: [github.com/Mirix-AI/MIRIX](https://github.com/Mirix-AI/MIRIX) at `8cb06a6` (2026-08-20), `mirix` 0.1.0
(client `mirix-client` on PyPI), Apache-2.0, Python ≥ 3.10; the paper "MIRIX: Multi-Agent Memory System for LLM-Based
Agents" (Wang & Chen, [arXiv 2507.07957](https://arxiv.org/abs/2507.07957), July 2025).*

**What it is.** A personal assistant whose memory is built from **screen observation**, voice, files and
conversation — a perception-driven world model of a user's digital life. A Docker backend (Postgres with pgvector
and native BM25) and a dashboard; clients for Python; defaults to Gemini models for both language and embeddings.
Long-term data stays on the user's machine.

### How its memory works
- **Six memory types, defined by purpose.** *Core* — who the user is and how to interact with them (persona and
  human blocks); *episodic* — what happened when, each entry with a timestamp; *semantic* — concepts, people,
  places and organizations in the user's world; *procedural* — reusable skills with triggers and instructions;
  *resource* — documents, files and screenshots the user shared or referenced; *knowledge vault* — static reference
  data: contacts, IDs, addresses and, deliberately, credentials (`secret_value`, labeled with a sensitivity level;
  no encryption found in the code).
- **One manager agent per type.** Incoming messages accumulate; a *meta memory manager* reads each batch and routes
  it to the managers of the affected types, which update their memory through tools. A chat agent answers from all
  of them.
- **Procedural memory from the work process.** Tool calls, tool errors, retries and the fix that finally worked are
  passed in with the conversation — "the distiller's strongest signals" for learning a skill.
- **Consolidation.** A *reflexion* agent runs per query or daily to deduplicate and repair every memory type; an
  *auto-dream* endpoint reviews one memory component at a time, merges duplicates and resolves conflicts
  conservatively — the more recent or more detailed item wins, and **if uncertain, both are kept and the
  discrepancy is recorded**.
- **Retrieval:** topic-based search across the memory types with BM25 and vectors; a rule-based parser turns "today",
  "yesterday", "last week" into a date range.
- **Evaluation:** the paper reports **85.4 % on LoCoMo** and, on its own ScreenshotVQA benchmark (sequences of ~20,000
  screenshots), 35 % higher accuracy than a RAG baseline with 99.9 % less storage.

### Side by side

| | MIRIX | OpenWiki (Path B) |
|---|---|---|
| Purpose | a personal assistant that remembers what happens on the user's screen | the memory under a coding agent, next to a document wiki |
| Perception | screenshots, voice, files, chat | conversation transcripts (+ the documents of the wiki) |
| Models | Gemini by default (any provider) | local only (a 30B chat model + bge-m3) |
| Store | Postgres + pgvector + BM25 | Kuzu (archived upstream, R10) |
| Memory types | six, by purpose, each with its own manager agent | one fact store; `source` tags only |
| Write path | a router agent + six manager agents per batch | one capture call per session + a deterministic merge |
| Conflicts | the newer / more detailed wins; if unsure, keep both and note the discrepancy | valid-time supersession; a coexistence check keeps compatible values |
| Secrets | stored on purpose in the knowledge vault | never stored (P0 blocks instructions; redaction still missing) |
| Procedural memory | skills distilled from tool errors and fixes | out of scope; tool output is stripped from capture |
| Evaluation | LoCoMo 85.4 %; ScreenshotVQA | LoCoMo 60.7 % J (local 30B, audited ≈ 7 points generous) |

### What we learn
1. **Typed memory with purpose definitions.** MIRIX makes CoALA's taxonomy concrete — core, episodic, semantic,
   procedural, resource, plus a vault for lookups — each with a "key question" that decides where a fact belongs.
   Our facts carry no type. A type tag at capture (a cheap field in the existing call) would allow per-type recall
   budgets — the user's core preferences always present, episodes for time questions, resources when a document is
   referenced — and connects to the always-present core and Hindsight's world/experience split.
2. **Errors and fixes are the strongest procedural signal.** MIRIX feeds tool errors, retries and the final fix to
   its skill distiller; Mem0's coding plugin records failed commands with their fixes. Our capture strips tool
   output from the transcript, so a coding session's most reusable lesson — what failed, and what finally worked —
   never reaches memory. Capturing bounded failure → fix pairs as facts is a capture change worth measuring.
3. **Record uncertainty instead of forcing a winner.** When auto-dream is unsure which of two conflicting entries is
   right, it keeps both and writes the discrepancy down. Our coexistence check keeps compatible values, but an
   unresolved conflict is either closed or kept silently — a "disputed" mark would let the context say so.
4. **A counter-example on secrets.** Storing credentials by design, with only a sensitivity label, is the opposite of
   what Mem0, Cognee and Hindsight do. For a memory injected into every prompt we keep the opposite rule — and it
   underlines that our missing redaction is a gap, not a choice.

### What we would not adopt
- **Seven LLM agents on the write path** — a router plus one manager per memory type, per batch: far beyond a local
  30B on one GPU.
- **Secrets in memory**, and screen capture as a perception source — outside our scope, and a privacy load.
- **Cloud models by default** for processing screenshots of a user's desktop.

**In short.** MIRIX takes CoALA's taxonomy furthest: six purpose-typed memories, each with its own manager agent, fed
by what happens on a user's screen. Compared with Cognitive Substrate it shares the perception-first idea but has no
ground-truth tier and no per-tier write authority — every type is written by its own LLM manager. For OpenWiki its
value is the taxonomy (typed facts with per-type budgets), procedural memory distilled from errors and fixes, and a
rule for disagreements: keep both and say so.


---

## 9. AriGraph

*Sources: [github.com/AIRI-Institute/AriGraph](https://github.com/AIRI-Institute/AriGraph) at `e884b76` (2024-09-10),
MIT, research code (~4,000 lines; Linux only because of TextWorld; unchanged since September 2024); the paper
"AriGraph: Learning Knowledge Graph World Models with Episodic Memory for LLM Agents" (Anokhin et al., AIRI,
[arXiv 2407.04363](https://arxiv.org/abs/2407.04363), IJCAI 2025).*

**What it is.** The memory of *Ariadne*, an LLM agent that plays text adventures (TextWorld): it explores rooms,
picks up items, reads notes and follows recipes, and builds a **knowledge-graph world model** of the environment
from scratch as it goes — the most literal "world model from incoming data" of the shortlist.

### How its memory works
- **Per observation, two LLM calls.** First, extract triplets from the new observation ("kitchen, contains, fridge";
  "key, is in, locker"), with earlier triplets as examples; subjects and objects stay atomic, and **uncertain
  statements become hypotheses** ("John, could be, winner", never "John, will be, winner"). Second, a *refining*
  call compares the new triplets with the existing ones around the same entities and names the **outdated** ones to
  replace — "item, is in, locker" → "item, is in, inventory" when the player takes it — with a strongly
  conservative bias: replace only on a conflict about the *same* aspect; when unsure, keep.
- **Semantic memory = the current state.** Outdated triplets are deleted from the semantic graph; it always describes
  the world *now*.
- **Episodic memory = the history.** Every raw observation is stored as an episodic vertex, linked to the triplets
  extracted from it.
- **Retrieval by semantic breadth-first search.** For each entity in the agent's plan, find the triplets most similar
  to it (above a 0.75 threshold), then queue the entities of those triplets as new queries, down to a set depth —
  spreading activation over facts. **Episodes are ranked** by how much their triplets overlap the retrieved subgraph,
  weighted by their similarity to the plan; the top ones come back as raw text.
- **Evaluation:** on its five TextWorld environments AriGraph reaches normalized scores of 1.0 / 0.79 / 1.0 (Treasure
  Hunt / Cleaning / Cooking) and 1.0 on both hard variants, against 0.05–0.52 for full history, summaries and RAG,
  and at or above the top human players. Without architecture changes it also answers multi-hop QA (MuSiQue F1
  47.4, HotpotQA F1 69.9 with GPT-4).

### Side by side

| | AriGraph | OpenWiki (Path B) |
|---|---|---|
| Purpose | the world model of a game-playing agent | the memory under a coding agent, next to a document wiki |
| Input | one observation per step | conversation transcripts per session |
| Write path | extract triplets + an LLM names outdated ones (per step) | one capture call per session + a deterministic valid-time merge |
| Current vs. history | current state in the semantic graph; history in raw episodes | both in one fact store (closed intervals), as-of / known-at |
| Uncertainty | hypotheses as their own triplets | not captured (planned facts have their own status) |
| Retrieval | semantic BFS over triplets from the plan's entities; episodes ranked by overlap | single-hop similarity over facts + themes |
| Raw source | episodes returned with the facts | transcripts stay outside the memory tier |
| Evaluation | TextWorld games, MuSiQue, HotpotQA | cross-session sets; LoCoMo 60.7 % J |

### What we learn
1. **Multi-hop recall by expansion.** Retrieve facts similar to the query, then the facts around *their* subjects and
   objects, with a similarity threshold and a depth limit. Our memory recall is single-hop similarity, and multi-hop
   is a LoCoMo category we lose (65.2 %). The expansion runs over the facts already in memory — subjects and objects
   are strings, so "around" means sharing one — and is cheap to test as a paired re-answer. (It is also a concrete
   version of B8, spreading activation.)
2. **Episodes linked to their facts, returned with them.** Keeping the raw observation as an episode linked to the
   facts it produced, and ranking episodes by overlap with the retrieved facts, gives the answering model the context
   that atomic facts lose. For us: store each capture window's text (or a short summary) with links to its facts, and
   add the best-matching windows to the context — the "raw sessions searchable" theme, in its simplest form.
3. **The current state and the history, kept in different places.** AriGraph's graph always says what is true *now*,
   while history lives in the episodes. We keep both in one fact store (closed facts stay as history), which serves
   as-of questions — at the price of history competing with the present in recall. Our recall filters to current
   facts, so the outcome is similar; the split is still a clean way to think about a world model.
4. **Hypotheses as hypotheses.** Uncertain statements are stored as such ("could be"), not as facts — the second
   project after LangMem to do so; it strengthens the hedged-facts idea (§6, lesson 4).
5. **When unsure, keep.** The refining prompt's conservative bias — replace only on a conflict about the same aspect
   — is the same lesson as our veto-only coexistence check, arrived at independently.

### What we would not adopt
- **Destructive deletes** in the semantic graph — the history survives only as raw episodes, with no as-of view.
- **Two LLM calls per observation** — fine for a game agent, too much for a local 30B over long sessions.
- **The code as a dependency** — research code, Linux only, unmaintained since 2024.

**In short.** AriGraph is the purest "world model from incoming data" of the series: per observation, extract
triplets, replace what has become false, keep the raw observation as an episode linked to its triplets, and retrieve
by expanding through the graph from the entities the agent is planning around. Close in spirit to Cognitive
Substrate (semantic + episodic, current state vs. history), and research-grade. For OpenWiki its two retrieval
ideas — semantic expansion through shared entities, and episodes ranked by overlap with the retrieved facts — are
cheap to test on LoCoMo's multi-hop questions.


---

## 10. Nemori

*Sources: [github.com/nemori-ai/nemori](https://github.com/nemori-ai/nemori) at `d2a6dff` (2026-04-16), `nemori` 0.2.0,
MIT, Python ≥ 3.10 (a rewrite aligned with the paper; the earlier MVP lives on a branch); the paper, now titled
"What Deserves Memory: Adaptive Memory Distillation for LLM Agents" (Ma et al.,
[arXiv 2508.03341](https://arxiv.org/abs/2508.03341), v4 April 2026).*

**What it is.** A long-term memory substrate for conversational agents built on two ideas from cognitive science:
*event segmentation* — memory is organized in episodes whose boundaries fall where the topic shifts — and
*predictive processing* — what deserves to be learned is what the current model of the world failed to predict.
PostgreSQL for metadata and text search, Qdrant for vectors; hosted models through OpenRouter or OpenAI.

### How its memory works
- **Segmentation.** Messages are buffered per user (1–20 at a time) and a model detects topic boundaries, so each
  episode is one coherent stretch of conversation.
- **Episodes.** Each segment becomes an episodic memory: a 10–20-word title, a third-person narrative with "who, at
  what time, what was discussed, what was decided, what emotions, what plans", and a timestamp precise to the hour;
  relative dates are converted to absolute ones in the text ("on the upcoming weekend (March 16, 2024)"). A
  new episode that continues an existing one (same event, less than an hour apart) is merged into it.
- **Predict–calibrate.** For each new episode the system retrieves the semantic statements relevant to its title
  — "your current world model" — and asks a model to *predict* what happened in the episode from those alone. A
  second call compares the prediction with the real conversation and extracts **only what the original contains
  that the prediction missed or got wrong**, filtered by four tests: still true in six months, specific, useful for
  predicting future needs, understandable on its own. Semantic memory therefore grows only by what was surprising.
- **Retrieval:** hybrid vector and text search over episodes and semantic statements; the LoCoMo setup puts the top
  10 episodes and the top 20 statements into the answer context (optionally the original messages of the best
  episodes).
- **Evaluation:** the README reports **LoCoMo 0.83** (LLM judge) with gpt-4.1-mini — single-hop 0.89, multi-hop 0.79,
  **temporal 0.79**, open-domain 0.59.

### Side by side

| | Nemori | OpenWiki (Path B) |
|---|---|---|
| Unit of memory | dated narrative episodes + atomic semantic statements | atomic facts with validity intervals |
| Segmentation | topic boundaries detected by a model | capture per session (hooks) or per fixed window (backfill) |
| What gets stored | only what the existing knowledge failed to predict | every durable fact; re-stating one raises its confidence |
| Time | absolute dates written into each episode; hour-precise timestamps | valid-from per fact; bi-temporal merge |
| Answer context | top 10 episodes + top 20 statements | top 16 facts + themes |
| Calls per unit | segmentation + episode + prediction + extraction | one capture call per session (+ lazy merge checks) |
| Evaluation | LoCoMo 0.83 (gpt-4.1-mini); temporal 0.79 | LoCoMo 60.7 % J (local 30B); temporal 45.8 % |

### What we learn
1. **Narrative episodes in the answer context.** The widest category gap between Nemori and us is temporal (0.79 vs
   45.8 %), and temporal questions are exactly where a dated narrative helps: the event and its absolute date sit
   in one sentence, where our atomic facts scatter them. With waku's episodes, Graphiti's sagas, Mem0's rich
   memories and Hindsight's 5W facts, this is the fifth system pointing the same way — the strongest case yet for
   the episode experiment: one narrative per LoCoMo session with absolute dates, retrieved next to the facts,
   re-answered paired.
2. **Our own capture misses most of a long session.** Nemori segments the *whole* stream; checking our hook capture
   against that showed it reads only the **last 20,000 characters** of the transcript at each compaction and at
   session end (`parse_claude_transcript`'s default). For the long dogfooding session that wrote this review —
   1.5 million characters of conversation over 36 days, nine compactions — that is at most ~13 % of the
   conversation; the rest never reaches memory through the hooks (`backfill` covered older history once). The fix
   is mechanical: remember a per-session capture watermark and capture everything since it, cut into bounded windows
   (the windowing `backfill` already uses), in the detached worker.
3. **Store what was surprising.** Predict–calibrate is a principled novelty filter: semantic memory grows only by
   prediction error, so it stays free of what is already known. Our design takes the opposite view of repetition —
   re-stating a fact raises its confidence — and keeps redundancy in check by deduplication instead. Both are
   defensible; the filter costs two extra model calls per episode, which is the deciding factor on a local 30B.
4. **A recall budget split by memory type.** Ten episodes plus twenty statements is a deliberate mix; with typed
   memory (§8) we could budget facts, episodes and themes separately instead of one ranked list.

### What we would not adopt
- **Four model calls per segment** (segmentation, episode, prediction, extraction) on the write path.
- **PostgreSQL + Qdrant** as infrastructure, and hosted models as the default.

**In short.** Nemori gives a principled answer to "what deserves memory": cut the stream where the topic changes,
keep each segment as a dated narrative, and distill into semantic memory only what the existing knowledge could not
predict. Its LoCoMo profile is strongest where we are weakest — temporal questions — which points at narrative
episodes; and its insistence on segmenting the whole stream exposed a real gap in our own capture.


---

## 11. memory-champ

*Source: [github.com/mikeleewoodai/memory-champ](https://github.com/mikeleewoodai/memory-champ) at `60691eb` (2026-10-01),
`memory-champ` 1.0.0, MIT, Python ≥ 3.10 (not on PyPI; installed from GitHub); its published tool contract and policy
schema (`contracts/`). A small, carefully engineered project (~7,900 lines with tests, one test per acceptance
criterion).*

**What it is.** A memory *service* for agent orchestrations, structured explicitly on CoALA: episodic, semantic and
procedural memory, plus CoALA's working memory as "decision cycles", exposed as nine MCP tools (stdio only) and kept
by an independent daemon. SQLite with sqlite-vec and FTS5; a local embedding model; **no language model by default**
— the host agent writes its own memories through the tools. It never reaches the network, never touches files
outside its database, never talks to a user: "safe to attach to an arbitrary agentic loop".

### How its memory works
- **Learning gates per memory type** (in `policy.yaml`). *Episodic* writes are automatic — "a record of what happened
  is not a claim". *Semantic* writes are automatic too, but **contradictions are surfaced, never resolved**: a write
  that conflicts with existing facts returns them as a warning, recall returns them alongside the results, and only
  an explicit `supersedes` replaces a fact. *Procedural* memory is **always a proposal**: the agent can only queue a
  procedure; approving it requires an **Ed25519 signature** from a reviewer key the agent does not have, and the daemon
  may never approve. Procedures carry success statistics and are judged after enough invocations.
- **Importance priors:** 0.5 by default, +0.2 when the record is a failure ("failures teach more than successes"),
  +0.3 when a human wrote it, +0.1 per corroboration.
- **Forgetting by type:** episodes expire after 90 days and older ones are consolidated into semantic facts (clusters
  of three or more); semantic facts never expire but carry a **volatility class** — stable, slow, volatile — that
  schedules a recheck after 365, 90 or 14 days. Removal is a tombstone (reversible), a redaction (content
  overwritten, shape and provenance kept — for personal data written by mistake), or an explicit hard delete.
- **Working memory as decision cycles.** A host may open a cycle, record observations in it, and close it, which
  promotes them to episodes; a crashed or abandoned cycle is reaped and promoted by the daemon. Loop safety detects an
  agent repeating itself and caps writes per minute.
- **Recall:** reciprocal rank fusion over FTS5 and vector search, weighted by relevance 0.5, recency 0.2 (half-life
  72 hours) and importance 0.3; strategies hybrid / semantic / keyword / recent; 12 records and a **measured** hard
  ceiling of 1,500 tokens for the context block; episodes are opt-in; records flagged sensitive are redacted in the
  context block.
- **The daemon** (every six hours): reap cycles, expire by TTL, consolidate episodes, detect contradictions, turn
  repeated successful patterns into procedure *proposals*, re-embed after a model change. An optional LLM
  adjudication pass is off by default.
- **Health:** `memory_stats` returns warnings — proposals nobody reviews, procedures that keep failing, cycles that
  never close.

### Side by side

| | memory-champ | OpenWiki (Path B) |
|---|---|---|
| Who writes memories | the host agent, through tools (no LLM in the server) | a local 30B captures transcripts; the agent may add via `wiki_remember` |
| Memory types | episodic, semantic, procedural + working-memory cycles | one fact store |
| Contradictions | surfaced, never resolved (explicit `supersedes` only) | resolved by a valid-time merge and a coexistence check |
| Risky writes | procedures behind a signed human approval | instructions blocked by policy; agent writes opt-in |
| Staleness | volatility classes with recheck intervals | restatement + `wiki_remember`; ephemeral events forgotten |
| Importance | priors by failure, human authorship, corroboration | confidence by corroboration; material ×0.75 |
| Recall | FTS5 + vectors fused; relevance / recency / importance weights | cosine × confidence × recency |
| Budget | 12 records, a measured 1,500-token ceiling | 16 facts in 3,000 characters (~4 per token) |
| Store | SQLite + sqlite-vec + FTS5 | Kuzu (archived upstream, R10) |
| Evaluation | acceptance tests, a recall eval on fixtures | cross-session sets; LoCoMo 60.7 % J |

### What we learn
1. **Volatility classes for facts.** A fact that is true "now" — a current release, a count, "the remaining item",
   "next on the roadmap" — goes stale on its own, while a definition does not. Every stale fact we corrected this week
   through `wiki_remember` was of the first kind. A volatility tag at capture (one more field in the existing call)
   would let recall mark a volatile fact as "possibly outdated" after a few weeks, or rank it lower — a deterministic
   handle on the stale-state debt (D12).
2. **A human gate for the riskiest write path.** memory-champ puts procedural memory behind a signature the agent
   cannot produce. We have the matching open question: an always-present core of user conventions (§1, §6) would be
   the most powerful — and most poisonable — memory we could add. Gate it the same way: conventions enter the core
   only by explicit human approval (a CLI or Gedächtnis-tab action), never by capture alone.
3. **Surface contradictions you cannot resolve.** The second system after MIRIX to keep both sides of an unresolved
   conflict and say so. Our merge resolves conflicts by valid time; where it cannot decide, a "disputed" mark shown in
   the context would be more honest than either outcome.
4. **Importance by provenance and outcome.** Failures and human-authored records start with higher importance. We
   down-weight discussed material, but give no lift to the user's own decisions — and capture no failures at all
   (§8, lesson 2).
5. **Health warnings.** A memory that reports its own warning signs — for us: a journal that is not draining, capture
   failures in the hook log, a growing share of volatile facts past their recheck date — would make `openwiki status`
   more useful than counts alone.
6. **The other way to write memory.** Here the host agent — usually a frontier model — writes its memories itself, and
   the server stays deterministic. That sidesteps local-model capture quality entirely, at the price of depending on
   the agent's diligence. `wiki_remember` is the same mechanism for us; memory-champ shows it can be the main path.

### What we would not adopt
- **Agent writes as the only path** — memory would depend on the agent remembering to write.
- **An English-only small embedder** (all-MiniLM-L6-v2) for a German corpus.
- **The decision-cycle API** as a requirement — even memory-champ makes it optional.

**In short.** memory-champ is CoALA taken literally and engineered carefully: three memory types with their own write
rules, contradictions surfaced rather than resolved, procedures behind a signed human gate, volatility-driven
rechecks, and a server with no model of its own. Of all the systems in the series it is the closest to Cognitive
Substrate's "server-enforced authority per tier". For OpenWiki its sharpest ideas are a volatility class per fact and a
human gate for whatever memory becomes always-present.


---

## 12. Hermes Agent

*Sources: [github.com/NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent) at `d795726` (2026-10-03),
release `v2026.9.24`, MIT, Python (about three quarters of a million lines in its main packages); its user guide on
memory, skills, the curator and memory providers (`website/docs/user-guide/features/`). Reviewed on request, from a
description that circulates with it — checked claim by claim below.*

**What it is.** Nous Research's self-hosted agent, "the agent that grows with you": a CLI, TUI and desktop app plus
messaging gateways (Telegram, Discord, Slack, WhatsApp, e-mail), cron jobs, subagents and sandboxed terminals. Memory
is one part of a large harness, and the built-in part is small on purpose; deeper memory comes from provider plugins.

### How its memory works
- **Two curated files.** `MEMORY.md` (the agent's notes on its environment, 2,200 characters) and `USER.md` (the
  user's profile, 1,375 characters), written by the agent itself through a `memory` tool — add, or replace / remove by
  a unique substring. Both enter the system prompt as a **frozen snapshot** at session start, never mid-session, so
  the prompt cache survives; a gauge shows the fill level ("67 % — 1,474/2,200 chars"). A full store refuses the
  write and the agent must consolidate in the same turn — nothing is compacted automatically.
- **Declarative, durable, narrow.** The system prompt asks for facts, not instructions ("User prefers concise
  responses", not "Always respond concisely" — imperatives get re-read as directives later), sends everything
  task-specific to skills — memory is "the narrow exception for facts that apply to every session" — and keeps
  volatile state out: "a fact stale within a week belongs in session history".
- **Session history.** Every message of every session sits in SQLite with FTS5; `session_search` finds sessions and
  scrolls through them — no LLM, no summaries. Cron sessions are demoted so their repetitive vocabulary can't crowd out
  the user's own ("recall blindness").
- **The learning loop.** After a reply is delivered, a **background review** forks the agent — on the same prompt
  cache, or on a cheaper model with a digest of the conversation — every 10 user turns for memory and after 10
  tool-calling iterations without a skill write for skills. The skill prompt pushes for action ("a pass that does
  nothing is a missed learning opportunity"), names the signals — the user corrected style or workflow, a fix was
  found, a loaded skill was wrong — and what never to keep: environment-dependent failures, **negative claims about
  tools** ("they harden into refusals the agent cites against itself for months"), and unresolved failures written up
  as a working method. On a local GPU the review waits until the machine is idle.
- **Skills as procedural memory.** A skill is Markdown in the agentskills.io format — `SKILL.md` plus `references/`,
  `templates/`, `scripts/` — loaded on demand; written in a turn, by the review, or with `/learn` from documents and
  URLs. The content rule is "lessons, not logs": a pitfall is a general rule plus one clause of why, with no incident
  story, date or PR number. A patch needs a fresh read of the skill (enforced).
- **The curator** keeps agent-made skills in check: usage counts; an unused skill turns stale after 14 days and is
  archived after 30 — never deleted, pinned skills exempt; an LLM pass that merges skills into class-level ones is
  opt-in (50–100 calls per run). Every change lands in a ledger with content-addressed before/after copies, so one
  change can be rolled back.
- **Hygiene.** Writes to memory and skills pass a threat-pattern scan — prompt injection, promptware / C2 vocabulary,
  exfiltration, SSH backdoors, hardcoded secrets — on Unicode-NFKC-folded text, plus a check for invisible
  characters. An optional **write approval** stages every write (`/memory pending`, `approve`, `reject`); a staged
  replace is pinned to the exact entry it was reviewed against.
- **Providers.** Five bundled memory plugins (Mem0, Holographic, OpenViking, RetainDB, ByteRover) and more in a catalog
  (Honcho, Hindsight, Supermemory) run alongside the files, through hooks that mirror ours: prefetch before a turn,
  sync after it, extract before compression and at session end. Recall is skipped for trivial prompts ("ok",
  "thanks", "continue").

### The description, against the code
| Claim | In the code |
|---|---|
| a semantic knowledge graph of facts and preferences | two Markdown files of 3,575 characters; graphs only through optional plugins (Hindsight, Holographic) |
| episodic memory of past tasks, successes and errors | every message in SQLite, searchable by full text; no separate record of outcomes |
| skills compiled into a Python tool library | Markdown procedures (with optional scripts), loaded into the prompt on demand |
| one timeline across CLI, Telegram and Discord | one session store and one memory per profile; chats stay separate sessions |
| zero amnesia, no "hallucination dip" | long sessions are compressed; the docs warn that a session run for weeks grows expensive and its learning loop "almost never gets to fire", and recommend `/new` at natural boundaries |

### Side by side

| | Hermes Agent | OpenWiki (Path B) |
|---|---|---|
| Purpose | a self-hosted agent harness (CLI, desktop, messaging gateways, cron) with a memory slot | the memory under a coding agent, next to a document wiki |
| Built-in memory | two agent-curated Markdown files, 3,575 characters, in the system prompt | ~1,200 current facts; 16 recalled per prompt within 3,000 characters |
| Who writes | the agent (`memory` tool) and a background review every 10 turns | a local 30B captures each session; the agent via `wiki_remember` |
| History | every message in SQLite + FTS5, searched by the agent | transcripts outside memory; `backfill` turns them into facts |
| Time and contradictions | none — a replace overwrites the entry | bi-temporal facts merged by valid time; as-of / known-at |
| Procedural memory | skills written by the agent and the review, kept by a curator | none (Claude Code skills are written by hand) |
| Injection | once per session (frozen, cache-friendly) + provider recall per turn | facts on every prompt + the handoff brief at session start (v0.98) |
| Hygiene | threat-pattern scan (NFKC, invisible characters, secrets); optional write approval | P0 policy on facts and the handoff note; one-off events forgotten by `sleep`; optional approval of agent writes (v0.110) |
| Store | files + SQLite; provider plugins alongside | Kuzu (archived upstream, R10) |
| Evaluation | behavior probes; no memory benchmark in the repository | cross-session sets; LoCoMo 60.7 % J |

### What we learn
1. **Writes must land during a session, not only after it.** Hermes' docs say it plainly: memory "needs session
   boundaries". Our new handoff showed the same on its first run (v0.98): 144 facts were waiting in the journal — 126
   from the evening's compaction capture, 18 from the agent's own `wiki_remember` — because the MCP server holds the
   graph read-only for as long as a session lives, so nothing written during a session lands before it ends; the
   longer the session, the larger the backlog. Hermes writes plain files and never meets a lock. For us: let the MCP
   server fold the journal itself when it is idle — release its read connection, fold writable, reopen.
2. **Skip memory for prompts that don't need it.** Hermes skips recall for "ok" and "continue". Its list matches 1 of
   the 465 prompts of our dogfooding session — but release chores ("push", "push and tag …", "sync arc42 docs") are
   75 of them (16 %), and each received 16 facts. The idea transfers; the trivial set is project-specific.
3. **Harden the policy against evasion.** NFKC folding before matching (full-width "ｃａｔ" → "cat"), a check for
   invisible and bidirectional characters, and a hardcoded-secret pattern — three small additions to `is_unsafe_text`;
   the last is the credential redaction already first on our list.
4. **Inject once, search on demand.** Hermes loads its memory once per session, keeps the prompt cache intact and leaves
   the rest to search — the pattern our SessionStart brief now follows for the handoff. The per-prompt facts remain
   the open "when to inject" question.
5. **Guardrails for procedural memory, should we add it.** Hermes' do-not-capture list is the most concrete in the
   series: no environment-dependent failures, no negative tool claims, no unresolved failure presented as a method.
   Checked against our current facts, the durable capture already avoids both risks we can measure — imperative
   phrasing (5 of 1,187 facts contain imperative words, mostly descriptive: "always exits 0") and negative tool claims
   (3, none a stale refusal) — so the list matters for the "procedural memory from errors" candidate, not for today's
   capture.
6. **Approval through the journal.** `write_approval` stages writes for a person to approve. Our journal already holds
   the agent's writes until the next fold; a `pending` / `approve` step before folding would give `wiki_remember` the
   same gate — and the always-present core, if it comes.

### What we would not adopt
- **A few kilobytes as the whole memory.** 3,575 characters suit a personal assistant's profile; a project memory of
  ~1,200 facts with history does not fit, and a substring `replace` keeps no history.
- **A review biased toward writing** ("Be ACTIVE"): Hermes needs a curator to clean up after it, and our measurements
  found local-model judgments of memory unreliable (`path-b-memory.md` §13.1, §13.3–13.5).
- **Replaying the conversation for every review.** About 30,000 tokens per event is cheap with a cloud prompt cache and
  slow on a local 30B — Hermes itself defers reviews on local GPUs.

**In short.** Hermes Agent is a large, carefully engineered agent harness whose built-in memory is small on purpose: two
curated files injected once per session, full-text search over every message, and a background review that turns
corrections and fixes into skills — procedural memory with a curator, a ledger and rollback. The description that
circulates with it promises a knowledge graph and zero amnesia that the code does not contain; its own docs say memory
needs session boundaries. That observation, confirmed on our memory by the new handoff, is its sharpest lesson for
OpenWiki: writes should land while a session is still running.


---

## 13. A design report: predictive world models through transfer entropy

*Source: "Building a Predictive World Model in Digital Knowledge Management: Integrating Dynamic Experience Networks
through Transfer Entropy" — a report without author or date, shared on 2026-10-04, with 40 references; checked against
those references and against OpenWiki's own data. A design proposal, not a system: there is no code to read.*

**What it proposes.** A Second Brain stores knowledge as a static graph that only grows; to become a *predictive world
model* it should learn which new experiences change which established concepts. The report separates a stable
**world-model graph** — concepts joined by directed, weighted causal edges — from temporary **experience subgraphs**
(a debugging session, a project, a book), and merges the second into the first only where **transfer entropy**
(Schreiber 2000) shows directed information flow over time: how much the past of X reduces the uncertainty about Y's
future beyond Y's own past.

### The pipeline
1. **Time series.** Local telemetry turns every note into an activity series — reads, edit bursts, timestamps —
   collected by Obsidian plugins (TSDB, Effort Index, Activity Atlas, Patina).
2. **Transfer entropy** between an experience node and an established concept, estimated with the KSG
   nearest-neighbour estimator (JIDT) or a learned estimator (AGM-TE), to cope with short series.
3. **Merge.** Above a threshold, add a directed edge weighted by the TE value (case A); on an existing edge, strengthen
   or weaken it — forgetting as "synaptic depression" (case B); near zero, keep the experience out, however similar it
   looks (case C).
4. **Denoise** with conditional transfer entropy or PCMCI (Runge 2019), so that A → B → C does not also leave a direct
   A → C.

Beyond that it sketches TE-steered message passing in graph neural networks and warnings from learned fault cascades
("error X has preceded failure Y before").

### The claims, checked
- **The mathematics and the attributions hold.** Transfer entropy (Schreiber 2000), its equivalence with Granger
  causality for Gaussian processes, the KSG estimator, conditional TE, PCMCI and JIDT are real and described correctly
  in outline.
- **The cited sources exist — and say less than the report.** The four Obsidian plugins are real and record what it
  says (a local time-series database, edit bursts, 10-minute activity bursts, a decay score with a half-life). The GCN
  paper (Moldovan et al. 2024) finds that TE-based node selection "enhances accuracy", not that it "drastically
  reduces" errors. The Max Planck / Ontic Labs article is about world models for robots trained on video, not about
  knowledge management. AGM-TE (Kornai et al., CLeaR 2025) is demonstrated on 250-dimensional neural spike data — long,
  dense series — and opens by defining causation through interventions.
- **"Causal" means predictive.** TE measures directed predictive information. Edit and read telemetry records the
  *user's* attention, so a high TE from X to Y says that working on X tends to be followed by working on Y — a
  regularity of the workflow, with the task as a hidden common cause that no conditioning on observed notes removes.
  The report reads it as X causally driving Y.
- **Significance is assumed.** A fixed threshold (`THRESHOLD = 0.15  # Defined significance level`) stands in for
  surrogate tests, and n concepts mean n² directed tests without a correction for multiple comparisons; "mathematically
  proven" and "guarantees … a strictly minimal, causal network" overstate what estimates under PCMCI's assumptions (no
  hidden confounders, stationarity) can deliver.
- **The code is a sketch.** `get_node_activity_history` and `create_te_calculator` are undefined, and NetworkX has no
  `add_directed_edge`. Nothing is evaluated: no data set, no comparison with plain co-occurrence, no effect on retrieval
  or answers.

### Against OpenWiki's data
TE needs long activity series per concept. Measured on the dogfooding project (read-only):
- **Memory:** 1,486 facts about 304 distinct subjects; the facts about a subject were said on a median of **1 day**
  (90th percentile 2, maximum 7 — "project"). No subject is active on 10 days, so no pair of subjects has series to
  estimate from.
- **Usage memory:** **0** `REINFORCES` edges and 0 pending usage records. The one directed, decaying signal we built —
  seed page → page pulled in by GraphRAG — comes from `wiki_ask`, and the dogfooding session (465 prompts) called it 0
  times: it read memory through the hook and wrote it through `wiki_remember` (9 calls).
- **Git history:** the densest signal — 173 commits, 12 files changed in at least 30 of them — but its strongest
  couplings are release mechanics (`openwiki/__init__.py` with `pyproject.toml` in 114 commits), and they are
  simultaneous — the same commit — where TE looks for a lag.

### What we learn
1. **Check the data before the method.** A learning-from-use mechanism needs a use signal, and we lacked one without
   knowing it: the usage memory has been empty in the workflow it was meant for. Before any TE-like idea, the coding
   workflow needs a signal it actually produces — which recalled facts an answer uses, which files change together.
2. **Change coupling is the cheap, testable variant for code.** Files that change together in git history (release
   mechanics excluded) are a deterministic edge type for a code-corpus wiki — "when `cli.py` changes, `CLAUDE.md` and the
   tests usually do too" — and the baseline any directed measure would have to beat.
3. **Experience versus world model is the right split, and we have it.** Sessions and their facts on one side,
   consolidated themes and the wiki on the other, with consolidation as the merge. The report's filter — admit only what
   adds predictive information — has a form that works on sparse data: Nemori's predict–calibrate (§10), which asks a
   model what it failed to predict instead of estimating entropies from activity.

### What we would not adopt
- **Transfer entropy on interaction telemetry** for a personal or project memory: the series are far too short (above),
  the signal is the workflow, and n² pairs need significance control.
- **Rejecting links by TE** (case C): it would drop true references and typed relations that are rarely co-edited.
- **Keystroke and reading-time telemetry** — privacy-heavy, editor-specific, and absent from a coding agent's setting.

### Thought experiment: a transfer-entropy estimator for very short data

*Added 2026-10-04.* Suppose an estimator existed that recovers transfer entropy from a handful of events. It would
remove the first obstacle above (series too short), not the other two: the signal would still be the workflow, with
the task as a hidden common cause, and n² pairs would still need significance control. And a few events carry only a
few bits — an estimator that works there must bring the rest from a **prior**, learned on other histories, so its edges
would be hypotheses that the data confirms or weakens over time (which would make the report's "Bayesian update"
meaningful). The data would be at hand: B7 keeps every attribute's history as validity intervals, a series of change
points.

**What it would change in consolidation.**
- **An influence graph next to the similarity graph:** directed, lagged edges ("a change in X is followed by a change
  in Y within a day"); themes could describe mechanisms — release → test count → docs — instead of topics.
- **Staleness by dependency — the main payoff.** Our open problem (D12, §13.4–13.6 of `path-b-memory.md`): a "current"
  fact goes stale when the world changes and nothing says so. With learned dependencies, consolidation would act like a
  build system — when X changes, mark what depends on X "possibly outdated" and recheck it.
- **Measured volatility:** the entropy rate of a fact's own series — memory-champ's stable / slow / volatile classes,
  measured instead of guessed.
- **Keep the causes, derive the rest:** conditional TE finds facts that others fully explain — a principled redundancy
  criterion for forgetting, Nemori's predict–calibrate made quantitative.
- **Surprise on write** (an unexpected change is the learning signal) and **directed recall** ("why did X change?"
  follows edges backward — the temporal and multi-hop questions where our LoCoMo scores are lowest).

**What would go wrong.** Stable knowledge is invisible to TE (a constant series has no entropy, so "OpenWiki uses Kuzu"
looks inert — forgetting by low TE would delete the bedrock). Routines look like dependencies ("push and tag" moves
version, docs and test-count facts together) — though a coding agent's confounder is partly observable (the user's
prompts) and its own edits are interventions, which is what turns predictive edges into causal ones. Injected memory
steers the agent, so TE would learn the memory's own influence unless it conditions on what was injected; an attacker
who controls timing can plant edges; and over-eager propagation marks half the memory stale at every release.

**Checked on our data.** Before building an influence graph for any estimator, the staleness idea can be tested with a
crude dependency proxy. The dev memory was rewound to 2026-09-27 09:00, just before `wiki_remember` closed the 14
labeled stale facts of §13.4 (1,191 current facts then; labels cover samples, so other stale facts go unlabeled). Rules
flag a current fact "possibly outdated"; lift = recall / share of memory flagged (1 = chance):

| Rule | Stale caught | Memory flagged | Lift |
|---|---|---|---|
| co-change on the same day, attribute level, k ≥ 2 | 0/14 | 2.7 % | 0 |
| co-change, attribute level, k = 1 | 6/14 | 64.3 % | 0.67 |
| lead-lag 1–2 days (the TE-like proxy), attribute level, k = 1 | 8/14 | 55.3 % | 1.03 |
| co-change, subject level, k = 3 (the best lift) | 2/14 | 6.0 % | 2.36 |
| lead-lag 1–2 days, subject level, k = 1 | 9/14 | 53.1 % | 1.21 |
| age > 7 days | 10/14 | 88.2 % | 0.81 |
| volatile phrasing — plans, running states, counts / versions, capability gaps (written after seeing the 14: optimistic) | 12/14 | 10.4 % | 8.23 |

**All 14 stale facts belong to attributes stated exactly once** — there is no history from which any estimator, TE or
co-change, could learn a dependency; at the subject level dependencies exist but follow the routine, at chance. What
caught them is the *kind* of fact — a plan, a count, a running state — which is the prior a short-data estimator would
have to supply anyway. So the evidence points away from an influence graph (for now) and toward **volatility classes
at capture** (plan item 12 in `agent-memory-summary.md`), to be confirmed on a fresh labeled set.

**In short.** A well-written synthesis of real methods — transfer entropy, KSG, conditional TE, PCMCI — applied where
their preconditions fail: personal-knowledge telemetry is sparse, confounded by the user's own attention, and tested n²
times. No implementation, no evaluation, and "causal" throughout where the measure is predictive. Its lasting value for
OpenWiki was the check it prompted: our one learning-from-use signal turned out to be empty, and git co-changes are the
denser, testable substitute.

---

## 14. HippoRAG 2

*Sources: [github.com/OSU-NLP-Group/HippoRAG](https://github.com/OSU-NLP-Group/HippoRAG) at `d5c8329` (2026-10-06),
MIT, Python (about 9,200 lines in `src/hipporag`), with an MCP server and a Claude Code plugin added in October 2026;
the paper "From RAG to Memory: Non-Parametric Continual Learning for Large Language Models" (Gutiérrez, Shu, Qi, Zhou,
Su; Ohio State / UIUC; [arXiv 2502.14802](https://arxiv.org/abs/2502.14802), ICML 2025). The first review from the
brain-inspired part of the [shortlist](#candidates--world-models-and-coala), after the plan was complete.*

**What it is.** A retrieval library named after the hippocampal indexing theory: the language model as neocortex, a
knowledge graph walked by Personalized PageRank as the hippocampal index. It frames retrieval as *memory* —
"non-parametric continual learning": new documents enter the index without training a model, and the graph lets a
question reach passages that share no words with it. Since October 2026 an MCP server and a Claude Code plugin offer
it as long-term memory for coding agents.

### How its memory works
- **Indexing: two LLM calls per passage.** Named-entity recognition, then triple extraction conditioned on those
  entities (one-shot prompts); triples are normalized (case-folded, punctuation removed). The graph has **phrase
  nodes** (subjects and objects), **fact edges** between them (weighted by how often the pair was extracted), **passage
  nodes** linked to the phrases of their triples ("context edges"), and **synonym edges** between phrases whose
  embeddings are at least 0.8 similar (up to 100 per phrase). Passages, facts (embedded as their tuple string) and
  phrases are all embedded — NV-Embed-v2 (7B) in the paper; the plugin defaults to OpenAI's gpt-4o-mini and
  text-embedding-3-small.
- **Retrieval: question → facts → PageRank.** The question is embedded and every fact scored by similarity; the top 5
  go to **recognition memory** — one LLM call with a DSPy-optimized prompt and ten demonstrations that keeps the
  relevant ones. Their subjects and objects become the walk's seeds, each weighted by the fact's score divided by the
  number of passages the phrase occurs in (a specificity weight), the best 5 kept; every passage is seeded too, with its
  dense score × 0.05. Personalized PageRank (damping 0.5, undirected, weighted) then ranks the passages. If no fact
  survives the filter, retrieval falls back to plain dense search.
- **Updates.** Incremental indexing (only new passages' triples and synonyms) and deletion by passage or source —
  edges carry the passages that produced them. No notion of time and no contradictions: a fact stays exactly as long as
  its passage does.
- **Evaluation** (paper; Llama-3.3-70B for extraction, filter and answers): retrieval Recall@5 over five sets
  **78.2 vs 73.4** for NV-Embed-v2 alone — MuSiQue 74.7 vs 69.7, 2Wiki 90.4 vs 76.5, HotpotQA 96.3 vs 94.5, NQ 78.0 vs
  75.4, PopQA 51.7 vs 51.0; QA F1 over seven sets 59.8 vs 57.0, ahead of GraphRAG (49.6), RAPTOR (48.8) and LightRAG
  (6.6). The ablations (multi-hop Recall@5) say where the gain comes from: linking the question to **facts** (87.1)
  rather than to entities (74.6 via NER, 59.6 via embeddings); seeding the passages too (+6.1); the LLM filter adds
  0.7. Cost on MuSiQue's corpus: indexing 99.5 minutes vs 12.1 for dense retrieval, 1.2 s per question vs 0.3 s.

### The description, against the code
- The plugin's skill says `retrieve` "makes no LLM call". In the default (online) mode every retrieval runs the
  recognition filter — one call to the configured LLM per question (`rerank_facts` → `DSPyFilter`). In offline mode
  the filter is absent, the call on it raises inside a `try`, and retrieval silently falls back to dense search.
- "Every new passage costs one LLM extraction call" — two: recognition, then extraction.
- The plugin installs the repository's current `HEAD` through `uvx` at first launch — an unpinned dependency — and
  sends documents to OpenAI unless both endpoints are pointed elsewhere.

### Side by side

| | HippoRAG 2 | OpenWiki |
|---|---|---|
| Purpose | retrieval over a document collection, framed as continual learning | a document wiki and a session memory under a coding agent |
| Units | short passages + extracted triples | pages and chunks + typed entities and relations; facts with valid time |
| Write path | two LLM calls per passage | entities and relations: one call each per page (opt-in); memory: one capture call per window |
| Retrieval | question → facts, an LLM filter, PageRank over phrases and passages | dense + BM25 over chunks, graph expansion for answers; memory: dense recall with a BM25 aid and a time window |
| Time, contradictions | none | bi-temporal facts, supersession |
| Hygiene | none | the P0 policy, credential redaction |
| Surfaces | Python, MCP (`index` / `retrieve` / `rag_qa` / `delete`), a Claude Code plugin | CLI, web UI, MCP |
| Evaluation | NQ, PopQA, MuSiQue, 2Wiki, HotpotQA, LV-Eval, NarrativeQA | own sets, LoCoMo |

### Against OpenWiki's data
One claim matters for us: PageRank over a fact graph retrieves better than dense similarity, above all where a
question needs several passages. HippoRAG 2's retrieval was rebuilt from its code (`graph_search_with_fact_entities`,
`run_ppr`; model-free apart from the filter) and checked three times (`RAG-vs-GraphRAG.md` Finding 5,
`path-b-memory.md` §13.30):

1. **Its own setting, our models.** MuSiQue as HippoRAG ships it — 1,000 multi-hop questions, 11,656 passages,
   140,825 triples extracted by Llama-3.3-70B — with bge-m3 instead of NV-Embed-v2 and our local 30B running its filter
   prompt: Recall@5 **54.2 → 61.9 %** (248 questions better, 85 worse; p ≈ 10⁻¹⁹), R@2 40.5 → 44.9 %. Without the
   filter only 56.1 % (R@2 35.8 %). The method replicates — with a weaker embedder the filter carries most of it.
2. **The informatik wiki** (120 pages, 4,056 chunks, 2,193 entities, 1,875 typed relations; the RAG-vs-GraphRAG
   question sets), entities as phrases, relations as facts. With pages as passages the walk loses everywhere
   (definitional MRR 0.595 vs 0.848, relational recall@5 50.0 vs 70.8 %); with chunks as passages it is even on recall
   and trades MRR — relational 0.610 vs 0.468 (6 questions better, 4 worse), definitional 0.762 vs 0.848 (1 / 4); the
   filter changes nothing beyond noise.
3. **LoCoMo memory** (1,540 questions, the offline check of §13.20 — the gold answer's words among the top 20 facts):
   facts as passages, their subjects and objects as phrases — **0.428**, against 0.430 for dense recall alone and
   0.456 for production recall; on multi-hop, with the filter, 0.474 vs 0.482 dense and 0.501 production.

### What we learn
1. **Link the question to facts, not to entities.** It is the part of HippoRAG 2 that carries its gains, and our
   memory recall already works that way — every remembered fact is scored against the question.
2. **With a weaker embedder, the filter is the method.** The paper credits its LLM filter with 0.7 points; with bge-m3
   it was worth 5.8 (56.1 → 61.9 %) — the facts a question links to are noisier, and the filter keeps 2.3 of 5.
3. **The walk needs bridge questions and dense triples.** MuSiQue's questions pass through an entity they don't name,
   and each of its passages carries about 12 triples. Our wiki questions name their topics, our relation layer has
   0.46 relations per chunk, and the facts a LoCoMo multi-hop question needs are linked by meaning, not by a shared
   subject or object (§13.20) — on such data dense similarity is hard to beat.
4. **Graph retrieval needs small passages.** Our wiki pages carry about 25 entities each; PageRank drains into
   entity-rich pages, and at page level it lost to dense search on every measure.
5. **A specificity weight for graph seeds.** HippoRAG divides a seed's weight by the number of passages its phrase
   occurs in — an IDF for walks. Our GraphRAG expansion treats every neighbour alike.

### What we would not adopt
- **Open extraction over every chunk** with a local 30B: two calls per passage — about 8,000 calls for the informatik
  wiki, 11–22 hours — plus a filter call per question, for a gain our questions would not see.
- **PageRank as the ranking of memory recall** — below dense recall even with the filter (§13.30).
- **The plugin's defaults** for a local-first setup: documents to OpenAI, an unpinned install, an LLM call per
  retrieval the description says is free.

**In short.** HippoRAG 2 is a careful, well-measured retrieval method: the question finds facts, an LLM keeps the
relevant ones, and a PageRank walk from their entities lifts passages connected through them. It replicates with local
models on its own benchmark — +7.7 points of Recall@5 on MuSiQue, most of it from the filter — but needs two things
OpenWiki's data lacks: questions that bridge through an entity they don't name, and a dozen triples per passage. On the
informatik wiki the walk is mixed at best, on the memory below dense recall. What transfers is the order of its steps:
link the question to facts first.

---

## 15. The Missing Knowledge Layer

*Sources: "The Missing Knowledge Layer in Cognitive Architectures for AI Agents" (Michaël Roynard,
[arXiv 2604.11364](https://arxiv.org/abs/2604.11364), v2 2026-06-12), a position paper; its companion implementations
[github.com/dutiona/knowledge-base](https://github.com/dutiona/knowledge-base) at `8fa69bd` (2026-07-23; Python, about
11,000 lines) and [github.com/dutiona/memory-engine](https://github.com/dutiona/memory-engine) at `b59f9ee` (2026-07-23;
Rust, about 25,000 lines), both MIT / Apache-2.0. The second review from the brain-inspired part of the
[shortlist](#candidates--world-models-and-coala).*

**What it is.** An argument about persistence. CoALA names semantic memory but gives it the persistence of episodic
memory; JEPA has no knowledge layer at all. The paper proposes four layers that persist differently:
**knowledge** — "what is true about the world": indefinite, superseded with provenance, never decayed;
**memory** — "what happened, what I was told": bi-temporal, Ebbinghaus decay; **wisdom** — "what works": durable,
revised only on evidence (a prediction from one episode, *core* after three or more sessions, *anchor* after ten cycles
without contradiction); **intelligence** — reasoning, ephemeral. Its litmus: decay is a *storage-level* mechanism for
experience, recency a *query-time* heuristic. A system that decays facts in storage "forgets what it should remember"
(NornicDB: a 69-day half-life for semantic memory); one that keeps everything "remembers what it should forget"
(Hindsight).

### How its memory works — the implementations
- **knowledge-base** — a Python MCP server (46 tools) over SQLite with FTS5 and sqlite-vec: documents and papers,
  extraction of methods, datasets, metrics and entities, and research **conclusions** the agent records with a
  confidence and source chunks and supersedes explicitly (`supersede_conclusion` — a `superseded_by` chain). Its
  "prediction errors" log searches whose best hit is weak — a retrieval-failure signal, not stale knowledge. Local by
  default: bge-m3 and qwen3.5:27b through Ollama.
- **memory-engine** — a Rust crate (SQLite, FTS5 + vectors fused by RRF, optional HNSW, an in-memory graph): an
  append-only event log, bi-temporal facts with four timestamps, three fact types (episodic, semantic, procedural) and
  forgetting by an importance score — 0.3 × Ebbinghaus recency (half-life 69 days) + 0.2 × access frequency + 0.3 ×
  graph degree + 0.2 × a base prior; below 0.1 a fact is soft-deleted. Semantic and procedural facts are exempt from
  the recency term: "applying decay to them is the category error the four-layer model exists to prevent". Retrieval
  has no recency term at all. The engine makes no model calls — embedder, summarizer, conflict arbiter, persistence
  classifier and reranker are the consumer's.
- **Wisdom** is designed, not built ("Phase 5 … implementation pending").
- **Evaluation:** a pilot on BEAM's 100K split, two categories, 80 questions: typed routing 46.3 % vs a flat store 33.4 %
  (McNemar p = 0.035) — with the paper's own caveats: no ablation of routing against store semantics, full-text
  retrieval only, one local 26B model answering and judging.

### Side by side

| | The Missing Knowledge Layer + its implementations | OpenWiki |
|---|---|---|
| Layers | knowledge (superseded), memory (decays), wisdom (evidence-gated), intelligence | a document wiki; one fact store, superseded by valid time (B4 / B7); themes and lessons derived; the agent |
| Fact types | episodic / semantic / procedural, set by the consumer | untyped (a source tag); volatile kinds as a review list (v0.109) |
| Time | four timestamps per fact | valid + transaction time (B7) |
| Forgetting | importance below a threshold — episodic facts age, the rest are exempt | policy-based archiving of one-off events (`sleep`); facts never decay; usage edges do |
| Recency in retrieval | none in the engine — "a query-time heuristic" for the consumer | a bounded factor (≥ 0.9) — since v0.113 for the kinds of fact that go stale only |
| Supersession | conclusions superseded by the agent | the merge closes rivals by valid time; the agent's `wiki_remember` replaces |
| Evaluation | a BEAM pilot (80 questions) | own sets, LoCoMo, judged real prompts |

### Against OpenWiki's data
The shortlist put the challenge as "facts are superseded, never decayed — a challenge to our recency factor in
recall". OpenWiki already passes the litmus: facts are superseded and never decayed in storage, and recency is a
query-time factor, bounded at 0.9 since LoCoMo (§13.7). The open question was whether the factor earns its place — and
for which facts (`path-b-memory.md` §13.31):
1. **LoCoMo** (1,540 questions, offline — the gold answer's words among the top 20 facts): without recency 0.461
   against 0.456 shipped (73 questions better, 56 worse; n.s.); a stronger factor (floor 0.8) 0.436.
2. **The live path** (the dev memory, 267 real prompts, recall as the inject hook does it; the 352 hand labels of
   §13.26): without recency the 16 facts change for 217 prompts — older facts come in (median 54 vs 21 days) but no
   more stale ones per prompt (27 more, 24 fewer), and a blind judge finds them as helpful (11.2 vs 9.4 %).
3. **Recency only for the kinds that go stale** — plans, counts, gaps, versions, running states, stale 37 % of the
   time among labeled facts against 7 % for the rest: LoCoMo 0.461, as without recency; on the live path fewer
   stale-labeled facts in 67 prompts and more in 6 (p ≈ 4·10⁻¹⁴), judged helpfulness 14.6 vs 11.9 %; temporal set 13/13,
   cue-trigger set 8/8 cues in context. **Adopted in v0.113** (ADR-49).
4. **Wisdom's corroboration gate:** 1,483 of our 1,486 facts were never re-affirmed — the capture rephrases — and
   grouped by attribute (B9), facts said in three or more sessions were stale more often (3 of 7 labeled) than facts
   said once (14 %). In a coding memory, what recurs across sessions is the state that changes.

### What we learn
1. **Storage time versus query time is the right litmus,** and a cheap one to check. OpenWiki passes it: facts are
   superseded, never decayed; recency lives in the query.
2. **Type-appropriate decay becomes type-appropriate recency.** Whether a fact's truth depends on time is a property
   of its kind, not of every fact: recency for volatile kinds keeps old versions, counts and plans out of the live
   context, and lets old decisions and descriptions compete on relevance — the benchmark doesn't notice.
3. **Corroboration needs a semantic notion of "the same fact".** Exact re-affirmation almost never happens with a
   capture that rephrases; and session counts reward the facts that keep changing.
4. **Conclusions superseded on the record** — knowledge-base's `supersede_conclusion` is our `wiki_remember` with
   `replaces`, arrived at independently.

### What we would not adopt
- **Ebbinghaus decay of experience in storage:** LoCoMo asks about months-old events, and decay halved accuracy there
  (ADR-34); our forgetting stays policy-based.
- **Routing by fact types from a model's classification:** the local model's typing was unreliable (ADR-45); the
  pilot's +12.8 points rest on 80 questions in two categories, unablated.
- **Wisdom tiers by session counts** — see 4 above.

**In short.** A clear position paper with real code behind it: knowledge is superseded, experience decays, wisdom
needs evidence, reasoning is ephemeral — and recency is a query-time heuristic, not a storage-level fate. OpenWiki had
kept its facts out of decay already; the paper's litmus sharpened one thing. Recall's recency now applies only to the
kinds of fact whose truth changes with time, which keeps stale versions, counts and plans out of the live context at
no measurable cost.

---

## 16. A human-inspired memory architecture (Microsoft)

*Source: "Human-Inspired Memory Architecture for LLM Agents" (Doga Kerestecioglu, Alexei Robsky, Clemens Vasters, Anshul
Sharma, Yitzhak Kesselman — all Microsoft; [arXiv 2605.08538](https://arxiv.org/abs/2605.08538), v1 2026-05-08, 10
pages). No code is released. The third review from the brain-inspired part of the
[shortlist](#candidates--world-models-and-coala).*

**What it is.** A memory pipeline modelled on six mechanisms from neuroscience, each aimed at a failure of memory that
only accumulates — sleep-phase consolidation, interference-based forgetting, engram maturation, reconsolidation on
retrieval, an entity knowledge graph and hybrid multi-cue retrieval — over three tiers: a hot cache (minutes to hours),
a warm episodic vector store (days to weeks) and a permanent knowledge graph. All thresholds are calibrated on synthetic
conversations, so that no benchmark data leaks into them.

### How its memory works
- **Write path.** Every event is kept in the episodic store with a timestamp, metadata, entity references and an
  importance score (the calibrated formula weighs content length 0.363 — AUC 0.77 —, turn position 0.325, embedding
  surprise and recency 0.019 — AUC 0.51: recency barely predicts importance). Entity extraction and consolidation gists
  call a model (GPT-4o-mini); the lifecycle mechanisms are deterministic.
- **Consolidation** every 6 hours: temporal validation (out-of-order arrivals, duplicates, causal inversions), then the
  top 20 % of events are promoted to the graph, the middle 60 % kept and the bottom 20 % pruned; near-duplicates
  (cosine ≥ the 99th percentile of pairwise similarity) merged, clusters summarized into gists.
- **Forgetting**: passive decay of importance (half-life ≈ 29 days) plus *interference* — a memory's summed similarity
  to the others (retroactive 0.6, proactive 0.4); high-interference, low-value memories go.
- **Maturation**: a new memory starts *silent* (activation 0.03), crosses the retrieval threshold after a week (sigmoid,
  t½ = 168 h) and is mature after two; below threshold it only primes.
- **Reconsolidation**: a retrieved memory stays *labile* for 60 minutes; new context, a contradiction or an elaboration
  is blended in by confidence, recency and contradiction severity.
- **Retrieval**: hot cache, then the warm store filtered by importance, then the graph filtered by activation; vector
  search seeds graph traversal; results merged, deduplicated and ranked with a recency boost. Dates on retrieved
  memories in the answer prompt add "+10 percentage points versus date-unaware prompts across all benchmarks".
- **Evaluation** (GPT-4o answering and judging, text-embedding-3-large): on 13,127 VSCode issues (120,000 events)
  consolidation and forgetting keep the events later referenced at 97.2 % retention precision with 58 % fewer stored
  (keep-everything: 75.4 %) — "deduplication-based consolidation is the dominant mechanism"; graph retrieval and
  maturation are not integrated there. On LongMemEval no configuration beats plain retrieval: S tier 78.4 % (raw RAG)
  vs 76.8 % (deduplication only), 75.8 % (+ reconsolidation), 74.8 % (+ graph), 48.4 % (aggressive consolidation); the
  M tier (475 sessions, ~540 K turns, streamed in order) 71.2 % vs 70.1 % at a 200 K-token budget and 38.8 % at 25 K.
  Maturation and reconsolidation are not measured — the benchmark has no repeated access and no contradictions.

### Side by side

| | The human-inspired architecture | OpenWiki |
|---|---|---|
| Unit | events (turns, issue events) with an importance score | facts captured per session window |
| Tiers | hot cache, warm episodic store, permanent graph | one fact store with valid time; themes; session search over raw turns |
| Consolidation | every 6 h: promote / keep / prune by score, deduplicate, cluster into gists | `sleep`: forget one-off events by rule, re-consolidate themes; the merge deduplicates exact restatements |
| Forgetting | importance decay (≈ 29 days) + interference | policy, not decay; usage edges decay |
| New memories | silent for about a week (maturation) | retrievable at once |
| Retrieval-time updates | reconsolidation in a 60-minute window | re-affirmation raises confidence; `wiki_remember` replaces |
| Evaluation | VSCode retention precision; LongMemEval S / M, GPT-4o judge | own sets, LoCoMo, judged real prompts |

### Against OpenWiki's data
Two of its mechanisms could change what our recall puts in front of an agent; both were checked on our memories
(`path-b-memory.md` §13.32), together with the method itself:
1. **Maturation** — 339 real prompts of this repository, replayed at their own time with the memory as it stood a day
   before each: in the 75 judged, 36 % of the facts recall gave were younger than a week, and so were 40 % of the facts a
   blind judge found helpful (young facts helpful 26.9 % of the time, older ones 22.4 %). A week of silence would have
   taken at least one helpful fact from 39 of the 75 prompts (with same-day facts allowed: 70 % of the helpful facts,
   62 of 75 prompts).
2. **Deduplication as a recall aid** — dropping near-duplicates (the paper's calibration: the 99.9th percentile of
   pairwise similarity) from the recalled facts and refilling: LoCoMo coverage 0.461 → 0.463 (48 / 31 questions); on
   the replayed prompts it hurt — the "duplicates" (cosine ≥ 0.75 in a topically dense coding memory) were helpful
   24.9 % of the time, their replacements 9.2 % (7 prompts better, 42 worse).
3. **The replay itself** checked v0.113: recency on every fact against recency for volatile kinds only, judged alike
   with the memory as it stood 6 hours or a day before each prompt (14 / 11, 9 / 11 prompts); only with the last hours'
   facts in memory — facts the agent still has in its context — did recency on every fact win (23 / 8).

### What we learn
1. **Measure time-dependent mechanisms at prompt time.** Our earlier live-path judgments recalled every prompt
   against today's memory with "now" set to today; for recency or maturation that misplaces the prompt in time. A replay
   (`as_of` the prompt's time, a capture lag) is the honest setup — and it confirmed v0.113.
2. **In a coding memory the newest facts are the useful ones.** Facts under a week old were judged helpful at least as
   often as older ones: maturation, which protects a memory from transient noise, would hide the current task.
3. **Near-duplicate is a property of the memory, not a number.** A percentile threshold that merges duplicates in
   personal chat merges distinct, related facts in a dense coding memory.
4. **Dates in the context matter** (+10 points there) — our assembled context carries them already.

### What we would not adopt
- **Maturation** — above.
- **Deduplication at recall time** — above; the merge's exact deduplication and B9's attribute groups stay.
- **Pruning by an importance score** — aggressive consolidation lost 30 points on LongMemEval; our forgetting stays
  policy-based (ADR-32).
- **Reconsolidation windows** — not measured by the paper either; re-affirmation and `wiki_remember` cover the update
  path.

**In short.** A carefully argued architecture with an honest evaluation: of its six mechanisms, deduplication is the
one that pays — on a stream of repetitive events — and on conversational memory none beats plain retrieval. For a
coding agent's memory, maturation would silence the facts it needs most, and similarity-based deduplication would drop
related facts it uses. What it gave OpenWiki is a method: replay real prompts at their own time before judging anything
that depends on time.

---

## 17. OpenCog Hyperon and Hyperon-MCP

*Sources: "OpenCog Hyperon: A Framework for AGI at the Human Level and Beyond" (Ben Goertzel and twelve co-authors,
[arXiv 2310.18318](https://arxiv.org/abs/2310.18318), 2023) — an informal overview of a framework in development; the core
[hyperon-experimental](https://github.com/trueagi-io/hyperon-experimental) at `3f76dc4` (2026-02-11; MeTTa in Rust with
Python bindings); and [Hyperon-MCP](https://github.com/amiroussama/Hyperon-MCP) (`atomspace-agent` 0.1.0, MIT per its
`pyproject`) at `9628b36` (2026-07-20; Python, about 3,300 lines with the vendored MeTTa rule libraries; three commits,
all that day) — the shortlist's "symbolic memory with inference for coding agents". The fourth review from the
brain-inspired part of the [shortlist](#candidates--world-models-and-coala).*

**What it is.** Hyperon is a framework for building AGI, not a memory product: the *Atomspace*, a metagraph of atoms —
nodes and links that may carry subgraphs, truth and attention values — distributed over MongoDB and Redis; *MeTTa*, a
language whose programs are themselves atoms that rewrite the Atomspace (pattern matching with unification,
non-determinism, self-modification); and cognitive processes over both — probabilistic logic (PLN), economic attention
allocation (ECAN: short- and long-term importance, forgetting), evolutionary program learning, pattern mining — meant to
cooperate ("cognitive synergy"), with LLMs as modules a reasoning core controls. The paper says plainly that it
describes work in progress; it reports no benchmarks. Hyperon-MCP brings a slice of it to coding agents: persistent
atoms with truth values, one Atomspace per repository and a global one, and PLN/NAL inference over them.

### How its memory works (Hyperon-MCP)
- **Store.** SQLite per scope — a repository keyed by its normalized git remote, plus a global scope for preferences;
  an atom's id is the SHA-1 of its canonical form; a term index bounds inference to a query's neighbourhood. Atoms are
  parsed to an AST and validated (a closed whitelist of heads and symbols, size caps), never evaluated as code.
- **What the agent writes:** five shapes — `Inheritance` (taxonomy), `Implication` (change impact, invariants),
  `Similarity`, `Evaluation` (conventions, decisions, preferences), `Not` — over namespaced terms (`file:`, `module:`,
  `dir:`, `dep:`, `decision:`, `user:`). The skill budgets about five asserts per work session — durable, verified, not
  derivable from a file read. Confidence comes from the source (a tool result 0.9, the user 0.8, prior knowledge 0.7,
  the model 0.55), discounted by 0.9.
- **Contradictions:** re-asserting an atom with a diverging frequency triggers NAL revision, both provenance rows stay;
  `atom_retract` supersedes, never deletes.
- **Inference:** `infer` pairs the premises of a query's neighbourhood (at most 64 atoms and one ring of neighbours)
  through the vendored PLN/NAL rule tables, two hops, a confidence beam (≥ 0.3), with proof traces, in a subprocess under
  a hard timeout. Without the `hyperon` runtime a pure-Python backend applies the same rule table (the project's
  conformance tests hold the two equal on this schema).
- **Bootstrap:** an import scan turns every local Python / TypeScript import into `(Implication (affected file:dep)
  (affected file:dependent))` (confidence 0.81) and document headings into topic atoms, written to a committable
  `.atomspace/seed.metta`; `infer (Implication (affected file:X) $y)` is the "blast radius" the skill tells an agent to
  check before a cross-module change.
- **`hybrid_recall`:** token overlap over the atoms (a vector store only through OmegaClaw's Chroma collection), plus
  one hop of inference from the best hit.
- **Evaluation:** gates in a sibling benchmark repository — engine conformance, retrieval, multi-hop decision change,
  agent outcomes; the history shows the first gate in progress.

### Side by side

| | Hyperon-MCP, on OpenCog Hyperon | OpenWiki |
|---|---|---|
| Unit | typed atoms in five shapes, with (strength, confidence) | captured facts with free predicates, valid time, confidence |
| Who writes | the agent — about five curated atoms a session — and an import scan | a capture model per session window; the agent via `wiki_remember` |
| Retrieval | pattern queries, token overlap, inference from the best hit | dense + BM25 + the question's time window; session search |
| Inference | PLN/NAL deduction, abduction, inversion, revision; two hops | none — themes are summaries, supersession is a merge rule |
| Contradictions | NAL revision of truth values; retraction supersedes | a valid-time merge with a coexistence check; `replaces` |
| Code structure | import-derived implication edges, a blast radius by inference | co-change edges from git (v0.112), references |
| Evaluation | conformance gates in progress | own sets, LoCoMo, judged real prompts |

### Against OpenWiki's data
Three checks, model-free, with Hyperon-MCP's own scanner and inference on this repository (`path-b-memory.md` §13.33):
1. **The blast radius as a predictor of what a change touches** — the question v0.112 asked of co-change: for each
   changed file of each of the last 59 commits, which other files did the commit change (549 queries)? Recall@10:
   co-change **0.53** (from Python files 0.49), embedding similarity 0.37 (0.25), the inferred blast radius **0.04**
   (0.13) — and exact import traversal no better (0.04 / 0.12). Imports describe structure; what changes together is the
   workflow — tests, docs, the web client.
2. **The inference against its own premises** — the inferred "affected" set of each of 108 files against the true
   two-hop dependents from the same import scan: precision **0.30**, recall 0.44; 50 files that nothing imports (the
   tests) still get a blast radius. The rule table derives reversed implications (inversion, abduction) above its
   confidence threshold, and the 64-premise neighbourhood misses edges.
3. **Our memory as premises** — 1,187 current facts carry 809 distinct predicates, 696 of them used once; mapped to the
   five shapes, 89 % are plain `Evaluation`s, 125 facts are dependency or taxonomy relations, and they form **2** two-hop
   chains through a shared term.

### What we learn
1. **Inference needs a vocabulary before it needs a reasoner.** Hyperon-MCP gets one by asking the agent for a few
   curated atoms in five shapes; our capture's free predicates would give a reasoner two chains in 1,187 facts.
2. **For code, the use signal beats the structure.** Imports — traversed exactly or inferred — find a change's
   companions at a tenth of co-change's rate; v0.112's choice holds against the symbolic alternative.
3. **Proof traces and confidence that decays per hop** are the right form for derived claims, should OpenWiki ever
   derive any.
4. **Atoms parsed, never evaluated** — the instinct of our P0 policy: memory content is data, not instructions.

### What we would not adopt
- **PLN/NAL inference over captured facts** — nothing to chain (3), and on its own structural task the inference was
  imprecise (2).
- **An import-derived blast radius** — co-change predicts a change's companions far better (1).
- **The MeTTa stack as a dependency** — research software (`hyperon` 0.2.x) and a young adapter without a history yet.

**In short.** Hyperon is a framework for building AGI, and its MCP adapter the most concrete coding-agent use of it: a
few curated, typed atoms with truth values, and probabilistic inference for questions like "what does a change to this
file affect". On this repository the inferred blast radius was imprecise against its own import graph and — even made
exact — predicted what a change touches far worse than git co-change, and our captured memory gives a symbolic reasoner
almost nothing to chain. The lesson is about vocabulary, not about logic.

---

## 18. MemOS

*Sources: [github.com/MemTensor/MemOS](https://github.com/MemTensor/MemOS) at `a7367d0` (2026-09-22), Apache-2.0 — a
Python core (`src/memos`), a TypeScript local plugin for coding agents (`apps/memos-local-plugin`), cloud and OpenClaw
plugins and evaluation scripts; the paper "MemOS: A Memory OS for AI System" (Zhiyu Li, … Feiyu Xiong — 39 authors,
MemTensor and partners; [arXiv 2507.03724](https://arxiv.org/abs/2507.03724), v4 2025-12-03, 36 pages). The fifth
review from the brain-inspired part of the [shortlist](#candidates--world-models-and-coala).*

**What it is.** A "memory operating system": memory as a managed system resource of three kinds — plaintext (retrieved
text), activation (KV caches of preloaded memory) and parametric (LoRA adapters) — packed into *MemCubes* that carry
content with provenance and versioning and can be composed, migrated and fused, under a scheduler that moves memory
between kinds. In practice the project is a memory platform: an API to add, search, edit and delete memories organized
as a graph (Neo4j and Qdrant when self-hosted), asynchronous ingestion, natural-language feedback and correction,
"cubes" per user or project, a cloud service, and plugins for agent harnesses (OpenClaw, Hermes Agent, DeepSeek
Harness).

### How its memory works
- **The core** (`src/memos`): a reader extracts memory items from conversations; textual memory is a tree / graph with
  working, long-term and user memory; search combines a vector database, the graph and a reranker; a scheduler ingests
  asynchronously and preloads working memory; a "dream" module consolidates; activation memory is a KV cache for local
  Hugging Face models, parametric memory a LoRA adapter.
- **The local plugin for coding agents** (`memos-local-plugin` 2.0; SQLite with FTS5 and vectors, a viewer): every agent
  step — thought, action, observation — is stored; at a task's end one model call scores the task (from a rubric and the
  user's reaction) and weights each step, and a value is propagated back over the steps (V_t = α_t·R + (1 − α_t)·γ·V_t+1).
  *Experiences* (trigger, procedure, verification, boundary) are induced from similar steps across tasks, an *environment
  model* (structure, regularities, constraints) is abstracted from several experiences, and *skills* crystallize when
  frequency, gain and stability thresholds and a double check pass. Retrieval comes in tiers by moment: a skill at a
  task's start, **the earlier step that fixed a similar error when a step fails** (error signature, embedding and tags,
  ranked by value), a similar sub-task's sequence, the environment model on "structural uncertainty". Its own docs: in a
  single-user setting the environment-model table stays empty for a long time.
- **Evaluation:** the README reports LoCoMo 88.83 and LongMemEval 89.20 through the project's own OmniMemEval (14
  commercial memory products, ten datasets). The repository's LoCoMo scripts recall per speaker, answer with a Mem0-style
  prompt and judge with Mem0's generous judge (gpt-4o-mini by default) over categories 1–4 — the judging style of ours,
  with hosted models.

### Side by side

| | MemOS | OpenWiki |
|---|---|---|
| Kinds of memory | plaintext, activation (KV cache), parametric (LoRA) | plaintext facts, themes, raw sessions; documents |
| Store | Neo4j + Qdrant (self-hosted), SQLite (local plugin), a cloud service | Kuzu (one file) + JSONL sidecars |
| Write path | a reader extracts items; the plugin stores every agent step and scores tasks with a model | one capture call per session window; `wiki_remember` |
| Procedural memory | experiences → environment model → skills, value-weighted | a lessons review list (v0.111) |
| Retrieval | vector + graph + reranker; tiers by moment — task start, failed step, sub-task, uncertainty | dense + BM25 + time window, every prompt; session search |
| Governance | MemCube provenance and versioning, cubes per user or project | provenance tags, bi-temporal history, the P0 policy, an approval step |
| Evaluation | OmniMemEval (LoCoMo 88.83, LongMemEval 89.20) | own sets, LoCoMo 78.2 % J (local 30B), judged real prompts |

### Against OpenWiki's data
Activation and parametric memory need a model whose KV cache or weights we control — not the coding agent's model
behind its host, and not Ollama's API — so they are out of reach here. The local plugin's failure-time recall fits a
coding agent and our data (`path-b-memory.md` §13.34): on the 47 resolved tool failures of this repository's 70-day
transcript (v0.111's episodes), for each the most similar earlier failure (at least an hour before) by error signature,
BM25 and bge-m3:
- an earlier fix genuinely applies — same cause, same remedy, by hand audit — for **10 of 46** later failures (22 %);
  the local judge said 32, rewarding surface likeness;
- the three matchers find 7–8 of the ten at rank 1, but suggest something for every failure — four suggestions in five
  are noise; at an embedding cosine of 0.85 or more, 5 suggestions, 4 right;
- the ten are recurring environment pitfalls — inline code broken by shell quoting, heredoc quoting, Git-Bash paths
  handed to Windows Python, a screenshot directory — the ones the lessons review (v0.111) lists and the agent's own
  memory records, which keeps them from failing at all.

### What we learn
1. **A value per step, propagated from the task's outcome**, is a principled use signal for procedural memory — if
   outcomes were scored; v0.111 counted recurrence instead.
2. **Retrieval by moment** — a task's start, a failed step, a moment of uncertainty — is a sharper "when" than our
   inject hook's every prompt.
3. **Failure-time recall pays only where failures recur** — here a handful of environment pitfalls, better written
   down once where the agent always reads.
4. **Leaderboard numbers need their models.** MemOS's LoCoMo harness judges like ours (Mem0's generous judge,
   categories 1–4); the gap to our 78.2 % is largely hosted answer models against a local 30B, which this review cannot
   separate.

### What we would not adopt
- **KV-cache and LoRA memory** — they need control of the model; ours is the coding agent's.
- **A step-level trace store with model-scored tasks** — a model call per task and weights per step, on top of a
  capture that already costs a call per window.
- **A failure-time recall hook** — about four useful recalls in 70 days (above).
- **Neo4j and Qdrant** — a server stack, against our one-file local store.

**In short.** MemOS is the most ambitious system of the series: memory as an OS resource of three kinds, a platform with
an API and plugins for agent harnesses, and a procedural layer that learns skills from scored task traces. Little of it
fits a local-first memory under someone else's model: its activation and parametric memory need the model's internals,
and its most transferable coding-agent idea — recall the earlier fix when a step fails — would have helped about four
times in 70 days here, each time with a pitfall better written down once.

---

## 19. Generative Agents

*Sources: the paper "Generative Agents: Interactive Simulacra of Human Behavior" (Joon Sung Park, Joseph C. O'Brien,
Carrie J. Cai, Meredith Ringel Morris, Percy Liang, Michael S. Bernstein — Stanford, Google Research, Google DeepMind;
UIST 2023; [arXiv 2304.03442](https://arxiv.org/abs/2304.03442)) and its code,
[github.com/joonspk-research/generative_agents](https://github.com/joonspk-research/generative_agents) at `fe05a71`
(2023-08-11), Apache-2.0 — the Smallville simulation server (`reverie/backend_server`) with its persona modules and
prompt templates. The last review from the [shortlist](#candidates--world-models-and-coala): the archetype CoALA draws
on.*

**What it is.** Twenty-five agents living two game days in a town like The Sims, each a language model with a memory: a
*memory stream* records what an agent perceives as natural-language observations, *retrieval* chooses what enters the
prompt by recency, importance and relevance, *reflection* periodically turns observations into higher-level insights
that join the stream, and *plans* for the day join it too. A research prototype for believable behavior, not a memory
product — and the design most agent memories since start from.

### How its memory works
- **The stream** — each record holds a description, a creation time, a last-access time, an embedding and an
  **importance** ("poignancy") score, rated 1–10 by the model when the record is created: "1 is purely mundane (e.g.,
  brushing teeth, making bed) and 10 is extremely poignant (e.g., a break up, college acceptance)".
- **Retrieval** — recency + importance + relevance, each min-max normalized over the stream: recency an exponential
  decay over the game hours since the record was last retrieved (factor 0.995), relevance the cosine to the query. The
  paper sets all three weights to 1; the top-ranked records that fit the context window enter the prompt.
- **Reflection** — when the importance of the latest events sums past 150 (two or three times a game day): the 100 most
  recent records → "what are 3 most salient high-level questions we can answer about the subjects in the statements?" →
  per question the relevant records, earlier reflections included → "What 5 high-level insights can you infer from the
  above statements? (example format: insight (because of 1, 5, 3))" → each insight stored as a record pointing to its
  evidence; reflections on reflections grow into trees.
- **Plans** — a day's agenda, decomposed recursively into hour-long and then 5–15-minute actions, stored in the stream
  and revised when the agent reacts to what it perceives.
- **Evaluation** — "interviews" after two game days (self-knowledge, memory, plans, reactions, reflections): for the same
  agent, the answers of the full architecture, three ablations and human crowdworkers ranked by believability by 100
  evaluators. TrueSkill: full 29.89, without reflection 26.88, without reflection and plans 25.64, crowdworkers 22.95,
  without any memory 21.21 (d = 8.16 between the first and the last). Each ablation removes a whole kind of memory; none
  isolates the importance score or the recency term. In the two-day run news spread from 1 to 8 and to 13 agents, 6 of
  453 answers about other agents were hallucinated, and the paper names embellished memories and retrieval failures;
  the run cost "thousands of dollars in token credits".

### Description vs. code
The released retrieval (`retrieve.py`, `new_retrieve`) differs from the paper in two places that matter:
- **Weights** — `gw = [0.5, 3, 2]`: relevance ×3, importance ×2, recency ×0.5. The paper says all 1; the settings
  `[1, 1, 1]` and `[1, 2, 1]` are commented out next to a note that the weights "should likely be learned".
- **Recency** — a decay over ranks, not hours, and inverted: the records are sorted by last access, oldest first, and
  given 0.99¹, 0.99², …, so after min-max scaling the *least* recently accessed record scores 1 and the latest 0. Since
  retrieval stamps what it returns as accessed, the term pushes records not retrieved lately to the front — the
  opposite of the paper's "attentional sphere".

Reflection in the code reads the records since the last reflection, not the 100 most recent, and retrieves 30 per
question.

### Side by side

| | Generative Agents | OpenWiki |
|---|---|---|
| Purpose | believable simulated people in a game world | the memory under a coding agent, next to a document wiki |
| Store | a JSON memory stream per agent (records + embeddings) | Kuzu (one file) + JSONL sidecars |
| Unit | a sentence: observation, reflection or plan | an atomic fact with validity, cardinality and source; themes; raw sessions searchable |
| Write path | every perception, rated 1–10 by the model | one capture call per session window; `wiki_remember` |
| Retrieval | recency + importance + relevance, min-max normalized | dense × confidence × recency for volatile kinds; a BM25 aid; the question's time window |
| Consolidation | reflection: questions → insights with evidence, recursive | themes over clusters of current facts (B5), warm-started |
| Time and contradictions | creation and last-access times; nothing resolved | a bi-temporal merge with supersession |
| Forgetting | none — recency only ranks | policy-based archiving at `sleep` |
| Evaluation | human believability rankings of interview answers | own sets, LoCoMo, judged real prompts |

### Against OpenWiki's data
Two of its mechanisms are missing from OpenWiki and checkable: importance and reflection. (Recency is ours already —
bounded, and since v0.113 only for the kinds of fact that go stale; plans belong to the agent, not its memory.)
`path-b-memory.md` §13.35 has the details.

**Importance** — every fact rated 1–10 by our local 30B with the paper's prompt, 25 facts a call (for the coding memory
adapted to project work: 1 a temporary path or a one-off command, 10 a core decision or constraint of the project).
On LoCoMo (the D13 graphs, 3,279 facts, categories 1–4; the gold answer's words among the top 20):

| recall | multi-hop | temporal | open-domain | single-hop | all |
|---|---|---|---|---|---|
| production (v0.113) | 0.513 | 0.195 | 0.221 | 0.571 | **0.461** |
| dense | 0.495 | 0.169 | 0.220 | 0.552 | 0.441 |
| dense + importance × 0.05 | 0.490 | 0.177 | 0.221 | 0.552 | 0.442 |
| dense + importance × 0.1 | 0.465 | 0.165 | 0.221 | 0.541 | 0.429 |
| GA's formula (released weights, recency newest-first) | 0.355 | 0.185 | 0.171 | 0.453 | **0.363** |
| the same without importance | 0.478 | 0.189 | 0.222 | 0.563 | 0.449 |

Inside GA's formula importance costs 8.6 points of coverage; as a small aid between +0.1 (× 0.05) and −1.2 (× 0.1).
On the live path — the dev memory's
1,486 facts, the 339 real prompts of this repository's transcript replayed at their own time with a 6-hour capture lag
(§13.32), a blind judge where the 16 recalled facts change — as an aid (dense + 0.1 × importance) it changed 327
prompts by 4.1 facts: the facts it brought in were helpful 11.5 % of the time, those it pushed out 15.1 % (16 / 18
prompts better / worse); inside GA's formula against the same formula without it, 336 prompts by 7.7 facts: 14.0 % vs
18.5 % (17 / 33, p ≈ 0.03). The ratings are not noise — core decisions do get 8–10 — but they rate the fact, not its use
for the request at hand: a core decision enters prompts it doesn't bear on and displaces a specific fact that does.

**Reflection** — GA's own prompts over the dev memory as a stream: the facts in the order they were said, a reflection
whenever their importance sums past 150 (65 times, every 22 facts), the 100 most recent records → 3 questions → the 30
most similar records, earlier reflections included → 5 insights with evidence. 924 insights from 260 calls of the local
30B. They stay with what they cite — 1 % of their specific terms are missing from their evidence, where narratives of
raw windows invented 12 % (§13.23) — but what they cite becomes themselves: 95 % of the evidence is earlier
reflections, and 74 % of the insights repeat an earlier one (cosine ≥ 0.90; 46 % at 0.95). Replayed at the prompts'
own time and competing with the facts for the 16 slots in one stream, reflections entered for 170 of 339 prompts (4.1
each). Judged blind on 80, those that entered were helpful 34.1 % of the time, the facts they pushed out 27.4 % — and
the prompts came out 19 better, 18 worse. The judge rewards overviews: of the 70 distinct reflections it called
helpful, 7 say nothing checkable ("designed to enable long-term adaptability, sustainability, and autonomous knowledge
development"), 7 are wrong or outdated — the manifest is "openwiki.json" (a stale fact in memory, summarized), "its
primary input is … especially PDFs" on 2026-09-23 — and the other 56 restate facts the memory holds.

### What we learn
1. **Importance belongs to the question, not the memory.** A fixed 1–10 rating lifts the same core facts into every
   prompt; relevance already decides which of them bear on it. In a simulation, where the poignant (a party
   invitation) should drive action, it may pay; for answering a request it costs.
2. **Read the code, not only the paper.** The released retrieval weighs relevance six times above recency, and its
   recency term points backwards — the published behavior came from code that differs from its description.
3. **Interpretations are recomputed from facts, never cited as evidence.** GA's reflections cite earlier reflections,
   so in a memory that keeps returning to the same topics they converge on a few overviews and keep whatever held when
   they were first written. Our themes are recomputed from the current facts at each `sleep` and cited by nothing — the
   series' convergent pattern OpenWiki already followed ([summary](agent-memory-summary.md#where-they-agree), point 6).
4. **The ablations remove kinds of memory, not scoring terms.** The paper's evidence is for keeping a stream,
   reflections and plans at all, not for its retrieval formula — which it calls a first implementation, to be tuned.

### What we would not adopt
- **An importance score per fact** — measured above, in both settings.
- **Reflections as records in recall** — an echo of earlier reflections, no better per prompt than the facts they
  displace, and one in ten of those judged helpful wrong or outdated, with no merge to close them; the themes tier
  holds the overview for one call per changed cluster.
- **Min-max normalization across the stream** — each term's weight then depends on the spread of the current
  candidates.
- **A model rating every memory at write time** — one more model judgment of memory on a local model, where our audits
  found them unreliable.

**In short.** Generative Agents is where agent memory started: a stream of observations, retrieval by recency,
importance and relevance, reflections that turn observations into beliefs. OpenWiki carries its descendants already —
relevance, a bounded recency, themes. What it lacked held up poorly here: an importance score lowered recall on LoCoMo
and the judged usefulness of real prompts' memory, and reflections became an echo of themselves — 95 % of their
evidence earlier reflections, three in four a repeat — no better per prompt than the facts they displaced, and wrong
where the facts had moved on. Its lasting lessons are ones OpenWiki follows: consolidate, and derive interpretations
from the facts each time.

---

## 20. A survey: architectures of agentic second-brain systems

*Source: "Architectures of Agentic Second-Brain Systems: From Cognitive Language Agents and GraphRAG to Infinite
Context Windows and Biophysical Brain Emulation" — a survey without author or date, shared on 2026-10-18, with 97
references; checked against the systems this series read from source and against OpenWiki's own measurements. A survey,
not a system: there is no code to read.*

**What it is.** A broad map of the field on four levels — cognitive frameworks, graph-based retrieval, memory products
and memory inside the model — plus whole-brain emulation as the far end of the scale. It describes each system in a
paragraph or two and closes with five trajectories for "the next generation of agentic Second-Brain architectures"; it
does not compare the systems on one yardstick or measure anything itself.

**The sources.** Primary papers — CoALA, Complementary Learning Systems theory (McClelland, McNaughton & O'Reilly 1995;
Kumaran, Hassabis & McClelland 2016), RAPTOR, PathRAG, HippoRAG 2, MemGraphRAG, GraphRAG-Bench
([arXiv 2506.05690](https://arxiv.org/abs/2506.05690)), TTT, Titans, the State of Brain Emulation Report 2025 — next to
secondary ones: five pages from Mem0's own website, a vendor comparison page, Medium posts, a Reddit thread, DeepWiki
pages and a news listicle. It reads like an exported deep-research report: the formulas are stripped ("self-attention
scales quadratically () in compute"), `[cite: 9]` tags are left in, and the reference list is headed "Referenzen".

### What it covers

| Level | Systems | In this series |
|---|---|---|
| Cognitive frameworks | CoALA; Complementary Learning Systems; sleep replay (sharp-wave ripples) | Path B's own frame (`path-b-memory.md` §1–2); CoALA as built by memory-champ (§11) |
| Graph-based retrieval | GraphRAG, RAPTOR, LightRAG, MiniRAG, PathRAG, SLAG, PanoramaRAG, HippoRAG 2, REMINDRAG, MemGraphRAG, MemoRAG, R3Mem, HiMem | GraphRAG's ideas built (Path A, ADR-6); HippoRAG 2 reviewed and measured (§14); the rest new to the series |
| Memory products | Letta, Mem0, Zep / Graphiti, Cognee, Khoj, Onyx, Pinchy | Zep, Mem0, Letta and Cognee reviewed (§2–§5); Khoj, Onyx and Pinchy new |
| Memory inside the model | StreamingLLM, H2O, SnapKV, KIVI, multi-head latent attention, Infini-attention, test-time training (TTT), Titans | model internals — out of reach for a local Ollama model, as MemOS's KV and LoRA memory were (§18) |
| Brain emulation | the State of Brain Emulation Report 2025 | out of scope |

### The claims, checked

**Confirmed by our measurements:**
- **Plain vector retrieval equals or beats graph methods on simple fact questions; graphs earn their keep on global,
  thematic ones** (from GraphRAG-Bench). OpenWiki's RAG-vs-GraphRAG finding: graph expansion lowered retrieval recall on
  definitional and relational question sets alike, while Path A's community summaries exist for exactly the thematic
  questions chunk retrieval can't answer (`ask --global`, scored by `eval --global`).
- **Fast episodic recording plus slow offline consolidation** (Complementary Learning Systems): capture, then `sleep` —
  forgetting by policy, themes, decay.
- **Information consistent with an existing schema is absorbed fast; contradictions need the slow path** (Kumaran et
  al. 2016): the merge — a fact that fits its attribute is merged deterministically (B7), and only a rival value calls
  the model's coexistence check (B9, ADR-27/29).
- **Bi-temporal facts and lexical search next to vector search** (Graphiti): B7's valid and transaction time with
  as-of / known-at views; BM25 as a recall aid since v0.103 (ADR-40).
- **Memory poisoning outlasts the session that planted it; skills load only when a task needs them:** the P0 policy,
  credential redaction, the approval step for agent writes (ADR-30, ADR-37, ADR-46).
- **A longer context window delays the problem and does not solve persistence** — the reason an external memory exists.

**Outdated or wrong:**

| The survey says | What we found |
|---|---|
| Mem0 resolves conflicts on every write (recency, explicitness, merging duplicates) | Mem0 dropped its model's UPDATE / DELETE decisions: single-pass, add-only extraction — "memories accumulate; nothing is overwritten" (§3) |
| Cognee's graph store is NetworkX by default | it was Kuzu and is now LadybugDB (§5) — the move OpenWiki scoped for itself (R10) |
| Letta is MemGPT's main / recall / archival paging | today memory blocks and files in git, curated by a "dreaming" reflection subagent (§4) |
| HippoRAG 2 surpasses competing methods across factual, multi-hop and sense-making sets | it replicates on its own MuSiQue setting with our local models (Recall@5 54.2 → 61.9 %), but loses to dense retrieval on the informatik wiki (definitional MRR 0.595 vs 0.848) and stays below dense recall on our memory (§14); its own paper puts GraphRAG (49.6), RAPTOR (48.8) and LightRAG (6.6) below a strong dense retriever (57.0) on QA F1 |
| PathRAG wins 59.93 % against GraphRAG and 57.09 % against LightRAG | LLM-judge win rates on generated answers, not retrieval metrics — the kind of score our audit found generous (`path-b-memory.md` §13.11) |
| LightRAG retrieves in 11.052 s against HippoRAG's 1.586 s — and, in the table, has "much faster indexing than GraphRAG (11.052 s retrieval time)" | the survey contradicts itself; the 1.586 s belongs to the first HippoRAG, not to HippoRAG 2 |
| Zep uses 1.6K tokens per retrieval against Mem0's 6.8K; Mem0 leads by "+22 accuracy points" | both from Mem0's own comparison page; the vendors dispute each other's benchmark numbers (§2–§3) |
| Today's systems capture during sessions or with simple hooks at session end; sleep-like consolidation is the next generation | OpenWiki runs a nightly `sleep` pass since v0.88, and Letta its dreaming subagent |

### Against OpenWiki's data

The survey's five trajectories, against what exists:

| Trajectory | OpenWiki |
|---|---|
| 1. Offline consolidation like sleep — replay, strengthen paths, prune contradictions, consolidate schemas into the base model's weights | `sleep`: forgetting by policy, re-consolidated themes, decay. The last step needs a trainable model and gives up what the memory is for: every fact, interval and closure can be read and corrected |
| 2. Graph memory unified with test-time plasticity — Titans' surprise as the trigger for episode boundaries and the write filter of a bi-temporal graph | not reachable with a black-box local model; Path C's explicit prediction error (`path-c-world-model.md` §3.4) is the auditable counterpart |
| 3. Verifiable governance against poisoning — signed mutation logs, permissions synchronized from the sources, bi-temporal rollback | the P0 policy, credential redaction, the approval step, provenance tags, as-of and known-at views; missing: a tamper-evident log |
| 4. Foundation models that infer a brain's dynamics from its connectome | out of scope |
| 5. Hardware convergence — KV compaction, neuromorphic chips, local-first runtimes | out of scope; OpenWiki is local-first already |

Two of the five exist in OpenWiki, and the other three need control of the model or neuroscience beyond the project.
What the survey adds are the graph structures this series hadn't measured: hierarchical summaries (RAPTOR), path-based
expansion (PathRAG), topic-segmented episodes (HiMem) — and a benchmark for the wiki side.

### What we learn
1. **The fast and the slow path have a theory.** Kumaran et al.'s schema-consistent learning is the best support for
   the merge's split: a consistent fact merges at once, a contradiction takes the slow, checked path.
2. **Graph methods win by question type, not by default.** The survey's own benchmark source says so, HippoRAG 2's paper
   ranks three graph methods below dense retrieval on answer F1, and our runs agree. The wiki side has never been
   measured on an external benchmark the way LoCoMo measures the memory — **candidate 1**.
3. **Two graph structures are untested here:** summaries at several levels, searched together (RAPTOR) —
   **candidate 2** —, and only the paths between a question's entities instead of their whole neighbourhoods (PathRAG)
   — **candidate 3**. Our graph expansion lost recall because neighbours displaced good hits; paths might not.
4. **Episodes have boundaries.** HiMem segments a conversation where its topic shifts or a surprise occurs; OpenWiki
   cuts capture windows by size and day — **candidate 4**.
5. **A survey needs the same check as a system.** Four of its system descriptions were out of date against code this
   series had read a fortnight earlier, and its numbers are vendor-reported or judged.
6. **For Path C:** Titans keeps a surprise with momentum and a forgetting gate — a repeated surprise adds up, an old one
   fades. The same rule fits the ranking of Path C's events: a variable's repeated misses gain salience, then decay.
   HiMem's surprise boundaries point the same way: a miss is where one episode ends and the next begins.

The four candidates are in the roadmap ([`roadmap.md` → Candidates from the second-brain survey](roadmap.md#candidates-from-the-second-brain-survey-msr-20)):

| # | Candidate | Measured with | Cost |
|---|---|---|---|
| 1 | GraphRAG-Bench for the wiki side — fact retrieval, multi-hop reasoning, summarization, creative generation | `owiki eval` (retrieval, `--answers`, `--global`) | a dataset and a few hours of local runs |
| 2 | Hierarchical summaries (RAPTOR) against one-level community summaries | `eval --global` on the thematic set, with `--judge` | one summary call per cluster and level |
| 3 | Path-based expansion (PathRAG) against neighbourhood expansion | `owiki eval` on `eval_relational.jsonl`, plus answer quality | no model call at query time beyond entity linking |
| 4 | Topic-aware capture windows (HiMem) against size-and-day windows | the dogfooding transcripts captured both ways into scratch graphs: junk and stale share, replay judge | small — an embedding change point, no model call |

### What we would not adopt
- **Memory inside the model** — KV compression, compressive attention, test-time training, Titans, trained memory models
  (MemoRAG, R3Mem): they need control of the model's weights and attention, and an Ollama model is a black box (§18).
- **Consolidation into the base model's weights** — irreversible and unauditable; it would undo the property every
  other part of the memory was built for.
- **Traversal memory (REMINDRAG) and usage reweighting (Cognee's `memify`)** — both need repeated graph queries, which a
  coding workflow doesn't produce (§13: the empty `REINFORCES` edges).
- **Date-aware embeddings** (Khoj's "Timely") — a model of their own; the rule-based time window took LoCoMo's dated
  questions from 46.2 to 56.2 % (`path-b-memory.md` §13.19).
- **Vendor-page numbers and LLM-judge win rates as evidence** — for anything adopted, the measurement comes from our
  harnesses.
- **Brain emulation** — out of scope. One sentence from it is worth keeping: Sandberg's information-bottleneck argument
  (a text record cannot specify the brain that wrote it) says what a Second Brain is — a record of decisions and
  states, not a model of a person.
- **Not now:** a tamper-evident log (hash-chaining the journal and the approval log) — cheap, but of little value on a
  single-user local machine; worth it once memory is shared (Direction F).

**In short.** A useful map of the field — breadth, vocabulary, 97 pointers — and weak as evidence: secondary and vendor
numbers, four outdated descriptions of systems this series read from source, one contradiction in its own figures. Of
its five trajectories, OpenWiki has two (nightly consolidation; time-aware, screened, reviewable memory), and three
need the model's internals or neuroscience out of scope. It mostly confirms the direction OpenWiki measured its way
to, and adds four testable candidates — two of them for the wiki side, which has never had an external benchmark.

## 21. NVIDIA Auto Ontology

*Sources: [github.com/NVIDIA/auto-ontology](https://github.com/NVIDIA/auto-ontology) at `086b25e` (2026-11-26),
Apache-2.0 — the README, `docs/architecture.md`, `docs/conversation-retrieval-plan.md` and the code of semantic
compilation (`auto_ontology/semantic/`), the answering agent (`auto_ontology/retrieval/text_to_sql/react/`) and the
conversation memory (`auto_ontology/conversations/semantic/`). Read, not run — it needs Docker and an NVIDIA API key;
the benchmark results are the project's own. Reviewed on request, outside the shortlist.*

**What it is.** A semantic layer over enterprise databases, built automatically so that agents answer analytics
questions in SQL reliably: "a revenue metric answered faster is worth nothing if the number is wrong." It leads two
text-to-SQL leaderboards with messy schemas and ambiguous questions (BIRD-Interact, BEAVER). Generate → a person
certifies → an agent answers, through MCP, a CLI and a REST API. A product-grade stack: Next.js, two FastAPI services,
Postgres with pgvector, NVIDIA's hosted models by default (any OpenAI-compatible endpoint works). Not an agent memory
in the first place — but it holds one (a conversation graph), and its discipline is the closest to OpenWiki's of the
series: the model proposes, deterministic checks decide.

### How it works
- **The ontology answers six questions**, one element each: what does it mean (a *term* with description and
  synonyms), where is it (column *mappings*), what's connected (*relationships* — joins, bridge tables), how do I
  calculate it (*SQL attributes* — reviewed SQL reused for a measure), where does it come from (*lineage*), should I
  use it (*certification* by an expert).
- **Generate** — catalog ingest by SQL (tables, keys, views, query history; PII tagging rules-first); a per-table pass
  (profiling by SQL — samples, distinct ratios, date formats — then the model for foreign-key candidates, column
  descriptions and term names); a cross-table pass: *term families* by rules (copies of one schema told apart by a
  prefix, `OLD_ROOMS` / `NEW_ROOMS`, kept apart rather than merged), **semantic foreign keys** — the model picks a
  target column from an embedding shortlist, the pick is kept only if the column's stored values are contained in the
  target's, and the link is stored only if a join probe returns a row (retried with both sides cast to text); a guard
  refuses value confirmation when the values are ones any surrogate key holds (`VoteTypeId` 1–16 is "contained" in any
  `Id`). The architecture document marks every step as model call or deterministic.
- **Certify** — a separate, explicit human state ("marked as reviewed"); it doesn't change retrieval. A recompilation
  only compiles tables without a term yet, so edits survive it (one exception, documented: the default join is
  re-selected every time).
- **Answer** — a ReAct loop where the model chooses each tool, surrounded by code that checks it: `retrieve` (vector +
  substring search, no model), `run_sql` (names checked against the catalog with the nearest real name suggested;
  **a table no `retrieve` result showed is refused** — the prompt says so, the code holds it to that), `submit` (the
  same checks; the final query runs). An empty result from a filtered query is held back until each filter literal is
  probed against how the values are stored (`site_id = '1'` against an integer column is not "no orders"); an
  aggregate a join repeats is caught (`fanout.py`: "it only reports what the catalog proves"). Limits per question (24
  tool calls, 10 SQL runs, 8,000 characters per observation); out of budget → a refusal, not a guess.
- **`check_answerable`** — before answering: the entities the question names, their candidates in the ontology,
  coverage as the share with a candidate; an agent asks the user to clarify when coverage is low ("no term covers
  *ad spend*").
- **Provenance** — each saved analysis the episode showed the model is graded by the furthest stage that can be
  proven: *retrieved* (shown), *reference* (the answer's SQL keeps its filters), *executed* (the answer ran its exact
  SQL, by a hash of the normalized statement).
- **Conversation memory** (`conversations/semantic/`, ~9,200 lines) — a graph of past conversations with knowledge
  edges and derived `supersedes` / `contradicts` / `precedes` edges; benchmarked on BEAM (0.856 against Cognee's 0.794,
  by their own harness, kept byte-exact and separate from the agent so the number stays comparable). Two checks on it:
  **`verify`** reads each extracted edge back against the turns it was taken from — the edge carries them, so a check
  is "is this true of these ~600 characters", batched to about ten calls for a hundred-turn graph, with three verdicts:
  *supported*, *unsupported*, *absent* (an endpoint isn't mentioned there — usually a misattribution); **`audit`**
  checks the derived edges, arithmetic first (a containment relation both ways, a self-edge, a `precedes` against its
  own dates — free, always on), then a model on the surviving pairs with their turns: "is this one quantity that
  changed, or two quantities that share a key". Found by reading 24 derived edges by hand: "error rate reduced from 9 %
  to 2 %" recorded as the transcript contradicting itself, and a peak latency chained to an average latency "because
  the extractor filed both under one property key".

### Description vs. code
- The README's **"Learn: fold certified corrections and usage back into the ontology"** is mostly ahead of the code:
  certification "doesn't change how the agent retrieves" (their own architecture document), and SQL attributes from
  query history are "the first 10 found, not the most used" — usage ranking "isn't active yet".
- Letting the answering agent search past conversations is "a plan, not a built thing" — the conversation memory and
  the SQL agent are separate today.
- Otherwise the documents are unusually exact about what calls a model and what doesn't, and say where a heuristic is
  a heuristic ("not proof the model followed the definition").

### Side by side

| | Auto Ontology | OpenWiki |
|---|---|---|
| Purpose | reliable text-to-SQL over enterprise databases | a wiki over documents and code, a memory under a coding agent, a world model of the repository |
| Store | Postgres + pgvector, five services | Kuzu (one file) + JSONL sidecars, stdlib |
| Unit | terms, column and SQL attributes, joins; conversation nodes and edges | wiki pages, entities; atomic facts with validity; variables, laws, events |
| Model checks | proposals confirmed by data (value containment, join probes); answers checked by code | laws proven on planted violations; proposals screened; the merge's coexistence check (model, unverified) |
| Human gate | certification (a mark); edits survive recompilation | acceptance of sensors and laws (decision 5), the approval step; a rebuild regenerates the wiki |
| Before answering | `check_answerable` — coverage of the question's entities | none — the hook always injects, `ask` always answers |
| Contradictions | derived edges, audited structurally and by a model with their turns | a bi-temporal merge; no audit of what it closed |
| Evidence of use | retrieved → reference → executed | the text holds the fact (replay); a blind judge on helpfulness |
| Models | four roles, per-role endpoints, a shared default | local Ollama, hybrid by task (ADR-52) |

### Against OpenWiki's data
The free audit, applied to openwiki-dev's memory (read-only, no model; 3,019 facts, 514 `SUPERSEDES` edges): **no
structural damage** — no negative interval, no fact superseding itself, no two-way supersession, no superseding fact
that starts before what it supersedes. The B7 merge is arithmetically clean.

The second question — one quantity that changed, or two that share a key — is not. **416 of the 514 supersessions are
within one session**; 336 of them in captured sessions (the rest are the agent's own `wiki_remember` writes), and in
all 336 the older fact is closed today — 318 of them as zero-length intervals: the merge accepted the pair as rivals
(the local model's coexistence check, or the capture's tags where no checker ran) and the same-capture rule closed
the earlier one at the same instant. Hand-labeled by one annotator, a random sample of 20 (seed 21; 16 written in
September, during the history backfill): **2 real changes** (`owiki has release v0.40.0 → v0.41.0`, `version is set to
v0.43.0 → v0.44.0`), 1 restatement, **17 closing a fact that still holds** — `B7 uses cardinality` closed by `B7 uses
record time fallback`, six times for "B7 uses …"; `v0.125 includes C1.10` closed by `… C1.11`; `P0 memory safety
applies to security-weakening statements` closed by `… secrets or payments`. Since October — after the coexistence
check and B9 — 102 more such closings; a sample of 10 (seed 7): 1 real change, 2 unclear, **7 closing a fact that still
holds** (`Path C has measured C0.3 blind labelling` closed by `… C0.4 sensor plan`). Together **24 of 30**: most
same-capture closings hide a true fact from recall — on this sample's rate, some 270 of the 3,019 facts, about 9 %.
Which mechanism decided each pair isn't recorded (the merge's verdicts aren't persisted, path-b-memory §12.3), so logging them is the
first step. Two candidate fixes, to be measured on these 30 labels before anything changes: put the closed pairs to a
model with their source text and Auto Ontology's question, and treat a relation of membership ("uses", "includes",
"applies to") as many-valued unless the text says it replaced something.

**Followed up (v0.129, path-b-memory §13.38, arc42 ADR-63).** Measured on 50 hand-labeled closings — the 30 above
plus 20 whose values both hold a number: the coexistence check had said "can't both be true" for 32 of the 37 that
both hold; the "changed or two quantities" question kept 2 – 7 of them with the local 30B, the source turns making it
worse; the membership rule kept 26 and none of the 9 real changes. Adopted: the merge's verdicts are kept
(`graph.merges.jsonl`), two members said in one capture coexist without a model call, and `sleep` audits the merge and
reopens such closings — 155 facts on openwiki-dev, no structural damage.

### What we learn
1. **Audit what the merge closed** — the finding above. A structural pass is free and belongs in `sleep`; the
   "changed or two quantities" pass costs one call per batch of pairs, and its first job is to reopen the facts it
   finds wrongly closed. Highest value of this review: it attacks the memory's largest measured error.
2. **Store where a fact was said, and read it back** — the turn span at capture (today a fact knows its session and
   window, and "where it was said" is found again by session search), then `verify`'s three verdicts. Our local 30B
   failed at judging whether a fact is *stale* (path-b-memory §13.4–13.5); judging whether 600 characters *say* a fact
   is a far easier question. Measure on the hand-labeled facts of path-b-memory §13.26.
3. **Ask whether a question can be answered** — coverage of the request's entities by the wiki and the memory, before
   `ask` answers or the hook injects; measured on LoCoMo's adversarial category (83.9 → 76.9 % when session excerpts joined the
   context, path-b-memory §13.25) and the cross-session "not known" questions.
4. **Evidence of use, not only of retrieval** — did the next assistant turn use an injected fact (reference) or act on
   it (a command, an edit)? That is the missing signal for C2.11's question whether the world slice helps, and a better
   reinforcement signal than retrieval alone (B1 reinforces what was *retrieved*).
5. **Proposals confirmed by data** — what laws already do (planted violations, ADR-58) and v0.127's screens: extend it to
   entity merges (a merge kept only when the pages' neighbourhoods agree) and to B9's attribute groups.
6. **Edits survive a rebuild** — a person's page edits and entity merges, and "certified" as a status a rebuild and the
   merge respect.
7. **Code holds the agent to what it was shown** — for `ask`: an answer whose citations name no shown excerpt is
   retried or refused; measured with `eval --answers`' grounding.
8. **Smaller** — per-role model settings with a shared default (track L); a benchmark path kept byte-exact beside the
   agentic one (as our LoCoMo guard).

### What we would not adopt
- **The stack** — five services, Postgres and an auth gateway are right for an enterprise analytics product and wrong
  for a local, single-user toolkit with one file of graph.
- **Cloud models by default** — Paths B and C route to the cloud only where really needed (ADR-52); Path A stays local.
- **SQL as the answer language** — OpenWiki answers from documents, memory and sensors; its laws are a small expression
  language interpreted node by node, never generated queries.
- **The ReAct loop as the default read path** — the inject hook has milliseconds to seconds; the agent pulls through
  MCP tools when it needs more. A tool loop is the agent's job, not the hook's.

**In short.** The most rigorous system in the series about *checking* a model: every inferred link confirmed by the
data, every answer checked by code, every edge read back against its source. Its "learn from use" is ahead of its code.
Applied to OpenWiki's own memory, its cheapest idea found the memory's largest error yet: 24 of 30 sampled closings
within one capture hid a fact that still holds — the merge is arithmetically clean and semantically too eager.

---

## 22. agentmemory

*Sources: [github.com/rohitg00/agentmemory](https://github.com/rohitg00/agentmemory) at `da093fa` (2026-11-30), v0.9.34,
Apache-2.0 — the README, `ROADMAP.md`, `eval/README.md`, the benchmark reports of 2026-10-09 and 2026-10-28, and the
code of saving and versioning (`functions/remember.ts`), forgetting (`auto-forget.ts`, `retention.ts`, `evict.ts`),
consolidation (`consolidation-pipeline.ts`), lessons, the injected context (`context.ts`), the file enrichment
(`enrich.ts`, `hooks/pre-tool-use.ts`), the privacy filter and the temporal graph. Read, not run — it needs Node and a
pinned external runtime (iii-engine v0.25.1). Reviewed on request, outside the shortlist.*

**What it is.** Persistent memory for coding agents: one local server between the agents and a file-based store,
reached through hooks, MCP (54 tools, 6 resources, 3 prompts, 17 skills; a "core" set of 9) and REST, with a live
viewer on port 3113 and integrations for a dozen hosts (Claude Code, Codex, Copilot CLI, Cursor, Gemini CLI,
OpenCode, Hermes, OpenClaw, pi …). TypeScript, about 25,000 lines of functions and 394 test files ("5,200+ tests").
Keyword recall needs no model; vectors (a local MiniLM, or remote), LLM compression, summaries, consolidation and a
knowledge graph are each turned on by their own setting. Its README credits a design gist that extends Karpathy's
"LLM Wiki" pattern — the idea OpenWiki starts from — with confidence, lifecycle, a graph and hybrid search.

### How it works
- **Capture** — per tool call (PostToolUse) a *synthetic observation* from the tool's input and output, plus the
  user's prompts and the assistant's final replies, privacy-filtered (credential patterns, and `<private>…</private>`
  blocks the user marks) and BM25-indexed; with an LLM provider each observation is compressed into a title,
  narrative, facts and an importance 1–10 (keyless, every observation has importance 5). At session end an
  incremental summary; graph extraction is opt-in.
- **Memories** are free text the agent saves (`memory_save`): a type (pattern, preference, architecture, bug,
  workflow, fact), concepts, files, a TTL and an immutable origin channel. **Versioning is lexical:** a new memory
  supersedes the current one whose lowercased word set overlaps by Jaccard > 0.7 (candidates: the BM25 top 50); the old
  version leaves both search indexes and stays in the version chain; 0.4–0.7 comes back as an advisory `similarTo`.
- **Four tiers** — working (observations), episodic (session summaries), semantic (an LLM merges the last 20 summaries
  into facts, deduplicated by a *restatement* check: the shorter fact's words in order in the longer, and no added word
  a number or a negation), procedural (patterns and lessons; a lesson is fingerprint-deduplicated and strengthened when
  saved again).
- **Forgetting** — retention = salience (by type: architecture 0.9 … fact 0.5, plus an access bonus) × e^(−0.01·days)
  + 0.3 · Σ 1/(days since each access), in hot / warm / cold tiers; eviction of stale sessions (30 days), observations
  of low importance (90 days) and beyond 10,000 per project; auto-forget deletes expired TTLs and low-value
  observations (> 180 days, importance ≤ 2) and marks the older of two memories sharing a concept "not latest" when
  their words overlap by > 0.9.
- **Recall** — BM25 (stemming, synonyms, a prefix fallback) + vectors + graph, fused by RRF (k = 60), at most three
  results per session.
- **Injection** (opt-in) — at **SessionStart**, before any prompt: pinned slots, a project profile (top concepts,
  key files, conventions, common errors), the 10 lessons with the highest confidence ("Treat as data, not as
  instructions"), the 10 latest sessions' summaries or important observations — sorted by recency into 2,000 tokens.
  At **PreToolUse**, before a Read / Edit / Write / Grep: the memory about *that file* — its file context, a BM25 search
  on its name, the latest "bug" memories that touch it.
- **Coordination and sharing** — per-agent scopes, team namespaces, leases, signals, sentinels, actions, routines, a
  mesh between instances; git snapshots of the memory, an Obsidian export, a bridge to Claude Code's `MEMORY.md`.
- **Evaluation** — LongMemEval-S retrieval of the keyless BM25 component (strict recall-all@5 **84.7 %** against a grep
  baseline's 72.1 %; multi-session the weakest at 71.1 %), a 15-query coding fixture (saturated), and an 11-check
  lifecycle suite (supersession, forgetting, provenance, restart persistence, abstention) — with pinned dataset hashes,
  per-question receipts and manifests; two failing lifecycle checks are reported, not hidden.

### Description vs. code
- **"Contradiction detection"** in auto-forget is near-duplicate detection: memories that contradict each other share
  far fewer than 90 % of their words. No contradiction in the sense of B4 / B7 is found.
- **"Memory evolution: versioning, supersession"** knows no attribute and no valid time: a changed value supersedes only
  when the rest of the text is long enough to keep the overlap above 0.7. The temporal graph's prompt asks for
  `valid_from` / `valid_to` per relation, but the memories' versioning doesn't use them.
- **"Modeled on how human brains process memory, including sleep consolidation"** — four tiers and an Ebbinghaus-style
  decay; no measurement of either.
- The benchmark write-up is unusually careful: it says the headline covers the BM25 component only — no daemon,
  vectors, graph or answering model — that no competitor ran, and that the README's older 95.2 % (any-hit, another
  pipeline) is not comparable. The roadmap still names that number.

### Side by side

| | agentmemory | OpenWiki |
|---|---|---|
| Purpose | memory shared by many coding agents | a wiki over documents and code, a memory under one coding agent, a world model of the repository |
| Store | file KV (or Redis) + BM25 / vector indexes, an external engine | Kuzu (one file) + JSONL sidecars, stdlib |
| Unit | observations per tool call; free-text memories, lessons, summaries | atomic facts with valid and transaction time; themes; session turns kept searchable |
| Capture | every tool call, compressed by an LLM if one is set | per window of turns, one local-model call, facts only |
| Versioning | word overlap > 0.7 | B7 by valid time within an attribute (B9), a coexistence check, ADR-63's membership rule |
| Forgetting | TTL, decay, eviction — deleted | policy-based archiving (`forgotten_at`), as-of views kept |
| Injection | at session start, by recency; before file tools, by file | per prompt, by relevance, once per stretch; the world slice by what a prompt touches |
| Poisoning | credential redaction, `<private>` blocks, a "data, not instructions" label | P0 policy + redaction, measured (0/5 leaks) |
| Evaluation | LongMemEval-S retrieval, a lifecycle suite, receipts | LoCoMo with a judge, four cross-session guard sets, prompts replayed at their own time |

### Against OpenWiki's data
Its versioning rule on the 50 hand-labeled same-capture pairs of §21 / path-b-memory §13.38 (the facts' three parts as
text): it closes **none** — all 37 that both hold stay open, as they should, and so do all **9 real changes**:
"version is set to v0.43.0" against "v0.44.0" overlaps by 0.67, "release has version v0.119.0" against "v0.120.0" by
0.60. On atomic facts the rule is add-only — the stale version current next to the new one. The "contradiction" rule
(> 0.9) closes none either. It is the mirror image of §13.38: a lexical merge never hides a true fact and never notices a
change; staleness is left to TTLs, decay and the agent's own updates. (OpenWiki's add-only ablation, path-b-memory
§13.21: LoCoMo hardly noticed, the temporal set did — 12 of 13.)

### What we learn
1. **Memory keyed to the file about to be touched** — the PreToolUse enrichment recalls by the file an Edit or Read
   names, not by the prompt. OpenWiki knows files in three places — a binding's sensor reads one, `CO_CHANGED` links
   them, and the world slice already counts a named file — but injects only per prompt. Candidate: before an edit of
   a file, the facts that name it, the laws that watch it and its co-changed files, within a tight latency budget;
   measured on replayed sessions with evidence of use (did the next turn act on it?) — the signal C2.11 needs anyway.
2. **`<private>` blocks** — a marker the user puts around text that must never be stored. Cheap and user-controlled:
   strip it before capture, session search and the handoff note, as credential redaction does today.
3. **A free restatement check** — "the shorter fact's words in order in the longer, no added number or negation" —
   could answer some of B9's attribute-resolution calls and the theme cache's comparisons without a model; measured
   on the labeled facts first.
4. **A retrieval-only benchmark next to LoCoMo** — LongMemEval-S's strict recall-all@5 needs no reader and no judge;
   OpenWiki's session search (BM25 over turns, §13.25) is the comparable component to their 84.7 % (check the
   dataset's license before keeping it).
5. **Receipts** — per-question evidence and a manifest of code, dependency and dataset hashes, as the guard suite's
   fingerprint does; failing checks published as failing.

### What we would not adopt
- **Lexical versioning as the merge** — measured above: on atomic facts it closes no change.
- **Hard deletes** by TTL, importance or eviction — archiving keeps the as-of and known-at views (B7).
- **Recency-ordered summaries as the injected context** — OpenWiki's measurements favour facts relevant to the prompt
  (path-b-memory §13.12, §13.24), and raw excerpts on every prompt were measured and not adopted (§13.36).
- **Fifty-four tools and an external engine** — a small MCP surface and a stdlib runtime are deliberate; agentmemory
  itself offers a core set of nine.

**In short.** The broadest integration surface of the series and one of its most careful benchmark write-ups — but its
memory knows neither time nor an attribute's value: versioning is near-duplicate detection, which on our labeled facts
closes nothing, the true facts and the stale ones alike. Its best idea for us is where it looks, not what it stores:
memory keyed to the file the agent is about to touch.

---

## Across the series — what it suggests for OpenWiki

Eighteen systems — six in a first round, then Hindsight, MIRIX, AriGraph, Nemori and memory-champ from the world-model
shortlist, Hermes Agent on request, and HippoRAG 2, The Missing Knowledge Layer, a human-inspired architecture,
OpenCog Hyperon, MemOS and Generative Agents from the brain-inspired part — read from their source in October 2026,
plus one design report (§13) and one survey of the field (§20); in November NVIDIA Auto Ontology (§21), whose memory
audit, applied to OpenWiki's own memory, found most closings within one capture hid a fact that still holds. Where OpenWiki stands out: a real time model (only Graphiti matches it; Hindsight has event and
mention time; Mem0 keeps time-aware retrieval on its hosted platform; Cognee has a query-time window),
deterministic hygiene against poisoning (of the eighteen, only Hermes Agent has a comparable policy — a threat-pattern
scan on memory writes), policy-based forgetting,
local-first operation on a 30B model, and audited measurement. Where it lags, the same gaps recur — and Hindsight
shows how large the distance can be (83.6 % on LongMemEval with a 20B open model):

| Theme | Seen in | OpenWiki today | Candidate | Cost |
|---|---|---|---|---|
| Credentials in memory | Mem0, Cognee, Hindsight (redaction before storage), Hermes (a hardcoded-secret pattern blocks the write); MIRIX stores them on purpose | **fixed in v0.99** — before, a pasted key could become an injected fact | redaction before capture and in `remember()`, the journal, `wiki_remember` and the handoff — done | — |
| Readable, portable memory | waku (`MEMORY.md`), Letta (git), Cognee (COGX) | **fixed in v0.102** — before, memory lived only in a Kuzu file, archived upstream (R10) | a COGX export / import + a git-tracked Markdown view, written at `sleep` — done; a LadybugDB spike found three changes before a move | — |
| When to inject | waku (model gate), Mem0 (first prompt + pull), Letta (core + index + pull), Cognee (per file read), Hindsight (every prompt + one reflect per session; page count, not titles), Hermes (once per session, frozen for the prompt cache; recall skipped for trivial prompts) | **changed in v0.107** (path-b §13.24): every non-chore prompt, but each fact once per stretch — later prompts still had 3–4 useful new facts, and 55 % of injected facts were repeats; 49 % fewer characters | an index of themes, facts on file reads — not measured | small |
| BM25 next to embeddings | waku, Graphiti, Mem0, Cognee, Hindsight (+ graph, time range, cross-encoder) | **done in v0.103** — before, memory recall was dense only | BM25 as a recall aid in `recall` (the dense top 2k, distinctive terms) — LoCoMo +0.9 J (n.s.), real prompts 21.9 % vs 12.0 % helpful | — |
| Capture during a session | Mem0, Letta, Cognee, LangMem, Hindsight (write-back every turn), Hermes (a background review every 10 turns) | at session end / compaction | debounced idle capture through the detached worker | small–medium |
| Writes land during a session | Hermes and Letta (plain writes, immediate) | **fixed in v0.100** — before, writes queued while the MCP server held the graph read-only for the whole session (144 facts waiting at the first v0.98 handoff) | readers hold the graph per call, writers lock only to apply (two phases), `wiki_remember` folds at once — done | — |
| Capture coverage | Nemori (segments the whole stream), Cognee (a watermark per session), Mem0 (every batch) | **fixed in v0.97** — before, the hook read only the last 20,000 characters per capture (~13 % of a long session) | every turn since a per-session watermark, in bounded windows — done | — |
| Raw sessions searchable | Graphiti, Letta, Mem0, Cognee, Hindsight, AriGraph (episodes ranked by overlap with retrieved facts), Hermes (FTS5 over every message, no LLM; automation demoted) | **done in v0.108** (path-b §13.25): BM25 over every turn of the transcripts, verbatim dated excerpts — `wiki_sessions`; on LoCoMo 5 excerpts next to the facts +15.3 J | an agentic answer condition (search, then search again); excerpts injected on the live path **measured, not adopted** (path-b §13.36): mostly matches of a prompt's recurring phrasing — 8–11 genuinely useful in ~77 replayed prompts, fewer than the same characters of extra facts | — |
| A curated always-present core | waku, Letta, LangMem, Hindsight (mental models), Hermes (two files, 3,575 characters) | a hand-written identity string; agent writes can be staged for approval since v0.110 | **measured, not built** (path-b §13.27): none of the user-tagged captured facts was a standing convention — the host's own memory and `CLAUDE.local.md` hold them | — |
| Richer context than atomic facts | waku (episodes), Graphiti (sagas), Mem0 (rich memories), Cognee (lessons with reasons), Hindsight (5W facts), Nemori (dated narrative episodes) | **measured in v0.106** (path-b §13.22): one dated narrative per session next to the facts — LoCoMo 62.9 → 74.7 % J, adversarial −12 | not for the live path — they invent (§13.23); verbatim session excerpts did better at the same size (§13.25) | — |
| Write-time model judgments | Mem0 dropped them; Letta and LangMem rely on strong curators; Hindsight confines them to a derived layer over immutable facts | **measured in v0.105** (path-b §13.21): on LoCoMo add-only is as good (63.8 vs 62.9 %, n.s.); on changing state the checks are needed (13 / 13 vs 12 / 13 add-only, 10 / 13 tags alone) | keep both checks | — |
| Time in the question | Cognee (query-time window), Mem0 platform, Hindsight and MIRIX (rule-based date parsers) | **done in v0.104** — before, recall ignored times in the query | a bonus for facts whose valid time falls in the question's window (rule-based) — done: LoCoMo dated questions 46.2 → 56.2 %, overall +1.3 J (p ≈ 5·10⁻⁵) | — |
| Multi-hop recall by expansion | AriGraph (semantic BFS over triplets), Graphiti (BFS from entities), Hindsight (graph links), Cognee (graph completion), HippoRAG 2 (PageRank from the facts a question links to) | **measured, not adopted** (path-b §13.20, §13.30): linked facts lost to the ranking's own next candidates; HippoRAG 2's walk stayed below dense recall even with its LLM filter (multi-hop 0.474 vs 0.482) | expansion through shared subjects / objects, words or embeddings, depth 1–2 — offline, worse when swapped in and when added; PageRank over facts replicated on MuSiQue (+7.7 Recall@5), not on our memory or wiki | — |
| Typed memory | waku (facts / episodes / skills / persona), Letta (core / deferred / skills), Hindsight (world / experience), MIRIX (six purpose types), memory-champ (episodic / semantic / procedural, per-type write gates) | one untyped fact store (`source` tags only) | a type tag at capture, per-type recall budgets | small–medium |
| Procedural memory from errors | Mem0 plugin (failed commands with fixes), MIRIX (tool errors → skills), Hermes (skills from corrections and fixes — never negative tool claims or unresolved failures), MemOS (skills from value-scored task traces; the earlier fix recalled when a step fails) | **done in v0.111 as a review list** (path-b §13.28): `owiki sessions lessons` — lessons learned on two or more days from resolved failures, with the guardrails; the model alone called 121 of 122 failures a lesson; failure-time recall of past fixes **measured, not adopted** (path-b §13.34): a genuinely applicable earlier fix for 10 of 46 failures, 4 of 5 right at a strict similarity bar | recorded by a person where the agent always sees them | — |
| Staleness by volatility | memory-champ (stable / slow / volatile facts, rechecked after 365 / 90 / 14 days), the Missing Knowledge Layer (decay by fact type — semantic and procedural facts exempt) | stale "current" facts persist until restated or corrected via `wiki_remember` (D12) | **measured in v0.109** (path-b §13.26): out of sample the phrasing rule's flags were 25 % stale — a review list (`analyze memory --review`), not a "possibly outdated" label; refined rules and the local model's tags did worse; **changed in v0.113** (path-b §13.31): recall's recency applies only to volatile kinds — fewer stale facts in 67 of 267 real prompts, more in 6; LoCoMo unchanged | — | — |
| Unicode evasion of the policy | Hermes (NFKC folding, invisible and bidirectional characters) | **fixed in v0.99** — before, the regexes matched the raw text | NFKC, zero-width characters removed, bidirectional overrides refused — done | — |
| Unresolved conflicts shown | MIRIX (keep both, note the discrepancy), memory-champ (surfaced, never resolved) | the merge closes or keeps silently | a "disputed" mark in the context | small |
| Learning from use | the transfer-entropy report (§13: directed, decaying edges from activity), Hermes (skill usage counts drive the curator) | **done in v0.112** (path-b §13.29): `CO_CHANGED` edges from git for code corpora — online, 51 % of a commit's specific files in the top 10 vs 36 % by embedding similarity | facts an answer uses; a learning-from-use method only on top of such a signal | — |
| Lifecycle mechanisms from neuroscience | the human-inspired architecture (sleep consolidation, interference-based forgetting, engram maturation, reconsolidation) | policy-based forgetting at `sleep`, themes, supersession | **measured, not adopted** (path-b §13.32), on real prompts replayed at their own time: maturation would hide 40 % of the helpful facts; deduplicating similar facts at recall hurt (7 / 42 prompts) | — |
| Symbolic inference over memory | OpenCog Hyperon via Hyperon-MCP (PLN/NAL over curated typed atoms, an import-derived blast radius) | none — facts are retrieved, not reasoned over | **measured, not adopted** (path-b §13.33): 1,187 captured facts with 809 distinct predicates form 2 two-hop chains; the inferred blast radius had precision 0.30 against its own import graph and recall@10 0.04 for what a change touches (git co-change: 0.53) | — |
| Importance scoring | Generative Agents (a 1–10 rating per memory, a retrieval term), the human-inspired architecture (every event scored) | none — relevance, confidence and a bounded recency rank | **measured, not adopted** (path-b §13.35): LoCoMo coverage 0.449 → 0.363 when GA's formula adds it (production 0.461); on real prompts the facts it lifted were judged less helpful than those they displaced (14.0 vs 18.5 %, 17 / 33 prompts) | — |
| Reflection into higher-level beliefs | Generative Agents (insights citing their evidence, recursively), Hindsight (observations over facts), Letta (a dreaming subagent) | themes over current facts (B5), recomputed at `sleep` | **measured, not adopted** (path-b §13.35): GA's reflections cited earlier reflections 95 % of the time and repeated each other (74 %); in recall no better per prompt than the facts they displaced (19 / 18) | — |
| Memory writes documents | Hindsight (five knowledge pages per repository), Letta (memory as Markdown) | the wiki is built from documents only; memory writes no pages | "Decisions" / "Conventions" pages regenerated from facts at `sleep`; git history as a capture source | medium |
| Wiki-side retrieval structures | the survey (§20): RAPTOR (summary trees searched together), PathRAG (only the paths between a question's entities), GraphRAG-Bench (an external benchmark by question type) | one level of community summaries; neighbourhood expansion, measured below dense retrieval — on our own corpora only | candidates 1–3 of §20 (roadmap) | small–medium |
| Episode boundaries | HiMem (topic-shift and surprise segmentation), Nemori (topic segments) | capture windows cut by size (20,000 characters) and day | candidate 4 of §20 — an embedding change point, no model call (roadmap) | small |

**The order** in which we take these up — deterministic fixes, then paired LoCoMo experiments, then changes judged in
real sessions — is in the summary: [`agent-memory-summary.md` → What we will do](agent-memory-summary.md#what-we-will-do--in-order).


---

## Candidates — world models and CoALA

A shortlist from a search on 2026-10-03 for projects that build world models from incoming data and organize memory
the CoALA way, as `G:\Claude\Cognitive Substrate` does (episodic / semantic / procedural memory plus a canonical
ground-truth tier, consolidation as a sleep cycle, perception from many sources). Reviewed ones link to their section.

**Closest matches — for full reviews**
1. **Hindsight** — world facts apart from the agent's experiences, evidence-backed beliefs, mental models; per-repo
   memory for coding agents from git history and sessions. → [§7](#7-hindsight)
2. **MIRIX** — six memory types (core, episodic, semantic, procedural, resource, knowledge vault), each managed by
   its own agent, fed by continuous screen observation. → [§8](#8-mirix)
3. **AriGraph** — the most literal world model from observations: a semantic knowledge graph of the current state plus
   episodic nodes linking each observation to its triples. → [§9](#9-arigraph)
4. **Nemori** — topic-segmented narrative episodes, semantic memory learned by *predict–calibrate* (store only what
   existing memory failed to predict). → [§10](#10-nemori)
5. **memory-champ** — CoALA as an MCP service with per-type write gates; procedures behind a signed human approval.
   → [§11](#11-memory-champ)

**Brain-inspired and theory**
6. **[HippoRAG 2](https://arxiv.org/abs/2502.14802)** (ICML 2025) — the LLM as neocortex, a knowledge graph with
   Personalized PageRank as hippocampus; non-parametric continual learning over documents. → [§14](#14-hipporag-2)
7. **[Human-Inspired Memory Architecture for LLM Agents](https://arxiv.org/abs/2605.08538)** (Microsoft) —
   sleep consolidation, interference-based forgetting, engram maturation, reconsolidation on retrieval, an entity
   graph, multi-cue retrieval; a streaming LongMemEval evaluation (475 sessions, ~540 K turns). → [§16](#16-a-human-inspired-memory-architecture-microsoft)
8. **[The Missing Knowledge Layer in Cognitive Architectures](https://arxiv.org/abs/2604.11364)** — argues CoALA lacks
   a knowledge layer with its own persistence: facts are superseded, never decayed; applying decay to factual claims
   is a category error — a challenge to our recency factor in recall. → [§15](#15-the-missing-knowledge-layer)
9. **[OpenCog Hyperon](https://arxiv.org/abs/2310.18318)** + **[Hyperon-MCP](https://glama.ai/mcp/servers/amiroussama/Hyperon-MCP)**
   — a symbolic metagraph world model with probabilistic logic inference; symbolic memory with inference for coding
   agents. → [§17](#17-opencog-hyperon-and-hyperon-mcp)
10. **[MemOS](https://github.com/MemTensor/MemOS)** ([paper](https://arxiv.org/abs/2507.03724)) — memory types below the
    prompt: plaintext, activation (KV cache) and parametric (LoRA) memory under one scheduler. → [§18](#18-memos)
11. **[Generative Agents](https://arxiv.org/abs/2304.03442)** (Park et al., UIST 2023) — the memory stream, reflection
    into beliefs, planning: the archetype CoALA draws on. → [§19](#19-generative-agents)

**Trends and references.** Between-session "dreaming" consolidation is spreading (OpenDream, Opencode-Dreams,
clawdreamer; Anthropic's Dreaming for Claude Managed Agents, research preview since May 2026). A second exchange
format besides COGX: [memorywire](https://arxiv.org/abs/2606.01138). No open-source project was found that combines an
LLM world model with OPC UA or sensor telemetry the way Cognitive Substrate does — that work is academic (industrial
digital-twin architectures). Lists: [Awesome-Agent-Memory](https://github.com/TeleAI-UAGI/Awesome-Agent-Memory),
[Agent-Memory-Paper-List](https://github.com/Shichun-Liu/Agent-Memory-Paper-List),
[Awesome-GraphMemory](https://github.com/DEEP-PolyU/Awesome-GraphMemory).
