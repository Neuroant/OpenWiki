# 4. Solution Strategy

> arc42 §4 — The fundamental decisions and approaches that shape the architecture, and how
> they serve the quality goals. **Status: complete.**

A short summary; each strategy's full reasoning (context, alternatives, consequences) is the
ADR referenced in the last column — see [Architecture Decisions](09-architecture-decisions.md).

## The foundation — a theory of long-term agentic memory

The strategies below realize one theory, written down in [`../memory-theory.md`](../memory-theory.md): **a long-term
memory is a maintained model, not a store** — evidence comes in, claims are extracted, an ontology decides how claims
fit together, and the model is shown to an agent through a viewport chosen for each decision. It must keep what it
believes **true**, **current** and **relevant**, and it is judged by the decisions it improves. Its seven layers map
onto the strategies of this chapter:

| Theory layer (memory-theory §3) | What the layer must guarantee | The strategies that realize it |
|---|---|---|
| L0 Evidence | the record is kept; everything above is a cache with provenance | IR-centric pipeline · coexisting tiers · portable memory · memory at the host's lifecycle (searchable sessions) |
| L1 Claims | every claim carries valid time, transaction time, source, confidence, scope | coexisting tiers (reified assertions) · bi-temporal memory · memory hygiene by policy |
| L2 Ontology | identity, cardinality and laws decide how claims combine | deep semantic graph layer · fact identity · the merge's trail and audit (membership relations) · the world model's laws |
| L3 Knowledge graph | a symbolic, dated state and its trajectory | additive knowledge graph · optional layers as empty tables · a use signal before learning from use |
| L4 Dynamics | only mismatches change the state; slow loops consolidate, audit and forget | reader-XOR-writer concurrency · memory hygiene (sleep) · the world model (authority rule, events) · operations |
| L5 Semantic layer | similarity selects, never decides truth; the viewport fits a budget | recall with measured tie-breakers · implicit constraints · memory at the host's lifecycle · graph connectivity as overlays · the world slice |
| L6 Use | the model proposes; people and observations dispose; value is measured | evaluation-driven design · grounded agents · the handoff · approvals and acceptances |

Two of the theory's results shape the strategies directly. **The gluing rule** (memory-theory §5) — two claims
conflict only if they share identity and a one-valued property, overlap in valid time and differ in value; authority
decides first, then time — is what bi-temporal memory, fact identity, the authority rule and the membership relations
each supply one input to; every memory bug measured so far was a wrong input to it. **The error model** (§6) — false,
stale, wrongly hidden, missed, noise — is how the memory's quality goals are read: each strategy below fights one or
two of those rates, and §10 holds their measurements.

## The strategies

| Strategy | What it means | Serves | ADR |
|---|---|---|---|
| **IR-centric staged pipeline** | A single intermediate representation (`ParsedDocument` in `models.py`) sits between ingestion and everything downstream. Each stage is a pure-ish transform reading the previous stage's artifact. | Q4, Q3 | ADR-1 |
| **Local-first via Ollama + protocols** | Inference runs on a local Ollama by default, behind the `Embedder`/`ChatModel` protocols so backends are swappable; Path A's corpus never leaves the machine. Paths B and C may route a task to a cloud model where it is really needed — measured, gated by the data class, verifiable, with a local fallback (ADR-52). | Q1, Q4 | ADR-2, ADR-52 |
| **Stdlib-leaning, deps isolated** | Web server, MCP server, and 3 of 4 source parsers are stdlib-only; PyMuPDF and Kuzu are confined to single modules and imported lazily. | Q2 | ADR-4, ADR-5 |
| **Additive knowledge graph (a mirror)** | The Kuzu graph is layered *over* the wiki + index without mutating them; embeddings are mirrored in so traversal + vector search share one query. The index stays authoritative. | Q4 | ADR-3 |
| **Deep semantic graph layer** | Over the structural graph, an opt-in LLM layer: typed entities (deterministic-normalized), typed `Entity→Entity` **relations** (traversed by GraphRAG), and corpus-wide **entity resolution** (canonical + aliases + descriptions). | Q4, Q5 | ADR-12/22/23 |
| **Optional layers as empty-by-default tables** | Entities, relations, communities, and reinforcement edges are always-created (possibly empty) tables, so all store/agent code works with or without them. | Q4 | ADR-7 |
| **Reader-XOR-writer concurrency: short locks + a journal** | Kuzu is reader-XOR-writer, so both sides hold the graph as briefly as possible: readers (`serve`, `chat`, `ask`, the MCP server) open it **per call**, and memory writers plan on a read-only connection and lock only to apply (two phases) — an agent's write lands within seconds. A lock-free write-ahead journal stays the fallback while a long pass holds the lock. `--sync` is exclusive-writable. | correctness, Q2 | ADR-8/17/19/38 |
| **Coexisting document + remembered tiers (Path B)** | In Second Brain mode the graph adds an *authoritative* remembered tier — sessions → reified `Assertion`s, preserved across document rebuilds. Wiki Mode = memory off. | Q4 | ADR-14/15/16/18 |
| **Bi-temporal memory (Path B+)** | Every remembered fact carries **valid time** (when it held in the world) and **transaction time** (when it was recorded / retracted); facts merge by valid time, so backfills land in history, corrections differ from changes, and `recall --as-of`/`--known-at` answer point-in-time questions. Measured on a temporal eval (7/13 → 13/13). | correctness, Q5 | ADR-27 |
| **Fact identity (Path B+)** | Paraphrased attributes across sessions ("has version" / "is versioned") resolve onto one canonical key (embedding candidates + one LLM choice), so the valid-time merge can order them; a coexistence check decides rivalry per pair. Measured on the real development memory. | correctness, Q5 | ADR-29 |
| **Memory hygiene by policy, not model judgment (Path B++)** | Four measured attempts to let the local model *judge* memory (a poisoning audit, a forgetting review, a staleness check, update-aware capture) failed; so what memory keeps is decided by **deterministic policy** — never persist security-sensitive / injected instructions (source-independent), **forget** one-off session events in a nightly, schedulable **`sleep`** pass (archived, not deleted; also folds the journal, re-consolidates themes within a `--budget`, decays usage) — and by **the writer that knows**: stale state is fixed by the coding agent recording the new state (`wiki_remember`, opt-in, journaled; optionally held for a person's approval). Credentials are redacted wherever text enters memory. Where a rule is not precise enough to act alone, it produces a **list for a person** — the volatile kinds to check, lessons learned twice. | correctness, security, Q5 | ADR-30/32/33/37/45/46/47 |
| **The merge keeps a trail and is audited (Path B, v0.129)** | Every verdict the merge acts on — closed, retracted, kept — is written with what decided it (the coexistence check, the capture's tags, a membership relation, a correction, an observation); two facts of a bare membership relation said in one capture both stay current; `sleep` checks the supersessions structurally and reopens closings within one capture that the membership rule says were wrong. Chosen over a model check after measuring both on 50 hand-labeled closings — the theory's *wrongly hidden* rate. | correctness, Q5 | ADR-63 |
| **Operations for an unattended memory (track O)** | A saved run log, scheduled tasks installed from the CLI (`sleep` nightly, `world observe` every 15 minutes), a rolling full backup before every `sleep`, and one health check (`owiki doctor`) — the graph is the memory's only copy and Kuzu is archived upstream. | correctness, Q5, R10 | ADR-55 |
| **Implicit constraints on request (Path B++)** | Opt-in constraint probes (one call guesses hypothetical user facts) reserve recall slots for facts *about the user*, shown first under "Keep in mind"; off by default (one call per prompt). | correctness | ADR-31 |
| **Recall: relevance first, measured tie-breakers** | Remembered facts rank by embedding relevance × confidence; every aid is bounded and adopted only after a paired measurement — a BM25 aid within the dense pool, a bonus for the time window a question names, recency only for the kinds of fact that go stale. Importance scores, multi-hop expansion, PageRank walks, maturation, deduplication and reflections were measured and not adopted. | correctness, Q5 | ADR-34/40/41/49 |
| **Memory at the host's lifecycle** | Host hooks inject the assembled context into each non-chore prompt — each fact once per stretch — capture finished turns in a detached worker, and give the next session a handoff brief; the raw transcripts stay searchable by full text, **pulled** by the agent rather than injected. | usability, correctness | ADR-35/36/43/44 |
| **Portable memory against an archived engine** | The graph is the only store of remembered content and Kuzu is archived upstream, so the memory leaves the engine in two forms: a lossless COGX export / import and a git-diffable Markdown view written at `sleep`; a LadybugDB spike mapped the move. | Q4, R10 | ADR-39 |
| **A use signal before learning from use** | For code corpora git already records which files change together, so `CO_CHANGED` edges come first ("changed together" for agents and readers); learning-from-use methods wait for a signal to learn from. | Q4, Q5 | ADR-48 |
| **A world model with two boundaries (Path C — C0 and C1 done, C2 under way: v0.123 – v0.128)** | The main architectural plan: the memory becomes an internal dynamical system — observed state, laws, predictions and events around Path B's facts, with a forward step and an update; digital twins are the stateful boundary to the environment, language the boundary to agents and people; the semantic space is the language interface's index; the model predicts and checks, the agent acts. Twins are programs — the executable half of the world model — written by the coding agent through reviewed commits and run without any language-model call; the local model builds and maintains the knowledge model. Projects gain environments — a third input class next to sources and sessions; twins run as their own processes, OpenWiki their client. Staged C0–C4, each with a measured exit (`docs/path-c-world-model.md` §2.1–2.3); built so far: sensors and bindings, the authority rule and the read-time overlay (C1), laws, events, decisions' preconditions, law proposals, the world slice (off until measured), the `world_*` read verbs and the *Welt* tab (C2). | correctness, Q4, Q5 | ADR-50, ADR-51, ADR-53, ADR-56 – ADR-62 |
| **Borrow GraphRAG ideas, not the library** | Community detection + summaries + global search reimplemented natively/locally. | Q2, Q5 | ADR-6 |
| **Project manifest + settings precedence** | `openwiki.toml` groups a KB; unset settings resolve `flag > manifest > ~/.openwiki config > built-in default`. | usability | ADR-10 |
| **Incremental, fingerprinted builds** | Per-stage input+param fingerprints skip unchanged stages; each stage records duration + token spend. | performance | ADR-11, ADR-20 |
| **Evaluation-driven design** | A backend-agnostic eval harness turns "is the graph / this retrieval add-on worth it?" into measured findings (RAG vs GraphRAG vs Hybrid vs Rerank vs Global) — add-ons are scored *before* they're trusted. Memory is held to the same rule, internally (cross-session, temporal, poisoning, cue-trigger sets) and **externally** (LoCoMo, `eval --locomo`): changes are adopted when they win a paired comparison (recency floor, relative event dates, the inference answer prompt, a 20-fact recall budget) and recorded as *measured, not adopted* when they don't (the episodic capture style). A benchmark finding is re-measured on the path it would change before it ships there: the larger recall budget reached the live hook context only after its token cost, the usefulness of the extra facts and its effect on answers were measured on that path (ADR-35). The measurer is measured too: a hand audit of the LLM judge (51/60 agreement, ≈ 7 points generous) qualifies the absolute numbers. A benchmark gain whose text can be wrong on the live path stays in the harness (dated episodes), and mechanisms that depend on time are judged by replaying real prompts at their own time. Each reviewed memory system's idea is checked on OpenWiki's own data before it is adopted. | Q5 | ADR-9, ADR-21, ADR-34, ADR-35, ADR-42, ADR-49 |
| **World-model analysis (measure the structure)** | A read-only, additive `analysis/` toolkit (`owiki analyze`) measures the *structure* of the knowledge — graph↔semantic **coupling** (+ a 2-D map), **gaps**, fingerprint **compare**, and memory-tier **dynamics**. Analysis is to structure what eval is to retrieval; pure-NumPy core, heavier bits behind `[analysis]`. | Q5, Q4 | ADR-25 |
| **Capability-complete no-build UI** | The browser SPA surfaces *every* major backend capability (Ask with retrieval controls, the Analyse toolkit, the Begriffe entity browser, provenance filtering) and **streams** answers over SSE — holding the stdlib-server, no-build, zero-JS-dependency line. | usability, Q2 | ADR-26 |
| **Graph connectivity as reader overlays** | The graph's links (references, backlinks, similar pages, shared entities, typed relations) are shown *where people read* — a "Verwandte Seiten" panel + entity auto-links — computed at read time; the page source stays verbatim. | usability, Q4 | ADR-28 |
| **Always-on observability** | A bounded, in-process metrics collector captures the latency + token counts Ollama returns (per call, per request, per build stage) — surfaced in the CLI, the System tab, and Projekt. | Q5, performance | ADR-20 |
| **Ship it: `owiki` build + Docker + CI** | Installable/containerizable, with CI running the offline suite (Linux, 3.11–3.13) + Docker build on every push; public publishing is license-gated. | Q2, usability | ADR-24 |
| **Grounded agents** | RAG/editing agents answer only from provided excerpts and cite provenance; the graph adds context, never ungrounded claims. | correctness, trust | §8.4 |

## 4.1 How the strategy maps to the top quality goals

```mermaid
flowchart LR
  Q1["Q1 Local-first"] --- S_local["Ollama + protocols"]
  Q2["Q2 Minimal deps"] --- S_std["stdlib server/MCP; deps isolated"]
  Q3["Q3 Testability"] --- S_pure["pure logic + fakes"]
  Q4["Q4 Modularity"] --- S_ir["IR + dispatch + additive layers"]
  Q5["Q5 Measurability"] --- S_eval["eval harness"]
```

## 4.2 Architecture at a glance

```
source ──parse_source──▶ ParsedDocument (IR) ──▶ JSON / Markdown
                               │
                        WikiBuilder ──▶ Wiki ──▶ output/wiki/
                               │
                   chunk_wiki + Embedder ──▶ SemanticIndex ──▶ output/index/
                               │
                RAGAgent + ChatModel ──▶ cited answer   (RAG / GraphRAG / hybrid / rerank)
                               │
              WikiAgent + WikiTools ⇄ ChatModel ──▶ edits pages/*.md
                               │
                    GraphBuilder ──▶ Kuzu graph ──▶ GraphStore
                               │  (+ entities/typed relations/resolution, communities, REINFORCES, CO_CHANGED)
       capture_session + GraphStore.remember ──▶ remembered tier   (Path B, Second Brain)
                               │     (Session/Assertion, bi-temporal, fact identity; recall --as-of/--known-at)
          host hooks (inject / capture / resume) · backfill · handoff ──▶ memory in / out
          MCP wiki_remember (journal; optional approval) · wiki_sessions (verbatim excerpts, pulled)
          sleep: backup → fold journal → observe → redact → forget (policy) → merge audit + reopen
                 → consolidate themes (--budget) → decay → Markdown view        (merge verdicts → graph.merges.jsonl)
          memory export / import ──▶ COGX archive (portable memory)
   world/ (Path C): sensors + bindings ──observe──▶ observations (authority rule) · laws · events
          read-time overlay · world slice (opt-in) · world_* MCP verbs        (scheduled: world observe, sleep)
                    WikiWebApp (http.server) ──▶ browser SPA (11 tabs incl. Welt; Ask streams via SSE)
                    MCPStdioServer ──▶ coding agents
   (every LLM/embed call → metrics.COLLECTOR: latency + tokens, observability)
   analysis/ (owiki analyze) ──▶ world-model coupling / gaps / compare / memory dynamics (read-only)
```

---
*Chapter complete. Each strategy row links to its ADR in §9 (full context/alternatives/
consequences there); the strategy→quality-goal mapping refines the goals from §1.2; the theory the strategies realize
is [`../memory-theory.md`](../memory-theory.md).*
