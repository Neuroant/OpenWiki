# OpenWiki projects — design & roadmap

Status: **Complete — Phases 1–4 landed.** Project model + `init` + project-aware
commands; `build` + `status` + staleness; `~/.openwiki/` global config + project
registry; multi-source merge (several `[[sources]]` → one corpus).

An **OpenWiki project** is a folder with a declarative manifest (`openwiki.toml`)
and its own outputs, so state persists and you can keep several knowledge bases
side by side and jump between them — the classical software-project model.

## Concept map

| Classical software | OpenWiki | Role |
|---|---|---|
| `git init` / `cargo new` | `openwiki init` | scaffold a project |
| `pyproject.toml` / `Cargo.toml` | **`openwiki.toml`** | identity + declarative config |
| `src/` | `sources/` | inputs (PDF today; txt/web/repo later) |
| `target/` · `build/` | `output/` (`wiki/`, `index/`, `graph`) | generated artifacts (gitignored) |
| `Cargo.lock` | `.openwiki/state.json` | build provenance + staleness |
| `cargo build` / `make` | `openwiki build` | run the pipeline from the manifest |
| find `.git` upward | discover `openwiki.toml` upward | "which project am I in?" |
| `conda activate` / `kubectl use-context` | `openwiki use <name>` | switch project by name (registry) |
| `git config` layering | flag > env > manifest > user config > default | config resolution |

## Decisions (locked)

- **One corpus per project, multi-source** — one wiki/index/graph built from one or
  more sources merged into a single corpus.
- **`openwiki.toml`** (pyproject-style, with comments). Read via stdlib `tomllib`
  (3.11+) / `tomli` (3.10); **written** via a small hand-rolled emitter for our
  schema (no `tomli-w` dependency).
- **Location-based** resolution is primary (walk up for `openwiki.toml`; `cd` to
  switch; `--project` to override). A named **registry** is an optional fallback
  used only when you are *not* inside a project.
- **Full v1** target: `init` · `build` · `status` · registry (`use`/`project list`)
  · `~/.openwiki/config.toml` global defaults · `.openwiki/state.json` staleness.

## Resolution precedence

```
project:      --project PATH  >  $OPENWIKI_PROJECT  >  nearest openwiki.toml (cwd upward)
                              >  registry active (openwiki use)  >  legacy ./output
per setting:  CLI flag  >  env  >  project [table]  >  ~/.openwiki/config.toml  >  built-in default
```
Location always wins over the registry: `openwiki use X` sets a from-anywhere
default, but `cd`-ing into another project selects *that* one (git-style).

## Manifest (`openwiki.toml`)

```toml
[project]
name = "nautilus-manual"
description = "Korg NAUTILUS DE manual → wiki + graph"

[[sources]]                 # one or more; all merge into ONE corpus
type = "pdf"
path = "sources/301357_NAUTILUS_OG_G1.pdf"

[build]
split_level = 2             # single source of truth — index & graph can't drift
tables = true
chunk_size = 180
overlap = 30

[models]
host  = "http://localhost:11434"
embed = "bge-m3"
chat  = "qwen3:30b-a3b-instruct-2507-q4_K_M"

[graph]
similar_k = 6
references = true
entities = false

[serve]
port = 8137
```

## Layout

```
my-project/
├─ openwiki.toml            # manifest — committed
├─ sources/                 # inputs — committed
├─ output/                  # artifacts — gitignored, regenerable
│   ├─ parsed/  wiki/  index/  graph
├─ handoff/                 # session handoff (HANDOFF.md, handoff.json, archive/) — `owiki handoff`
├─ memory/                  # readable Markdown view of the memory (Second Brain) — `sleep` rewrites it; commit it
└─ .openwiki/state.json     # build provenance / staleness — gitignored
```

## CLI surface

```
openwiki init [DIR] --name N --source PATH…   # scaffold
openwiki build [--only ingest,wiki,index,graph] [--force]   # (Phase 2) run the pipeline from the manifest
openwiki status                                # (Phase 2) name · sources · counts · staleness
openwiki project list | use NAME | add NAME PATH   # (Phase 3) registry
openwiki search|ask|chat|serve|mcp|ingest|build-wiki|index|graph-build   # project-aware; flags override
openwiki memory export [--full] | import PATH   # portable memory: a COGX archive (gitignored) / the Markdown view
# global: --project PATH  (+ $OPENWIKI_PROJECT)
```

## Multi-source merge (the one pipeline change)

`build-wiki` takes a single `ParsedDocument`; multi-source needs a combine step:
ingest each source, concatenate pages with a running page offset, wrap each source
under a synthetic top-level outline node (its name) so slugs don't collide.
**Cross-references stay per-source** — `detect_page_offset` runs per source and
"siehe Seite N" resolves only within that source's physical page span. Staged last.

## Roadmap

- [x] **Phase 1 — foundation**
  - [x] `Project` model: discover (`find`), `load`, `resolve`, layout dirs, setting precedence
  - [x] `openwiki init` (scaffold `openwiki.toml` + `sources/` + `.gitignore`)
  - [x] Make existing commands project-aware (`--project`, manifest fills path/model/host/split-level defaults)
  - [x] Back-compat: no manifest → today's `./output`
  - [x] `tomllib`/`tomli` read + hand-rolled TOML writer; tests
- [x] **Phase 2 — build & status**
  - [x] `openwiki build` (single-source: ingest → wiki → index → graph from the manifest; `--only`, `--force`)
  - [x] `.openwiki/state.json` staleness (incremental builds via a per-stage fingerprint chain)
  - [x] `openwiki status`
- [x] **Phase 3 — registry & global config**
  - [x] `~/.openwiki/config.toml` cross-project defaults (slots between manifest and built-in defaults)
  - [x] registry: `openwiki project list` / `use` / `add` / `remove`
  - [x] `project add-source` (surgical `[[sources]]` append — preserves comments, no full re-emit)
  - [x] switching in the web UI (v0.120): the header badge lists the served, the registered and the nearby projects
    (`project.find_projects`) and takes any folder; `serve` swaps its app without a restart (`web.AppHolder`, the
    next app built from the flags as given and the target's manifest — `cli._project_switcher`); every API answer
    names its project (`X-OpenWiki-Project`), so another open page notices; `--sync` can't switch
- [x] **Phase 4 — multi-source merge**
  - [x] `combine_documents` (page/table/image offset + synthetic per-source top node; single source = passthrough)
  - [x] per-source cross-references (`extract_references_multi`, resolved within each source's span via retained per-source IR)
- [ ] **Phase 5 — environments (Path C, under way; `docs/path-c-world-model.md` §2.3, ADR-53, ADR-54)**
  - [x] v0.123: `[[environments]]` and `[[world.sensors]]` parsed and validated (`Project.environments`,
    `world_sensors`, `world_enabled`, `code_paths`; `world.bindings.load_world`), each code source a repository
    environment by default; `[world] enabled` needs `[memory] enabled`; `owiki world status` (read-only)
  - [ ] a third input class next to sources and sessions: `[[environments]]` — a repository, or a running twin reached by URL on localhost (`url` + `token_env`; `command` only for twins OpenWiki owns) — feeding a world tier the graph keeps across rebuilds like the memory tier
  - [x] nested modes: Wiki ⊂ Second Brain ⊂ World model (`[world] enabled` requires `[memory] enabled`; v0.125: unset,
    on for a Second Brain with a code source — nothing written until a person accepts a binding)
  - [x] authoritative tables in one registry that the rebuild's snapshot / restore reads (v0.126: `graph/schema.py`,
    arc42 ADR-59); `Session.kind` still derived from the session id
  - [x] `[[world.laws]]` — rules over the variables, proposed until a person accepts them (v0.126, ADR-58); law
    proposals from the git history held in the graph, decisions' preconditions, events (v0.127, ADR-60, ADR-61)
  - [x] the world slice (`[world] slice`, opt-in until measured — v0.128, ADR-62), the `world_*` read tools and the
    web UI's *Welt* tab, where a person accepts or revokes a sensor or a law (v0.128)
  - [ ] twins as separate processes, OpenWiki their client; actions through OpenWiki's `act`
  - [x] between sessions the loop runs as a scheduled `owiki world observe` (v0.124: `owiki schedule install --task
    world-observe`, every 15 minutes)
  - [ ] tracked in `docs/path-c-roadmap.md` (C1.2, C1.12, C1.13, C2.1, C3.1, C3.9)
