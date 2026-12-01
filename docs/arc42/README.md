# OpenWiki — Architecture Documentation (arc42)

This is the architecture documentation for **OpenWiki**, structured after the
[arc42](https://docs.arc42.org/home/) template. arc42 organises architecture knowledge
into 12 sections, from goals and constraints down to building blocks, runtime, decisions,
quality, and risks.

> **The foundation: [`../memory-theory.md`](../memory-theory.md)** — a theory of long-term agentic memory: a memory as
> a maintained model in seven layers (evidence, claims, ontology, knowledge graph, dynamics, semantic layer, use), the
> gluing rule that decides how claims combine, and an error model with a five-rate scorecard. This documentation is
> its realization: §4 maps the layers onto the solution strategies, §5 onto the building blocks, §8.21 holds the
> concepts they share, and every decision in §9 sits on one of the layers (theory §9). Read the theory first for the
> *why* behind the memory; read arc42 for the *how*.

> **Status: COMPLETE** (maintained through v0.129). All 12 chapters are complete; diagrams use Mermaid
> (rendered by GitHub) and have been validated. The **Path B agent-memory** direction is complete
> (B0–B6; ADR-14–19). Since then the architecture has grown eight more decision clusters (§9), all
> reflected here: the graph **deepened** — typed `Entity→Entity` relations + relation-aware GraphRAG
> (ADR-22) and corpus-wide **entity resolution** (ADR-23) — plus **observability** (ADR-20), a *measured*
> retrieval-add-on discipline (hybrid BM25+dense, LLM re-rank — ADR-21), a **shipping** story
> (`owiki` packaging + Docker + CI, ADR-24), a **world-model analysis** toolkit (`owiki analyze` —
> coupling / gaps / compare / memory dynamics; ADR-25, §8.19, Direction I complete), a
> **capability-complete web UI** (Ask mode + retrieval controls, streaming, the Analyse + Begriffe tabs,
> provenance; ADR-26, §8.20, Direction J complete), graph connectivity as **reader overlays** (the
> "Verwandte Seiten" panel + entity auto-links; ADR-28), and — Path B+ — **bi-temporal memory** (valid +
> transaction time, merged by valid time, `--as-of`/`--known-at`, a veto-only coexistence check; measured
> 7/13 → 13/13 on a temporal eval; ADR-27, §8.15, QS-15), then **fact identity** (B9, ADR-29) and — Path B++ —
> **memory hygiene by policy** (a source-independent security policy, ADR-30; forgetting in a nightly `sleep`
> pass, ADR-32), opt-in **cue-trigger recall** (ADR-31), and **agent-recorded state** against stale facts
> (`wiki_remember`, ADR-33) — with host hooks + `backfill` feeding memory from Claude Code sessions (§6.8–6.10,
> QS-16–19) — and the first external memory benchmark, **LoCoMo** (overall J 50.0 % with a local 30B → 60.7 % after
> relative event dates, an inference answer prompt and a 20-fact recall budget, 62.9 % with hybrid recall and the
> question's time window; it set recall recency to a
> tie-breaker, ADR-34), whose more-facts finding was then measured on the live path and carried into the hook
> context (16 facts in 3,000 chars, ≈ 710 tokens per prompt; ADR-35, QS-21) — and a **session handoff** between
> Claude Code sessions (derived state + the agent's note, injected at session start; ADR-36, §6.11, QS-22), and
> **credential redaction** wherever text enters memory, with a Unicode-normalized instruction policy (ADR-37), and
> **writes that land during a session** — per-call readers and two-phase writers (ADR-38, QS-23) — and **portable
> memory**: a COGX export / import and a Markdown view, with a LadybugDB spike for R10 (ADR-39, QS-24) — and **hybrid
> recall**, BM25 as a recall aid within the dense pool (ADR-40, QS-25), and **the question's time window** favouring
> facts from the period a question names (ADR-41, QS-26) — and dated **episodes**, measured on the benchmark first
> (ADR-42) — and memory injected **once per stretch**, each fact until the next compaction (ADR-43, QS-27) — and
> the raw sessions kept **searchable** by full text for agents (ADR-44, QS-28) — and volatile kinds as a **review
> list** rather than a label, measured out of sample (ADR-45) — and an opt-in **approval step** for agent writes
> (ADR-46, QS-29) — and **lessons from failures**, only those learned twice, listed for a person (ADR-47) — and **git
> co-changes** as a use signal for code corpora (ADR-48) — and recall's **recency only for the kinds of fact that go
> stale** (ADR-49, QS-30); the other ideas from the reviewed memory systems were measured on OpenWiki's own data and
> recorded as *not adopted* (addenda to ADR-21/42/47/48/49). Deep detail: `docs/path-b-memory.md`,
> `docs/RAG-vs-GraphRAG.md`.
>
> **Path C — the world model** (ADR-50 – ADR-62, §6.12 – §6.13, §7.5, §8.22): the main architectural plan (a dynamical
> system with two boundaries, ADR-50), twins as programs (ADR-51), hybrid language models (ADR-52), environments as a
> third input class (ADR-53) and its deployment (ADR-54); then **operations** — a run log, scheduled tasks, rolling
> backups, a health check (ADR-55, v0.121) — and C1 – C2 built in v0.123 – v0.128: the **authority rule** (an accepted
> sensor's observation outranks a belief, ADR-56), the **read-time overlay** (ADR-57), **laws** proven on a planted
> violation (ADR-58), one **table registry** (ADR-59), **events** (ADR-60), **law proposals** (ADR-61) and the **world
> slice** (off until measured, ADR-62). And back in Path B, the memory merge keeps a **trail** and `sleep` reopens what
> it closed wrongly within one capture (ADR-63, v0.129).
>
> **Open risk:** Kuzu, the embedded graph store, was archived upstream in 2025-10 — tracked as §11 **R10**
> (pinned to 0.11; since v0.102 the memory exports losslessly to COGX, and a LadybugDB spike found the three changes
> a move needs — the vector extension, a fresh statement cache after DDL, and a writer lock of our own).

## Audience & relationship to the other docs

| Doc | Audience | Purpose |
|---|---|---|
| `docs/memory-theory.md` | Architects, researchers | **The theoretical foundation**: what a long-term agentic memory is — seven layers, taxonomy / ontology / knowledge / knowledge graph / semantic layer defined, the gluing rule, the error model and scorecard, goals and testable predictions; its §9 places every ADR on a layer |
| **This (arc42)** | Architects, contributors, "production-readiness" review | The *why* and *how* of the architecture, systematically — the theory's realization |
| `CLAUDE.md` (repo root) | Claude Code / AI coding agents | Operational guide: commands, module map, conventions, gotchas |
| `docs/roadmap.md` | Anyone | What was built (history) + prioritized future directions |
| `docs/RAG-vs-GraphRAG.md` | Evaluators | The measured findings behind the graph design |
| `docs/projects.md` | Architects, users | Deep design of the **project** concept (§8.14): manifest, discovery, registry, layout, multi-source merge |
| `docs/path-b-memory.md` | Architects | **Path B (agent memory)** design + staged plan — realized by ADR-15/16/17/18/19, resolving §11 D1/D2/D6 (B0–B6 + concurrency landed); §12 = Path B+ (B7 → ADR-27, B9 → ADR-29); §13 = Path B++ (hygiene, cue-trigger, sleep + forgetting, stale facts, `wiki_remember`, LoCoMo, handoff, redaction, short locks, portable memory, recall aids, session search, approvals, lessons, co-change, recency, the guards, the merge's audit → ADR-30–49 and ADR-63, incl. the measured negative results); §14 = a neuroscience reading and an experiment plan |
| `docs/memory-systems-review.md` + `docs/agent-memory-summary.md` | Architects | Nineteen other agent-memory systems, a design report and a survey read from their source and checked against OpenWiki's data — NVIDIA Auto Ontology (§21, behind ADR-63) and agentmemory (§22) the latest; the summary holds the ranked plan behind ADR-37–48 and what was measured and not adopted |
| `docs/path-c-world-model.md` | Architects | **Path C (world models)** design; §2.1 is the main architectural plan (ADR-50), §2.2 the twins as programs (ADR-51) — observed state, laws, predictions and events on top of Path B; the repository first, machines federated with Cognitive Substrate, the working Ableton Live twin (sibling project) as the test playground; C0 – C1 done and C2 under way (v0.123 – v0.128, ADR-53 – ADR-62), §18 its measurements |
| `docs/path-c-roadmap.md` | Contributors | **Path C's implementation roadmap** — the measurement harness (M), C0 – C4 and the Ableton playground's prerequisites (P) as work packages with gates, releases, status and a log |
| `docs/second-brain-guide.md` | Users | The Second Brain from the user's side: architecture overview, a working day, CLI + web UI tutorials with real `openwiki-dev` output, cheat sheet |
| `docs/coding-agents.md` | Users | MCP / OpenCode / Claude Code setup |

The arc42 docs and `CLAUDE.md` overlap by design (both describe the architecture); this doc
cross-references `CLAUDE.md` for exhaustive module detail rather than duplicating it.

## Chapters

| # | Chapter | Status |
|---|---|---|
| 1 | [Introduction and Goals](01-introduction-and-goals.md) | **complete** |
| 2 | [Architecture Constraints](02-architecture-constraints.md) | **complete** |
| 3 | [Context and Scope](03-context-and-scope.md) | **complete** |
| 4 | [Solution Strategy](04-solution-strategy.md) | **complete** |
| 5 | [Building Block View](05-building-block-view.md) | **complete** |
| 6 | [Runtime View](06-runtime-view.md) | **complete** |
| 7 | [Deployment View](07-deployment-view.md) | **complete** |
| 8 | [Cross-cutting Concepts](08-crosscutting-concepts.md) | **complete** |
| 9 | [Architecture Decisions](09-architecture-decisions.md) | **complete** |
| 10 | [Quality Requirements](10-quality-requirements.md) | **complete** |
| 11 | [Risks and Technical Debt](11-risks-and-technical-debt.md) | **complete** |
| 12 | [Glossary](12-glossary.md) | **complete** |

## Conventions in this doc

- **Status** per chapter: `draft` (first pass) → `in progress` → `complete`.
- **`TODO:`** markers flag content to be added during completion steps.
- Module/file references use the repo path (e.g. `openwiki/graph/store.py`).
- arc42 template © Dr. Gernot Starke, Dr. Peter Hruschka — CC-BY-SA; used here for structure only.
