# 11. Risks and Technical Debt

> arc42 §11 — Known risks and technical debt, stated honestly. **Status: complete.**
> Cross-references the candid "open topics" in `docs/roadmap.md`.

## 11.1 Risks

| # | Risk | Impact | Likelihood | Mitigation / notes |
|---|---|---|---|---|
| R1 | **No authentication** on `serve` and MCP | High if exposed | Low (localhost default) | Assume trusted local host; **do not expose** without adding auth first. Documented in §3 scope + §7. |
| R2 | **Local model quality/latency** bounds answer quality | Medium | Medium | Grounding limits hallucination; models are swappable via ADR-2. |
| R3 | **Brute-force O(n) retrieval** won't scale | Medium | Medium (grows with corpus) | Fine at current scale (~thousands of chunks); Kuzu HNSW exists but retrieval doesn't use it yet (debt D3). |
| R4 | **Entity extraction is slow + non-deterministic** | Medium | Medium | ~1 LLM call/page; mitigated by greedy+seed determinism, output bounding, retry-on-empty — still opt-in and slow. |
| R5 | **Findings rest on small N / one corpus / one embedder** | Medium (generalization) | — | Two aligned signals (objective + judge); flagged as a caveat in `RAG-vs-GraphRAG.md`. For memory, LoCoMo (1,986 questions, 10 conversations) now backs the hand-written sets — but its numbers are judged by the same local 30B that answers — a hand audit of 60 judgments found it generous (51/60 agreement, no false negatives, 8 % lenient false positives, ≈ −7 points) — and two captures of one conversation differ (~200 single-hop flips), so small deltas need paired runs and significance, not single scores (ADR-34). |
| R6 | **Windows-primary; CI Linux-only** | Low–Medium | Low | ✅ **Partly addressed (v0.64, ADR-24)** — GitHub Actions runs the offline suite (Py 3.11–3.13) + the Docker build on `ubuntu-latest` every push, so Linux is now *verified* (not just claimed). Remaining: no Windows/macOS CI leg. |
| R8 | **LLM-dependent memory semantics** — the capture model decides a fact's stated date + cardinality, and a coexistence verdict can keep a stale value current; and (since the hooks inject memory into the agent's prompts) **memory poisoning** — an instruction hidden in pasted material could come back as trusted memory | Medium (wrong current fact; injected instruction) | Low–Medium | Dates are taken only when *stated* (never guessed) and validated; the coexistence check is **veto-only** (it can keep a fact, never hide one), deterministic (temperature 0), and skipped for explicit `--correct`; measured on `eval_temporal.jsonl` (ADR-27). Poisoning: a source-independent security-sensitive memory policy (ADR-30) — `eval_poisoning.jsonl` 2/5 → 0/5 leaked, legit facts kept; credentials are redacted before capture and wherever text enters memory (ADR-37). Measured four times that the local model is **not** a reliable judge *of* memory (poisoning audit, forgetting review, staleness check, update-aware capture), so hygiene is deterministic policy (ADR-30/32) and change is recorded by the agent (ADR-33); the forgetting rules catch 19 of 30 labeled junk facts (events only, never states). |
| R9 | **Agent write access** (`wiki_remember`) — a manipulated coding agent could persist a false fact or close a true one | Medium (wrong memory in every later prompt) | Low (opt-in) | Off unless `[memory] agent_writes = true`; the P0 policy + the ephemeral rule screen every fact; `replaces` closes only **exact** matches to believed facts, and closing keeps the fact as history (reversible via `--timeline`/`--known-at`); every op is a plain JSONL line in the journal until folded — within seconds since v0.100 (ADR-33/38). Since v0.110 an opt-in **approval step** (`[memory] approve_writes`) holds every write until a person approves it (`openwiki memory approve`, the Gedächtnis tab — no MCP tool approves) and keeps rejected writes in an audit log (ADR-46); off by default (about a dozen agent writes a day). |
| R7 | **Licensing before redistribution** | High if redistributed | Low (not yet redistributed) | PyMuPDF is **AGPL-3.0** and there is **no project LICENSE** yet (§2 LC1/LC3). Packaging is publish-*ready* (ADR-24) but deliberately **gated**: a `Private :: Do Not Upload` classifier + a manual-only publish workflow block release until a (AGPL-compatible) license is chosen — or a non-AGPL PDF backend is swapped in behind the parser boundary. |
| R10 | **The graph database is archived upstream** — Kùzu Inc. archived Kuzu on 2025-10-10 (its team later joined Apple). OpenWiki runs on Kuzu 0.11, and since B0 the graph is the **only store of remembered content** (ADR-16) | High over time — no fixes, no security updates, no new wheels (no Python 3.14, TC2 / ADR-5); a future Python, OS or dependency change could strand the memory tier in an unmaintained file format — reduced since v0.102: the memory exports to COGX, and the graph migrates to LadybugDB | Certain (it has happened); the impact grows with time | Pin `kuzu` 0.11 — it works today. The blast radius is small by design: only `graph/builder.py` and `graph/store.py` import `kuzu` (TC5), the document subgraph is a rebuildable mirror (ADR-3), and the memory tier already round-trips through Python in B0's snapshot / restore. **Done in v0.102 (ADR-39):** (a) the **memory export** — `owiki memory export` (COGX; `--full` lossless) and `import` keep remembered content independent of one engine's file format (a round trip kept all 1,486 dogfooding facts identical in every field); (b) the **LadybugDB spike** (0.19.0, Windows, Python 3.13): OpenWiki's tests pass 643 / 645 through a `kuzu` shim; the schema, shortest paths, `list_transform` and `ALTER … DEFAULT` work; the dev graph migrates by `EXPORT` / `IMPORT DATABASE` (or a rebuild + `memory import`), identical apart from approximate vector search. Before a move: install and load the vector extension (no longer linked in; `INSTALL` downloads it), a fresh statement cache after DDL, and **a lock of our own** — LadybugDB does not keep a writer out while a read-only database is open (measured on Windows), which ADR-19 / ADR-38 rely on; plus the OpenSSL workaround for its Windows wheels. FalkorDBLite (embedded, a different engine) stays the fallback. **Since v0.121 (ADR-55)** `sleep` writes a full backup before it changes anything and keeps the newest 7, so the only copy is never the only copy for long. Due before any move beyond Python 3.13 (`docs/path-b-memory.md` §13.17). Found through Graphiti, which deprecated its own Kuzu driver for this reason (`docs/memory-systems-review.md` §2). **Re-checked 2026-10-09 with 0.21.2:** the gaps persist and widened — a reader now opens under a writer too; the suite passes 710 / 714 through the shim. The move is scoped in `docs/ladybugdb-move.md` (an engine adapter, an OpenWiki reader/writer lock, `graph-migrate`, gates G1–G5); recommendation: prepare, and move when a trigger fires. |

## 11.2 Technical Debt

| # | Debt | Why it exists | Cost to address |
|---|---|---|---|
| D1 | **Graph is a mirror, not authoritative** | Deliberate (ADR-3) for a document wiki | ✅ **Addressed (v0.48, B0 / ADR-16)** — a remembered tier is now preserved across doc rebuilds; the doc tier stays a rebuildable mirror. |
| D2 | **Reinforcement only fires in writable contexts** | Kuzu exclusive-lock model (ADR-8) | ✅ **Addressed (v0.49, B1 / ADR-17; generalized v0.57 / ADR-19)** — read-only `ask`/MCP append usage to a log a writer folds in; ADR-19 then makes `serve`/`chat` read-only too so readers run concurrently and *all* writes queue to a lock-free journal (Kuzu is reader-XOR-writer — no simultaneous read+write). |
| D3 | **Retrieval ignores Kuzu's HNSW; brute-force cosine** | Simplicity at small scale | Medium — back `SemanticIndex.search` with an ANN index when corpora grow. |
| D4 | **Incremental upsert recomputes only `SIMILAR_TO`** | Cheap live sync for edits | Medium — CHILD_OF/NEXT/REFERENCES/entities still need a full `graph-build`. |
| D5 | **Community precision is moderate / labels heuristic-then-LLM** | Broad thematic questions span themes | Low — acceptable; measured (precision 56.7% on the thematic set). |
| D6 | **No contradiction handling / time-versioning of facts** | Out of scope for a static wiki | ✅ **Addressed (v0.50, B4 / ADR-18; bi-temporal since v0.81, B7 / ADR-27)** — facts carry valid + transaction time and merge by valid time; `recall` returns the current fact, `--as-of`/`--known-at`/`--timeline` read the history. |
| D7 | **Minimal observability** (stderr logs only) | Local single-user tool | ✅ **Addressed (v0.58/v0.60, ADR-20)** — an in-process metrics collector captures per-call LLM/embed latency + tokens (and per-build-stage), surfaced in the CLI, the **System** tab, and Projekt. |
| D9 | **B7 limits** — a multi-valued fact ends only via `--correct` (no negation capture: "we no longer use X"); `known_at` is approximate when an interval is re-closed later (rows are updated in place, not versioned) | Kept the model minimal (ADR-27) | Low–Medium — capture negations as an explicit end date; row versioning if exact belief-history ever matters. |
| D10 | **Inline citations stay plain text** — "Abschnitt 1.6 / Seite 42" in the prose is not a link (the targets appear only in the "Verwandte Seiten" panel) | The reference label wasn't stored on `REFERENCES` (ADR-28) | ✅ **Addressed (v0.83)** — `REFERENCES.labels` + client-side inline linking; `openwiki references` refreshes an older graph in place (informatik: 33/33 phrases linked). |
| D11 | **Fact identity** — paraphrased subjects/predicates across sessions ("project version is" / "has version") are different keys, so supersession never fires; measured on real history: 43 version facts on 23 keys, 23 still "current" (v0.84 dogfooding) | Exact normalized-key matching (ADR-18/27) | ✅ **Largely addressed (v0.85, B9 / ADR-29)** — attribute resolution + per-pair coexistence: version facts still "current" 23 → 11, stale current facts 1,355 → 1,195; remaining: declined merges (~4), no general subject resolution. |
| D12 | **Stale state stays current** — a fact true when said ("the web UI has six tabs", "U7 is the remaining item") remains current when no later session restates the new state; measured: for 12 of 14 labeled stale facts memory holds no successor, and re-resolution / a wiki check / update-aware capture with the local model fail | Capture records what a session *says*, not what it *changed* | ✅ **Partly addressed (v0.90, ADR-33)** — the agent records the new state via `wiki_remember` (14/14 labeled stale facts closed on the dogfooding memory); depends on the agent calling it — unprompted behavior is unmeasured (a `CLAUDE.local.md` instruction nudges it). A "possibly outdated" label by volatility class was measured and not adopted (v0.109, ADR-45: 25 % precision out of sample); `analyze memory --review` lists the volatile kinds to check instead — one pass closed 39 stale facts. Since v0.113 recall's recency applies only to those kinds (ADR-49): fewer stale-labeled facts in the context of 67 of 267 real prompts, more in 6. Remaining: a stale fact outside the volatile kinds, phrased unlike its successor ("the project configuration file is named openwiki.json" next to "the project uses manifest file openwiki.toml"), stays current until someone closes it. |
| D13 | **Relative event dates are not resolved at capture** — "went to a support group *yesterday*" is stored as valid from the session date, not the day before | The capture prompt took `valid_from` only when a date is *stated* (B7 never guesses) | ✅ **Addressed (v0.92)** — the capture rule dates an event by a relative expression resolved against the session date, and gives an undated habit / state none (never a default year). LoCoMo temporal J 34.0 → 41.7 % (net +25 of 321, p ≈ 0.005); regression sets unchanged. |
| D14 | **Capture keeps too little episodic detail** — ~12 facts per session, tuned for durable project facts | The capture prompt skips chit-chat and one-off details by design | **Measured, not adopted (v0.94)** — an episodic capture style (~2× the facts) gained +2.8 points overall J on 4 LoCoMo conversations, not significant (p ≈ 0.26), inconsistent per conversation, adversarial −4, at ~2× capture + merge cost; kept as a benchmark option (`--capture-style episodic`). Open: a decisive run (all conversations × repeated captures). |
| D15 | **The ontology is implicit** — cardinality and identity, the inputs the gluing rule needs most (`../memory-theory.md` §4.2, §5), live in code and model calls: `memory.membership_relation`, B9's embedding thresholds and chooser prompt, the coexistence check | They grew one measured fix at a time (ADR-29, ADR-63) | Medium — per-property cardinality and identity as data a person sees and accepts, proposed from the merge's trail (`graph.merges.jsonl`) and the labels; measured on the wrongly-hidden rate (theory §13, candidate 1) |
| D16 | **No evidence of use** — the memory knows what it showed (the inject state, the replay) but not whether the next turn used it; the theory's L6 has no decision yet | Retrieval and helpfulness were measurable first; use needs the following turn | Medium — detect a reference to, or an action on, an injected line in the next assistant turn; the signal C2.11 needs for the world slice (theory §13, candidate 3) |
| D8 | **Packaging is Windows/pipx-only** | Primary platform | ✅ **Partly addressed (v0.64/v0.65, ADR-24)** — a Docker image + compose, CI, and a clean build as the `owiki` distribution; the actual PyPI publish remains (license-gated, R7). |

## 11.3 Debt that is *not* present (by design)

- No dual-write consistency problem (ADR-3: one authority).
- No feature-flag sprawl for optional layers (ADR-7: empty tables).
- No hidden cloud dependency or key management (ADR-2).

## 11.4 Risk posture — accept vs. track

For a single-user, local, learning project the sensible posture is:

- **Accepted (by design, given the local-first scope):** R1 (no auth — mitigated by
  localhost-only, §7.4), R2 (local-model quality), D5 (community precision). These are consequences
  of decisions in §9, not defects.
- **Addressed (Path B landed):** D1 / D2 / D6 — B0 / B1 / B4 (ADR-16 / 17 / 18); the memory tier is
  authoritative, reads reinforce, and facts are time-versioned — **bi-temporally** since B7 (ADR-27). See
  `docs/path-b-memory.md`.
- **Addressed (post-Path-B):** D7 observability (ADR-20), D8 packaging + R6 CI *partly* (ADR-24 — Docker +
  Linux CI landed; PyPI publish + Windows/macOS CI remain).
- **Tracked (address if the project's goals expand):**
  - *Scale* → R3 / D3 (brute-force retrieval) — back `SemanticIndex.search` with an ANN index.
  - *Redistribution* → **R7** (licensing) — the gating item before any PyPI release (packaging is ready).
  - *Portability* → R6 (a Windows/macOS CI leg, now that Linux is covered).
  - *Dependency* → **R10** (Kuzu archived upstream) — pinned for now; the memory exports (COGX, v0.102), and the
    LadybugDB spike found three changes to make before a move (the vector extension, the statement cache after DDL,
    our own reader/writer lock) — due before any Python upgrade past 3.13 or any sign that 0.11 stops installing.
  - *Memory fidelity* → R8 / D9 / D11 ✅ / **D12** / **D13** (LLM-decided dates + coexistence; negation capture,
    exact belief history; fact identity (v0.85); stale state — the agent must record changes (v0.90); relative event
    dates at capture — addressed v0.92); **R9** (agent write access — opt-in + screened; an approval step since v0.110).
  - *Wiki linking* → D10 ✅ (inline citation links, v0.83).

## 11.5 Debt → roadmap direction

| Debt | Addressed by (see `docs/roadmap.md` "Future directions") |
|---|---|
| ✅ D1 authoritative graph (B0), D2 read-path reinforcement (B1), D6 contradiction versioning (B4) | Path B — **landed** (v0.48–v0.50); sessions/experiences in + time-versioned facts |
| D3 brute-force retrieval | Direction A — hybrid landed (ADR-21); ANN still open |
| D4 partial incremental upsert | Direction E — full incremental graph |
| ✅ D7 observability (v0.58/v0.60, ADR-20) | Direction F — metrics collector + System tab + build timings |
| D9 B7 limits | Path B+ — B7 follow-ups (negation capture; row versioning only if needed) |
| ✅ D11 fact identity (v0.85) | Path B+ — **B9** attribute-key resolution (ADR-29) |
| D12 stale state *partly* (v0.90) | Path B++ — `wiki_remember` (ADR-33); the local-model alternatives measured and rejected; a review list of the volatile kinds (ADR-45); recency only for those kinds (ADR-49) |
| ✅ D13 relative event dates (v0.92) · D14 episodic detail (measured, not adopted, v0.94) | Path B++ — capture refinements, measured on LoCoMo (`owiki eval --locomo`) |
| ✅ D10 inline citation links (v0.83) | The wiki-linking track (#1) — `REFERENCES.labels` + `openwiki references` |
| ✅ D8 packaging *partly* (v0.64/v0.65, ADR-24) | Direction F — Docker + CI + `owiki` build; PyPI publish license-gated |

---
*Chapter complete. R7/D-items are honest and specific rather than reassuring; the Path-B debts
(D1, D2, D6) that ADR-3/ADR-8 flagged "revisit for Path B" have now been **designed out and shipped**
(B0/B1/B4, ADR-16/17/18) — see `docs/path-b-memory.md`.*
