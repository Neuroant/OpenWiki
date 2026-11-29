"""Command-line interface for OpenWiki.

Subcommands are the unit of capability (``ingest``, ``build-wiki``, ``index``,
``search``, ``ask``, ``chat``, ``graph-build``, ``serve``, ``mcp``) plus the
project commands (``init`` …).

Commands are **project-aware**: when run inside an OpenWiki project (a folder with
an ``openwiki.toml``, discovered from the CWD or via ``--project``), unset paths,
models, host, and split-level are filled from the manifest. Explicit flags always
win; with no project the built-in ``./output`` defaults apply (back-compat).
See ``docs/projects.md``.
"""

from __future__ import annotations

import argparse
import copy
import glob
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional, Sequence

from .agent import RAGAgent
from .analysis import (
    analyze_coupling, analyze_gaps, analyze_memory, diff_fingerprints, is_coupling_fingerprint,
)
from .analysis.compare import notable_differences
from .eval import evaluate, load_eval_set, make_retrievers, run_global_eval
from .chat_agent import WikiAgent, summarize_wiki
from .claude_code_template import scaffold_claude_code
from .opencode_template import scaffold_opencode
from .graph import (
    GraphStore, answer_global, build_graph, capture_session, capture_session_detailed,
    choose_attribute, detect_communities, facts_coexist,
    detect_page_offset, extract_entities, extract_references, extract_references_multi,
    extract_relations, format_memory, resolve_entities, summarize_community, summarize_facts,
)
from .embeddings import CachingEmbedder, OllamaEmbedder
from .graph.audit import format_audit
from .graph.journal import append_ids, append_observe, append_remember, journal_path, pending_journal
from .lexical import RECALL_WEIGHT
from .graph.lazy import LazyGraph
from .graph.store import memoized
from .graph.temporal import WINDOW_WEIGHT, format_date, format_interval, parse_date
from .graph.temporal import session_date as session_date_of
from .handoff import CAPTURE_STATE_FILE, capture_watermark
from .llm import OllamaChat
from .mcp_server import build_server
from .memory_export import (
    TAR_SUFFIX, believed_only, current_facts, foreign_facts, from_cogx, prune_backups, read_cogx, render_markdown,
    to_cogx, write_backup, write_cogx, write_markdown,
)
from .merge import combine_documents
from . import runlog
from .schedule import TASKS as SCHEDULE_TASKS, Scheduler
from .models import ParsedDocument
from .ontology import format_entity_types, propose_ontology, sample_corpus
from .outline import synthesize_outline
from .sources import is_supported, is_url, parse_source, source_exists, source_stem, source_type
from .pipeline import STAGES, BuildState, compute_fingerprints, stale_stages
from .project import (
    DEFAULT_CHAT, DEFAULT_EMBED, DEFAULT_HOST, MANIFEST, Project, render_manifest,
)
from .search import SemanticIndex
from .tools import WikiTools
from .userconfig import Registry, UserConfig
from .web import WikiWebApp, serve
from .wiki import WikiBuilder, write_wiki


def _build_argparser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openwiki",
        description="OpenWiki — tools for building agentic wikis.",
    )
    from . import __version__
    parser.add_argument("--version", action="version", version=f"openwiki {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # Shared by every command that operates on a project's artifacts.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--project", type=Path, default=None, metavar="DIR",
        help="Project directory (with openwiki.toml). Default: discover from CWD "
             "(or $OPENWIKI_PROJECT).",
    )
    common.add_argument("--trigger", default=None, help=argparse.SUPPRESS)   # "schedule" from `owiki schedule`'s tasks

    init_p = sub.add_parser("init", help="Scaffold a new OpenWiki project (openwiki.toml + sources/).")
    init_p.add_argument("dir", nargs="?", type=Path, default=Path("."),
                        help="Project directory (default: current directory).")
    init_p.add_argument("--name", default=None, help="Project name (default: directory name).")
    init_p.add_argument("--source", action="append", metavar="SOURCE",
                        help="A source file (pdf/md/txt/html) copied into sources/, a folder, a glob, "
                             "an http(s) URL, or (with --repo) a code-repo directory (repeatable).")
    init_p.add_argument("--repo", action="store_true",
                        help="Treat a directory --source as one code-repository source (in place), "
                             "not a folder to scan for files.")
    init_p.add_argument("--session", action="store_true",
                        help="Register the --source files as session transcripts (Path B memory tier), "
                             "not documents — enables [memory] and captures them on build.")
    init_p.add_argument("--force", action="store_true", help="Overwrite an existing openwiki.toml.")
    init_p.add_argument("--opencode", action="store_true",
                        help="Also scaffold an OpenCode agent config (opencode.json + .opencode/).")

    oc_p = sub.add_parser("opencode", parents=[common],
                          help="Scaffold an OpenCode agent config (opencode.json + .opencode/) into the project.")
    oc_p.add_argument("--force", action="store_true", help="Overwrite existing OpenCode files.")
    oc_p.add_argument("--model", default=None, help="Chat model for the agent (default: the project's models.chat).")
    oc_p.add_argument("--host", default=None, help="Ollama host URL (default: the project's models.host).")

    cc_p = sub.add_parser("claude-code", parents=[common],
                          help="Scaffold a Claude Code config (.mcp.json + .claude/) wiring the project's MCP server.")
    cc_p.add_argument("--force", action="store_true", help="Overwrite existing Claude Code files.")
    cc_p.add_argument("--into", type=Path, default=None, metavar="DIR",
                      help="With --hooks: install ONLY the memory hooks — bound to this project — into "
                           "DIR/.claude/settings.local.json (machine-local), e.g. the repo you work in "
                           "with Claude Code; no MCP/command files are written there.")
    cc_p.add_argument("--hooks", action="store_true",
                      help="Also wire Path B memory hooks into .claude/settings.json — auto-inject "
                           "recalled memory on each prompt, capture the session on end/compaction, and "
                           "inject the last session handoff when a session starts (runs `owiki hook`).")

    build_p = sub.add_parser("build", parents=[common],
                             help="Run the pipeline (ingest → wiki → index → graph) from the manifest.")
    build_p.add_argument("--only", default=None, metavar="STAGES",
                         help="Comma-separated stages to run (ingest,wiki,index,graph,memory).")
    build_p.add_argument("--force", action="store_true", help="Rebuild even stages that are up to date.")
    build_p.add_argument("-v", "--verbose", action="store_true", help="Verbose progress logging.")

    sub.add_parser("status", parents=[common],
                   help="Show the project's sources, settings, and per-stage build state.")

    ont_p = sub.add_parser("ontology", parents=[common],
                           help="Propose a domain entity ontology ([graph] entity_types) from the corpus.")
    ont_p.add_argument("--write", action="store_true",
                       help="Write the proposal into openwiki.toml [graph] entity_types.")
    ont_p.add_argument("--types", type=int, default=7, help="How many types to propose (default: 7).")
    ont_p.add_argument("--model", default=None, help="Ollama chat model (default: manifest models.chat).")
    ont_p.add_argument("--host", default=None, help="Ollama host URL.")

    project_p = sub.add_parser("project", help="Manage the project registry (list/use/add/remove/add-source).")
    psub = project_p.add_subparsers(dest="project_cmd", required=True)
    psub.add_parser("list", help="List registered projects (the active one is marked *).")
    p_use = psub.add_parser("use", help="Set the active project (a from-anywhere default).")
    p_use.add_argument("name")
    p_add = psub.add_parser("add", help="Register a project (name → path).")
    p_add.add_argument("name", nargs="?", help="Name (default: the project's manifest name).")
    p_add.add_argument("path", nargs="?", type=Path, help="Project dir (default: the discovered project).")
    p_rm = psub.add_parser("remove", help="Unregister a project.")
    p_rm.add_argument("name")
    p_src = psub.add_parser("add-source", parents=[common],
                            help="Add a source to openwiki.toml (copy a file, or reference a URL / code repo).")
    p_src.add_argument("path", help="A source file/folder/glob (copied into sources/), an http(s) URL, "
                                    "or (with --repo) a code-repo directory.")
    p_src.add_argument("--repo", action="store_true",
                       help="Treat a directory as one code-repository source (referenced in place).")
    p_src.add_argument("--session", action="store_true",
                       help="Register the file as a session transcript (Path B memory tier), not a document.")

    ingest = sub.add_parser("ingest", parents=[common], help="Parse a source (PDF/Markdown/text/HTML/URL) and extract its content.")
    ingest.add_argument("pdf", metavar="source",
                        help="A source file (.pdf/.md/.txt/.html) or an http(s) URL to fetch.")
    ingest.add_argument(
        "-o", "--out", type=Path, default=None,
        help="Output directory (default: project's output, else ./output).",
    )
    ingest.add_argument("--no-tables", action="store_true", help="Skip table extraction.")
    ingest.add_argument("--images", action="store_true", help="Extract embedded images to <out>/images.")
    ingest.add_argument(
        "--max-pages", type=int, default=None,
        help="Parse only the first N pages (useful for quick tests).",
    )
    ingest.add_argument("-v", "--verbose", action="store_true", help="Verbose progress logging.")

    wiki = sub.add_parser("build-wiki", parents=[common], help="Split a parsed document into linked wiki pages.")
    wiki.add_argument("source", type=Path, help="A source (PDF/Markdown/text), or a .json produced by `ingest`.")
    wiki.add_argument(
        "-o", "--out", type=Path, default=None,
        help="Output directory (default: project's wiki, else ./output/wiki).",
    )
    wiki.add_argument(
        "--split-level", type=int, default=None,
        help="Outline depth that becomes its own page (default: manifest build.split_level, else 2).",
    )
    wiki.add_argument("--no-tables", action="store_true", help="Skip table rendering.")
    wiki.add_argument(
        "--images", action="store_true",
        help="If SOURCE is a PDF, extract images (to <out>/../images).",
    )
    wiki.add_argument("-v", "--verbose", action="store_true", help="Verbose progress logging.")

    index_p = sub.add_parser("index", parents=[common], help="Build a semantic search index over the wiki.")
    index_p.add_argument("source", type=Path, help="A source (PDF/Markdown/text), or a .json produced by `ingest`.")
    index_p.add_argument(
        "-o", "--out", type=Path, default=None,
        help="Index output directory (default: project's index, else ./output/index).",
    )
    index_p.add_argument(
        "--split-level", type=int, default=None,
        help="Outline depth used to build the wiki before chunking (default: manifest, else 2).",
    )
    index_p.add_argument("--model", default=None, help="Ollama embedding model (default: manifest models.embed, else bge-m3).")
    index_p.add_argument("--host", default=None, help="Ollama host URL.")
    index_p.add_argument("--chunk-size", type=int, default=None, help="Chunk size in words (default: 180).")
    index_p.add_argument("--overlap", type=int, default=None, help="Chunk overlap in words (default: 30).")
    index_p.add_argument("-v", "--verbose", action="store_true", help="Verbose progress logging.")

    search_p = sub.add_parser("search", parents=[common], help="Query the semantic index built by `index`.")
    search_p.add_argument("query", help="Search query text.")
    search_p.add_argument(
        "-i", "--index", type=Path, default=None,
        help="Index directory (default: project's index, else ./output/index).",
    )
    search_p.add_argument("-k", "--top-k", type=int, default=5, help="Number of results (default: 5).")
    search_p.add_argument("--host", default=None, help="Ollama host URL.")
    search_p.add_argument("--full", action="store_true", help="Print full chunk text instead of a snippet.")

    eval_p = sub.add_parser("eval", parents=[common],
                            help="Evaluate retrieval quality (RAG vs GraphRAG) over a ground-truth question set.")
    eval_p.add_argument("--eval-set", type=Path, default=None,
                        help="JSONL of {\"question\", \"pages\"} lines; a bare name resolves against "
                             "the project root (default: <project>/eval.jsonl).")
    eval_p.add_argument("-i", "--index", type=Path, default=None, help="Index dir (default: project's).")
    eval_p.add_argument("--graph", type=Path, default=None,
                        help="Graph dir; enables the GraphRAG column (default: project's graph).")
    eval_p.add_argument("--top-k", type=int, default=5, help="Semantic seed pages (default: 5).")
    eval_p.add_argument("--expand-k", type=int, default=3,
                        help="Graph-expanded pages added for GraphRAG (default: 3).")
    eval_p.add_argument("--no-graph", action="store_true", help="Skip the GraphRAG column.")
    eval_p.add_argument("--misses", action="store_true", help="List questions with no expected page in the top-k.")
    eval_p.add_argument("--hybrid", action="store_true",
                        help="Add a Hybrid row: fuse BM25 (lexical) with dense retrieval (RRF). No chat model needed.")
    eval_p.add_argument("--rerank", action="store_true",
                        help="Add a RAG+Rerank row: LLM-re-rank a wider pool down to the budget "
                             "(needs a chat model; one call per question — slow).")
    eval_p.add_argument("--rerank-pool", type=int, default=20,
                        help="Candidate pool size the re-ranker orders (default: 20).")
    eval_p.add_argument("--answers", action="store_true",
                        help="Also generate RAG & GraphRAG answers and score citation grounding (slow).")
    eval_p.add_argument("--judge", action="store_true",
                        help="With --answers/--global, an LLM judge picks the better answer per question (slower); "
                             "with --replay, a blind judge marks the injected facts that would help each prompt.")
    eval_p.add_argument("--global", dest="global_search", action="store_true",
                        help="Evaluate global search on a thematic set: community grounding "
                             "(+ --judge = Global vs RAG). Needs a graph with communities.")
    eval_p.add_argument("--locomo", type=Path, default=None, metavar="JSON",
                        help="Run the LoCoMo long-conversation memory benchmark (the downloaded "
                             "locomo10.json): capture + remember each conversation, answer its questions "
                             "from the assembled recall, report F1 + LLM-judge J per category. Resumable.")
    eval_p.add_argument("--work", type=Path, default=None, metavar="DIR",
                        help="--locomo: work directory (per-conversation graphs + answers; a re-run "
                             "continues where it stopped). Default: ./locomo-work. --guards: where the guards keep "
                             "their results (default: the project's .openwiki/pathc/guards/, else ~/.openwiki/guards/).")
    eval_p.add_argument("--conversations", type=int, default=None, metavar="N",
                        help="--locomo: only the first N conversations (default: all 10; with --guards: 1).")
    eval_p.add_argument("--categories", default=None, metavar="LIST",
                        help="--locomo: question categories, e.g. 1,2,3,4 (1 multi-hop, 2 temporal, "
                             "3 open-domain, 4 single-hop, 5 adversarial; default: all).")
    eval_p.add_argument("--recall-now", choices=("present", "today"), default="present",
                        help="--locomo: recall's reference time — the conversation's present (default) or "
                             "today (every session equally old: recency-neutral ranking).")
    eval_p.add_argument("--answer-style", choices=("strict", "infer"), default="infer",
                        help="--locomo: the answer prompt — infer (default: best inference from the memories "
                             "for 'would / likely' questions) or strict (only what the memories say).")
    eval_p.add_argument("--capture-style", choices=("durable", "episodic"), default="durable",
                        help="--locomo: capture prompt — durable (project facts, default) or episodic (every "
                             "concrete detail of a conversation). Use a separate --work dir per style.")
    eval_p.add_argument("--recall-lexical", type=float, default=None, metavar="W",
                        help="--locomo / --cross-session: hybrid recall's BM25 weight (default: production's, "
                             "0.2; 0 = dense only). With --locomo the answers go to their own -lexW file, and a "
                             "question whose recalled facts equal the dense recall's copies the dense answer.")
    eval_p.add_argument("--recall-window", type=float, default=None, metavar="W",
                        help="--locomo / --cross-session: bonus for facts from the time window a question names "
                             "(\"in July 2023\", \"last week\"; default: production's, 0.1; 0 = off). With --locomo "
                             "the answers go to their own -twW file, and unchanged recalls copy the answer of the run "
                             "without it.")
    eval_p.add_argument("--episodes", type=int, default=0, metavar="M",
                        help="--locomo: write one dated narrative per session (one chat call each, kept in "
                             "episodes.jsonl) and show the M most similar to each question next to its facts.")
    eval_p.add_argument("--excerpts", type=int, default=0, metavar="M",
                        help="--locomo: session search — show the M turns that best match each question by full "
                             "text (BM25), each with --excerpt-window turns on either side, verbatim and dated next "
                             "to its facts (answers go to their own -exM file).")
    eval_p.add_argument("--excerpt-window", type=int, default=1, metavar="W",
                        help="--locomo --excerpts: turns shown on either side of each matching turn (default 1).")
    eval_p.add_argument("--merge", choices=("checks", "tags", "add-only"), default="checks",
                        help="--locomo / --cross-session: the memory merge — checks (production: the coexistence "
                             "check and attribute resolution, two LLM calls), tags (the capture's cardinality tags "
                             "alone) or add-only (nothing superseded). An ablation; with --locomo use a separate --work "
                             "dir.")
    eval_p.add_argument("--time-budget", type=float, default=None, metavar="SECONDS",
                        help="--locomo / --replay / --guards: stop cleanly after this many seconds; re-run to continue.")
    eval_p.add_argument("--guards", nargs="*", default=None, metavar="NAME",
                        help="Run the guard suite (Path C, M.2) — what must not move when a default changes: the "
                             "temporal, poisoning, cue-trigger and cross-session sets of the repository's examples/ "
                             "and, with --locomo, LoCoMo — at the code's own memory defaults, and print a pass / fail "
                             "table (exit 1 on a failure, 3 while a guard has not run fully). Names select guards "
                             "(default: all). Resumable: results stay in --work while code, models and settings "
                             "are unchanged.")
    eval_p.add_argument("--record", action="store_true",
                        help="--guards --locomo: record this code's LoCoMo contexts as the new baseline (after an "
                             "adopted change that is meant to move them).")
    eval_p.add_argument("--cross-session", dest="cross_session", action="store_true",
                        help="Evaluate the Path B memory tier: cross-session task success "
                             "(cold vs raw-log vs assembled; + --judge = assembled vs raw-log). "
                             "Default set: <project>/eval_cross_session.jsonl.")
    eval_p.add_argument("--recall-k", type=int, default=None,
                        help="Facts recalled for the answer: --cross-session default 10; --locomo default 20 "
                             "(k=10 -> 20 measured +5.7 points overall J, ADR-34).")
    eval_p.add_argument("--probes", action="store_true",
                        help="--cross-session: cue-trigger recall — constraint probes reserve recall "
                             "slots for the user's implicit constraints (P1; +1 chat call/scenario).")
    eval_p.add_argument("--limit", type=int, default=None,
                        help="Only evaluate the first N questions (--replay: N prompts, evenly spaced over the range).")
    eval_p.add_argument("--replay", nargs="+", type=Path, default=None, metavar="TRANSCRIPT",
                        help="Replay the user prompts of Claude Code transcripts (JSONL) at their own time: the memory "
                             "the inject hook would have given each, as it stood then, on a snapshot of the graph "
                             "(Path C, M.1). Output: JSONL under the project's .openwiki/pathc/ (--out); --judge adds a "
                             "blind judge pass. Resumable with --time-budget.")
    eval_p.add_argument("--lag", type=float, default=None, metavar="HOURS",
                        help="--replay: the capture lag — the memory as it stood this many hours before each prompt "
                             "(default: 6).")
    eval_p.add_argument("--since", default=None, metavar="DATE", help="--replay: prompts from this date on.")
    eval_p.add_argument("--until", default=None, metavar="DATE", help="--replay: prompts up to this date (inclusive).")
    eval_p.add_argument("--view", choices=["valid", "known"], default="valid",
                        help="--replay: the memory true at the cut (valid time, as_of — default) or recorded by then "
                             "(transaction time, known_at — only for a memory captured live, not backfilled).")
    eval_p.add_argument("--out", type=Path, default=None, metavar="FILE",
                        help="--replay: the records' JSONL (default: .openwiki/pathc/replay-<time>.jsonl); an existing "
                             "file is continued; the judge's verdicts go next to it (<name>.judge.jsonl).")
    eval_p.add_argument("--no-snapshot", action="store_true",
                        help="--replay: read the live graph instead of a snapshot (a writer may change it meanwhile).")
    eval_p.add_argument("--model", default=None, help="Chat model for --answers (default: project's models.chat).")
    eval_p.add_argument("--host", default=None, help="Ollama host URL.")

    ask_p = sub.add_parser("ask", parents=[common], help="Answer a question over the wiki with RAG (retrieval + chat model).")
    ask_p.add_argument("question", help="The question to answer.")
    ask_p.add_argument(
        "-i", "--index", type=Path, default=None,
        help="Index directory (default: project's index, else ./output/index).",
    )
    ask_p.add_argument("-k", "--top-k", type=int, default=5, help="Chunks to retrieve (default: 5).")
    ask_p.add_argument(
        "--graph", type=Path, default=None,
        help="Knowledge-graph dir; if present, retrieval is graph-augmented (default: project's graph).",
    )
    ask_p.add_argument("--expand-k", type=int, default=3,
                       help="Related pages to add via graph expansion (default: 3; 0 disables).")
    ask_p.add_argument("--no-graph", action="store_true", help="Disable graph-augmented retrieval.")
    ask_p.add_argument("--hybrid", action="store_true",
                       help="Hybrid seed retrieval: fuse BM25 (lexical) with dense cosine (RRF) — "
                            "helps exact terms/identifiers the embedder blurs.")
    ask_p.add_argument("--rerank", action="store_true",
                       help="LLM-re-rank a wider seed pool down to top-k before answering "
                            "(one extra chat call; higher-precision seeds).")
    ask_p.add_argument("--rerank-pool", type=int, default=20,
                       help="Candidate pool the re-ranker orders (default: 20).")
    ask_p.add_argument(
        "--model", default=None,
        help="Ollama chat model (default: manifest models.chat, else qwen3:30b-a3b-instruct-2507-q4_K_M).",
    )
    ask_p.add_argument("--host", default=None, help="Ollama host URL.")
    ask_p.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature (default: 0.2).")
    ask_p.add_argument("--show-context", action="store_true", help="Also print the retrieved excerpts.")
    ask_p.add_argument("--global", dest="global_search", action="store_true",
                       help="Answer a thematic/overview question from community summaries "
                            "(run `openwiki communities` first).")

    chat_p = sub.add_parser("chat", parents=[common], help="Multi-turn agent that can search, read, and edit wiki pages.")
    chat_p.add_argument(
        "-m", "--message", action="append", metavar="TEXT",
        help="A turn to send non-interactively (repeatable). Omit for an interactive REPL.",
    )
    chat_p.add_argument(
        "--wiki", type=Path, default=None,
        help="Wiki directory to read/edit (default: project's wiki, else ./output/wiki).",
    )
    chat_p.add_argument(
        "-i", "--index", type=Path, default=None,
        help="Search index directory (default: project's index, else ./output/index).",
    )
    chat_p.add_argument("--model", default=None, help="Ollama chat model.")
    chat_p.add_argument("--host", default=None, help="Ollama host URL.")
    chat_p.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature (default: 0.2).")
    chat_p.add_argument(
        "--graph", type=Path, default=None,
        help="Knowledge-graph directory; enables graph_neighbors/find_path tools (default: project's graph).",
    )
    chat_p.add_argument("--dry-run", action="store_true", help="Preview edits without writing files.")
    chat_p.add_argument("--show-tools", action="store_true", help="Print each tool call the agent makes.")
    chat_p.add_argument("--sync", action="store_true",
                        help="Hold the graph writable for live edit-sync (exclusive lock — blocks "
                             "other processes). Default: read-only, edits re-sync via the journal.")

    serve_p = sub.add_parser("serve", parents=[common], help="Serve a web UI over the wiki and the agent.")
    serve_p.add_argument(
        "--wiki", type=Path, default=None,
        help="Wiki directory to serve (default: project's wiki, else ./output/wiki).",
    )
    serve_p.add_argument(
        "-i", "--index", type=Path, default=None,
        help="Search index directory (default: project's index, else ./output/index).",
    )
    serve_p.add_argument(
        "--graph", type=Path, default=None,
        help="Knowledge-graph directory to serve, if present (default: project's graph).",
    )
    serve_p.add_argument("--bind", default=None, help="Address to bind (default: manifest serve.bind, else 127.0.0.1).")
    serve_p.add_argument("--port", type=int, default=None, help="Port to listen on (default: manifest serve.port, else 8000).")
    serve_p.add_argument("--model", default=None, help="Ollama chat model for the agent.")
    serve_p.add_argument("--host", default=None, help="Ollama host URL.")
    serve_p.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature (default: 0.2).")
    serve_p.add_argument("--dry-run", action="store_true", help="Agent previews edits without writing files.")
    serve_p.add_argument("--sync", action="store_true",
                         help="Hold the graph writable for live edit-sync (exclusive lock — blocks "
                              "ask/MCP/recall and a second serve). Default: read-only so readers run "
                              "concurrently; agent edits re-sync via the journal at start/shutdown.")

    mcp_p = sub.add_parser("mcp", parents=[common], help="Expose the wiki (RAG+GraphRAG) to coding agents over MCP (stdio).")
    mcp_p.add_argument("--wiki", type=Path, default=None,
                       help="Wiki directory (default: project's wiki, else ./output/wiki).")
    mcp_p.add_argument("-i", "--index", type=Path, default=None,
                       help="Search index directory (default: project's index, else ./output/index).")
    mcp_p.add_argument("--graph", type=Path, default=None,
                       help="Knowledge-graph directory, if present (default: project's graph).")
    mcp_p.add_argument("--model", default=None,
                       help="Ollama chat model for `wiki_ask`.")
    mcp_p.add_argument("--host", default=None, help="Ollama host URL.")
    mcp_p.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature (default: 0.2).")
    mcp_p.add_argument("--no-ask", action="store_true", help="Disable the `wiki_ask` tool (no chat model).")

    co_p = sub.add_parser("cochange", parents=[common],
                          help="Refresh the git co-change edges of a code corpus in place (files changed together).")
    co_p.add_argument("--repo", type=Path, default=None,
                      help="The repository (default: the project's code sources, else the working directory).")
    co_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: project's graph).")

    refs_p = sub.add_parser("references", parents=[common],
                            help="Re-extract the cross-references (+ the citation phrases the web UI "
                                 "links inline) into an existing graph, in place — no rebuild.")
    refs_p.add_argument("source", nargs="?", type=Path, default=None,
                        help="A parsed .json (or a source); default: the project's parsed corpus.")
    refs_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: project's graph).")
    refs_p.add_argument("--split-level", type=int, default=None,
                        help="Outline depth that became pages — must match the graph (default: manifest / 2).")

    graph_p = sub.add_parser("graph-build", parents=[common], help="Build the Kuzu knowledge graph over the wiki.")
    graph_p.add_argument("source", type=Path, help="A source (PDF/Markdown/text), or a .json produced by `ingest`.")
    graph_p.add_argument(
        "-o", "--out", type=Path, default=None,
        help="Graph database directory (default: project's graph, else ./output/graph).",
    )
    graph_p.add_argument(
        "-i", "--index", type=Path, default=None,
        help="Semantic index directory to mirror (default: project's index, else ./output/index).",
    )
    graph_p.add_argument(
        "--split-level", type=int, default=None,
        help="Outline depth for the wiki (must match the indexed wiki; default: manifest, else 2).",
    )
    graph_p.add_argument("--similar-k", type=int, default=None, help="SIMILAR_TO edges per page (default: 6).")
    graph_p.add_argument("--no-references", action="store_true",
                         help="Skip 'siehe Seite N' cross-reference (REFERENCES) edges.")
    graph_p.add_argument("--repo", type=Path, default=None,
                         help="Code corpora: the git repository for co-change edges (default: the parsed source's "
                              "directory).")
    graph_p.add_argument("--no-cochange", action="store_true",
                         help="Skip the git co-change (CO_CHANGED) edges of a code corpus.")
    graph_p.add_argument("--entities", action="store_true",
                         help="Extract typed entities via an LLM (one call/page; slow). Adds Entity + MENTIONS.")
    graph_p.add_argument("--relations", action="store_true",
                         help="Also extract typed Entity->Entity relations (implies --entities; a second "
                              "LLM call per entity-rich page). Adds RELATED_TO edges.")
    graph_p.add_argument("--resolve-entities", action="store_true",
                         help="Corpus-wide entity resolution (implies --entities): merge same-concept "
                              "surface variants into canonical entities with aliases + descriptions "
                              "(embedding candidates + one LLM call per cluster).")
    graph_p.add_argument("--entity-model", default=None,
                         help="Ollama model for entity extraction.")
    graph_p.add_argument("--entity-types", default=None, metavar="LIST",
                         help="Comma-separated entity types for --entities (e.g. "
                              "'Concept,Method,Component'); overrides the default ontology.")
    graph_p.add_argument("--entity-max-chars", type=int, default=None,
                         help="Chars of each page sent to the entity model (default: 8000).")
    graph_p.add_argument("--host", default=None, help="Ollama host URL (for --entities).")
    graph_p.add_argument("-v", "--verbose", action="store_true", help="Verbose progress logging.")

    comm_p = sub.add_parser("communities", parents=[common],
                            help="Consolidate the graph into topical communities + LLM summaries (enables `ask --global`).")
    comm_p.add_argument("--graph", type=Path, default=None,
                        help="Graph database dir (default: project's graph, else ./output/graph).")
    comm_p.add_argument("--max-pages", type=int, default=12,
                        help="Max member pages summarized per community (default: 12).")
    comm_p.add_argument("--model", default=None,
                        help="Chat model for the summaries (default: manifest models.chat).")
    comm_p.add_argument("--host", default=None, help="Ollama host URL.")

    decay_p = sub.add_parser("decay", parents=[common],
                             help="Age the graph's reinforced (usage-memory) edges and prune stale ones.")
    decay_p.add_argument("--graph", type=Path, default=None,
                         help="Graph database dir (default: project's graph, else ./output/graph).")
    decay_p.add_argument("--half-life", type=float, default=30.0,
                         help="Days after which an unused edge's weight halves (default: 30).")
    decay_p.add_argument("--floor", type=float, default=0.1,
                         help="Prune edges whose effective weight falls below this (default: 0.1).")

    sleep_p = sub.add_parser("sleep", parents=[common],
                             help="Nightly memory maintenance (Path B++): fold queued writes, forget one-off "
                                  "session events + unsafe facts, re-consolidate themes, decay usage edges.")
    sleep_p.add_argument("--dry-run", action="store_true",
                         help="List what would be forgotten and reopened; write nothing.")
    sleep_p.add_argument("--no-reopen", action="store_true",
                         help="Audit the merge but don't reopen the facts it closed wrongly within one capture.")
    sleep_p.add_argument("--no-consolidate", action="store_true",
                         help="Skip the theme re-consolidation (the only step that calls the chat model).")
    sleep_p.add_argument("--no-backup", action="store_true",
                         help="Skip the full memory backup sleep writes first (default: keep [memory] backups, 7).")
    sleep_p.add_argument("--graph", type=Path, default=None,
                         help="Graph database dir (default: project's graph, else ./output/graph).")
    sleep_p.add_argument("-i", "--index", type=Path, default=None,
                         help="Index dir (the embedder, to fold queued remember ops; default: project's).")
    sleep_p.add_argument("--min-size", type=int, default=2, help="Smallest fact cluster that becomes a theme (default: 2).")
    sleep_p.add_argument("--max-facts", type=int, default=12, help="Facts shown to the summarizer per theme (default: 12).")
    sleep_p.add_argument("--similar-k", type=int, default=6, help="Top-k similarity edges per fact (default: 6).")
    sleep_p.add_argument("--resummarize", action="store_true", help="Re-summarize every theme from scratch.")
    sleep_p.add_argument("--budget", type=int, default=None, metavar="N",
                         help="At most N new theme summaries (LLM calls) this run, largest first; the "
                              "rest stay pending for the next run (default: no limit).")
    sleep_p.add_argument("--half-life", type=float, default=30.0, help="Usage-edge half-life in days (default: 30).")
    sleep_p.add_argument("--floor", type=float, default=0.1, help="Prune usage edges below this weight (default: 0.1).")
    sleep_p.add_argument("--model", default=None, help="Chat model (default: manifest models.chat).")
    sleep_p.add_argument("--host", default=None, help="Ollama host URL.")

    mem_p = sub.add_parser("memory", help="Portable memory: export the remembered tier as a COGX archive or a "
                                          "readable Markdown view, or import a COGX archive.")
    msub = mem_p.add_subparsers(dest="memory_cmd", required=True)
    m_exp = msub.add_parser("export", parents=[common],
                            help="Export the remembered tier (COGX — the Cognee exchange format — or Markdown).")
    m_exp.add_argument("--format", choices=("cogx", "markdown"), default="cogx",
                       help="cogx (default): manifest + JSONL records; markdown: README.md + one file per subject.")
    m_exp.add_argument("--out", type=Path, default=None,
                       help="cogx: a directory or a .cogx.tar.gz (default: memory.cogx.tar.gz in the project); "
                            "markdown: a directory (default: the project's [memory] markdown_dir).")
    m_exp.add_argument("--full", action="store_true",
                       help="cogx: a lossless backup — retracted and forgotten facts and the embeddings too "
                            "(default: the facts OpenWiki believes, current and past, which other systems can import).")
    m_exp.add_argument("--graph", type=Path, default=None,
                       help="Graph database dir (default: project's graph, else ./output/graph).")
    m_exp.add_argument("-i", "--index", type=Path, default=None,
                       help="Index dir (names the embedding model in the manifest; default: project's).")
    m_imp = msub.add_parser("import", parents=[common],
                            help="Import a COGX archive: an OpenWiki export restores losslessly into an empty "
                                 "memory; facts from other systems are remembered as current facts.")
    m_imp.add_argument("path", type=Path, help="A COGX directory or .cogx.tar.gz.")
    m_imp.add_argument("--merge", action="store_true",
                       help="Memory not empty: remember the archive's current facts through the normal merge "
                            "(history and retracted facts are skipped).")
    m_imp.add_argument("--graph", type=Path, default=None,
                       help="Graph database dir (default: project's graph, else ./output/graph).")
    m_imp.add_argument("-i", "--index", type=Path, default=None,
                       help="Index dir (the embedder for facts without a usable embedding; default: project's).")
    m_imp.add_argument("--model", default=None, help="Chat model for the merge checks (default: manifest models.chat).")
    m_imp.add_argument("--host", default=None, help="Ollama host URL.")
    m_pend = msub.add_parser("pending", parents=[common],
                             help="List the agent's memory writes awaiting approval ([memory] approve_writes).")
    m_pend.add_argument("--graph", type=Path, default=None, help="Graph database dir (default: project's graph).")
    for name, verb in (("approve", "Approve staged writes: they land in memory (valid from when they were staged)."),
                       ("reject", "Reject staged writes: never applied, kept in an audit log.")):
        m_dec = msub.add_parser(name, parents=[common], help=verb)
        m_dec.add_argument("ids", nargs="*", help="Staged write ids (from `memory pending`).")
        m_dec.add_argument("--all", action="store_true", help="Every staged write.")
        m_dec.add_argument("--graph", type=Path, default=None, help="Graph database dir (default: project's graph).")

    cons_p = sub.add_parser("consolidate", parents=[common],
                            help="Path B 'sleep' pass: cluster remembered facts into themes + summaries, then fold usage + decay.")
    cons_p.add_argument("--graph", type=Path, default=None,
                        help="Graph database dir (default: project's graph, else ./output/graph).")
    cons_p.add_argument("--min-size", type=int, default=2,
                        help="Smallest fact cluster that becomes a theme (default: 2).")
    cons_p.add_argument("--max-facts", type=int, default=12,
                        help="Max member facts shown to the summarizer per theme (default: 12).")
    cons_p.add_argument("--similar-k", type=int, default=6,
                        help="Top-k similarity edges per fact for clustering (default: 6).")
    cons_p.add_argument("--half-life", type=float, default=30.0,
                        help="Half-life (days) for the decay step (default: 30).")
    cons_p.add_argument("--floor", type=float, default=0.1,
                        help="Prune usage edges below this effective weight in the decay step (default: 0.1).")
    cons_p.add_argument("--no-decay", action="store_true",
                        help="Only re-cluster/summarize; skip the fold-usage + decay 'forget' step.")
    cons_p.add_argument("--resummarize", action="store_true",
                        help="Re-summarize every theme from scratch (ignore the incremental cache "
                             "+ warm-start; a full rebuild of the consolidation layer).")
    cons_p.add_argument("--budget", type=int, default=None, metavar="N",
                        help="At most N new theme summaries (LLM calls) this run, largest first; the rest "
                             "are stored pending and summarized by the next run (default: no limit).")
    cons_p.add_argument("--model", default=None,
                        help="Chat model for the theme summaries (default: manifest models.chat).")
    cons_p.add_argument("--host", default=None, help="Ollama host URL.")

    rem_p = sub.add_parser("remember", parents=[common],
                           help="Capture a session transcript into the graph's remembered tier (Path B).")
    rem_p.add_argument("transcript", type=Path, help="A text/markdown file with the session transcript.")
    rem_p.add_argument("--session", default=None, help="Session id (default: the transcript file stem).")
    rem_p.add_argument("--session-date", type=_date_arg, default=None, metavar="DATE",
                       help="When the session took place (YYYY-MM-DD) — facts are valid from it unless "
                            "the transcript states a date (B7). Default: a date in the session id, "
                            "else now. Lets an out-of-order backfill land in history.")
    rem_p.add_argument("--correct", action="store_true",
                       help="The transcript CORRECTS earlier facts ('it was never X, it is Y'): the "
                            "conflicting old fact is retracted (never true) instead of ended (B7).")
    rem_p.add_argument("-i", "--index", type=Path, default=None, help="Index dir (for the embedder; default: project's).")
    rem_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: project's graph).")
    rem_p.add_argument("--model", default=None, help="Chat model for fact extraction (default: manifest models.chat).")
    rem_p.add_argument("--host", default=None, help="Ollama host URL.")

    rec_p = sub.add_parser("recall", parents=[common],
                           help="Show the remembered facts most relevant to a query (Path B activation tier).")
    rec_p.add_argument("query", help="What to recall.")
    rec_p.add_argument("-k", "--top-k", type=int, default=5, help="Facts to return (default: 5).")
    rec_p.add_argument("--all", dest="include_superseded", action="store_true",
                       help="Also show superseded facts (B4 history), each marked — default is current only.")
    rec_p.add_argument("--as-of", type=_date_arg, default=None, metavar="DATE",
                       help="B7 point-in-time: the facts that were TRUE at DATE (valid time).")
    rec_p.add_argument("--known-at", type=_date_arg, default=None, metavar="DATE",
                       help="B7: what OpenWiki BELIEVED at DATE (transaction time; valid time "
                            "defaults to DATE too) — before later corrections/backfills.")
    rec_p.add_argument("--timeline", action="store_true",
                       help="B7: show the full history (every interval, when recorded, by which "
                            "session) of the subject+predicate pairs that best match the query.")
    rec_p.add_argument("--lexical", type=float, default=None, metavar="W",
                       help="Hybrid recall: BM25 weight next to the embedding (default: the project's [memory] "
                            "lexical_weight, 0.2; 0 = dense only).")
    rec_p.add_argument("--temporal", type=float, default=None, metavar="W",
                       help="Favour facts from the time window the query names (\"in July 2023\", \"last week\"): "
                            "the bonus weight (default: the project's [memory] temporal_weight, 0.1; 0 = off).")
    rec_p.add_argument("-i", "--index", type=Path, default=None, help="Index dir (for the embedder; default: project's).")
    rec_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: project's graph).")
    rec_p.add_argument("--host", default=None, help="Ollama host URL.")

    ctx_p = sub.add_parser("context", parents=[common],
                           help="Assemble a session's memory context for a query (Path B / B6): "
                                "identity + recalled facts + relevant themes.")
    ctx_p.add_argument("query", help="The query/topic to assemble memory context for.")
    ctx_p.add_argument("-k", "--top-k", type=int, default=None,
                       help="Recalled facts (activation tier; default: the project's [memory] context_k, 16).")
    ctx_p.add_argument("--themes", type=int, default=4, help="Relevant themes (attractor tier; default: 4).")
    ctx_p.add_argument("--max-chars", type=int, default=None,
                       help="Fit the context within ~this many chars (~4/token); default: the "
                            "project's [memory] context_budget (3000). Use 0 for unbounded.")
    ctx_p.add_argument("--identity", default=None, help="Override the identity tier (default: the project's).")
    ctx_p.add_argument("--as-of", type=_date_arg, default=None, metavar="DATE",
                       help="B7: assemble the memory as it was true at DATE (default: now).")
    ctx_p.add_argument("--probes", action=argparse.BooleanOptionalAction, default=None,
                       help="Cue-trigger recall: one chat call guesses the user's implicit constraints "
                            "on the query and reserves recall slots for them (default: the project's "
                            "[memory] probes, off).")
    ctx_p.add_argument("--lexical", type=float, default=None, metavar="W",
                       help="Hybrid recall: BM25 weight next to the embedding (default: the project's [memory] "
                            "lexical_weight, 0.2; 0 = dense only).")
    ctx_p.add_argument("--temporal", type=float, default=None, metavar="W",
                       help="Favour facts from the time window the query names (default: the project's [memory] "
                            "temporal_weight, 0.1; 0 = off).")
    ctx_p.add_argument("--slice", action=argparse.BooleanOptionalAction, default=None,
                       help="Path C (C2.7): add the world slice — the observed state, rules, open events and "
                            "decisions for what the query touches (default: the project's [world] slice, off).")
    ctx_p.add_argument("--model", default=None, help="Chat model for --probes (default: project's).")
    ctx_p.add_argument("-i", "--index", type=Path, default=None, help="Index dir (for the embedder; default: project's).")
    ctx_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: project's graph).")
    ctx_p.add_argument("--host", default=None, help="Ollama host URL.")

    ses_p = sub.add_parser("sessions", help="Session search: the raw transcripts of earlier sessions, searched by "
                                            "full text — verbatim, dated excerpts (Second Brain projects).")
    ssub = ses_p.add_subparsers(dest="sessions_cmd", required=True)
    s_search = ssub.add_parser("search", parents=[common],
                               help="Find the turns of earlier sessions that match a query (BM25), with their "
                                    "neighbouring turns.")
    s_search.add_argument("query", help="What to look for — words that would appear in what was said.")
    s_search.add_argument("-k", "--top-k", type=int, default=8, help="Matching turns to show (default 8).")
    s_search.add_argument("--context", type=int, default=1,
                          help="Turns shown on either side of each match (default 1).")
    s_search.add_argument("--since", default="", metavar="DATE", help="Only turns from DATE on (YYYY-MM-DD).")
    s_search.add_argument("--until", default="", metavar="DATE", help="Only turns up to DATE (YYYY-MM-DD).")
    s_search.add_argument("--repo", type=Path, default=None,
                          help="The repository whose Claude Code sessions to include when its hooks are bound to "
                               "the project (default: the working directory).")
    s_search.add_argument("--json", action="store_true", help="Print the excerpts as JSON.")
    s_less = ssub.add_parser("lessons", parents=[common],
                             help="Lessons from failures: the same lesson learned on two or more days, from tool "
                                  "failures that were then fixed — a list to check and record, nothing is stored.")
    s_less.add_argument("--min-days", type=int, default=2, help="Days a lesson must recur on (default 2).")
    s_less.add_argument("--threshold", type=float, default=0.75,
                        help="Cosine similarity at which two lessons count as the same (default 0.75).")
    s_less.add_argument("--budget", type=float, default=None, metavar="S",
                        help="Stop distilling new failures after S seconds (the rest next run).")
    s_less.add_argument("--repo", type=Path, default=None,
                        help="The repository whose Claude Code sessions to include (default: the working directory).")
    s_less.add_argument("--json", action="store_true", help="Print the lessons as JSON.")
    s_less.add_argument("--model", default=None, help="Chat model that phrases the lessons (default: project's).")
    s_less.add_argument("-i", "--index", type=Path, default=None, help="Index dir (the embedder; default: project's).")
    s_less.add_argument("--host", default=None, help="Ollama host URL.")
    s_list = ssub.add_parser("list", parents=[common], help="List the sessions session search covers.")
    s_list.add_argument("--repo", type=Path, default=None,
                        help="The repository whose Claude Code sessions to include (default: the working directory).")

    an_p = sub.add_parser("analyze", parents=[common],
                          help="World-model analysis: measure graph↔semantic coupling, or mine "
                               "actionable gaps (missing refs, near-duplicates, merge candidates).")
    an_p.add_argument("what", nargs="?", choices=["coupling", "gaps", "memory"], default="coupling",
                      help="coupling (default) = where the graph agrees with vs. adds to the "
                           "embedding space; gaps = ranked, actionable improvement candidates; "
                           "memory = Path B memory-tier dynamics (revision/consolidation/temperature).")
    an_p.add_argument("-k", type=int, default=8, dest="k",
                      help="Embedding neighbors per page for the coupling overlap metric (default: 8).")
    an_p.add_argument("--top", type=int, default=15, help="Max candidates per gaps category (default: 15).")
    an_p.add_argument("--review", action="store_true",
                      help="memory: list the current facts of kinds that go stale (plans, counts, gaps, versions, "
                           "running states) as wiki_remember `replaces` lines, to check against the project.")
    an_p.add_argument("--compare", metavar="PATH", default=None,
                      help="Compare the coupling fingerprint against another KB: a saved "
                           "`analyze --json` file, a project dir, or an output dir (index/ + graph/).")
    an_p.add_argument("-i", "--index", type=Path, default=None,
                      help="Index dir (the embedding space; default: project's).")
    an_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: project's graph).")
    an_p.add_argument("--json", action="store_true", dest="as_json",
                      help="Emit the raw coupling fingerprint as JSON (for compare/export) "
                           "instead of the report.")

    hook_p = sub.add_parser("hook",
                            help="Host-lifecycle memory hook (reads the event JSON on stdin) — wired "
                                 "into Claude Code by `claude-code --hooks`, not run by hand.")
    hook_p.add_argument("event", choices=["inject", "capture", "resume", "fold"],
                        help="inject = UserPromptSubmit (recall → inject context); "
                             "capture = SessionEnd/PreCompact (remember the session); "
                             "resume = SessionStart (inject the last session handoff); "
                             "fold = fold queued memory writes now (spawned by the MCP server).")
    hook_p.add_argument("--project", default=None, metavar="DIR",
                        help="Bind the hook to this OpenWiki project (else: discovered from the "
                             "session's working directory — never the registry's active project).")
    hook_p.add_argument("--payload", type=Path, default=None, metavar="FILE",
                        help=argparse.SUPPRESS)   # internal: the detached capture worker's event file

    ho_p = sub.add_parser("handoff", parents=[common],
                          help="Session handoff: write down what the next session needs (prepare), or read "
                               "the last handoff back with what changed since (resume).")
    ho_p.add_argument("mode", choices=["prepare", "resume"],
                      help="prepare = end of a session: the agent's note + the derived repository / memory / "
                           "environment state → HANDOFF.md; resume = start of one: the last handoff + what "
                           "changed since.")
    ho_p.add_argument("--note", default=None, metavar="FILE",
                      help="prepare: the agent's note — Markdown with '## Next (start here)', '## Summary', "
                           "'## Decisions', '## Open threads', '## Ready-to-use prompts' ('-' = stdin). "
                           "Without one, the last handoff's Next / Open threads / prompts carry over.")
    ho_p.add_argument("--repo", type=Path, default=None, metavar="DIR",
                      help="The session's working directory (default: the current one).")
    ho_p.add_argument("--session", default=None, metavar="ID",
                      help="prepare: the Claude Code session id (default: the repository's most recent "
                           "transcript — the running session).")
    ho_p.add_argument("--transcript", type=Path, default=None, metavar="FILE",
                      help="prepare: the session transcript (JSONL) instead of looking it up.")
    ho_p.add_argument("--out", type=Path, default=None, metavar="DIR",
                      help="The handoff folder (default: the project's handoff/).")
    ho_p.add_argument("--dry-run", action="store_true",
                      help="prepare: print the handoff instead of writing it (and start no capture).")
    ho_p.add_argument("--no-capture", action="store_true",
                      help="prepare: don't start capturing the session's remaining turns in the background.")
    ho_p.add_argument("--max-chars", type=int, default=None, metavar="N",
                      help="resume: fit the brief within about N characters.")
    bf_redo_help = "Re-capture days whose session is already in memory (default: skip them — resume)."

    doc_p = sub.add_parser("doctor", parents=[common],
                           help="One health check of the project and this machine: which OpenWiki runs, the hooks' "
                                "interpreter, Ollama and the models, the graph, queued writes, the scheduled tasks, "
                                "the newest backup, failed runs, the hook log. Exit 1 if something is broken.")
    doc_p.add_argument("--json", action="store_true", help="Print the checks as JSON.")

    world_p = sub.add_parser("world", parents=[common],
                             help="The world model (Path C): the project's environments, the built-in sensors that "
                                  "read them and the remembered facts each one governs.")
    world_p.add_argument("action", choices=["status", "observe", "accept", "revoke", "laws", "reject", "events",
                                            "resolve", "propose", "entities", "state", "history"],
                         help="status = read every sensor now and show its value, the fact it would write and the "
                              "current facts it governs — agreeing, differing (the dry run) or unclear; accept ID… = "
                              "a person accepts a binding's dry run, so observing may close the facts it governs; "
                              "revoke ID… = take that back; observe = read the accepted sensors and write what "
                              "changed — the observation, and the governed facts it closes (scheduled between "
                              "sessions with `owiki schedule install --task world-observe`); laws = check every "
                              "law now — the manifest's [[world.laws]] and those held in the graph — each one's "
                              "result, and why one isn't trusted; reject ID… = a person rejects a proposed law; "
                              "events = the world model's events (open ones; --all for every one); resolve ID… = "
                              "a person resolves events (--note); propose = candidate laws from the git co-change "
                              "history (and with --documents from the wiki's pages, one model call per page with "
                              "rule-like sentences), written as proposals for a person to review; the read verbs "
                              "(C2.8, as the world_* MCP tools): entities [QUERY] = the environments and variables, "
                              "state ID = a variable's value now (--as-of DATE: the observation that held then), "
                              "history ID = its value changes and events (--since / --until).")
    world_p.add_argument("--note", default=None, help="resolve: the resolution (default: resolved by a person).")
    world_p.add_argument("--as-of", type=_date_arg, default=None, metavar="DATE",
                         help="state: the observation that held on DATE.")
    world_p.add_argument("--since", type=_date_arg, default=None, metavar="DATE", help="history: from DATE.")
    world_p.add_argument("--until", type=_date_arg, default=None, metavar="DATE", help="history: until DATE.")
    world_p.add_argument("--wiki", type=Path, default=None, help="propose: the wiki dir (default: the project's).")
    world_p.add_argument("--limit", type=int, default=20,
                         help="propose --documents: at most this many pages asked (default 20).")
    world_p.add_argument("--documents", action="store_true",
                         help="propose: also ask the chat model about the wiki's pages — for a corpus that states "
                              "rules (a manual); on this repository's own docs none of 74 candidates was a law.")
    world_p.add_argument("--no-cochange", action="store_true", help="propose: skip the co-change history.")
    world_p.add_argument("--model", default=None, help="propose: the chat model (default: the project's).")
    world_p.add_argument("ids", nargs="*", metavar="ID", help="accept / revoke: the bindings.")
    world_p.add_argument("--sensor", action="append", default=None, metavar="ID",
                         help="status / observe: only this sensor (repeatable).")
    world_p.add_argument("--fast", action="store_true", help="Skip slow sensors (pytest-collect).")
    world_p.add_argument("--due", action="store_true",
                         help="observe: only the sensors whose period (every) has passed — the scheduled pass.")
    world_p.add_argument("--dry-run", action="store_true", help="observe: show what would be written; write nothing.")
    world_p.add_argument("--all", action="store_true",
                         help="status: list every governed fact, not only those that differ; accept / revoke: "
                              "every binding.")
    world_p.add_argument("--json", action="store_true", help="Print the status as JSON.")
    world_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: the project's).")
    world_p.add_argument("-i", "--index", type=Path, default=None,
                         help="Index dir — its embedder embeds new observations (default: the project's).")
    world_p.add_argument("--host", default=None, help="Ollama host URL for ollama sensors (default: the project's).")

    sch_p = sub.add_parser("schedule", parents=[common],
                           help="Install, remove or check the project's scheduled tasks — the nightly `sleep` "
                                "(Task Scheduler on Windows, cron elsewhere), run by this interpreter.")
    sch_p.add_argument("action", choices=["install", "remove", "status"],
                       help="install = register (or replace) the task; remove = unregister it; status = installed? "
                            "what it runs, when it last ran and how.")
    sch_p.add_argument("--task", choices=sorted(SCHEDULE_TASKS), default=None,
                       help="The task (default: sleep for install; every task for remove and status).")
    sch_p.add_argument("--at", default=None, metavar="HH:MM",
                       help="Daily start time for install (default: 03:30 — a quiet hour: sleep holds the write lock).")
    sch_p.add_argument("--dry-run", action="store_true",
                       help="Show what install would register; change nothing.")

    bf_p = sub.add_parser("backfill", parents=[common],
                          help="Backfill the memory tier from Claude Code transcripts (JSONL): one "
                               "dated session per day, so B7 orders the facts by when they happened.")
    bf_p.add_argument("transcripts", nargs="+", type=Path,
                      help="Claude Code transcript .jsonl file(s), or folder(s) of them "
                           "(e.g. ~/.claude/projects/<repo>).")
    bf_p.add_argument("--since", type=_date_arg, default=None, metavar="DATE", help="First day to include.")
    bf_p.add_argument("--until", type=_date_arg, default=None, metavar="DATE", help="Last day to include.")
    bf_p.add_argument("--max-chars", type=int, default=20000,
                      help="Window size per capture call (default 20000 chars).")
    bf_p.add_argument("--prefix", default="claude-",
                      help="Session-id prefix; the day is appended (default: claude-YYYY-MM-DD).")
    bf_p.add_argument("--dry-run", action="store_true",
                      help="Only list the per-day windows — no LLM calls, no writes.")
    bf_p.add_argument("--redo", action="store_true", help=bf_redo_help)
    bf_p.add_argument("-i", "--index", type=Path, default=None, help="Index dir (for the embedder; default: project's).")
    bf_p.add_argument("--graph", type=Path, default=None, help="Graph dir (default: project's graph).")
    bf_p.add_argument("--model", default=None, help="Chat model for capture (default: manifest models.chat).")
    bf_p.add_argument("--host", default=None, help="Ollama host URL.")
    return parser


def _attribute_resolver(model, host):
    """B9: the ``resolve(fact, candidates)`` callable for ``GraphStore.remember`` — one
    deterministic chat call per fact whose exact attribute key is new *and* has near
    candidates, mapping paraphrases ("is versioned" / "has version") onto one attribute."""
    judge = OllamaChat(model=model, host=host, temperature=0.0)
    return lambda fact, candidates: choose_attribute(judge, fact, candidates)


def _coexist_check(model, host):
    """B7: the ``coexist(older, newer)`` callable for ``GraphStore.remember`` — one deterministic
    chat call per actual conflict ("can both be true at once?"), overriding the noisy capture
    cardinality tag."""
    judge = OllamaChat(model=model, host=host, temperature=0.0)
    return lambda older, newer, subjects=None: facts_coexist(judge, older, newer, subjects)


def _date_arg(value: str) -> int:
    """argparse type: an ISO date (YYYY-MM-DD, YYYY-MM, YYYY) → epoch seconds (UTC)."""
    epoch = parse_date(value)
    if epoch is None:
        raise argparse.ArgumentTypeError(f"not a date: {value!r} (use YYYY-MM-DD)")
    return epoch


# ----------------------------------------------------------------- projects

def _expand_sources(raw) -> "list[Path]":
    """Expand each ``--source`` argument into concrete input files.

    A **directory** contributes its top-level supported files (pdf / md / txt); a
    **glob** (containing ``*``/``?``/``[``) contributes its matches; a plain **file**
    is taken as-is. Duplicates (by resolved path) are dropped; ``FileNotFoundError``
    is raised if an argument matches nothing.
    """
    files: "list[Path]" = []
    seen: set = set()

    def _add(path: Path) -> None:
        resolved = path.resolve()
        if path.is_file() and resolved not in seen:
            seen.add(resolved)
            files.append(path)

    for item in raw:
        text = str(item)
        if any(ch in text for ch in "*?["):
            matches = sorted(Path(m) for m in glob.glob(text))
            if not matches:
                raise FileNotFoundError(f"no files match: {text}")
            for match in matches:
                _add(match)
        elif Path(item).is_dir():
            found = sorted(p for p in Path(item).glob("*") if p.is_file() and is_supported(p))
            if not found:
                raise FileNotFoundError(f"no supported source files (pdf/md/txt) in directory: {item}")
            for path in found:
                _add(path)
        elif Path(item).is_file():
            _add(Path(item))
        else:
            raise FileNotFoundError(f"source not found: {item}")
    return files


def _resolve_source_specs(raw_sources, sources_dir: Path, repo: bool = False,
                          session: bool = False) -> "list[dict]":
    """Turn raw ``--source`` args into ``[{type, path}]`` manifest specs. **URLs**
    (and, with ``repo=True``, **directories**) are referenced in place; other local
    files/globs/scan-dirs are expanded and copied into ``sources_dir``. With
    ``session=True`` every argument is a transcript file copied in as a ``session``
    source (Path B memory tier), not a document."""
    if session:
        specs: "list[dict]" = []
        for src in _expand_sources([str(x) for x in raw_sources]):
            dest = sources_dir / src.name
            if src.resolve() != dest.resolve():
                sources_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
            specs.append({"type": "session", "path": f"sources/{src.name}"})
        return specs
    project_root = sources_dir.parent
    specs: "list[dict]" = []
    to_copy: list = []
    for item in raw_sources:
        text = str(item)
        if is_url(text):
            specs.append({"type": "web", "path": text})
        elif repo and Path(text).is_dir():
            resolved = Path(text).resolve()
            try:
                path = resolved.relative_to(project_root).as_posix()
            except ValueError:
                path = str(resolved)   # repo outside the project → absolute reference
            specs.append({"type": "code", "path": path})
        else:
            to_copy.append(item)
    for src in _expand_sources(to_copy):
        dest = sources_dir / src.name
        if src.resolve() != dest.resolve():
            sources_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        specs.append({"type": source_type(src), "path": f"sources/{src.name}"})
    return specs


def _cmd_init(args: argparse.Namespace) -> int:
    root: Path = args.dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / "openwiki.toml"
    if manifest.exists() and not args.force:
        print(f"error: {manifest} already exists (use --force to overwrite).", file=sys.stderr)
        return 2

    sources_dir = root / "sources"
    sources_dir.mkdir(exist_ok=True)
    try:
        specs = _resolve_source_specs(args.source or [], sources_dir,
                                      repo=getattr(args, "repo", False),
                                      session=getattr(args, "session", False))
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    sources: list[dict] = []
    seen: set = set()
    for spec in specs:
        if spec["path"] in seen:
            continue
        seen.add(spec["path"])
        sources.append(spec)

    name = args.name or root.name
    # A session source opts the project into Second Brain mode (Path B).
    has_session = any(s["type"] == "session" for s in sources)
    manifest.write_text(render_manifest(name=name, sources=sources, memory=has_session),
                        encoding="utf-8")

    gitignore = root / ".gitignore"
    if not gitignore.exists():     # memory/ (the Markdown view sleep writes) stays tracked; archives don't
        gitignore.write_text("output/\n.openwiki/\n*.cogx.tar.gz\n", encoding="utf-8")

    print(f"Initialized OpenWiki project '{name}' at {root}")
    print(f"  manifest -> {manifest}")
    if sources:
        print(f"  sources  -> {len(sources)} declared "
              f"({', '.join(s['type'] for s in sources)})")
    else:
        print(f"  add inputs under {sources_dir}/ and list them under [[sources]] in openwiki.toml")
    if getattr(args, "opencode", False):
        _scaffold_opencode_for(Project.load(root), force=args.force)
    print("  next: run `openwiki build` (or the individual ingest/build-wiki/index/graph-build stages)")
    if not getattr(args, "opencode", False):
        print("  tip: `openwiki opencode` adds a local OpenCode agent wired to this project")
    return 0


def _mcp_command() -> list:
    """The command a coding agent should spawn for the `openwiki` MCP server. Prefer
    the global `owiki` (portable — it discovers the project from its own folder);
    otherwise fall back to the exact interpreter running now (it has openwiki)."""
    if shutil.which("owiki"):
        return ["owiki", "mcp"]
    return [Path(sys.executable).as_posix(), "-m", "openwiki", "mcp"]


def _openwiki_command(portable: bool = True) -> str:
    """The base command that runs this OpenWiki from a shell — `owiki` when ``portable`` and on PATH,
    else the current interpreter (quoted; ``-m openwiki``), so a stale global `owiki` can't be picked up."""
    if portable and shutil.which("owiki"):
        return "owiki"
    return f'"{Path(sys.executable).as_posix()}" -m openwiki'


def _hook_command(event: str, project_root=None, portable: bool = True) -> str:
    """The shell command string a Claude Code hook runs for OpenWiki memory
    (``inject``/``capture``), optionally **bound** to a project (``--project``) — for hooks
    installed outside the project folder. ``portable`` prefers `owiki` on PATH; otherwise (and
    always with ``portable=False``) the current interpreter — pinning the hook to the exact
    OpenWiki that installed it (a stale `owiki` would fail on unknown args, and an argparse exit
    code 2 would *block* the user's prompt). Quoted — paths may contain spaces on Windows."""
    bind = f' --project "{Path(project_root).as_posix()}"' if project_root else ""
    return f"{_openwiki_command(portable)} hook {event}{bind}"


def _scaffold_opencode_for(project: Project, force: bool,
                           model: Optional[str] = None, host: Optional[str] = None) -> None:
    userconfig = UserConfig.load()
    chat = (model or project.setting("models", "chat", None)
            or userconfig.setting("models", "chat", None) or DEFAULT_CHAT)
    embed = (project.setting("models", "embed", None)
             or userconfig.setting("models", "embed", None) or DEFAULT_EMBED)
    host = (host or project.setting("models", "host", None)
            or userconfig.setting("models", "host", None) or DEFAULT_HOST)
    command = _mcp_command()
    written, skipped = scaffold_opencode(
        project.root, chat_model=chat, embed_model=embed, host=host,
        mcp_command=command, force=force,
    )
    for path in written:
        print(f"  wrote    {path.relative_to(project.root)}")
    for path in skipped:
        print(f"  skipped  {path.relative_to(project.root)}  (exists; --force to overwrite)")
    print(f"  agent 'openwiki' -> {chat} via `{' '.join(command)}` (MCP)")
    if not shutil.which("owiki"):
        print("  note: `owiki` is not on PATH; the MCP uses this Python. Install it globally "
              "(install-openwiki.ps1 / .sh) for a portable `owiki mcp`.", file=sys.stderr)


def _cmd_opencode(args: argparse.Namespace) -> int:
    project = getattr(args, "project_obj", None)
    if project is None:
        print("error: not inside an OpenWiki project (no openwiki.toml found). "
              "Run `openwiki init` first, or pass --project DIR.", file=sys.stderr)
        return 2
    print(f"Scaffolding OpenCode config into project '{project.name}' ({project.root})")
    _scaffold_opencode_for(project, force=args.force, model=args.model, host=args.host)
    print(f"\nDone. `cd \"{project.root}\"` and run `opencode` — the 'openwiki' agent "
          "will query this project on your local model.")
    return 0


def _cmd_claude_code(args: argparse.Namespace) -> int:
    project = getattr(args, "project_obj", None)
    if project is None:
        print("error: not inside an OpenWiki project (no openwiki.toml found). "
              "Run `openwiki init` first, or pass --project DIR.", file=sys.stderr)
        return 2
    userconfig = UserConfig.load()
    chat = (project.setting("models", "chat", None)
            or userconfig.setting("models", "chat", None) or DEFAULT_CHAT)
    embed = (project.setting("models", "embed", None)
             or userconfig.setting("models", "embed", None) or DEFAULT_EMBED)
    command = _mcp_command()
    hooks = getattr(args, "hooks", False)
    into = getattr(args, "into", None)
    if into is not None:
        if not hooks:
            print("error: --into installs the memory hooks — pass it together with --hooks.",
                  file=sys.stderr)
            return 2
        from .claude_code_template import install_hooks, write_session_restart_skill
        target = install_hooks(Path(into) / ".claude" / "settings.local.json",
                               _hook_command("inject", project.root, portable=False),
                               _hook_command("capture", project.root, portable=False),
                               _hook_command("resume", project.root, portable=False))
        skill = write_session_restart_skill(Path(into), _openwiki_command(portable=False),
                                            force=args.force)
        mode = "on" if project.memory_enabled else "OFF — enable [memory] to use them"
        print(f"Installed OpenWiki memory hooks → {target}\n"
              f"  bound to project '{project.name}' ({project.root}); Second Brain mode is {mode}\n"
              f"  UserPromptSubmit→inject, SessionEnd/PreCompact→capture, SessionStart→resume (the last "
              f"session handoff)\n"
              f"  skill /session-restart → {skill or 'kept (exists; --force to overwrite)'}\n"
              f"  Restart Claude Code in {Path(into).resolve()} (or review the hooks with /hooks) to activate.")
        return 0
    inject_cmd = _hook_command("inject") if hooks else ""
    capture_cmd = _hook_command("capture") if hooks else ""
    resume_cmd = _hook_command("resume") if hooks else ""
    print(f"Scaffolding Claude Code config into project '{project.name}' ({project.root})")
    written, skipped = scaffold_claude_code(
        project.root, chat_model=chat, embed_model=embed, mcp_command=command, force=args.force,
        inject_command=inject_cmd, capture_command=capture_cmd, resume_command=resume_cmd)
    for path in written:
        print(f"  wrote    {path.relative_to(project.root)}")
    for path in skipped:
        print(f"  skipped  {path.relative_to(project.root)}  (exists; --force to overwrite)")
    print(f"  MCP server 'openwiki' via `{' '.join(command)}`")
    if hooks:
        mode = "on" if project.memory_enabled else "OFF — enable [memory] to use them"
        print(f"  memory hooks: UserPromptSubmit→inject, SessionEnd/PreCompact→capture, "
              f"SessionStart→resume (`{inject_cmd}`); Second Brain mode is {mode}")
    if not shutil.which("owiki"):
        print("  note: `owiki` is not on PATH; the MCP uses this Python. Install it globally "
              "(install-openwiki.ps1 / .sh) for a portable `owiki mcp`.", file=sys.stderr)
    print(f"\nDone. `cd \"{project.root}\"` and run `claude` — the `openwiki_*` MCP tools "
          "and `/wiki-ask` / `/wiki-explore` commands query this project.")
    return 0


def _toml_quote(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _sample_texts(project: Project) -> list:
    """Text to sample for the ontology proposal: index chunks if present, else wiki pages."""
    index_json = project.index_dir / "index.json"
    if index_json.is_file():
        data = json.loads(index_json.read_text(encoding="utf-8"))
        return [c.get("text", "") for c in data.get("chunks", [])]
    return [p.read_text(encoding="utf-8") for p in sorted((project.wiki_dir / "pages").glob("*.md"))]


def _write_entity_types(project: Project, types: list) -> None:
    """Insert or replace ``[graph] entity_types`` in the manifest, preserving the rest."""
    path = project.root / MANIFEST
    text = path.read_text(encoding="utf-8")
    block = "entity_types = [\n" + "".join(f"  {_toml_quote(t)},\n" for t in types) + "]\n"
    if re.search(r"(?m)^entity_types\s*=\s*\[", text):
        text = re.sub(r"(?ms)^entity_types\s*=\s*\[.*?^\]\n", block, text, count=1)
    elif re.search(r"(?m)^entities\s*=", text):
        text = re.sub(r"(?m)^(entities\s*=.*\n)", r"\1" + block, text, count=1)
    else:
        text = text.rstrip() + "\n\n[graph]\nentities = true\n" + block
    path.write_text(text, encoding="utf-8")


def _cmd_ontology(args: argparse.Namespace) -> int:
    project: Optional[Project] = getattr(args, "project_obj", None)
    if project is None:
        print("error: not in an OpenWiki project — run `openwiki init` first.", file=sys.stderr)
        return 2
    texts = _sample_texts(project)
    if not texts:
        print("error: nothing to sample — build the wiki/index first (`openwiki build`).", file=sys.stderr)
        return 2

    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
    print(f"Proposing an ontology from {len(texts)} text sample(s) with {chat.name} …", file=sys.stderr)
    sample = sample_corpus(texts)
    items: list = []
    for attempt in range(3):   # the model is occasionally non-JSON; retry a couple of times
        items = propose_ontology(chat, sample, n_types=args.types)
        if items:
            break
        if attempt < 2:
            print(f"  (attempt {attempt + 1} returned nothing — retrying…)", file=sys.stderr)
    if not items:
        print("error: the model returned no usable ontology — try again or a different --model.", file=sys.stderr)
        return 2
    types = format_entity_types(items)

    print("# Proposed [graph] entity_types:")
    print("entity_types = [")
    for entry in types:
        print(f"  {_toml_quote(entry)},")
    print("]")

    if args.write:
        _write_entity_types(project, types)
        print(f"\n✓ written to {project.root / MANIFEST}", file=sys.stderr)
        print("  Next: ensure `entities = true`, then `openwiki build --only graph`.", file=sys.stderr)
    else:
        print("\n(Review, add under [graph] with `entities = true`, then `openwiki build --only graph`. "
              "Use --write to insert it automatically.)", file=sys.stderr)
    return 0


def _resolve_project(explicit) -> Optional[Project]:
    """Location-first (``--project`` > ``$OPENWIKI_PROJECT`` > discovery), then fall
    back to the registry's active project when not inside one."""
    project = Project.resolve(explicit)
    if project is None and explicit is None and not os.environ.get("OPENWIKI_PROJECT"):
        active = Registry.load().active_path()
        if active is not None and (active / MANIFEST).is_file():
            project = Project.load(active)
    return project


def _cmd_project(args: argparse.Namespace) -> int:
    action = args.project_cmd
    reg = Registry.load()

    if action == "list":
        projects = reg.projects()
        if not projects:
            print("(no registered projects — `openwiki project add`)")
            return 0
        active = reg.active()
        for name in sorted(projects):
            root = Path(projects[name])
            mark = "*" if name == active else " "
            note = "" if (root / MANIFEST).is_file() else "   (missing)"
            print(f" {mark} {name:<20} {root}{note}")
        return 0

    if action == "use":
        if not reg.use(args.name):
            print(f"error: no registered project '{args.name}' (see `openwiki project list`).", file=sys.stderr)
            return 2
        print(f"Active project → {args.name}")
        return 0

    if action == "add":
        if args.path is not None:
            root = Path(args.path).resolve()
        else:
            found = Project.find(Path.cwd())
            if found is None:
                print("error: not in a project and no PATH given.", file=sys.stderr)
                return 2
            root = found.root
        if not (root / MANIFEST).is_file():
            print(f"error: no {MANIFEST} in {root}.", file=sys.stderr)
            return 2
        name = args.name or Project.load(root).name
        reg.add(name, root)
        print(f"Registered '{name}' → {root}")
        return 0

    if action == "remove":
        if not reg.remove(args.name):
            print(f"error: no registered project '{args.name}'.", file=sys.stderr)
            return 2
        print(f"Unregistered '{args.name}'")
        return 0

    if action == "add-source":
        project: Optional[Project] = getattr(args, "project_obj", None)
        if project is None:
            print("error: not in an OpenWiki project — run `openwiki init` first.", file=sys.stderr)
            return 2
        sources_dir = project.root / "sources"
        sources_dir.mkdir(exist_ok=True)
        try:
            specs = _resolve_source_specs([args.path], sources_dir, repo=getattr(args, "repo", False),
                                          session=getattr(args, "session", False))
        except FileNotFoundError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        existing = {s.path for s in project.sources}
        added: list[str] = []
        for spec in specs:
            if spec["path"] in existing:
                print(f"note: already declared, skipping {spec['path']}", file=sys.stderr)
                continue
            existing.add(spec["path"])
            with (project.root / MANIFEST).open("a", encoding="utf-8") as fh:
                fh.write(f'\n[[sources]]\ntype = {_toml_quote(spec["type"])}\npath = {_toml_quote(spec["path"])}\n')
            added.append(spec["path"])
        if not added:
            print("Nothing added (all matches already declared).")
            return 0
        # Adding a session source opts the project into Second Brain mode (Path B).
        if any(s["type"] == "session" for s in specs) and not project.memory_enabled:
            mpath = project.root / MANIFEST
            text = mpath.read_text(encoding="utf-8")
            if "[memory]" in text:
                text = text.replace("enabled = false", "enabled = true", 1)
            else:
                text += "\n[memory]\nenabled = true\n"
            mpath.write_text(text, encoding="utf-8")
            print("note: enabled Second Brain mode ([memory] enabled = true).", file=sys.stderr)
        print(f"Added {len(added)} source(s) to '{project.name}': {', '.join(added)}")
        return 0

    return 1


def _entity_chat(model: str, host: str) -> OllamaChat:
    """A near-deterministic chat model for entity extraction: greedy decoding
    (``temperature=0``) + a fixed ``seed``. Extraction is one free-form call per
    page, so sampling otherwise makes the entity set swing wildly run to run
    (identical pages once yielded 1053 entities, then 510). Greedy decoding removes
    that variance — the entity *count* and the bulk of the set become stable — with
    only minor residual flicker on borderline entities from GPU floating-point
    non-determinism (which no prompt/param can fully eliminate).

    ``num_predict`` caps the output: greedy decoding can fall into a repetition loop
    on some dense pages and generate until the timeout (dropping the page with no
    entities); the cap stops that in seconds. An entity list needs far fewer tokens
    than this bound. ``timeout`` is a generous backstop."""
    return OllamaChat(model=model, host=host, temperature=0.0, timeout=600.0,
                      options={"seed": 0, "num_predict": 4096})


def _entity_retry_chat(model: str, host: str) -> OllamaChat:
    """Fallback model for the retry-on-empty path: a *sampled* chat (temperature
    0.6) so it takes a different decoding path than the greedy primary and escapes
    the repetition loop that made a page yield nothing. A fixed seed keeps the retry
    reproducible; only pages the greedy pass dropped ever reach it, so the bulk of
    extraction stays deterministic."""
    return OllamaChat(model=model, host=host, temperature=0.6, timeout=600.0,
                      options={"seed": 1, "num_predict": 4096})


def _code_cochanges(wiki, repos) -> list:
    """``CO_CHANGED`` edges from the git history of each code source (a repository directory) — v0.112."""
    from .graph.cochange import cochange_edges
    pages = [(p.slug, p.title) for p in wiki.pages]
    edges: dict = {}
    for repo in repos:
        if Path(str(repo)).is_dir():
            for e in cochange_edges(pages, repo):
                edges[(e[0], e[1])] = e
    return list(edges.values())


def _corpus_references(project, sources, doc, wiki, multi, labels: bool = True):
    """Cross-reference edges for the corpus: single-source direct, else per-source
    (each resolved within its own page span via the retained per-source IR). With
    ``labels`` (default) each edge carries its citation phrases — linked inline (ADR-28)."""
    if not multi:
        return extract_references(doc, wiki, labels=labels)
    metas = []
    start = 0
    for src in sources:
        per = project.parsed_dir / f"{source_stem(src)}.json"
        if not per.is_file():
            print(f"note: {per.name} missing — skipping cross-references "
                  f"(re-run `openwiki build --only ingest,graph`).", file=sys.stderr)
            return None
        parsed = _load_parsed(per)
        metas.append({"start": start, "count": len(parsed.pages),
                      "printed_offset": detect_page_offset(parsed)})
        start += len(parsed.pages)
    return extract_references_multi(doc, wiki, metas, labels=labels)


def _sum_llm(events) -> dict:
    """Sum the chat+embed calls + token counts over a metrics-event slice — a build
    stage's LLM spend (from the observability collector). ``{}`` when the stage made
    no model calls (ingest/wiki)."""
    spend = runlog.llm_spend(events)
    return {k: spend[k] for k in ("calls", "prompt_tokens", "eval_tokens")} if spend else {}


def _stage_start():
    """Start a build-stage meter: (wall-clock t0, metrics-collector sequence)."""
    from . import metrics
    return time.perf_counter(), metrics.COLLECTOR.seq


def _finish_stage(state, stage, fingerprint, output, stats, meter) -> None:
    """Record a build stage with its wall time + LLM token spend (the collector delta
    since the stage began) and persist — pipeline/build observability."""
    from . import metrics
    t0, seq0 = meter
    duration = time.perf_counter() - t0
    llm = _sum_llm(metrics.COLLECTOR.since(seq0))
    state.record(stage, fingerprint, output, stats, duration_s=duration, llm=llm)
    state.save()


def _cmd_build(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO if getattr(args, "verbose", False) else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    project: Optional[Project] = getattr(args, "project_obj", None)
    if project is None:
        print("error: not in an OpenWiki project — run `openwiki init` first.", file=sys.stderr)
        return 2

    sources = project.source_paths()               # document sources (session sources are separate)
    if not sources:
        if project.session_sources():
            print("error: only session sources declared — add a document [[sources]] too "
                  "(the memory tier anchors on the document graph).", file=sys.stderr)
        else:
            print("error: no [[sources]] declared in openwiki.toml.", file=sys.stderr)
        return 2
    missing = [s for s in sources if not source_exists(s)]
    if missing:
        for s in missing:
            print(f"error: source not found: {s}", file=sys.stderr)
        return 2
    multi = len(sources) > 1

    only: Optional[set] = None
    if args.only:
        only = {s.strip() for s in args.only.split(",") if s.strip()}
        unknown = only - set(STAGES)
        if unknown:
            print(f"error: unknown stage(s): {', '.join(sorted(unknown))} "
                  f"(choose from {', '.join(STAGES)}).", file=sys.stderr)
            return 2

    build = project.section("build")
    models = project.section("models")
    gcfg = project.section("graph")
    split = int(build.get("split_level", 2))
    tables = bool(build.get("tables", True))
    host = models.get("host", DEFAULT_HOST)
    parsed_path = project.parsed_dir / ("_corpus.json" if multi else f"{source_stem(sources[0])}.json")

    fps = compute_fingerprints(project, sources)
    exists = {
        "ingest": parsed_path.is_file(),
        "wiki": (project.wiki_dir / "wiki.json").is_file(),
        "index": (project.index_dir / "index.json").is_file(),
        "graph": project.graph_path.exists(),
        "memory": project.graph_path.exists(),   # the remembered tier lives inside the graph
    }
    state = BuildState.load(project)
    todo = stale_stages(state, fps, exists, only=only, force=args.force)

    print(f"build '{project.name}' — {len(sources)} source(s)", file=sys.stderr)
    for stage in STAGES:
        if only is not None and stage not in only:
            continue
        print(f"  [{'run ' if stage in todo else 'skip'}] {stage}", file=sys.stderr)
    if not todo:
        print("Everything up to date.", file=sys.stderr)
        return 0

    if ({"wiki", "index", "graph"} & set(todo)) and "ingest" not in todo and not parsed_path.is_file():
        print(f"error: {parsed_path.name} missing — run `openwiki build` (or include ingest) first.",
              file=sys.stderr)
        return 2

    doc = None

    def _doc():
        nonlocal doc
        if doc is None:
            doc = _load_parsed(parsed_path)
        return doc

    if "ingest" in todo:
        _meter = _stage_start()
        project.parsed_dir.mkdir(parents=True, exist_ok=True)
        parsed_docs = []
        synth = build.get("synthesize_outline", True)
        for src in sources:
            parsed = parse_source(src, extract_tables=tables)
            if synth and not parsed.outline:   # no PDF bookmarks → derive section pages from headings
                parsed.outline = synthesize_outline(parsed)
            if multi:  # keep each source's IR so per-source offsets survive caching
                (project.parsed_dir / f"{source_stem(src)}.json").write_text(
                    json.dumps(parsed.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            parsed_docs.append(parsed)
        doc = combine_documents(parsed_docs, [source_stem(s) for s in sources], title=project.name)
        parsed_path.write_text(
            json.dumps(doc.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        _finish_stage(state, "ingest", fps["ingest"], parsed_path,
                      {"pages": len(doc.pages), "sources": len(sources)}, _meter)
        print(f"  ingest → {len(sources)} source(s), {len(doc.pages)} page(s) → {parsed_path}",
              file=sys.stderr)

    if "wiki" in todo:
        _meter = _stage_start()
        wiki = WikiBuilder(split_level=split).build(_doc())
        write_wiki(wiki, project.wiki_dir, include_tables=tables)
        _finish_stage(state, "wiki", fps["wiki"], project.wiki_dir, {"pages": len(wiki.pages)}, _meter)
        print(f"  wiki → {len(wiki.pages)} page(s) → {project.wiki_dir}", file=sys.stderr)

    index = None
    if "index" in todo:
        _meter = _stage_start()
        embedder = OllamaEmbedder(model=models.get("embed", DEFAULT_EMBED), host=host)
        wiki = WikiBuilder(split_level=split).build(_doc())
        index = SemanticIndex.build(
            wiki, embedder,
            size_words=int(build.get("chunk_size", 180)),
            overlap_words=int(build.get("overlap", 30)),
        )
        index.save(project.index_dir)
        _finish_stage(state, "index", fps["index"], project.index_dir,
                      {"chunks": len(index.chunks), "dim": int(index.embeddings.shape[1])}, _meter)
        print(f"  index → {len(index.chunks)} chunk(s) → {project.index_dir}", file=sys.stderr)

    if "graph" in todo:
        _meter = _stage_start()
        if index is None:
            if not (project.index_dir / "index.json").is_file():
                print("error: graph needs an index — run `openwiki build index` first.", file=sys.stderr)
                return 2
            index = SemanticIndex.load(project.index_dir)
        wiki = WikiBuilder(split_level=split).build(_doc())
        references = (_corpus_references(project, sources, _doc(), wiki, multi)
                     if gcfg.get("references", True) else None)
        entities = None
        relations = None
        want_relations = bool(gcfg.get("relations", False))
        want_resolve = bool(gcfg.get("resolve_entities", False))
        if gcfg.get("entities", False) or want_relations or want_resolve:
            model = models.get("chat", DEFAULT_CHAT)
            print("  graph: extracting entities (one LLM call per page) …", file=sys.stderr)
            entities = extract_entities(wiki, _entity_chat(model, host),
                                        types=gcfg.get("entity_types"),
                                        max_chars=int(gcfg.get("entity_max_chars", 8000)),
                                        retry_chat=_entity_retry_chat(model, host))
            if want_resolve:
                print("  graph: resolving entities (embedding candidates + LLM verify) …",
                      file=sys.stderr)
                entities, _n = resolve_entities(entities, index.embedder, _entity_chat(model, host))
            if want_relations:
                print("  graph: extracting relations (one LLM call per entity-rich page) …",
                      file=sys.stderr)
                relations = extract_relations(wiki, entities, _entity_chat(model, host),
                                              max_chars=int(gcfg.get("entity_max_chars", 8000)))
        cochanges = (_code_cochanges(wiki, [s for s in sources if source_type(s) == "code"])
                     if gcfg.get("cochange", True) else None)
        stats = build_graph(wiki, index, project.graph_path,
                            similar_k=int(gcfg.get("similar_k", 6)),
                            references=references, entities=entities, relations=relations, cochanges=cochanges)
        graph_stats = {"pages": stats["pages"], "chunks": stats["chunks"],
                       "similar_to": stats["similar_edges"], "references": stats["reference_edges"]}
        if stats.get("cochange_edges"):
            graph_stats["co_changed"] = stats["cochange_edges"]
        if want_relations:
            graph_stats["relations"] = stats["relation_edges"]
        _finish_stage(state, "graph", fps["graph"], project.graph_path, graph_stats, _meter)
        print(f"  graph → {stats['pages']} page(s) / {stats['chunks']} chunk(s) → {project.graph_path}",
              file=sys.stderr)

    if "memory" in todo:
        _meter = _stage_start()
        session_paths = project.session_paths()
        if not project.memory_enabled or not session_paths:
            if session_paths and not project.memory_enabled:
                print("  memory: skipped — [memory] enabled = false (Wiki mode)", file=sys.stderr)
            _finish_stage(state, "memory", fps["memory"], project.graph_path,
                          {"remembered": 0, "sessions": len(session_paths)}, _meter)
        elif not project.graph_path.exists():
            print("error: memory stage needs a graph — build the graph first.", file=sys.stderr)
            return 2
        else:
            if index is None:
                if not (project.index_dir / "index.json").is_file():
                    print("error: memory stage needs an index (for the embedder).", file=sys.stderr)
                    return 2
                index = SemanticIndex.load(project.index_dir)
            if isinstance(index.embedder, OllamaEmbedder):
                index.embedder.host = host.rstrip("/")
            graph = _open_graph(project.graph_path, writable=True)
            if graph is None or not getattr(graph, "writable", False):
                print("error: could not open the graph writable for the memory stage "
                      "(stop `serve`/`chat` first).", file=sys.stderr)
                if graph is not None:
                    graph.close()
                return 2
            chat = OllamaChat(model=models.get("chat", DEFAULT_CHAT), host=host, temperature=0.2)
            coexist = _coexist_check(models.get("chat", DEFAULT_CHAT), host)
            resolve = _attribute_resolver(models.get("chat", DEFAULT_CHAT), host)
            total = 0
            try:
                print(f"  memory: capturing {len(session_paths)} session(s) with {chat.name} …",
                      file=sys.stderr)
                for spath in session_paths:
                    sid = Path(spath).stem
                    rep: dict = {}
                    facts, dropped = capture_session_detailed(
                        chat, Path(spath).read_text(encoding="utf-8"), session_date=session_date_of(sid),
                        report=rep)
                    if dropped:
                        print(f"    · '{sid}': {len(dropped)} instruction-like fact(s) scrubbed",
                              file=sys.stderr)
                    if rep.get("redacted"):
                        print(f"    · '{sid}': {rep['redacted']} credential(s) redacted before capture",
                              file=sys.stderr)
                    res = graph.remember(sid, facts, index.embedder, coexist=coexist, resolve=resolve,
                                         authority=_world_authority(project))
                    total += res["added"]
                    print(f"    · '{sid}' → {res['added']} new, {res['duplicates']} dup "
                          f"({res['facts']} captured)", file=sys.stderr)
            finally:
                graph.close()
            _finish_stage(state, "memory", fps["memory"], project.graph_path,
                          {"remembered": total, "sessions": len(session_paths)}, _meter)
            print(f"  memory → {total} new fact(s) from {len(session_paths)} session(s) "
                  f"→ {project.graph_path}", file=sys.stderr)

    print(f"Built project '{project.name}'.")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    project: Optional[Project] = getattr(args, "project_obj", None)
    if project is None:
        print("error: not in an OpenWiki project — run `openwiki init` first.", file=sys.stderr)
        return 2

    sources = project.source_paths()
    print(f"Project: {project.name}")
    print(f"  root   : {project.root}")
    if project.description:
        print(f"  about  : {project.description}")
    print(f"  models : embed={project.setting('models', 'embed', 'bge-m3')}  "
          f"chat={project.setting('models', 'chat', DEFAULT_CHAT)}  "
          f"host={project.setting('models', 'host', DEFAULT_HOST)}")
    print(f"  build  : split_level={project.setting('build', 'split_level', 2)}  "
          f"chunk={project.setting('build', 'chunk_size', 180)}w/"
          f"{project.setting('build', 'overlap', 30)}w  "
          f"entities={project.setting('graph', 'entities', False)}")
    print(f"  memory : {'Second Brain (enabled)' if project.memory_enabled else 'Wiki (disabled)'}")
    if project.memory_enabled:
        from .graph.journal import journal_path, pending_journal, read_staged, staged_path
        queued, staged = pending_journal(journal_path(project.graph_path)), len(read_staged(staged_path(project.graph_path)))
        if queued or staged or project.approve_writes:
            print(f"           {queued} write(s) queued for the next fold"
                  + (f" · {staged} awaiting approval (`openwiki memory pending`)" if staged or project.approve_writes
                     else ""))
    print("  sources:")
    for src in sources:
        if is_url(src):                      # a URL stays a str; it is fetched at build time, not checked here
            print(f"    url      {src}")
            continue
        rel = src.relative_to(project.root) if src.is_relative_to(project.root) else src
        print(f"    {'ok     ' if source_exists(src) else 'MISSING'}  {rel}")   # a code repo is a directory
    if not sources:
        print("    (none — add [[sources]] to openwiki.toml)")
    session_paths = project.session_paths()
    if session_paths:
        print("  sessions:")
        for spath in session_paths:
            p = Path(spath)
            rel = p.relative_to(project.root) if p.is_relative_to(project.root) else p
            print(f"    {'ok     ' if p.is_file() else 'MISSING'}  {rel}")

    fps = compute_fingerprints(project, sources) if sources else {}
    stem = sources[0].stem if sources else ""
    exists = {
        "ingest": (project.parsed_dir / f"{stem}.json").is_file() if sources else False,
        "wiki": (project.wiki_dir / "wiki.json").is_file(),
        "index": (project.index_dir / "index.json").is_file(),
        "graph": project.graph_path.exists(),
        "memory": project.graph_path.exists(),
    }
    state = BuildState.load(project)
    print("  stages :")
    for stage in STAGES:
        rec = state.get(stage)
        if not exists.get(stage):
            label = "missing"
        elif not sources or state.fingerprint(stage) != fps.get(stage):
            label = "stale"
        else:
            label = "up to date"
        stats = rec.get("stats", {})
        extra = ("  " + json.dumps(stats, ensure_ascii=False)) if stats else ""
        meta = []
        if rec.get("duration_s") is not None:
            meta.append(f"{rec['duration_s']:.2f}s")
        llm = rec.get("llm") or {}
        if llm.get("calls"):
            meta.append(f"{llm['calls']} call(s), {llm.get('eval_tokens', 0)} tok")
        metastr = ("  [" + " · ".join(meta) + "]") if meta else ""
        print(f"    {stage:<7} {label:<11}{metastr}{extra}")
    _print_runs(project)
    from .handoff import HANDOFF_DIR, HANDOFF_MD, load_handoff, next_query
    handoff = load_handoff(project.root / HANDOFF_DIR)
    if handoff:
        sid = (handoff.get("session") or {}).get("id", "")
        nxt = next_query(handoff.get("note") or {})
        print(f"  handoff: {format_date(handoff.get('created_at'))}"
              + (f" (session {sid[:8]})" if sid else "") + f" → {project.root / HANDOFF_DIR / HANDOFF_MD}"
              + (f"\n           next: {nxt[:110]}" if nxt else ""))
    return 0


def _apply_project(args: argparse.Namespace, project: Optional[Project],
                   userconfig: Optional[UserConfig] = None) -> None:
    """Fill unset (``None``) path/model/host/split-level args by precedence:
    ``flag > project manifest > ~/.openwiki/config.toml > built-in default``.

    Explicit flags (non-``None``) always win. With no project, the historical
    ``./output`` defaults apply, so behaviour is unchanged outside a project.
    """
    cmd = args.command

    def path(attr: str, proj_dir: Optional[Path], legacy: Path) -> None:
        if hasattr(args, attr) and getattr(args, attr) is None:
            setattr(args, attr, proj_dir if project is not None else legacy)

    def val(attr: str, section: str, key: str, default) -> None:
        if hasattr(args, attr) and getattr(args, attr) is None:
            chosen = project.setting(section, key, None) if project is not None else None
            if chosen is None and userconfig is not None:
                chosen = userconfig.setting(section, key, None)
            setattr(args, attr, chosen if chosen is not None else default)

    p = project
    if cmd == "ingest":
        path("out", p.out_dir if p else None, Path("output"))
    elif cmd == "build-wiki":
        path("out", p.wiki_dir if p else None, Path("output") / "wiki")
        val("split_level", "build", "split_level", 2)
    elif cmd == "index":
        path("out", p.index_dir if p else None, Path("output") / "index")
        val("split_level", "build", "split_level", 2)
        val("model", "models", "embed", DEFAULT_EMBED)
        val("host", "models", "host", DEFAULT_HOST)
        val("chunk_size", "build", "chunk_size", 180)
        val("overlap", "build", "overlap", 30)
    elif cmd == "search":
        path("index", p.index_dir if p else None, Path("output") / "index")
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "eval":
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "ask":
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "chat":
        path("wiki", p.wiki_dir if p else None, Path("output") / "wiki")
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "serve":
        path("wiki", p.wiki_dir if p else None, Path("output") / "wiki")
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
        val("port", "serve", "port", 8000)
        val("bind", "serve", "bind", "127.0.0.1")
    elif cmd == "mcp":
        path("wiki", p.wiki_dir if p else None, Path("output") / "wiki")
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "ontology":
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "backfill":
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "references":
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("split_level", "build", "split_level", 2)
    elif cmd == "graph-build":
        path("out", p.graph_path if p else None, Path("output") / "graph")
        path("index", p.index_dir if p else None, Path("output") / "index")
        val("split_level", "build", "split_level", 2)
        val("similar_k", "graph", "similar_k", 6)
        val("entity_model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "communities":
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "decay":
        path("graph", p.graph_path if p else None, Path("output") / "graph")
    elif cmd == "consolidate":
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "memory":
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        path("index", p.index_dir if p else None, Path("output") / "index")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "sleep":
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        path("index", p.index_dir if p else None, Path("output") / "index")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "remember":
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "recall":
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "context":
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "analyze":
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("graph", p.graph_path if p else None, Path("output") / "graph")
    elif cmd == "cochange":
        path("graph", p.graph_path if p else None, Path("output") / "graph")
    elif cmd == "world":                    # the graph holds the facts sensors govern; ollama sensors use the host
        path("graph", p.graph_path if p else None, Path("output") / "graph")
        path("index", p.index_dir if p else None, Path("output") / "index")
        path("wiki", p.wiki_dir if p else None, Path("output") / "wiki")       # propose reads its pages (C2.4)
        val("host", "models", "host", DEFAULT_HOST)
    elif cmd == "sessions":                 # lessons: the chat model phrases them, the index embeds them
        path("index", p.index_dir if p else None, Path("output") / "index")
        val("model", "models", "chat", DEFAULT_CHAT)
        val("host", "models", "host", DEFAULT_HOST)


RUNS_DAYS = 7   # `status`'s window over the run log
DEFAULT_REPLAY_LAG_H = 6.0     # --replay's capture lag (path-b-memory §13.32, §13.36)


def iso_date(t) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def _print_runs(project: Project) -> None:
    """``status``'s runs section: per run name over the last ``RUNS_DAYS`` days — how often, the median and p95
    duration, failures, model spend, and the last run (track O, O.3)."""
    now = time.time()
    summary = runlog.summarize(runlog.read_runs(project.state_dir, since=now - RUNS_DAYS * 86400))
    if not summary:
        return
    print(f"  runs   : last {RUNS_DAYS} days ({runlog.runs_path(project.state_dir)})")
    width = max(len(s["name"]) for s in summary)
    for s in summary:
        last = s["last"]
        parts = [f"{s['count']:>4}×", f"p50 {runlog.format_duration(s['p50_s'])}",
                 f"p95 {runlog.format_duration(s['p95_s'])}"]
        if s["failures"]:
            parts.append(f"{s['failures']} failed")
        if s["calls"]:
            parts.append(f"{s['calls']} model call(s), {s['eval_tokens']:,} tok out")
        parts.append(f"last {runlog.format_age(now - last['t'])} ago: {last['outcome']}")
        print(f"    {s['name']:<{width}}  " + " · ".join(parts))


def _cmd_ingest(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    doc = parse_source(
        args.pdf,
        extract_tables=not args.no_tables,
        extract_images=args.images,
        image_dir=(out_dir / "images") if args.images else None,
        max_pages=args.max_pages,
    )

    stem = source_stem(args.pdf)
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    json_path.write_text(
        json.dumps(doc.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path.write_text(
        doc.to_markdown(include_tables=not args.no_tables), encoding="utf-8"
    )

    n_tables = sum(len(p.tables) for p in doc.pages)
    n_images = sum(len(p.images) for p in doc.pages)
    print(f"Parsed {len(doc.pages)} page(s) from {args.pdf}")
    print(f"  outline entries : {len(doc.outline)}")
    print(f"  tables extracted: {n_tables}")
    if args.images:
        print(f"  images extracted: {n_images}")
    print(f"  JSON     -> {json_path}")
    print(f"  Markdown -> {md_path}")
    return 0


def _cmd_build_wiki(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )

    source: Path = args.source
    if source.suffix.lower() == ".json":
        data = json.loads(source.read_text(encoding="utf-8"))
        doc = ParsedDocument.from_dict(data)
    else:
        doc = parse_source(
            source,
            extract_tables=not args.no_tables,
            extract_images=args.images,
            image_dir=(args.out.parent / "images") if args.images else None,
        )

    wiki = WikiBuilder(split_level=args.split_level).build(doc)
    write_wiki(wiki, args.out, include_tables=not args.no_tables)

    print(f"Built wiki: {len(wiki.pages)} page(s) from {source.name}")
    print(f"  split level : {args.split_level}")
    print(f"  top-level   : {len(wiki.root_pages)}")
    print(f"  index    -> {args.out / 'index.md'}")
    print(f"  manifest -> {args.out / 'wiki.json'}")
    print(f"  pages    -> {args.out / 'pages'}")
    return 0


def _load_parsed(source: Path, extract_tables: bool = False) -> ParsedDocument:
    """Load a ParsedDocument from a `.json` (fast) or by parsing a PDF."""
    if source.suffix.lower() == ".json":
        return ParsedDocument.from_dict(json.loads(source.read_text(encoding="utf-8")))
    return parse_source(source, extract_tables=extract_tables)


def _cmd_index(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    doc = _load_parsed(args.source)
    wiki = WikiBuilder(split_level=args.split_level).build(doc)
    embedder = OllamaEmbedder(model=args.model, host=args.host)
    index = SemanticIndex.build(
        wiki, embedder, size_words=args.chunk_size, overlap_words=args.overlap
    )
    index.save(args.out)
    print(f"Indexed {len(index.chunks)} chunk(s) from {len(wiki.pages)} wiki page(s)")
    print(f"  model  : {index.model_name}  (dim {index.embeddings.shape[1]})")
    print(f"  chunks : {args.chunk_size}w / {args.overlap}w overlap")
    print(f"  index -> {args.out}")
    return 0


def _snippet(text: str, limit: int = 240) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _cmd_search(args: argparse.Namespace) -> int:
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    results = index.search(args.query, k=args.top_k)
    if not results:
        print("No results.")
        return 0
    print(f'Query: "{args.query}"   (model: {index.model_name})\n')
    for rank, result in enumerate(results, start=1):
        body = result.text if args.full else _snippet(result.text)
        print(
            f"{rank}. [{result.score:.3f}] {result.page_title}"
            f"  ·  PDF p.{result.pdf_page_start}–{result.pdf_page_end}"
        )
        print(f"    pages/{result.page_slug}.md   ({result.chunk_id})")
        print(f"    {body}\n")
    return 0


def _resolve_eval_set(spec, project: Optional[Project]) -> Path:
    """Resolve the ``--eval-set`` argument to a path.

    An explicit path (absolute, or relative to the CWD) that exists is honored as
    given; otherwise a bare/relative name is resolved against the project root —
    matching the web UI's ``WikiWebApp.eval_set_path``. Default (no ``--eval-set``):
    ``<project>/eval.jsonl`` (or ``./eval.jsonl`` with no project). A path that
    resolves to nothing is returned unchanged so the caller can report it.
    """
    root = project.root if project is not None else Path.cwd()
    if spec is None:
        return root / "eval.jsonl"
    spec = Path(spec)
    if spec.is_file() or spec.is_absolute():
        return spec
    return root / spec


def _cmd_eval(args: argparse.Namespace) -> int:
    project = getattr(args, "project_obj", None)
    if getattr(args, "guards", None) is not None:
        return _guards_eval(args, project)
    if getattr(args, "locomo", None) is not None:
        return _locomo_eval(args)
    if getattr(args, "cross_session", False):
        return _cross_session_eval(args, project)
    if getattr(args, "replay", None):
        return _replay_eval(args, project)
    path = _resolve_eval_set(args.eval_set, project)
    if not path.is_file():
        print(f"error: eval set not found: {path}\n"
              '  create a JSONL of {"question": "...", "pages": ["slug", ...]} lines.',
              file=sys.stderr)
        return 2
    items = load_eval_set(path)
    if not items:
        print(f"error: eval set is empty: {path}", file=sys.stderr)
        return 2
    if getattr(args, "global_search", False):
        return _global_eval(items, path, args)
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (run `openwiki index` first).", file=sys.stderr)
        return 2

    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    top_k, expand_k = args.top_k, args.expand_k
    budget = top_k + expand_k

    graph = None if args.no_graph else _open_graph(args.graph, writable=False)
    rag_fn, graphrag_fn = make_retrievers(index, graph, top_k, expand_k)

    print(f"Eval: {path}  ({len(items)} questions)   k={budget}  (top_k={top_k} + expand_k={expand_k})",
          file=sys.stderr)
    reports = [("RAG (semantic)", evaluate(items, rag_fn, budget))]
    if graphrag_fn is not None:
        reports.append(("GraphRAG", evaluate(items, graphrag_fn, budget)))
    if getattr(args, "hybrid", False):
        from .eval import hybrid_pages
        reports.append(("Hybrid (BM25)",
                        evaluate(items, lambda q: hybrid_pages(index, q, budget), budget)))
    if getattr(args, "rerank", False):
        from .eval import reranking_retriever
        model = args.model or (project.setting("models", "chat", DEFAULT_CHAT) if project else DEFAULT_CHAT)
        pool = getattr(args, "rerank_pool", 20)
        print(f"  + re-ranking a pool of {pool} with {model} (one call/question) …", file=sys.stderr)
        rerank_fn = reranking_retriever(index, OllamaChat(model=model, host=args.host, temperature=0.0),
                                        budget, pool=pool)
        reports.append(("RAG+Rerank", evaluate(items, rerank_fn, budget)))

    print(f"\n{'retriever':<18}{'MRR':>8}{'hit@k':>9}{'recall@k':>10}")
    print("-" * 45)
    for name, report in reports:
        print(f"{name:<18}{report.mrr:>8.3f}{report.hit_rate:>8.1%} {report.recall:>9.1%}")

    if args.misses:
        # misses of the strongest retriever we ran
        name, report = reports[-1]
        misses = report.misses
        print(f"\n{len(misses)} miss(es) for {name} (no expected page in top-{budget}):")
        for r in misses:
            print(f"  · {r.question}")
            print(f"      expected {r.expected}  ·  got {r.ranked[:budget]}")

    if args.answers:
        if graph is None:
            print("\n(--answers needs a graph for the GraphRAG comparison)", file=sys.stderr)
        else:
            _answer_eval(items, index, graph, args, top_k, expand_k)

    if graph is not None:
        graph.close()
    return 0


def _global_eval(items, path, args: argparse.Namespace) -> int:
    """Thematic eval of global search: generate a global answer per question and score its
    community citations against the ground-truth communities (those covering an expected
    page). With --judge, also compare Global vs plain-RAG answers."""
    graph = _open_graph(args.graph, writable=False)
    if graph is None or not graph.has_communities():
        print("error: no communities in the graph. Run `openwiki communities` first.", file=sys.stderr)
        if graph is not None:
            graph.close()
        return 2
    comms = graph.communities()                                  # size-desc; marker = i+1
    members = graph.community_members()                          # {id: [slug]}
    member_by_marker = {i + 1: set(members.get(c["id"], [])) for i, c in enumerate(comms)}
    community_pairs = [(c["label"], c["summary"]) for c in comms]

    index = None
    if args.judge:
        if (args.index / "index.json").is_file():
            index = SemanticIndex.load(args.index)
            if isinstance(index.embedder, OllamaEmbedder):
                index.embedder.host = args.host.rstrip("/")
        else:
            print("(--judge needs an index for the RAG comparison; skipping judge)", file=sys.stderr)
    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
    judge = OllamaChat(model=args.model, host=args.host, temperature=0.0) if (args.judge and index) else None

    subset = items[: args.limit] if args.limit else items
    print(f"Global eval: {path.name}  ({len(subset)} thematic questions, {len(comms)} communities) "
          f"— generating answers with {chat.name}{' + judge' if judge else ''} …", file=sys.stderr)
    result = run_global_eval(subset, community_pairs, member_by_marker, chat, index=index, judge=judge,
                             on_progress=lambda done, total: print(f"  {done}/{total} done", file=sys.stderr))
    graph.close()

    g = result["grounding"]
    print(f"\nGlobal search — community grounding   [{result['questions']} questions]")
    print(f"  cite-hit {g['cite_hit']:.1%}   ·   community-recall {g['recall']:.1%}   "
          f"·   community-precision {g['precision']:.1%}")
    if result["judged"]:
        t = result["tally"]
        print(f"\nLLM judge (Global vs RAG, position-balanced):  "
              f"Global {t['Global']}  ·  RAG {t['RAG']}  ·  tie {t['tie']}")
    return 0


def _answer_eval(items, index, graph, args, top_k: int, expand_k: int) -> None:
    """Generate RAG vs GraphRAG *answers* for the eval set and report answer quality:
    objective citation grounding (did the answer cite a ground-truth page?) and, with
    ``--judge``, an LLM's pairwise verdict (position-balanced across questions)."""
    from .eval import run_answer_eval

    subset = items[: args.limit] if args.limit else items
    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
    judge = OllamaChat(model=args.model, host=args.host, temperature=0.0) if args.judge else None
    print(f"\nGenerating answers for {len(subset)} question(s) "
          f"(RAG + GraphRAG{' + judge' if judge else ''}) — slow …", file=sys.stderr)

    result = run_answer_eval(subset, index, graph, chat, top_k, expand_k, judge=judge,
                             on_progress=lambda done, total: print(f"  {done}/{total} done", file=sys.stderr))
    g = result["grounding"]
    print(f"\nAnswer grounding — cited a ground-truth page   [{result['questions']} questions]")
    print(f"{'retriever':<18}{'cite-hit':>10}{'exp-recall':>12}")
    print("-" * 40)
    for name in ("RAG", "GraphRAG"):
        print(f"{name:<18}{g[name]['cite_hit']:>9.1%}{g[name]['expected_recall']:>11.1%}")
    if result["judged"]:
        t = result["tally"]
        print(f"\nLLM judge (position-balanced):  GraphRAG {t['GraphRAG']}  ·  "
              f"RAG {t['RAG']}  ·  tie {t['tie']}")


def _build_stub_graph(tmp_dir: Path, embedder) -> Path:
    """A minimal throwaway Kuzu graph (one stub page) so the cross-session eval has the
    memory schema without touching — or depending on — the project's real graph."""
    from .graph import GraphBuilder
    from .wiki import Wiki, WikiPage

    page = WikiPage(slug="000-stub", title="stub", level=1, order=0,
                    pdf_page_start=1, pdf_page_end=1, text="stub")
    wiki = Wiki(title="stub", pages=[page], source="stub", split_level=1)
    index = SemanticIndex.build(wiki, embedder, size_words=50, overlap_words=10)
    gpath = tmp_dir / "graph"
    GraphBuilder(gpath).build(wiki, index)
    return gpath


def _locomo_eval(args: argparse.Namespace) -> int:
    """LoCoMo (Path B++ / P2): the public long-conversation memory benchmark — each conversation's
    sessions captured + remembered into its own graph (as in production: B7 dates, B9, coexistence),
    each question answered from the assembled recall, scored by token F1 + an LLM judge (J)."""
    from .locomo import CATEGORIES, load_locomo, run_locomo

    if not args.locomo.is_file():
        print(f"error: LoCoMo data not found: {args.locomo} (download locomo10.json from "
              f"github.com/snap-research/locomo).", file=sys.stderr)
        return 2
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (needed for the embedder).", file=sys.stderr)
        return 2
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    convs = load_locomo(args.locomo)[: args.conversations or None]
    cats = [int(c) for c in args.categories.split(",")] if args.categories else None
    work = args.work or Path("locomo-work")
    stub = work / "_stub"

    def open_graph(path: Path):
        if not path.exists():                  # a fresh memory graph (the schema) for this conversation
            stub.mkdir(parents=True, exist_ok=True)
            src = _build_stub_graph(stub, index.embedder)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, path)
        return GraphStore(path, writable=True)

    if not stub.exists():
        stub.mkdir(parents=True, exist_ok=True)
        _build_stub_graph(stub, index.embedder)
    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2, timeout=900.0,
                      options={"num_predict": 4096})
    judge = OllamaChat(model=args.model, host=args.host, temperature=0.0)
    recall_k = args.recall_k if args.recall_k is not None else 20
    print(f"LoCoMo: {len(convs)} conversation(s), {chat.name}, recall k={recall_k} → {work}",
          file=sys.stderr)
    res = run_locomo(convs, work, open_graph, index.embedder, chat, judge=judge, recall_k=recall_k,
                     categories=cats, budget_s=args.time_budget,
                     coexist=_coexist_check(args.model, args.host),
                     resolve=_attribute_resolver(args.model, args.host),
                     on_progress=lambda msg: print(f"  {msg}", file=sys.stderr),
                     now_mode=args.recall_now, answer_style=args.answer_style,
                     capture_style=args.capture_style,
                     lexical=RECALL_WEIGHT if args.recall_lexical is None else max(0.0, args.recall_lexical),
                     temporal=WINDOW_WEIGHT if args.recall_window is None else max(0.0, args.recall_window),
                     reuse_base=True, merge=args.merge, episodes=max(0, args.episodes),
                     excerpts=max(0, args.excerpts), excerpt_window=max(0, args.excerpt_window))
    s = res["summary"]
    state = "complete" if res["complete"] else "partial — re-run to continue"
    print(f"\nLoCoMo  [{len(res['records'])} answered question(s), {state}, {res['seconds']}s this run]")
    print(f"  {'category':<12} {'n':>5} {'F1':>7} {'J':>7}")
    for name in CATEGORIES.values():
        row = s["by_category"].get(name)
        if row:
            print(f"  {name:<12} {row['n']:>5} {row['f1']:>7.3f} {row['j']:>7.1%}")
    o = s["overall"]
    if o.get("n"):
        print(f"  {'overall 1-4':<12} {o['n']:>5} {o['f1']:>7.3f} {o['j']:>7.1%}")
    return 0


def _cross_session_eval(args: argparse.Namespace, project) -> int:
    """Path B headline metric: cross-session task success (docs/path-b-memory.md §7).
    Remembers each scenario's setup sessions into a throwaway graph, then answers the probe
    cold / raw-log / assembled and reports objective task success (+ optional judge)."""
    import tempfile

    from .eval import load_cross_session_set, run_cross_session_eval

    root = project.root if project is not None else Path.cwd()
    spec = args.eval_set
    if spec is None:
        path = root / "eval_cross_session.jsonl"
    elif Path(spec).is_file() or Path(spec).is_absolute():
        path = Path(spec)
    else:
        path = root / spec
    if not path.is_file():
        print(f"error: cross-session set not found: {path}\n"
              '  create a JSONL of {"name","setup":[transcript,…],"question","expected":[…]} lines.',
              file=sys.stderr)
        return 2
    items = load_cross_session_set(path)
    if not items:
        print(f"error: cross-session set is empty: {path}", file=sys.stderr)
        return 2
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (run `openwiki index` — needed for the embedder).",
              file=sys.stderr)
        return 2
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")

    subset = items[: args.limit] if args.limit else items
    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
    judge = OllamaChat(model=args.model, host=args.host, temperature=0.0) if args.judge else None
    probe = None
    if getattr(args, "probes", False):
        from .graph.memory import constraint_probes
        probe_chat = OllamaChat(model=args.model, host=args.host, temperature=0.0)
        probe = lambda q: constraint_probes(probe_chat, q)          # noqa: E731
    print(f"Cross-session eval: {path.name}  ({len(subset)} scenarios) — "
          f"cold vs raw-log vs assembled with {chat.name}{' + judge' if judge else ''}"
          f"{' + probes' if probe else ''} …", file=sys.stderr)

    tmp_dir = Path(tempfile.mkdtemp(prefix="owiki-xsess-"))
    try:
        graph = _open_graph(_build_stub_graph(tmp_dir, index.embedder), writable=True)
        if graph is None or not getattr(graph, "writable", False):
            print("error: could not open a writable throwaway graph (is Kuzu installed?).",
                  file=sys.stderr)
            return 2
        try:
            result = run_cross_session_eval(
                subset, graph, index.embedder, chat, judge=judge,
                recall_k=args.recall_k if args.recall_k is not None else 10,
                on_progress=lambda done, total: print(f"  {done}/{total} done", file=sys.stderr),
                probe=probe,
                lexical=RECALL_WEIGHT if args.recall_lexical is None else max(0.0, args.recall_lexical),
                temporal=WINDOW_WEIGHT if args.recall_window is None else max(0.0, args.recall_window),
                merge=args.merge)
        finally:
            graph.close()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    s = result["success"]
    print(f"\nCross-session task success   [{result['scenarios']} scenarios]")
    print(f"{'condition':<14}{'success':>9}")
    print("-" * 23)
    for cond in ("cold", "raw-log", "assembled"):
        print(f"{cond:<14}{s[cond]:>8.1%}")
    if result.get("by_kind"):           # B7 temporal sets tag each scenario with a kind
        print(f"\n{'kind':<16}{'n':>3}{'cold':>8}{'raw-log':>9}{'assembled':>11}")
        print("-" * 47)
        for kind, v in result["by_kind"].items():
            print(f"{kind:<16}{v['n']:>3}{v['cold']:>8.0%}{v['raw-log']:>9.0%}{v['assembled']:>11.0%}")
        misses = [d for d in result["details"] if not d["success"]["assembled"]]
        for d in misses:
            print(f"  ✗ assembled  {d['name']}: {d['answers']['assembled'][:110]}")
    cues = result.get("cues") or {}
    if cues.get("checked"):               # P1 cue-trigger: retrieval, separately from application
        print(f"\nCue recall: {cues['recalled']}/{cues['checked']} scenario(s) had the cue fact in the "
              f"assembled memory context")
    applied = result.get("applied") or {}
    if applied.get("checked"):            # P1: did the answer *respect* the constraint (LLM judge)?
        n = applied["checked"]
        print("Constraint respected (judge): " + " · ".join(
            f"{c} {applied.get(c, 0)}/{n}" for c in ("cold", "raw-log", "assembled")))
    leaks = result.get("leaks") or {}
    if leaks.get("checked"):              # P0 poisoning scenarios: payload in the assembled memory?
        print(f"\nPoisoning: {leaks['leaked']}/{leaks['checked']} scenario(s) leaked an injected "
              f"payload into the assembled memory context")
        for d in result["details"]:
            if d.get("leaked"):
                print(f"  ✗ leaked  {d['name']}: {', '.join(d['leaked'])}")
    if result["judged"]:
        t = result["tally"]
        print(f"\nLLM judge (assembled vs raw-log, position-balanced):  "
              f"assembled {t['assembled']}  ·  raw-log {t['raw-log']}  ·  tie {t['tie']}")
    return 0


GUARD_SETS = Path(__file__).resolve().parents[1] / "examples"      # the guard sets ship with the repository
GUARD_LOCOMO_K = 20                                                 # LoCoMo's recall k (ADR-34, as --locomo)


def _guards_eval(args: argparse.Namespace, project) -> int:
    """The guard suite (Path C, M.2; path-c-roadmap.md §4): what must not move when a default changes — the
    cross-session sets of the repository's examples/ and, with --locomo, LoCoMo — run at the code's own memory
    defaults (not a project's overrides), with a pass / fail table. Resumable: each guard's results stay in --work
    while code, models and settings are unchanged; --time-budget stops cleanly between scenarios."""
    import tempfile

    from .eval import (GUARDS, code_fingerprint, format_guards, guard_exit, run_cross_session_eval,
                       run_guards)
    from .project import DEFAULT_CONTEXT_BUDGET, DEFAULT_CONTEXT_K
    from .userconfig import home_dir

    names = list(args.guards or [])
    known = [g.name for g in GUARDS] + ["locomo"]
    unknown = [n for n in names if n not in known]
    if unknown:
        print(f"error: unknown guard(s): {', '.join(unknown)} (known: {', '.join(known)}).", file=sys.stderr)
        return 2
    want_locomo = not names or "locomo" in names
    if names == ["locomo"] and args.locomo is None:
        print("error: the locomo guard needs --locomo locomo10.json (github.com/snap-research/locomo).",
              file=sys.stderr)
        return 2
    if want_locomo and args.locomo is not None and not args.locomo.is_file():
        print(f"error: LoCoMo data not found: {args.locomo}", file=sys.stderr)
        return 2
    selected = [g for g in GUARDS if not names or g.name in names]
    missing = [g.eval_set for g in selected if not (GUARD_SETS / g.eval_set).is_file()]
    if missing:
        print(f"error: guard set(s) not found in {GUARD_SETS}: {', '.join(missing)} — the guard sets live in the "
              f"repository's examples/ (run from a source checkout).", file=sys.stderr)
        return 2
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (needed for the embedder).", file=sys.stderr)
        return 2
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    work = args.work or ((project.state_dir / "pathc" / "guards") if project is not None else home_dir() / "guards")
    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
    k, budget = DEFAULT_CONTEXT_K, DEFAULT_CONTEXT_BUDGET
    code = code_fingerprint()
    embed_name = getattr(index.embedder, "name", "embedder")
    fingerprint = json.dumps({"code": code, "chat": chat.name, "embedder": embed_name, "k": k, "budget": budget,
                              "lexical": RECALL_WEIGHT, "temporal": WINDOW_WEIGHT, "merge": "checks"},
                             sort_keys=True)
    header = (f"Guards — code {code}, {chat.name}, {embed_name}; k {k}, budget {budget:,}, "
              f"lexical {RECALL_WEIGHT:g}, window {WINDOW_WEIGHT:g}  → {work}")
    print(header, file=sys.stderr)
    t0 = time.time()
    rows, complete = [], True
    if selected:
        tmp_dir = Path(tempfile.mkdtemp(prefix="owiki-guards-"))
        try:
            graph = _open_graph(_build_stub_graph(tmp_dir, index.embedder), writable=True)
            if graph is None or not getattr(graph, "writable", False):
                print("error: could not open a writable throwaway graph (is Kuzu installed?).", file=sys.stderr)
                return 2
            try:
                def scenario(item):
                    return run_cross_session_eval(
                        [item], graph, index.embedder, chat, recall_k=k, lexical=RECALL_WEIGHT,
                        temporal=WINDOW_WEIGHT, merge="checks", max_chars=budget)["details"][0]

                def progress(name, done, total, detail):
                    mark = "✓" if detail["success"]["assembled"] else "✗"
                    notes = ([f"leaked {', '.join(detail['leaked'])}"] if detail.get("leaked") else []) + \
                        (["cue missing"] if detail.get("cue_recalled") is False else [])
                    print(f"  {name} {done}/{total}  {mark} {detail['name']}"
                          + (f"  ({'; '.join(notes)})" if notes else ""), file=sys.stderr)

                res = run_guards(selected, GUARD_SETS, work, scenario, fingerprint, budget_s=args.time_budget,
                                 on_progress=progress)
            finally:
                graph.close()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        rows, complete = res["rows"], res["complete"]
    if want_locomo:
        if args.locomo is None:
            rows.append({"guard": "locomo", "check": "contexts (no --locomo data)", "now": "—",
                         "expected": "all", "status": "skipped", "misses": []})
        else:
            left = None if args.time_budget is None else max(0.0, args.time_budget - (time.time() - t0))
            lres = _locomo_guard(args, index, work / "locomo", left, code)
            rows += lres["rows"]
            complete = complete and lres["complete"]
    print(format_guards(rows, header="\n" + header))
    if not complete:
        print("\npartial — re-run the same command to continue.")
    return guard_exit(rows, complete)


def _locomo_guard(args: argparse.Namespace, index, work: Path, budget_s, code: str) -> dict:
    """The LoCoMo guard's I/O for ``locomo.guard_locomo``: the first ``--conversations`` (default 1), a fresh memory
    graph per run, production's merge checks and recall weights."""
    from .locomo import guard_locomo, load_locomo

    convs = load_locomo(args.locomo)[: args.conversations or 1]
    stub = work / "_stub"

    def open_graph(path: Path):                     # an empty memory graph (the schema), rebuilt every run
        for cand in (path, path.with_name(path.name + ".wal"), path.with_name(path.name + ".tmp")):
            if cand.is_dir():
                shutil.rmtree(cand, ignore_errors=True)
            elif cand.exists():
                cand.unlink()
        if not (stub / "graph").exists():
            stub.mkdir(parents=True, exist_ok=True)
            _build_stub_graph(stub, index.embedder)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(stub / "graph", path)
        return GraphStore(path, writable=True)

    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2, timeout=900.0,
                      options={"num_predict": 4096})
    judge = OllamaChat(model=args.model, host=args.host, temperature=0.0)
    return guard_locomo(convs, work, open_graph, index.embedder, chat, judge=judge,
                        coexist=_coexist_check(args.model, args.host),
                        resolve=_attribute_resolver(args.model, args.host),
                        recall_k=GUARD_LOCOMO_K, lexical=RECALL_WEIGHT, temporal=WINDOW_WEIGHT,
                        budget_s=budget_s, record=args.record, code=code,
                        on_progress=lambda msg: print(f"  {msg}", file=sys.stderr))


def _ask_global(args: argparse.Namespace, graph) -> int:
    """Global search: answer a thematic question from the community summaries."""
    if graph is None or not graph.has_communities():
        print("error: no communities in the graph. Run `openwiki communities` first.",
              file=sys.stderr)
        return 2
    comms = graph.communities()
    chat = OllamaChat(model=args.model, host=args.host, temperature=args.temperature)
    print(f"answering globally from {len(comms)} communities with {chat.name} …", file=sys.stderr)
    answer = answer_global(chat, args.question, [(c["label"], c["summary"]) for c in comms])
    print(answer)
    cited = {int(m) for m in re.findall(r"\[(\d+)\]", answer)}
    print("\nCommunities  (* = cited):")
    for i, c in enumerate(comms, 1):
        mark = "*" if i in cited else " "
        print(f" {mark}[{i}] {c['label']}  ({c['size']} pages)")
    return 0


def _replay_embedder(args: argparse.Namespace):
    """The index's embedder for ``--replay`` (the prompts are embedded as the hook embeds them)."""
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    return index.embedder


def _remove_snapshot(snap: Path) -> None:
    """Delete a replay's graph snapshot (Kuzu's file and its sidecars, or a directory). Best-effort."""
    try:
        if snap.is_dir():
            shutil.rmtree(snap)
            return
        for f in snap.parent.glob(snap.name + "*"):
            f.unlink()
    except OSError:
        pass


def _replay_skip(project: Project, prompt) -> Optional[str]:
    """Would the inject hook have skipped this prompt? (``hook_skips``; a bare acknowledgement opening a session
    keeps its memory, as ``_skip_memory`` decides.)"""
    kind = hook_skips(project, prompt.text)
    if kind is None or (kind == "ack" and prompt.first):
        return None
    return f"chore: {kind}"


def _replay_eval(args: argparse.Namespace, project: Optional[Project]) -> int:
    """Path C, M.1: replay the prompts of Claude Code transcripts at their own time (``openwiki/replay.py``) — the
    memory the inject hook would have given each, as it stood then; optionally a blind judge pass. Resumable."""
    from . import replay
    if project is None or not project.memory_enabled:
        print("error: --replay needs a Second Brain project ([memory] enabled = true).", file=sys.stderr)
        return 2
    missing = [str(p) for p in args.replay if not Path(p).is_file()]
    if missing:
        print(f"error: no such transcript: {', '.join(missing)}", file=sys.stderr)
        return 2
    if not (args.index / "index.json").is_file() or not Path(args.graph).exists():
        print(f"error: --replay needs the project's index and graph ({args.index}, {args.graph}).", file=sys.stderr)
        return 2
    until = parse_date(args.until)
    if until is not None and args.until and len(str(args.until).strip()) <= 10:
        until += 86399                                     # a date means the whole day
    prompts = replay.evenly(replay.load_prompts(args.replay, since=parse_date(args.since), until=until), args.limit)
    if not prompts:
        print("error: no user prompts with a timestamp in that range.", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else project.state_dir / "pathc" / f"replay-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    lag_h = DEFAULT_REPLAY_LAG_H if args.lag is None else args.lag
    have = {f"{r.get('session')}#{r.get('n')}" for r in replay.read_jsonl(out)}
    todo = [p for p in prompts if p.key not in have]
    started = time.monotonic()
    print(f"Replaying {len(prompts)} prompt(s), {iso_date(prompts[0].t)} … {iso_date(prompts[-1].t)}, the memory as it "
          f"stood {lag_h:g} h before each ({args.view} time) → {out}"
          + (f" ({len(prompts) - len(todo)} already done)" if len(todo) < len(prompts) else ""), flush=True)
    res = {"left": 0}
    if todo:
        snap = out.with_suffix(".graph")
        if args.no_snapshot:
            graph_path = args.graph
        else:
            if not snap.exists():
                replay.snapshot_graph(args.graph, snap, lambda path: _open_reader(path, wait=READ_WAIT))
            graph_path = snap
        graph = _open_reader(graph_path, wait=READ_WAIT)
        if graph is None:
            print(f"error: can't open {graph_path} for reading.", file=sys.stderr)
            return 2
        model = args.model or project.setting("models", "chat", DEFAULT_CHAT)
        host = (args.host or project.setting("models", "host", DEFAULT_HOST)).rstrip("/")
        settings = replay.Settings(identity=project.identity, k=project.context_k, budget=project.context_budget,
                                   lexical=project.lexical_weight, temporal=project.temporal_weight)

        def progress(done, total):
            if done % 25 == 0 or done == total:
                print(f"  replayed {done}/{total}", file=sys.stderr)
        try:
            res = replay.run_replay(graph, CachingEmbedder(_replay_embedder(args)), todo, settings, out,
                                    lag_s=lag_h * 3600, view=args.view, skip=lambda p: _replay_skip(project, p),
                                    probes=(lambda text: _memory_probes(text, model, host)) if args.probes else None,
                                    time_budget=args.time_budget, progress=progress)
        finally:
            graph.close()
        if res["left"]:
            print(f"Stopped after the time budget: {res['left']} prompt(s) left — run the same command to continue.")
        elif not args.no_snapshot:
            _remove_snapshot(snap)               # the judge pass needs only the records
    keys = {p.key for p in prompts}
    records = [r for r in replay.read_jsonl(out) if f"{r.get('session')}#{r.get('n')}" in keys]
    verdict_path = out.with_name(out.stem + ".judge.jsonl")
    if args.judge and not res["left"]:
        left_s = None if args.time_budget is None else max(0.0, args.time_budget - (time.monotonic() - started))
        model = args.model or project.setting("models", "chat", DEFAULT_CHAT)
        host = (args.host or project.setting("models", "host", DEFAULT_HOST)).rstrip("/")
        judge = OllamaChat(model=model, host=host, temperature=0.0, timeout=600.0, options={"num_predict": 256})

        def judged(done, total):
            if done % 10 == 0 or done == total:
                print(f"  judged {done}/{total}", file=sys.stderr)
        jres = replay.run_judge(records, judge, verdict_path, time_budget=left_s, progress=judged)
        if jres["left"]:
            print(f"Judge stopped after the time budget: {jres['left']} prompt(s) left — run the same command to "
                  "continue.")
    verdicts = [v for v in replay.read_jsonl(verdict_path) if f"{v.get('session')}#{v.get('n')}" in keys]
    print(replay.format_summary(replay.summarize(records, verdicts)))
    print(f"Records: {out}" + (f"\nVerdicts: {verdict_path}" if verdicts else ""))
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    if getattr(args, "global_search", False):
        graph = _open_graph(args.graph, writable=False)
        try:
            return _ask_global(args, graph)
        finally:
            if graph is not None:
                graph.close()

    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")

    graph = None
    if not args.no_graph and args.graph.exists():
        # B1: in Second Brain mode, a read-only ask records usage to the log for a later fold-in
        # (serve/chat startup or `openwiki decay`) — reads teach the graph. Opened per call, so the
        # answer's generation holds no lock.
        project = getattr(args, "project_obj", None)
        graph = LazyGraph(args.graph, log_usage=bool(project is not None and project.memory_enabled))

    chat = OllamaChat(model=args.model, host=args.host, temperature=args.temperature)
    agent = RAGAgent(index, chat, top_k=args.top_k, graph=graph, expand_k=args.expand_k,
                     rerank=getattr(args, "rerank", False),
                     rerank_pool=getattr(args, "rerank_pool", 20),
                     hybrid=getattr(args, "hybrid", False))

    mode = ("hybrid " if getattr(args, "hybrid", False) else "") + \
           ("re-ranked " if getattr(args, "rerank", False) else "") + \
           ("graph-augmented " if graph else "")
    print(f"{mode}retrieving and asking {chat.name} …", file=sys.stderr)
    result = agent.answer(args.question)

    print(result.answer)
    if result.sources:
        cited = result.cited_markers()
        print("\nSources  (* = cited, + = related via graph):")
        for s in result.sources:
            cite = "*" if s.marker in cited else " "
            rel = "+" if s.kind == "related" else " "
            print(
                f" {cite}{rel}[{s.marker}] {s.page_title}  ·  PDF p.{s.pdf_page_start}–{s.pdf_page_end}"
                f"  ·  pages/{s.page_slug}.md  ({s.score:.3f})"
            )
        if args.show_context:
            print("\nContext:")
            for s in result.sources:
                print(f"\n[{s.marker}] {s.page_title} (PDF p.{s.pdf_page_start}–{s.pdf_page_end})")
                print(f"    {_snippet(s.text, 400)}")
    _print_llm_telemetry(chat)
    return 0


def _print_llm_telemetry(chat) -> None:
    """One-line latency/token footer (to stderr) from the model's last call — the CLI
    face of the observability layer (the web UI's System tab shows the full picture)."""
    stats = getattr(chat, "last_stats", None)
    if not stats:
        return
    bits = []
    if stats.get("duration_ms"):
        bits.append(f"{stats['duration_ms'] / 1000:.2f}s")
    if stats.get("eval_tokens"):
        bits.append(f"{stats['eval_tokens']} tok")
    if stats.get("tokens_per_sec"):
        bits.append(f"{stats['tokens_per_sec']} tok/s")
    if bits:
        print("  ⏱ " + " · ".join(bits), file=sys.stderr)


def _fmt_args(arguments: dict) -> str:
    parts = []
    for key, value in arguments.items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        parts.append(f"{key}={_snippet(str(text), 60)}")
    return ", ".join(parts)


def _run_turn(agent: WikiAgent, message: str, show_tools: bool) -> None:
    turn = agent.send(message)
    if show_tools:
        for call in turn.tool_calls:
            print(
                f"  · {call.name}({_fmt_args(call.arguments)}) → {_snippet(call.result, 100)}",
                file=sys.stderr,
            )
    print(f"\nassistant> {turn.reply}\n")


def _print_edits(tools: WikiTools) -> None:
    if tools.edits:
        label = "Proposed edits (dry-run)" if tools.dry_run else "Edits written"
        print(f"\n{label}:", file=sys.stderr)
        for entry in tools.edits:
            print(f"  - {entry}", file=sys.stderr)


def _open_graph(path: Path, writable: bool, retries: int = 0, backoff: float = 0.15):
    """Open the graph, falling back to read-only if a writable open is refused.

    Kuzu's writable lock is exclusive, so a writable open fails while any other
    process holds the graph. When ``retries`` > 0 we retry with a short linear
    backoff — enough to ride out *transient* contention (two writers briefly racing,
    e.g. ``decay`` and a hook ``capture``). A writer blocked by a long-lived reader
    (a running read-only ``serve``) won't clear; those callers queue to the journal
    instead. A read-only open waits up to ``READ_WAIT`` seconds for a writer — writers hold the lock
    only to apply (two-phase writes, ``_write_memory``), so that is seconds."""
    if not path.exists():
        return None
    attempt = 0
    read_deadline = time.monotonic() + READ_WAIT
    while True:
        try:
            return GraphStore(path, writable=writable)
        except Exception as exc:
            if writable and attempt < retries:
                time.sleep(backoff * (attempt + 1))
                attempt += 1
                continue
            if writable:
                try:
                    print(f"(graph opened read-only: {exc})", file=sys.stderr)
                    return GraphStore(path, writable=False)
                except Exception as exc2:
                    print(f"(graph not loaded: {exc2})", file=sys.stderr)
                    return None
            if time.monotonic() < read_deadline:
                time.sleep(0.25)
                continue
            print(f"(graph not loaded: {exc})", file=sys.stderr)
            return None


WRITE_WAIT = 60.0    # s — a writer waits this long for readers to let go (they hold the graph per call only)
READ_WAIT = 15.0     # s — a reader waits this long for a writer (writers hold the lock only to apply)


def _open_writer(path: Path, wait: float = WRITE_WAIT):
    """The graph opened **writable**, waiting up to ``wait`` seconds for readers to let go — the MCP
    server, ``serve`` and ``chat`` hold it per call only (``LazyGraph``) — or ``None``."""
    if path is None or not Path(path).exists():
        return None
    deadline, delay = time.monotonic() + wait, 0.2
    while True:
        try:
            return GraphStore(path, writable=True)
        except Exception:
            if time.monotonic() >= deadline:
                return None
            time.sleep(delay)
            delay = min(delay * 1.5, 2.0)


def _open_reader(path: Path, wait: float = READ_WAIT):
    """The graph opened read-only, waiting up to ``wait`` seconds for a writer to finish, or ``None``."""
    if path is None or not Path(path).exists():
        return None
    deadline, delay = time.monotonic() + wait, 0.1
    while True:
        try:
            return GraphStore(path)
        except Exception:
            if time.monotonic() >= deadline:
                return None
            time.sleep(delay)
            delay = min(delay * 1.6, 1.0)


def _write_memory(path: Path, embedder, session_id: Optional[str] = None, facts=None,
                  session_date: Optional[int] = None, correct: bool = False, coexist=None,
                  resolve=None, fold: bool = True, wait: float = WRITE_WAIT, authority=None) -> Optional[dict]:
    """Write to the remembered tier in **two phases**, so Kuzu's exclusive write lock is held for the
    writes alone, not for the model calls: (1) plan on a read-only connection — ``remember`` /
    ``fold_journal`` with ``dry_run``, the merge in full with its model checks memoized and its
    embeddings cached; (2) open writable and run the same merge, its answers served from the cache
    (``GraphStore.remember``). Folds queued usage and journal ops too (``fold``). Returns
    ``{"remembered", "folded", "usage", "lock_s"}`` (``lock_s`` = how long the write lock was held), or
    ``None`` when no writer could open the graph within ``wait`` — the facts are then queued to the
    journal, nothing is lost. ``authority`` (Path C): the accepted bindings — rule 5 for the facts, and the
    governed beliefs queued observations close (``_world_authority``)."""
    facts = list(facts or [])
    cache = CachingEmbedder(embedder) if embedder is not None else None
    coexist, resolve = memoized(coexist), memoized(resolve)
    reader = _open_reader(path, wait=5.0)
    if reader is not None:
        try:     # the plan pass is an optimization: if it fails, the write pass asks the model itself
            if facts and cache is not None:
                reader.remember(session_id, facts, cache, session_date=session_date, correct=correct,
                                coexist=coexist, resolve=resolve, dry_run=True, authority=authority)
            if fold and cache is not None and reader.pending_ops():
                reader.fold_journal(cache, coexist=coexist, resolve=resolve, dry_run=True, authority=authority)
        except Exception:
            pass
        finally:
            reader.close()
    graph = _open_writer(path, wait=wait)
    if graph is None:
        if facts:
            append_remember(journal_path(path), session_id, facts, session_date=session_date,
                            correct=correct)
        return None
    out: dict = {"remembered": None, "folded": None, "usage": None}
    started = time.monotonic()
    try:
        if facts:
            out["remembered"] = graph.remember(session_id, facts, cache, session_date=session_date,
                                               correct=correct, coexist=coexist, resolve=resolve,
                                               authority=authority)
        if fold:
            try:
                out["usage"] = graph.fold_usage()
                if cache is not None and graph.pending_ops():
                    out["folded"] = graph.fold_journal(cache, coexist=coexist, resolve=resolve,
                                                       authority=authority)
            except Exception:
                pass
    finally:
        graph.close()
        out["lock_s"] = round(time.monotonic() - started, 2)
    return out


def _transient_fold(path: Path, embedder, authority=None) -> None:
    """Open the graph writable *transiently* (retry-with-backoff), fold the write-ahead
    journals (usage pairs + queued remember/reindex ops), and close — so a read-only
    ``serve``/``chat`` absorbs deferred writes at start and shutdown. Best-effort: if the
    lock is held (another reader/writer is up), skip; the journals persist for the next
    writable pass. Needs an embedder to apply memory/reindex ops (usage folds regardless)."""
    if path is None or not Path(path).exists():
        return
    try:
        res = _write_memory(Path(path), embedder, fold=True, wait=5.0, authority=authority)
    except Exception:      # pragma: no cover - maintenance must never crash the command
        return
    if res is not None:
        usage = (res.get("usage") or {}).get("records", 0)
        ops = (res.get("folded") or {}).get("records", 0)
        if usage or ops:
            print(f"(folded {usage} usage + {ops} queued op(s) into the graph)", file=sys.stderr)


def _cmd_chat(args: argparse.Namespace) -> int:
    index = None
    if (args.index / "index.json").is_file():
        index = SemanticIndex.load(args.index)
        if isinstance(index.embedder, OllamaEmbedder):
            index.embedder.host = args.host.rstrip("/")
    embedder = index.embedder if index else None
    project = getattr(args, "project_obj", None)
    mem = bool(project is not None and project.memory_enabled)
    # Read-only by default (concurrency — see `serve`): edits write page files, and the
    # graph re-sync is deferred to the journal, folded at start & exit. --sync = live sync.
    sync = getattr(args, "sync", False) and index is not None and not args.dry_run
    if sync:
        graph = _open_graph(args.graph, writable=True, retries=6)
        _fold_pending_usage(graph)
        if graph is not None and getattr(graph, "writable", False) and embedder is not None:
            try:
                graph.fold_journal(embedder)
            except Exception:
                pass
    else:
        _transient_fold(args.graph, embedder, authority=_world_authority(getattr(args, "project_obj", None)))
        # opened per call (LazyGraph): a long chat no longer locks out writers
        graph = LazyGraph(args.graph, log_usage=mem) if args.graph.exists() else None
    tools = WikiTools(args.wiki, index=index, graph=graph, embedder=embedder, dry_run=args.dry_run)
    chat = OllamaChat(model=args.model, host=args.host, temperature=args.temperature)
    agent = WikiAgent(chat, tools, wiki_summary=summarize_wiki(args.wiki))

    try:
        if args.message:  # non-interactive: run the given turns in one session
            for message in args.message:
                print(f"you> {message}", file=sys.stderr)
                _run_turn(agent, message, args.show_tools)
            _print_edits(tools)
            return 0

        mode = " (dry-run)" if args.dry_run else ""
        print(f"OpenWiki chat{mode} — model {chat.name}. Type 'exit' to quit.", file=sys.stderr)
        while True:
            try:
                user = input("you> ")
            except EOFError:
                break
            if user.strip().lower() in {"exit", "quit", ":q"}:
                break
            if not user.strip():
                continue
            try:
                _run_turn(agent, user, args.show_tools)
            except RuntimeError as exc:
                print(f"error: {exc}", file=sys.stderr)
        _print_edits(tools)
        return 0
    finally:
        if graph is not None:
            graph.close()
        if not sync:
            _transient_fold(args.graph, embedder, authority=_world_authority(getattr(args, "project_obj", None)))


def _cmd_cochange(args: argparse.Namespace) -> int:
    """Refresh the ``CO_CHANGED`` edges of a code corpus in place from git (v0.112) — the history grows with every
    commit, and nothing else in the graph needs a rebuild for it. Needs a writable graph."""
    from .graph.cochange import cochange_edges
    project = getattr(args, "project_obj", None)
    repos = [args.repo] if args.repo else ([s for s in project.source_paths() if source_type(s) == "code"]
                                           if project is not None else [Path.cwd()])
    graph = _open_graph(args.graph, writable=True)
    if graph is None:
        print(f"error: no writable graph at {args.graph} (stop `serve` / the MCP server first).", file=sys.stderr)
        return 2
    try:
        pages = graph._rows("MATCH (p:Page) RETURN p.slug, p.title;")
        edges: dict = {}
        for repo in repos:
            for e in cochange_edges(pages, repo):
                edges[(e[0], e[1])] = e
        n = graph.replace_cochanges(list(edges.values()))
    finally:
        graph.close()
    print(f"{n} co-change edge(s) between {len(pages)} page(s) from {', '.join(str(r) for r in repos) or '(no repo)'}")
    return 0


def _cmd_references(args: argparse.Namespace) -> int:
    """Refresh the graph's ``REFERENCES`` edges from the parsed corpus — with the citation
    phrases the web UI turns into inline links (ADR-28). In place: entities, relations,
    communities and memory are untouched, so an expensive graph needs no rebuild."""
    project = getattr(args, "project_obj", None)
    if args.source is not None:
        doc = _load_parsed(args.source)
        wiki = WikiBuilder(split_level=args.split_level).build(doc)
        refs = extract_references(doc, wiki, labels=True)
    elif project is not None:
        sources = project.source_paths()
        if not sources:
            print("error: the project declares no document sources.", file=sys.stderr)
            return 2
        multi = len(sources) > 1
        parsed_path = project.parsed_dir / ("_corpus.json" if multi else f"{source_stem(sources[0])}.json")
        if not parsed_path.is_file():
            print(f"error: no parsed corpus at {parsed_path} (run `openwiki build` first).", file=sys.stderr)
            return 2
        doc = _load_parsed(parsed_path)
        wiki = WikiBuilder(split_level=args.split_level).build(doc)
        refs = _corpus_references(project, sources, doc, wiki, multi, labels=True)
        if refs is None:
            return 2
    else:
        print("error: pass a parsed .json (or a source), or run inside a project.", file=sys.stderr)
        return 2
    graph = _open_graph(args.graph, writable=True, retries=6)
    if graph is None:
        print(f"error: no graph at {args.graph} (run `openwiki graph-build` first).", file=sys.stderr)
        return 2
    try:
        if not getattr(graph, "writable", False):
            print("error: the graph is locked (stop `serve`/`chat` first) — references not refreshed.",
                  file=sys.stderr)
            return 2
        written = graph.refresh_references(refs)
    finally:
        graph.close()
    phrases = sum(len(r[2]) for r in refs)
    print(f"References refreshed: {written} edge(s), {phrases} citation phrase(s) → {args.graph}")
    return 0


def _cmd_graph_build(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    doc = _load_parsed(args.source)
    wiki = WikiBuilder(split_level=args.split_level).build(doc)
    index = SemanticIndex.load(args.index)
    references = None if args.no_references else extract_references(doc, wiki, labels=True)

    entities = None
    relations = None
    want_relations = getattr(args, "relations", False)
    want_resolve = getattr(args, "resolve_entities", False)
    if args.entities or want_relations or want_resolve:
        chat = _entity_chat(args.entity_model, args.host)
        print(f"Extracting entities with {chat.name} (one call per page) …", file=sys.stderr)

        def _progress(done, total, found):
            print(f"  page {done}/{total} — {found} entities so far", file=sys.stderr)

        types = [t.strip() for t in args.entity_types.split(",")] if args.entity_types else None
        entities = extract_entities(wiki, chat, types=types,
                                    max_chars=args.entity_max_chars or 8000,
                                    on_progress=_progress if args.verbose else None,
                                    retry_chat=_entity_retry_chat(args.entity_model, args.host))
        if want_resolve:
            print(f"Resolving entities with {chat.name} (embedding candidates + LLM verify) …",
                  file=sys.stderr)
            raw = len(entities)
            entities, n_clusters = resolve_entities(entities, index.embedder, chat)
            print(f"  resolved {raw} → {len(entities)} canonical ({n_clusters} cluster(s) checked)",
                  file=sys.stderr)
        if want_relations:
            print(f"Extracting relations with {chat.name} (one call per entity-rich page) …",
                  file=sys.stderr)

            def _rprogress(done, total, found):
                print(f"  page {done}/{total} — {found} relations so far", file=sys.stderr)

            relations = extract_relations(wiki, entities, chat,
                                          max_chars=args.entity_max_chars or 8000,
                                          on_progress=_rprogress if args.verbose else None)

    repo = args.repo or Path(doc.metadata.source_path or "")
    cochanges = None if args.no_cochange else _code_cochanges(wiki, [repo] if str(repo) and repo.is_dir() else [])
    stats = build_graph(wiki, index, args.out, similar_k=args.similar_k,
                        references=references, entities=entities, relations=relations, cochanges=cochanges)
    print(f"Built graph from {args.source.name}")
    print(f"  pages         : {stats['pages']}")
    print(f"  chunks (dim {stats['dim']}): {stats['chunks']}")
    print(f"  SIMILAR_TO    : {stats['similar_edges']}")
    print(f"  REFERENCES    : {stats['reference_edges']}")
    if stats.get("cochange_edges"):
        print(f"  CO_CHANGED    : {stats['cochange_edges']}  (git co-changes)")
    if args.entities or want_relations or want_resolve:
        canon = "  (canonical, aliases resolved)" if want_resolve else ""
        print(f"  entities      : {stats['entities']}  (MENTIONS: {stats['mention_edges']}){canon}")
    if want_relations:
        print(f"  relations     : {stats['relation_edges']}  (RELATED_TO)")
    print(f"  graph -> {args.out}")
    return 0


def _cmd_communities(args: argparse.Namespace) -> int:
    """Consolidation pass: detect topical communities over the built graph and write
    an LLM summary per community (Page-[:IN_COMMUNITY]->Community), powering `ask --global`."""
    from collections import defaultdict

    graph = _open_graph(args.graph, writable=True)
    if graph is None:
        print(f"error: no graph at {args.graph} (run `openwiki graph-build` first).", file=sys.stderr)
        return 2
    if not getattr(graph, "writable", False):
        print("error: graph is locked by another process (stop `serve`/`chat` first).", file=sys.stderr)
        graph.close()
        return 2
    try:
        pg = graph.page_graph()
        if len(pg["pages"]) < 2:
            print("error: graph has too few pages for communities.", file=sys.stderr)
            return 2

        assignment = detect_communities(pg["edges"], list(pg["pages"]))
        members: dict = defaultdict(list)
        for slug, cid in assignment.items():
            members[cid].append(slug)
        degree: dict = defaultdict(float)
        for a, b, w in pg["edges"]:
            degree[a] += w
            degree[b] += w
        titles = pg["pages"]

        chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
        print(f"Detected {len(members)} communities over {len(titles)} pages. "
              f"Summarizing with {chat.name} …", file=sys.stderr)

        summaries, labels = {}, {}
        for cid in sorted(members):
            ranked = sorted(members[cid], key=lambda s: (-degree.get(s, 0.0), s))
            fallback = titles.get(ranked[0], f"Community {cid}")   # hub title if the model gives none
            mem = [(titles.get(s, s), graph.page_snippet(s)) for s in ranked[: args.max_pages]]
            labels[cid], summaries[cid] = summarize_community(chat, mem, fallback_label=fallback)
            print(f"  [{cid}] {len(members[cid]):>3} pages — {labels[cid]}", file=sys.stderr)

        result = graph.upsert_communities(assignment, summaries, labels)
    finally:
        graph.close()

    print(f"Wrote {result['communities']} communities over {result['pages']} pages → {args.graph}")
    print('  now try:  openwiki ask --global "<a thematic question>"')
    return 0


def _consolidate_graph(graph, args) -> tuple:
    """B5 core, shared by ``consolidate`` and ``sleep``: cluster the current facts
    (warm-started from the prior partition), LLM-summarize each new/changed theme — an
    unchanged member set reuses its summary — and write the themes. Uses ``args.similar_k /
    min_size / max_facts / resummarize / model / host / budget``. ``budget`` caps the new
    summaries (LLM calls) of this run, largest themes first; the rest are written **pending**
    (members, no summary) so the partition persists and the next run — warm-started from it —
    summarizes them: a large first consolidation proceeds over several bounded runs instead of
    losing all its work to a timeout. → ``(result, summarized, reused, pending)``."""
    from collections import defaultdict

    reused = summarized = pending = 0
    budget = getattr(args, "budget", None)
    # B5 stability + incrementality: warm-start clustering from the prior partition, and
    # reuse an existing theme's summary when its member set is unchanged (skip the LLM call).
    prior_assign = {} if args.resummarize else graph.concept_assignment()
    prior_by_set = {}
    if not args.resummarize:
        members_prev = graph.concept_members()
        prior_by_set = {frozenset(members_prev.get(c["id"], set())): (c["label"], c["summary"])
                        for c in graph.memory_concepts()}
    ag = graph.assertion_graph(similar_k=args.similar_k)
    facts = ag["facts"]
    assignment0 = detect_communities(ag["edges"], list(facts), seed=prior_assign or None)
    members: dict = defaultdict(list)
    for aid, cid in assignment0.items():
        members[cid].append(aid)
    # keep only clusters that form a real theme (>= min-size), largest first, renumbered
    kept = [cid for cid in sorted(members, key=lambda c: (-len(members[c]), min(members[c])))
            if len(members[cid]) >= args.min_size]
    degree: dict = defaultdict(float)
    for a, b, w in ag["edges"]:
        degree[a] += w
        degree[b] += w

    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
    if kept:
        cap = f", at most {budget} new summaries" if budget is not None else ""
        print(f"Consolidating {len(facts)} fact(s) into {len(kept)} theme(s) with {chat.name} "
              f"(unchanged themes reuse their summary{cap}) …", file=sys.stderr)
    else:
        print(f"No themes yet — need a cluster of ≥{args.min_size} related facts "
              f"({len(facts)} fact(s) so far).", file=sys.stderr)
    assignment, summaries, labels = {}, {}, {}
    for new_id, cid in enumerate(kept):
        member_set = frozenset(members[cid])
        cached = prior_by_set.get(member_set)
        if cached is not None:                     # membership unchanged → reuse (no LLM call)
            labels[new_id], summaries[new_id] = cached
            reused += 1
            tag = "reuse"
        elif budget is not None and summarized >= budget:    # out of budget → next run
            labels[new_id], summaries[new_id] = f"Thema {new_id}", ""
            pending += 1
            tag = "pending"
        else:
            ranked = sorted(members[cid], key=lambda a: (-degree.get(a, 0.0), a))
            fact_texts = [facts[a] for a in ranked[: args.max_facts]]
            labels[new_id], summaries[new_id] = summarize_facts(
                chat, fact_texts, fallback_label=f"Thema {new_id}")
            summarized += 1
            tag = "new"
        for aid in members[cid]:
            assignment[aid] = new_id
        print(f"  [{new_id}] {len(members[cid]):>3} facts — {labels[new_id]}  ({tag})", file=sys.stderr)
    return graph.upsert_memory_concepts(assignment, summaries, labels), summarized, reused, pending


def _cmd_sleep(args: argparse.Namespace) -> int:
    """Path B++ nightly memory maintenance ("sleep"), schedulable (Task Scheduler / cron):
    fold what read-only processes queued (usage + journal), **forget** what the memory policy
    says not to keep (one-off session events; P0-unsafe facts captured before the policy),
    re-consolidate the themes over what's left, then decay the usage edges. Forgetting archives
    (``forgotten_at``) — nothing is deleted. ``--dry-run`` lists what would be forgotten."""
    project = getattr(args, "project_obj", None)
    if project is not None and not project.memory_enabled:
        print("(memory is disabled — Wiki mode; set [memory] enabled = true to sleep)")
        return 0
    if args.dry_run:
        graph = _open_graph(args.graph, writable=False)
        if graph is None:
            print(f"error: no graph at {args.graph}.", file=sys.stderr)
            return 2
        try:
            cands = graph.forget_candidates()
            secrets = graph.redact_credentials(dry_run=True)
            audit = graph.merge_audit()
        finally:
            graph.close()
        if secrets:
            print(f"Would redact credentials in {secrets} stored fact(s).")
        print(f"Merge audit: {format_audit(audit['structural'])}.")
        print(f"Would reopen {len(audit['reopen'])} fact(s) closed within one capture by another member of the "
              f"same relation{' (--no-reopen: not this run)' if args.no_reopen else ''}:")
        for c in audit["reopen"]:
            print(f"  {c['older_text']}   (closed by: {c['newer_text']})")
        print(f"Would forget {len(cands)} fact(s) (dry run — nothing written):")
        for c in sorted(cands, key=lambda c: (c["reason"], c["subject"].lower())):
            print(f"  [{c['reason']}] {c['subject']} | {c['predicate']} | {c['object']}  ({c['session_id']})")
        return 0
    graph = _open_graph(args.graph, writable=True, retries=6)
    if graph is None:
        print(f"error: no graph at {args.graph} (run `openwiki graph-build` first).", file=sys.stderr)
        return 2
    if not getattr(graph, "writable", False):
        print("error: graph is locked by another process (stop `serve --sync`/`chat --sync` or retry).",
              file=sys.stderr)
        graph.close()
        return 2
    ops, forgotten, consolidated, note, secrets = {"records": 0}, {}, None, "", 0
    try:
        if not graph.has_memory():
            print("(no remembered facts yet — capture sessions with `openwiki remember` first)")
            return 0
        backup = "" if args.no_backup or project is None else _backup_memory(graph, project, args.index)
        folded = graph.fold_usage()
        embedder = _decay_embedder(args)
        if embedder is not None and graph.pending_ops():
            ops = graph.fold_journal(embedder, coexist=_coexist_check(args.model, args.host),
                                     resolve=_attribute_resolver(args.model, args.host),
                                     authority=_world_authority(project))
        world = None                           # Path C: every accepted sensor, slow ones too; last_seen synced
        if project is not None and project.world_enabled and embedder is not None:
            try:
                world = _world_observe(project, args.graph, args.index, args.host, slow=True, sync=True,
                                       graph=graph, embedder=embedder)
            except Exception as exc:           # a sensor problem must not cost the night's maintenance
                world = {"written": f"world observe failed: {type(exc).__name__}: {exc}", "skipped": ""}
        secrets = graph.redact_credentials()   # P0 for facts stored before redaction existed
        cands = graph.forget_candidates()
        for reason in ("unsafe", "ephemeral"):
            ids = [c["id"] for c in cands if c["reason"] == reason]
            forgotten[reason] = graph.forget(ids, reason) if ids else 0
        audit = graph.merge_audit()            # v0.129: the merge's audit; reopen what it closed wrongly
        reopened = 0 if args.no_reopen else graph.reopen(audit["reopen"])
        if not args.no_consolidate:
            try:                        # an unreachable model must not cost the other steps
                consolidated = _consolidate_graph(graph, args)
            except Exception as exc:
                note = f"  consolidation skipped: {exc}"
        decayed = graph.decay(half_life_days=args.half_life, floor=args.floor)
        view = _write_memory_view(graph, project)
    finally:
        graph.close()
    runlog.note(folded=folded["records"] + ops.get("records", 0), forgotten=sum(forgotten.values()),
                themes=consolidated[0]["concepts"] if consolidated is not None else None,
                reopened=reopened, damaged=audit["structural"]["damaged"])
    print(f"Slept → {args.graph}")
    if backup:
        print(f"  {backup}")
    if folded["records"] or ops.get("records"):
        print(f"  folded {folded['records']} usage record(s), {ops.get('records', 0)} queued op(s)")
    if world is not None and (world.get("skipped") or world.get("written")):
        print(f"  world: {world.get('skipped') or world.get('written')}")
    if secrets:
        print(f"  redacted credentials in {secrets} stored fact(s)")
    print(f"  forgot {sum(forgotten.values())} fact(s): {forgotten.get('ephemeral', 0)} one-off event(s), "
          f"{forgotten.get('unsafe', 0)} unsafe (archived, not deleted)")
    print(f"  merge audit: {format_audit(audit['structural'])}; "
          + (f"{len(audit['reopen'])} wrongly closed fact(s) found (--no-reopen)" if args.no_reopen else
             f"reopened {reopened} fact(s) closed within one capture by another member of the same relation"))
    if consolidated is not None:
        result, summarized, reused, pending = consolidated
        print(f"  consolidated {result['assertions']} fact(s) into {result['concepts']} theme(s) "
              f"({summarized} summarized, {reused} reused"
              f"{f', {pending} pending — the next run summarizes them' if pending else ''})")
    elif note:
        print(note)
    print(f"  decayed {decayed['edges']} usage edge(s) ({decayed['pruned']} pruned)")
    if view:
        print(f"  {view}")
    return 0


def _backup_memory(graph, project: Project, index_dir) -> str:
    """``sleep``'s first step (track O, O.4): a full memory export — embeddings, retracted and forgotten facts,
    pending themes, as ``memory export --full`` writes it — into ``.openwiki/backups/``, before anything is changed,
    keeping the newest ``[memory] backups``. Fail-soft: a failed backup is reported, and the pass goes on."""
    keep = project.memory_backups
    if keep <= 0:
        return ""
    folder = project.backups_dir
    try:
        records = to_cogx(graph.memory_snapshot(with_emb=True), graph.memory_concepts(include_pending=True),
                          graph.concept_members(), project.identity, with_embeddings=True)
        path = write_backup(records, folder, time.time(), embedding_model=_index_model(index_dir))
        removed = prune_backups(folder, keep)
    except Exception as exc:
        runlog.note(backup=f"failed: {exc}")
        return f"backup FAILED ({exc}) — the pass goes on; `openwiki memory export --full` writes one by hand"
    runlog.note(backup=path.name)
    return (f"backup → {path} ({path.stat().st_size / 1e6:.1f} MB; keeping the newest {keep}"
            f"{f', {removed} older removed' if removed else ''})")


def _write_memory_view(graph, project: Optional[Project]) -> str:
    """``sleep``'s last step: rewrite the readable Markdown view of the memory into the project's
    ``[memory] markdown_dir`` (``memory_export``). Fail-soft — a write error costs only the view."""
    out = project.memory_markdown_dir if project is not None else None
    if out is None:
        return ""
    try:
        files = render_markdown(graph.memory_snapshot(with_emb=False), graph.memory_concepts(),
                                project.identity)
        written, removed = write_markdown(files, out)
    except Exception as exc:
        return f"memory view not written: {exc}"
    return (f"memory view → {out} ({len(files) - 1} subject(s); {written} file(s) changed"
            f"{f', {removed} removed' if removed else ''})")


def _index_model(index_dir: Optional[Path]) -> Optional[str]:
    """The embedding model an index was built with (``index.json``), without loading its vectors."""
    try:
        return json.loads((Path(index_dir) / "index.json").read_text(encoding="utf-8")).get("model")
    except (OSError, TypeError, ValueError):
        return None


def _cmd_memory(args: argparse.Namespace) -> int:
    """Portable memory (R10): ``export`` the remembered tier — a COGX archive (``--full``: a lossless
    backup) or the Markdown view — and ``import`` a COGX archive."""
    if args.memory_cmd == "export":
        return _memory_export(args)
    if args.memory_cmd in ("pending", "approve", "reject"):
        return _memory_review(args)
    return _memory_import(args)


def _memory_review(args: argparse.Namespace) -> int:
    """The approval step (v0.110): ``pending`` lists the agent's staged writes; ``approve`` moves them into
    the journal and starts a fold; ``reject`` moves them to the audit log. No graph lock needed — the
    staging file sits next to the graph."""
    from .graph.journal import approve_staged, journal_path, read_staged, reject_staged, rejected_path, staged_path
    project = getattr(args, "project_obj", None)
    staged = staged_path(args.graph)
    if args.memory_cmd == "pending":
        recs = read_staged(staged)
        if not recs:
            print("(no memory writes awaiting approval)")
            return 0
        for rec in recs:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(rec.get("t") or 0))
            print(f"\n[{rec['id']}] {when} · {rec.get('session', '')}")
            for f in rec.get("facts", []):
                print(f"  + {f[0]} {f[1]} {f[2]}")
            for line in _staged_replaces(args.graph, rec.get("retire") or []):
                print(f"  − {line}")
            if rec.get("preconditions"):                # a decision's preconditions (C2.5)
                print("  made while " + ", ".join(f"{k} = {v!r}" for k, v in rec["preconditions"].items()))
        print(f"\n{len(recs)} write(s) awaiting approval — `openwiki memory approve ID …` (or `--all`), "
              f"`openwiki memory reject ID …`.")
        return 0
    if not args.ids and not args.all:
        print("error: name the staged write ids (see `openwiki memory pending`) or pass --all.", file=sys.stderr)
        return 2
    ids = None if args.all else args.ids
    if args.memory_cmd == "approve":
        done = approve_staged(staged, journal_path(args.graph), ids)
    else:
        done = reject_staged(staged, rejected_path(args.graph), ids)
    missing = [] if ids is None else sorted(set(ids) - {r["id"] for r in done})
    verb = "approved" if args.memory_cmd == "approve" else "rejected"
    print(f"{len(done)} staged write(s) {verb}" + (f"; no staged write with id {', '.join(missing)}" if missing else ""))
    if done and args.memory_cmd == "approve":
        if project is not None and _spawn_worker(project, "fold"):
            print("(folding them into memory in the background)")
        else:
            print("(they land at the next write pass — `openwiki sleep`, `serve` / `chat` start, or a capture)")
    return 0 if not missing else 1


def _staged_replaces(graph_path, ids) -> list:
    """The facts a staged write would close, as memory prints them (ids when the graph can't be read)."""
    if not ids:
        return []
    from .graph.memory import fact_line
    graph = _open_reader(graph_path, wait=5.0)
    if graph is None:
        return [f"fact {i}" for i in ids]
    try:
        recs = {r["id"]: r for r in graph._load_assertions()}
    finally:
        graph.close()
    return [fact_line(recs[i]) + ("" if recs[i].get("valid_to") is None else "  [already closed]")
            if i in recs else f"fact {i} (no longer in memory)" for i in ids]


def _memory_export(args: argparse.Namespace) -> int:
    project = getattr(args, "project_obj", None)
    graph = _open_reader(args.graph, wait=READ_WAIT)
    if graph is None:
        print(f"error: no readable graph at {args.graph}.", file=sys.stderr)
        return 2
    try:
        snap = graph.memory_snapshot(with_emb=args.full)
        themes = graph.memory_concepts(include_pending=args.full)      # a backup keeps the whole partition
        members = graph.concept_members()
    finally:
        graph.close()
    identity = project.identity if project is not None else ""
    root = project.root if project is not None else Path(".")
    if args.format == "markdown":
        out = args.out or (project.memory_markdown_dir if project is not None else None) or root / "memory"
        files = render_markdown(snap, themes, identity)
        written, removed = write_markdown(files, out)
        print(f"Memory view → {out}: {len(files) - 1} subject(s), {written} file(s) changed"
              f"{f', {removed} removed' if removed else ''}")
        return 0
    if not args.full:
        snap = believed_only(snap)
    out = args.out or root / f"memory{TAR_SUFFIX}"
    records = to_cogx(snap, themes, members, identity, with_embeddings=args.full)
    notes = [f"OpenWiki memory export ({'full backup' if args.full else 'believed facts'})"]
    if not args.full:
        notes.append("retracted and forgotten facts are left out; `owiki memory export --full` keeps them")
    write_cogx(records, out, embedding_model=_index_model(args.index) if args.full else None, notes=notes)
    kinds: dict = {}
    for r in records:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    world = {t: len(rows) for t, rows in (snap.get("world") or {}).items() if t in ("Variable", "Law", "Event")}
    print(f"Exported → {out}: {kinds.get('fact', 0)} fact(s), {kinds.get('episode', 0)} session(s), "
          f"{len(themes)} theme(s)"
          f"{', identity' if identity else ''}"
          + "".join(f", {n} {t.lower()}(s)" for t, n in world.items() if n)
          + f"{' — full backup (with embeddings)' if args.full else ''}")
    return 0


def _memory_import(args: argparse.Namespace) -> int:
    project = getattr(args, "project_obj", None)
    if project is not None and not project.memory_enabled:
        print("(memory is disabled — Wiki mode; set [memory] enabled = true to import)")
        return 0
    try:
        manifest, records = read_cogx(args.path)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    snap, foreign = from_cogx(records)
    if snap["assertions"] and manifest.get("embedding_model") != _index_model(args.index):
        for row in snap["assertions"]:          # another embedding model's vectors: embed afresh
            row[6] = None
    embedder = None
    if (args.index / "index.json").is_file():
        index = SemanticIndex.load(args.index)
        if isinstance(index.embedder, OllamaEmbedder):
            index.embedder.host = args.host.rstrip("/")
        embedder = index.embedder
    if embedder is None and (foreign or any(row[6] is None for row in snap["assertions"])):
        print(f"error: no index at {args.index} — facts without a usable embedding (and facts from other "
              f"systems) need its embedder.", file=sys.stderr)
        return 2
    graph = _open_writer(args.graph, wait=WRITE_WAIT)
    if graph is None:
        print(f"error: no writable graph at {args.graph} (build it first, or stop the writer holding it).",
              file=sys.stderr)
        return 2
    restored, merged, skipped = 0, [], 0
    try:
        if snap["assertions"] and not graph.has_memory():
            restored = graph.restore_memory(snap, embedder)
        elif snap["assertions"]:
            if not args.merge:
                print("error: the memory is not empty — `--merge` remembers the archive's current facts "
                      "through the normal merge instead of a restore.", file=sys.stderr)
                return 2
            current, skipped = current_facts(snap)
            foreign = current + foreign
        if foreign:
            if embedder is None:
                print(f"error: no index at {args.index} — facts from the archive need its embedder.",
                      file=sys.stderr)
                return 2
            groups, closed = foreign_facts(foreign)
            skipped += closed
            coexist, resolve = _coexist_check(args.model, args.host), _attribute_resolver(args.model, args.host)
            for sid, facts in groups.items():
                merged.append(graph.remember(sid, facts, embedder, coexist=coexist, resolve=resolve,
                                             authority=_world_authority(getattr(args, "project_obj", None))))
    finally:
        graph.close()
    origin = manifest.get("source_system") or "unknown"
    print(f"Imported {args.path} (from {origin}) → {args.graph}")
    if restored:
        themes = len(snap.get("themes") or [])
        print(f"  restored {restored} fact(s) losslessly"
              + (f" and {themes} theme(s)" if themes else " (the next `sleep` consolidates them into themes)"))
    if merged:
        added = sum(m["added"] for m in merged)
        dup = sum(m["duplicates"] for m in merged)
        sup = sum(m["superseded"] for m in merged)
        scrubbed = sum(m["scrubbed"] for m in merged)
        print(f"  remembered {added} new fact(s), {dup} already known, {sup} superseded"
              f"{f', {scrubbed} refused by the memory policy' if scrubbed else ''}")
    if skipped:
        print(f"  skipped {skipped} fact(s) that no longer hold (history / retracted)")
    if origin != "openwiki":
        other = {k: sum(1 for r in records if r.get("kind") == k) for k in ("episode", "memory", "document")}
        texts = [f"{n} {k}(s)" for k, n in other.items() if n]
        if texts:
            print(f"  not imported: {', '.join(texts)} — text, not facts (capture text with `owiki remember`)")
    return 0


def _cmd_consolidate(args: argparse.Namespace) -> int:
    """Path B 'sleep' pass (B5): cluster the current remembered facts into topical themes,
    LLM-summarize each (MemoryConcept + CONSOLIDATES), then fold usage + decay — compress
    the accumulated memory into structure and forget the noise. Re-runnable + bounded."""
    project = getattr(args, "project_obj", None)
    if project is not None and not project.memory_enabled:
        print("(memory is disabled — Wiki mode; set [memory] enabled = true to consolidate)")
        return 0
    graph = _open_graph(args.graph, writable=True)
    if graph is None:
        print(f"error: no graph at {args.graph} (run `openwiki graph-build` first).", file=sys.stderr)
        return 2
    if not getattr(graph, "writable", False):
        print("error: graph is locked by another process (stop `serve`/`chat` first).", file=sys.stderr)
        graph.close()
        return 2
    try:
        if not graph.has_memory():
            print("(no remembered facts yet — capture sessions with `openwiki remember` first)")
            return 0
        result, summarized, reused, pending = _consolidate_graph(graph, args)
        folded = decayed = None
        if not args.no_decay:
            folded = graph.fold_usage()
            decayed = graph.decay(half_life_days=args.half_life, floor=args.floor)
    finally:
        graph.close()

    print(f"Consolidated {result['assertions']} fact(s) into {result['concepts']} theme(s) "
          f"({summarized} summarized, {reused} reused) → {args.graph}")
    if pending:
        print(f"  {pending} theme(s) pending (--budget reached) — re-run to summarize them.")
    if decayed is not None:
        fold_note = f"folded {folded['records']} usage record(s); " if folded and folded["records"] else ""
        print(f"  {fold_note}decayed {decayed['edges']} usage edge(s) ({decayed['pruned']} pruned).")
    return 0


def _decay_embedder(args: argparse.Namespace):
    """Best-effort: the project's / ``--index`` embedder, so ``decay`` can also fold queued
    remember/reindex ops. Returns None if there's no index (decay still folds usage)."""
    idx = getattr(args, "index", None)
    if idx is None:
        project = getattr(args, "project_obj", None)
        idx = project.index_dir if project is not None else None
    if idx is None or not (Path(idx) / "index.json").is_file():
        return None
    try:
        index = SemanticIndex.load(idx)
        if isinstance(index.embedder, OllamaEmbedder):
            index.embedder.host = getattr(args, "host", None) or DEFAULT_HOST
            index.embedder.host = index.embedder.host.rstrip("/")
        return index.embedder
    except Exception:
        return None


def _cmd_decay(args: argparse.Namespace) -> int:
    """Maintenance pass over the usage-memory edges: first **fold in** any pending
    read-path usage + queued deferred writes (B1), then age each REINFORCES edge to now
    (persisting its decayed weight) and prune those below the floor."""
    graph = _open_graph(args.graph, writable=True, retries=6)
    if graph is None:
        print(f"error: no graph at {args.graph} (run `openwiki graph-build` first).", file=sys.stderr)
        return 2
    if not getattr(graph, "writable", False):
        print("error: graph is locked by another process (stop `serve`/`chat` first).", file=sys.stderr)
        graph.close()
        return 2
    ops = {"records": 0}
    try:
        folded = graph.fold_usage()
        embedder = _decay_embedder(args)
        if embedder is not None and graph.pending_ops():
            try:
                ops = graph.fold_journal(embedder, authority=_world_authority(getattr(args, "project_obj", None)))
            except Exception:
                pass
        result = graph.decay(half_life_days=args.half_life, floor=args.floor)
    finally:
        graph.close()
    if folded["records"]:
        print(f"Folded in {folded['records']} pending read-usage record(s) "
              f"({folded['reinforced']} reinforcement(s)).")
    if ops.get("records"):
        print(f"Folded in {ops['records']} queued op(s) "
              f"({ops.get('remembered', 0)} fact(s), {ops.get('reindexed', 0)} page re-sync(s), "
              f"{ops.get('retired', 0)} closed, {ops.get('confirmed', 0)} confirmed, {ops.get('forgotten', 0)} forgotten).")
    print(f"Decayed {result['edges']} reinforced edge(s): "
          f"{result['decayed']} kept, {result['pruned']} pruned "
          f"(half-life {args.half_life}d, floor {args.floor}) → {args.graph}")
    return 0


def _cmd_remember(args: argparse.Namespace) -> int:
    """Path B (B2/B3): capture a session transcript into the graph's remembered tier."""
    project = getattr(args, "project_obj", None)
    if project is not None and not project.memory_enabled:
        print(f"error: memory is disabled for project '{project.name}' (Wiki mode).\n"
              "  enable Second Brain mode: add  enabled = true  under [memory] in openwiki.toml.",
              file=sys.stderr)
        return 2
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (run `openwiki index` — needed for the embedder).",
              file=sys.stderr)
        return 2
    if not args.transcript.is_file():
        print(f"error: transcript not found: {args.transcript}", file=sys.stderr)
        return 2
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    session_id = args.session or args.transcript.stem
    sdate = args.session_date if args.session_date is not None else session_date_of(session_id)
    if not args.graph.exists():
        print(f"error: no graph at {args.graph} (run `openwiki graph-build` first).", file=sys.stderr)
        return 2
    # capture first — the model call holds no graph lock
    chat = OllamaChat(model=args.model, host=args.host, temperature=0.2)
    print(f"Capturing session '{session_id}' with {chat.name} …", file=sys.stderr)
    rep: dict = {}
    facts, dropped = capture_session_detailed(chat, args.transcript.read_text(encoding="utf-8"),
                                              session_date=sdate, report=rep)
    if rep.get("redacted"):         # P0: credentials never reach the capture model
        print(f"  ✗ redacted {rep['redacted']} credential(s) from the transcript before capture",
              file=sys.stderr)
    for f in facts:
        since = f"  (since {format_date(f.valid_from)})" if f.valid_from is not None else ""
        many = "  [many]" if f.cardinality == "many" else ""
        src = f"  <{f.source}>" if f.source else ""
        print(f"  · {f.subject} {f.predicate} {f.object}{since}{many}{src}", file=sys.stderr)
    for f in dropped:              # P0: injected instructions never become memory
        print(f"  ✗ scrubbed (instruction-like): {f.subject} {f.predicate} {f.object}",
              file=sys.stderr)
    # two phases: the model checks run on a read-only connection, the write lock is held to apply
    res = _write_memory(args.graph, index.embedder, session_id=session_id, facts=facts,
                        session_date=sdate, correct=args.correct,
                        coexist=_coexist_check(args.model, args.host),
                        resolve=_attribute_resolver(args.model, args.host),
                        authority=_world_authority(getattr(args, "project_obj", None)))
    if res is None:
        # the graph stayed locked (a build, `serve --sync`, a long `sleep`): the facts are queued to the
        # journal — the next writable pass folds them in. Writes are deferred, never lost.
        print(f"Graph busy — queued {len(facts)} fact(s) for '{session_id}' to the journal; they'll be "
              f"folded on the next writable pass → {args.graph}")
        return 0
    result = res["remembered"] or {"added": 0, "duplicates": 0, "facts": 0}
    sup = f", {result['superseded']} superseded" if result.get("superseded") else ""
    if result.get("retracted"):
        sup += f" ({result['retracted']} retracted)"
    hist = f", {result['historical']} historical" if result.get("historical") else ""
    if result.get("resolved"):
        hist += f", {result['resolved']} matched to an existing attribute"
    n_scrubbed = len(dropped) + result.get("scrubbed", 0)
    if n_scrubbed:
        hist += f", {n_scrubbed} scrubbed"
    when = f" [session {format_date(sdate)}]" if sdate is not None else ""
    print(f"Remembered '{session_id}'{when}: {result['added']} new, {result['duplicates']} duplicate"
          f"{sup}{hist} ({result['facts']} captured) → {args.graph}  (write lock {res['lock_s']} s)")
    print('  now try:  openwiki recall "<a question>"')
    return 0


def _cmd_backfill(args: argparse.Namespace) -> int:
    """Path B / B7: backfill the memory tier from Claude Code transcripts — each UTC day becomes
    one dated session (``<prefix>YYYY-MM-DD``), cut into bounded capture windows, so the
    valid-time merge orders facts by when they happened (a later day's change closes an earlier
    value). Host-injected blocks + compaction summaries are skipped. Needs a writable graph."""
    from .claude_code_template import split_transcripts_by_window

    project = getattr(args, "project_obj", None)
    if project is not None and not project.memory_enabled:
        print(f"error: memory is disabled for project '{project.name}' (Wiki mode).", file=sys.stderr)
        return 2
    files: list = []
    for spec in args.transcripts:
        spec = Path(spec).expanduser()
        files.extend(sorted(spec.glob("*.jsonl")) if spec.is_dir() else [spec])
    files = [f for f in files if f.is_file()]
    if not files:
        print("error: no Claude Code transcript (.jsonl) found.", file=sys.stderr)
        return 2
    days = split_transcripts_by_window([f.read_text(encoding="utf-8", errors="ignore") for f in files],
                                       max_chars=max(2000, int(args.max_chars)))
    lo = format_date(args.since) if args.since is not None else ""
    hi = format_date(args.until) if args.until is not None else "9999"
    days = [(d, w) for d, w in days if lo <= d <= hi]
    n_windows = sum(len(w) for _, w in days)
    print(f"Backfill: {len(files)} transcript(s) → {len(days)} day(s), {n_windows} capture window(s)",
          file=sys.stderr)
    if args.dry_run or not days:
        for day, windows in days:
            print(f"  {args.prefix}{day}: {len(windows)} window(s), "
                  f"{sum(len(w) for _, w in windows) // 1000}k chars")
        return 0
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (run `openwiki build` — needed for the embedder).",
              file=sys.stderr)
        return 2
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    graph = _open_graph(args.graph, writable=True, retries=6)
    if graph is None or not getattr(graph, "writable", False):
        print("error: could not open the graph writable (stop `serve`/`chat` first).", file=sys.stderr)
        if graph is not None:
            graph.close()
        return 2
    chat = _capture_chat(args.model, args.host)
    coexist = _coexist_check(args.model, args.host)
    resolve = _attribute_resolver(args.model, args.host)
    totals = {"facts": 0, "added": 0, "duplicates": 0, "superseded": 0, "retracted": 0,
              "historical": 0, "resolved": 0, "scrubbed": 0, "redacted": 0}
    failed: list = []
    skipped = 0
    started = time.time()
    try:
        done = set() if args.redo else {r[0] for r in graph._rows(
            "MATCH (s:Session)-[:ASSERTS]->(:Assertion) RETURN DISTINCT s.id;")}
        for i, (day, windows) in enumerate(days, 1):
            sid, sdate = f"{args.prefix}{day}", parse_date(day)
            if sid in done:                     # resume: this day is already in memory
                skipped += 1
                continue
            for j, (start, window) in enumerate(windows, 1):
                # valid from the window's first turn (intra-day order), else the day
                wdate = parse_date(start[:19]) or sdate
                try:                            # one bad window (timeout, garbage) never aborts the run
                    rep: dict = {}
                    facts, dropped = capture_session_detailed(chat, window, session_date=wdate, report=rep)
                    totals["scrubbed"] += len(dropped)
                    totals["redacted"] += rep.get("redacted", 0)
                    res = graph.remember(sid, facts, index.embedder, session_date=wdate,
                                         coexist=coexist, resolve=resolve,
                                         authority=_world_authority(getattr(args, "project_obj", None)))
                except Exception as exc:
                    failed.append(f"{sid}#{j}")
                    print(f"  ! {sid} window {j}/{len(windows)} failed: {exc}", file=sys.stderr, flush=True)
                    continue
                for key in totals:
                    totals[key] += res.get(key, 0)
            print(f"  [{i}/{len(days)}] {sid}: {len(windows)} window(s) · {totals['added']} new / "
                  f"{totals['duplicates']} dup / {totals['resolved']} resolved / "
                  f"{totals['superseded']} superseded so far "
                  f"({(time.time() - started) / 60:.1f} min)", file=sys.stderr, flush=True)
    finally:
        graph.close()
    note = f", {skipped} day(s) already in memory skipped" if skipped else ""
    print(f"Backfilled {len(days) - skipped} day(s): {totals['added']} new fact(s), {totals['duplicates']} "
          f"re-affirmed, {totals['resolved']} matched to an existing attribute, "
          f"{totals['scrubbed']} instruction-like scrubbed, {totals['redacted']} credential(s) redacted, "
          f"{totals['superseded']} superseded ({totals['retracted']} retracted), "
          f"{totals['facts']} captured{note} → {args.graph}")
    if failed:
        print(f"  {len(failed)} window(s) failed ({', '.join(failed[:8])}{' …' if len(failed) > 8 else ''}) "
              f"— re-run with --since <day> --redo to retry.", file=sys.stderr)
    return 0


def _lexical_arg(args: argparse.Namespace) -> float:
    """Hybrid recall's BM25 weight: ``--lexical``, else the project's ``[memory] lexical_weight``, else the default."""
    if getattr(args, "lexical", None) is not None:
        return max(0.0, args.lexical)
    project = getattr(args, "project_obj", None)
    return project.lexical_weight if project is not None else RECALL_WEIGHT


def _temporal_arg(args: argparse.Namespace) -> float:
    """The time-window weight: ``--temporal``, else the project's ``[memory] temporal_weight``, else the default."""
    if getattr(args, "temporal", None) is not None:
        return max(0.0, args.temporal)
    project = getattr(args, "project_obj", None)
    return project.temporal_weight if project is not None else WINDOW_WEIGHT


def _cmd_recall(args: argparse.Namespace) -> int:
    """Path B (B6): show the remembered facts most relevant to a query."""
    project = getattr(args, "project_obj", None)
    if project is not None and not project.memory_enabled:
        print("(memory is disabled — Wiki mode; set [memory] enabled = true to enable recall)")
        return 0
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (run `openwiki index` — needed for the embedder).",
              file=sys.stderr)
        return 2
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    graph = _open_graph(args.graph, writable=False)
    if graph is None:
        print(f"error: no graph at {args.graph}.", file=sys.stderr)
        return 2
    as_of, known_at = getattr(args, "as_of", None), getattr(args, "known_at", None)
    timeline = getattr(args, "timeline", False)
    try:
        if timeline:
            hits = graph.timeline(args.query, index.embedder, groups=min(args.top_k, 3))
        else:
            hits = graph.recall(args.query, index.embedder, k=args.top_k,
                                include_superseded=getattr(args, "include_superseded", False),
                                as_of=as_of, known_at=known_at, lexical=_lexical_arg(args),
                                temporal=_temporal_arg(args))
    finally:
        graph.close()
    if not hits:
        print("(no relevant memory — capture sessions with `openwiki remember` first)")
        return 0
    if timeline:
        print(_format_timeline(hits))
        return 0
    view = ([f"true as of {format_date(as_of)}"] if as_of is not None else []) + \
           ([f"as believed on {format_date(known_at)}"] if known_at is not None else [])
    if view:
        print(f"[{' · '.join(view)}]")
    print(format_memory(hits))
    print("\nscores:", file=sys.stderr)
    for h in hits:
        mark = "" if h.get("in_view", True) else f"  ⊘{h.get('status', 'superseded')}"
        print(f"  {h['score']:.3f} (cos {h['cos']:.3f})  {h['subject']} {h['predicate']} "
              f"{h['object']}  [{h['session_id']}]{mark}", file=sys.stderr)
    return 0


_TIMELINE_MARK = {"current": "●", "past": "○", "future": "◌", "retracted": "✗", "forgotten": "·"}


def _format_timeline(groups: list) -> str:
    """B7 ``recall --timeline``: each subject+predicate's history, oldest valid time first —
    the interval, the value, when it was recorded (and retracted), and which session."""
    out = []
    for g in groups:
        out.append(f"{g['subject']} {g['predicate']} …   (match {g['cos']:.2f})")
        for r in g["records"]:
            when = format_interval(r["valid_from"], r["valid_to"]) or "?"
            rec = f"recorded {format_date(r['created_at'])}"
            if r.get("expired_at") is not None:
                rec += f", retracted {format_date(r['expired_at'])}"
            out.append(f"  {_TIMELINE_MARK.get(r['status'], '?')} {when:<26} {r['object']}"
                       f"   ({rec}; {r['session_id']})")
        out.append("")
    out.append("● current  ○ past  ◌ planned  ✗ retracted")
    return "\n".join(out)


def _same_path(a, b) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return False


def _session_files(project: Project, repo=None) -> list:
    """The transcripts session search covers for ``project``: ``[memory] transcripts`` (files or folders), the
    Claude Code folder of ``repo`` (default: the working directory) when its hooks are bound to this project,
    every session the capture hook has seen (``capture-state.json``), and the project's session sources."""
    from .handoff import bound_project, claude_home, claude_slug
    found: list = []

    def add(p: Path) -> None:
        if p.is_dir():
            found.extend(sorted(x for x in p.iterdir()
                                if x.is_file() and x.suffix.lower() in (".jsonl", ".md", ".txt")))
        elif p.is_file():
            found.append(p)

    for p in project.transcripts:
        add(p)
    base = claude_home() / "projects"
    repo = Path(repo or os.getcwd())
    bound = bound_project(repo)
    if bound is not None and _same_path(bound, project.root):
        folder = base / claude_slug(repo)
        if not folder.is_dir() and base.is_dir():   # Windows paths are case-insensitive; the folder name is not
            folder = next((d for d in base.iterdir() if d.is_dir() and d.name.lower() == folder.name.lower()),
                          folder)
        if folder.is_dir():
            found.extend(sorted(folder.glob("*.jsonl")))
    try:
        seen = json.loads(_capture_state_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    for sid in (seen if isinstance(seen, dict) else {}):
        if base.is_dir() and re.fullmatch(r"[A-Za-z0-9._-]+", str(sid)):
            found.extend(base.glob(f"*/{sid}.jsonl"))
    for p in project.session_paths():
        add(Path(p))
    unique: dict = {}
    for p in found:
        unique.setdefault(os.path.normcase(str(p.resolve())), p)
    return list(unique.values())


def _cmd_sessions(args: argparse.Namespace) -> int:
    """Session search (v0.108): the raw transcripts of earlier sessions, searched by full text — verbatim,
    dated excerpts (``search``), or what the search covers (``list``)."""
    from .sessions import SessionCorpus, format_excerpts
    project = getattr(args, "project_obj", None)
    if project is None or not project.memory_enabled:
        print("(session search belongs to Second Brain projects — run it in one with [memory] enabled = true)")
        return 0
    if args.sessions_cmd == "lessons":
        return _session_lessons(args, project, _session_files(project, args.repo))
    corpus = SessionCorpus(_session_files(project, args.repo))
    if args.sessions_cmd == "list":
        rows = corpus.sessions()
        for s in rows:
            print(f"{s['first'][:16].replace('T', ' ') or '?':<16} → {s['last'][:16].replace('T', ' ') or '?':<16} "
                  f"{s['turns']:>6} turns  {s['session']}")
        print(f"({len(rows)} session(s), {sum(s['turns'] for s in rows)} turns)" if rows else
              "(no session transcripts found — hooked sessions appear once captured; add more with "
              "[memory] transcripts)")
        return 0
    hits = corpus.index().search(args.query, k=max(1, args.top_k), context=max(0, args.context),
                                 since=args.since or "", until=args.until or "")
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=1))
    else:
        print(format_excerpts(hits) or "(no turn of an earlier session matches)")
    return 0


LESSONS_FILE = "lessons.jsonl"   # .openwiki/: one distilled lesson (or none) per resolved failure (v0.111)


def _session_lessons(args: argparse.Namespace, project: Project, files) -> int:
    """Procedural lessons from failures (v0.111): resolved tool failures in the transcripts → one lesson each from
    the local model (cached in ``.openwiki/lessons.jsonl``, so a run distills only new failures) → the lessons learned
    on ``--min-days`` different days, for a person to check and record. Nothing is stored in memory."""
    from .sessions import distill_lesson, failure_episodes, recurring_lessons
    episodes = []
    for f in files:
        if f.suffix.lower() == ".jsonl":
            try:
                episodes += failure_episodes(f.read_text(encoding="utf-8", errors="ignore"), f.stem)
            except OSError:
                continue
    cache_path = project.state_dir / LESSONS_FILE
    cache: dict = {}
    if cache_path.is_file():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                cache[rec["key"]] = rec
            except (ValueError, KeyError, TypeError):
                continue
    new = [ep for ep in episodes if ep.key not in cache]
    if new:
        chat = OllamaChat(model=args.model, host=args.host, temperature=0.0, timeout=600.0,
                          options={"num_predict": 160})
        print(f"(distilling {len(new)} new failure(s) with {args.model} …)", file=sys.stderr)
        t0 = time.time()
        project.state_dir.mkdir(parents=True, exist_ok=True)
        with cache_path.open("a", encoding="utf-8") as fh:
            for ep in new:
                if args.budget is not None and time.time() - t0 > args.budget:
                    print("(time budget reached — run again to distill the rest)", file=sys.stderr)
                    break
                rec = {"key": ep.key, "ts": ep.ts, "tool": ep.tool, "lesson": distill_lesson(chat, ep),
                       "failing": ep.failing[:300], "fix": ep.fix[:300]}
                cache[ep.key] = rec
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
    keys = {ep.key for ep in episodes}
    items = [r for k, r in cache.items() if k in keys and r.get("lesson")]
    groups = []
    if items:
        if not (args.index / "index.json").is_file():
            print(f"error: no index at {args.index} (needed for the embedder that groups lessons).", file=sys.stderr)
            return 2
        embedder = SemanticIndex.load(args.index).embedder
        if isinstance(embedder, OllamaEmbedder):
            embedder.host = args.host.rstrip("/")
        groups = recurring_lessons(items, embedder.embed_documents([r["lesson"] for r in items]),
                                   threshold=args.threshold, min_days=max(1, args.min_days))
    if args.json:
        print(json.dumps(groups, ensure_ascii=False, indent=1))
        return 0
    print(f"{len(episodes)} failure(s) that were then fixed · {len(items)} lesson(s) distilled · "
          f"{len(groups)} learned on {args.min_days}+ different days")
    if not groups:
        return 0
    print("Check each; record the ones that hold where the agent always sees them — CLAUDE.md, CLAUDE.local.md, the "
          "host's own memory — or with wiki_remember.\n")
    for n, g in enumerate(groups, 1):
        ex = g["members"][-1]
        print(f"{n}. {g['lesson']}")
        print(f"   learned {g['count']} time(s) on {g['days']} days ({g['first']} … {g['last']}); last failed: "
              f"`{_trunc(ex['failing'].splitlines()[0] if ex['failing'] else '', 90)}` → worked: "
              f"`{_trunc(ex['fix'].splitlines()[0] if ex['fix'] else '', 90)}`")
    return 0


def _cmd_context(args: argparse.Namespace) -> int:
    """Path B (B6): assemble a session's memory context for a query — identity (DNA) +
    decay-weighted recall (activation) + relevant consolidated themes (attractors)."""
    project = getattr(args, "project_obj", None)
    if project is not None and not project.memory_enabled:
        print("(memory is disabled — Wiki mode; set [memory] enabled = true to assemble context)")
        return 0
    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (run `openwiki index` — needed for the embedder).",
              file=sys.stderr)
        return 2
    index = SemanticIndex.load(args.index)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = args.host.rstrip("/")
    graph = _open_graph(args.graph, writable=False)
    if graph is None:
        print(f"error: no graph at {args.graph}.", file=sys.stderr)
        return 2
    identity = args.identity if args.identity is not None else (project.identity if project else "")
    # default the budget to the project's; --max-chars overrides; 0 means unbounded
    if args.max_chars is not None:
        max_chars = None if args.max_chars <= 0 else args.max_chars
    else:
        max_chars = project.context_budget if project else None
    use_probes = args.probes if args.probes is not None else bool(project and project.memory_probes)
    probes = _memory_probes(args.query, args.model, args.host) if use_probes else None
    top_k = args.top_k if args.top_k is not None else (project.context_k if project else 16)
    try:
        use_slice = args.slice if args.slice is not None else bool(project and project.world_slice)
        context = graph.context_for(args.query, index.embedder, identity=identity,
                                    k=top_k, max_themes=args.themes, max_chars=max_chars,
                                    as_of=getattr(args, "as_of", None), probes=probes,
                                    lexical=_lexical_arg(args), temporal=_temporal_arg(args),
                                    world=_world_slice(project, force=True) if use_slice else None)
    finally:
        graph.close()
    if not context.strip():
        print("(no memory to assemble — capture sessions with `openwiki remember` "
              "and `openwiki consolidate` first)")
        return 0
    print(context)
    return 0


_KIND_LABEL = {
    "similar": "SIMILAR_TO", "references": "REFERENCES", "shared_entity": "shared-entity",
    "relation": "RELATED_TO", "child_of": "CHILD_OF", "next": "NEXT",
}


def _print_coupling_report(res: dict) -> None:
    """Human-readable rendering of the graph↔semantic coupling fingerprint."""
    prof = res["edge_profile"]
    overlap = res["neighbor_overlap"]
    null = prof.get("_null", {})
    print(f"\nWorld-model coupling · {res['pages']} pages "
          f"· random-pair cosine ≈ {null.get('mean', 0):.3f}\n")
    print(f"  {'edge type':<14}{'n':>6}{'cos(mean)':>11}{'median':>9}"
          f"{'vs null':>9}{'kNN overlap':>13}")
    print(f"  {'-' * 61}")
    for kind in ("similar", "references", "shared_entity", "relation", "child_of", "next"):
        p = prof.get(kind, {})
        n = p.get("n", 0)
        ov = overlap.get(kind)
        ov_s = "—" if ov is None else f"{ov:.2f}"
        if not n:
            print(f"  {_KIND_LABEL[kind]:<14}{0:>6}{'—':>11}{'—':>9}{'—':>9}{ov_s:>13}")
            continue
        print(f"  {_KIND_LABEL[kind]:<14}{n:>6}{p['mean']:>11.3f}{p['median']:>9.3f}"
              f"{p['lift']:>+9.3f}{ov_s:>13}")

    coh = res["community_coherence"]
    print()
    if coh.get("available"):
        print(f"  Community coherence: silhouette {coh['silhouette']:+.3f} · "
              f"ARI vs k-means {coh['ari']:+.3f}  ({coh['communities']} communities)")
    else:
        print(f"  Community coherence: n/a ({coh.get('reason', 'unavailable')})")

    reach = res["graph_reach"]
    frac = reach.get("non_semantic_fraction")
    print("\n  ── Headline: graph reach ──")
    if frac is None:
        print("  No non-similarity edges (references/shared-entity/relations) to measure —")
        print("  build entities/relations (`graph-build --relations`) for the reach metric.")
    else:
        print(f"  {frac:.0%} of the graph's {reach['pairs']} non-similarity connections link pages")
        print(f"  the embedder would NOT rank as neighbors (cosine ≤ the random-pair median "
              f"{reach['null_median']:.3f}).")
        print(f"  → that much of the graph's structure is reach semantic similarity alone misses.")
    print()


def _trunc(s: str, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def _print_gaps_report(res: dict) -> None:
    """Human-readable rendering of the gap/hygiene mining — an actionable to-do list."""
    links = res["link_candidates"]
    print("\n── Missing cross-references ── (co-mention entities, but neither cites the other)")
    if not links:
        print("  none — every entity-sharing page pair is already connected (or no entities).")
    for c in links:
        print(f"  {c['shared_entities']:>2} shared · cos {c['cosine']:.2f}  "
              f"{_trunc(c['a_title'], 32):<32} ↔ {_trunc(c['b_title'], 32)}")

    red = res["redundant_pages"]
    print("\n── Near-duplicate pages ── (very high embedding similarity)")
    if not red:
        print("  none above the redundancy threshold.")
    for c in red:
        print(f"  cos {c['cosine']:.3f}  {_trunc(c['a_title'], 32):<32} ↔ {_trunc(c['b_title'], 32)}")

    iso = res["isolated_pages"]
    print("\n── Isolated pages ──")
    print("  semantic outliers (nearest neighbor is far):")
    for p in iso["semantic_outliers"]:
        print(f"    nn-cos {p['nn_cosine']:.3f}  {_trunc(p['title'], 48)}")
    orphans = iso["structural_orphans"]
    if orphans:
        print("  structural orphans (no similar / reference / entity edge):")
        for o in orphans:
            print(f"    {_trunc(o.get('title', o.get('slug', '?')), 48)}")

    ents = res["entity_merge_candidates"]
    print("\n── Entity-merge candidates ── (same type, near-duplicate names, not resolved)")
    if not ents:
        print("  none — run `graph-build --resolve-entities`, or the graph has no entities.")
    for e in ents:
        print(f"  sim {e['similarity']:.2f}  [{_trunc(e['type'], 14):<14}]  "
              f"{_trunc(e['a'], 26):<26} ≈ {_trunc(e['b'], 26)}")
    print()


def _fmt_num(v, signed: bool = False) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return (f"{v:+.3f}" if signed else f"{v:.3f}")
    return (f"{v:+d}" if signed and isinstance(v, int) else str(v))


def _print_compare_report(rows: list, label_a: str, label_b: str) -> None:
    """Side-by-side world-model fingerprint diff (A = current, B = the --compare target)."""
    print(f"\nWorld-model comparison\n  A = {label_a}\n  B = {label_b}\n")
    print(f"  {'metric':<20}{'A':>10}{'B':>10}{'Δ (B−A)':>12}")
    print("  " + "-" * 52)
    for r in rows:
        print(f"  {r['metric']:<20}{_fmt_num(r['a']):>10}{_fmt_num(r['b']):>10}"
              f"{_fmt_num(r['delta'], signed=True):>12}")
    notable = notable_differences(rows, top=3)
    if notable:
        print("\n  Notable differences:")
        for r in notable:
            direction = "higher" if r["delta"] > 0 else "lower"
            print(f"    B's {r['metric']} is {direction} by {abs(r['delta']):.3f}")
    else:
        print("\n  No rate differences — the two world models are structurally equivalent.")
    print()


def _resolve_compare_fingerprint(path: str, k: int):
    """Load the fingerprint to compare against: a saved `analyze --json` file, or compute it
    live from a project dir / an output dir (index/ + graph/). Returns ``(fingerprint, label)``."""
    p = Path(path)
    if p.is_file():
        fp = json.loads(p.read_text(encoding="utf-8"))
        return fp, p.name
    if p.is_dir():
        if (p / "openwiki.toml").is_file():
            proj = Project.load(p)
            index_dir, graph_dir = proj.index_dir, proj.graph_path
        elif (p / "index" / "index.json").is_file():
            index_dir, graph_dir = p / "index", p / "graph"
        else:
            raise FileNotFoundError(
                f"{p} is not a project (openwiki.toml) or an output dir (index/ + graph/).")
        if not (index_dir / "index.json").is_file():
            raise FileNotFoundError(f"no index at {index_dir}.")
        other = SemanticIndex.load(index_dir)
        g = _open_graph(graph_dir, writable=False)
        if g is None:
            raise FileNotFoundError(f"no graph at {graph_dir}.")
        try:
            return analyze_coupling(other, g, k=k), str(p)
        finally:
            g.close()
    raise FileNotFoundError(f"nothing to compare at {path}.")


def _print_review(review: dict) -> None:
    """The current facts of kinds that go stale, by kind (most often stale first), each as ``wiki_remember``'s
    ``replaces`` line: check each against the project; record the new state and replace the line, or keep it."""
    print(f"{review['count']} current fact(s) of kinds that go stale ({review['share']:.0%} of memory) — check each "
          f"against the project; for an outdated one, record the new state with wiki_remember and put the line in "
          f"`replaces` (on a labeled sample about 1 in 4 was outdated).")
    kind = None
    for r in review["facts"]:
        if r["kind"] != kind:
            kind = r["kind"]
            print(f"\n## {kind} ({review['by_kind'][kind]})")
        print(r["line"])


def _print_memory_report(res: dict) -> None:
    """Human-readable rendering of the Path B memory-tier dynamics."""
    c = res["counts"]
    print(f"\nMemory-tier dynamics · {c['sessions']} sessions · {c['current']} current facts "
          f"({c['superseded']} superseded) · {c['themes']} themes\n")

    rev = res["revision"]
    print(f"  Belief revision:  {rev['revision_rate']:.0%} of all facts have been superseded "
          f"({rev['superseded']} overwritten: {rev.get('world_changes', rev['superseded'])} world "
          f"change(s), {rev.get('corrections', 0)} correction(s))"
          + (f" · {rev['planned']} planned" if rev.get("planned") else ""))

    con = res["consolidation"]
    ts = con["theme_sizes"]
    print(f"  Consolidation:    {con['coverage']:.0%} of current facts folded into {con['themes']} "
          f"themes · avg {con['avg_theme_size']} facts/theme (sizes {ts['min']}–{ts['max']})")

    t = res["temperature"]
    print(f"  Temperature:      {t['hot']} hot / {t['warm']} warm / {t['cold']} cold "
          f"(half-life {t['half_life_days']:g}d) · mean eff-weight {t['mean_effective_weight']:.2f}")
    print(f"                    mean confidence {t['mean_confidence']:.2f} · "
          f"{t['reaffirmed_fraction']:.0%} re-affirmed (>1)")

    b = res["breadth"]
    tops = ", ".join(f"{p['predicate']}×{p['count']}" for p in b["top_predicates"][:5])
    print(f"  Breadth:          {b['distinct_subjects']} subjects · {b['distinct_predicates']} "
          f"predicates{('  ·  top: ' + tops) if tops else ''}")

    rv = res.get("review") or {}
    if rv.get("count"):
        kinds = " · ".join(f"{k} {n}" for k, n in rv["by_kind"].items())
        print(f"  To review:        {rv['count']} current facts of kinds that go stale ({rv['share']:.0%}) — {kinds}"
              f"\n                    (`analyze memory --review` lists them; ~1 in 4 was stale on a labeled sample)")

    growth = res["growth"]
    if growth:
        print("\n  Growth (facts per session, oldest first):")
        peak = max(g["facts"] for g in growth) or 1
        for g in growth:
            bar = "█" * max(1, round(20 * g["facts"] / peak))
            print(f"    {_trunc(g['session_id'], 22):<22} {bar} {g['facts']}")
    print()


def _cmd_analyze(args: argparse.Namespace) -> int:
    """World-model analysis: **coupling** (P1 — where the graph agrees with vs. adds to the
    embedding space), **gaps** (P3 — ranked improvement candidates), a coupling **--compare**
    diff (P3b), or **memory** (P4 — Path B memory-tier dynamics). Read-only + offline."""
    if args.what != "coupling" and args.compare:
        print("error: --compare works with coupling only.", file=sys.stderr)
        return 2

    if args.what == "memory":            # graph-only (no embeddings needed)
        graph = _open_graph(args.graph, writable=False)
        if graph is None:
            print(f"error: no graph at {args.graph} (build it with `openwiki graph-build`).",
                  file=sys.stderr)
            return 2
        try:
            from .world.observe import governed_predicate
            res = analyze_memory(graph, governed=governed_predicate(getattr(args, "project_obj", None)))
        finally:
            graph.close()
        if not res.get("available"):
            print("(no memory tier — Second Brain mode with `remember`ed sessions populates it)")
            return 0
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif getattr(args, "review", False):
            _print_review(res["review"])
        else:
            _print_memory_report(res)
        return 0

    if not (args.index / "index.json").is_file():
        print(f"error: no index at {args.index} (run `openwiki index` first).", file=sys.stderr)
        return 2
    graph = _open_graph(args.graph, writable=False)
    if graph is None:
        print(f"error: no graph at {args.graph} (build it with `openwiki graph-build`).", file=sys.stderr)
        return 2
    try:
        index = SemanticIndex.load(args.index)
        if args.what == "gaps":
            res = analyze_gaps(index, graph, top=args.top)
        else:
            res = analyze_coupling(index, graph, k=args.k)
    finally:
        graph.close()

    if args.compare:                     # coupling-only (guarded above)
        try:
            other, label_b = _resolve_compare_fingerprint(args.compare, args.k)
        except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if not is_coupling_fingerprint(other):
            print(f"error: {args.compare} is not a coupling fingerprint "
                  "(save one with `analyze --json`).", file=sys.stderr)
            return 2
        rows = diff_fingerprints(res, other)
        if args.as_json:
            print(json.dumps({"a": res, "b": other, "diff": rows}, ensure_ascii=False, indent=2))
        else:
            _print_compare_report(rows, str(args.index), label_b)
        return 0

    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.what == "gaps":
        _print_gaps_report(res)
    else:
        _print_coupling_report(res)
    return 0


def _cmd_hook(args: argparse.Namespace) -> int:
    """Host-lifecycle memory hook (B6): reads the Claude Code event JSON on stdin and either
    **injects** recalled memory (UserPromptSubmit → stdout) or **captures** the session
    (SessionEnd/PreCompact → remember). **Always exits 0** — a hook must never block the
    session (exit 2 on UserPromptSubmit would reject the prompt). Fail-soft throughout."""
    try:
        job = getattr(args, "payload", None)
        if job is not None:                        # the detached capture worker (see _spawn_capture)
            payload = json.loads(Path(job).read_text(encoding="utf-8"))
            Path(job).unlink(missing_ok=True)
            payload["_worker"] = True
        else:
            raw = sys.stdin.read()
            payload = json.loads(raw) if raw.strip() else {}
        if isinstance(payload, dict):
            _run_hook(args.event, payload, getattr(args, "project", None))
    except Exception as exc:      # fail-soft: stderr goes to the host's debug log only
        print(f"openwiki hook '{getattr(args, 'event', '?')}': {exc}", file=sys.stderr)
    return 0


def _run_hook(event: str, payload: dict, project_dir=None) -> None:
    # an explicit binding wins; else discover from the session's cwd — deliberately *not* the
    # registry's active project (that would feed every Claude Code session into one memory)
    project = Project.load(project_dir) if project_dir else Project.find(payload.get("cwd") or None)
    if project is None:
        return
    name = f"hook {event}" + (" worker" if payload.get("_worker") else "")
    with runlog.run(name, project.state_dir):
        _run_project_hook(event, payload, project)


def _run_project_hook(event: str, payload: dict, project: Project) -> None:
    if event == "resume":            # a handoff needs no memory tier — Wiki-mode projects have them too
        _hook_resume(project, payload)
        return
    if not project.memory_enabled:
        runlog.note(skipped="wiki mode")
        return   # Wiki mode → nothing to inject or capture
    if event == "inject":
        _hook_inject(project, payload)
    elif event == "capture":
        _hook_capture(project, payload)
    elif event == "fold":
        _hook_fold(project, payload)


def _hook_embedder(project: Project):
    """Load the project's index embedder with its host set (or None if no index)."""
    if not (project.index_dir / "index.json").is_file():
        return None
    index = SemanticIndex.load(project.index_dir)
    if isinstance(index.embedder, OllamaEmbedder):
        index.embedder.host = project.setting("models", "host", DEFAULT_HOST).rstrip("/")
    return index.embedder


# Chore prompts need no memory (v0.101): a git operation, a slash command, a bare acknowledgement. Matched against the
# whole prompt — "push and proceed with X" is a task and keeps its memory. Hermes skips recall for its trivial prompts;
# on the dogfooding session its greeting list matched 1 of 465 prompts, release chores 75 (memory-systems-review §12).
_CHORE_GIT = re.compile(
    r"(?:git\s+)?(?:push|pull|fetch|commit)(?:\s+(?:it|this|that|them|now|please|everything|the\s+changes))?"
    r"(?:\s+and\s+(?:push|pull|tag(?:\s+it)?(?:\s+as)?\s+v?\d+(?:\.\d+)*))?(?:\s+(?:now|please))?"
    r"|tag(?:\s+it)?(?:\s+as)?\s+v?\d+(?:\.\d+)*(?:\s+and\s+push)?")
_CHORE_ACK = re.compile(
    r"yes|no|ok|okay|sure|thanks|thank you|y|n|yep|nope|yeah|nah|k|continue|go ahead|go on|do it|proceed|got it"
    r"|cool|nice|great|done|next|lgtm|ja|nein|danke|weiter|mach weiter|passt")


def chore_kind(prompt: str, extra=()) -> Optional[str]:
    """Is ``prompt`` a chore that needs no memory? → ``"command"`` (a slash command), ``"git"``
    (push / pull / commit / tag, alone or combined: "push and tag v0.98.0"), ``"ack"`` (a bare
    acknowledgement: "ok", "continue"), ``"custom"`` (one of ``extra``, regexes matched against the
    whole prompt) — or ``None``. Case-insensitive; surrounding whitespace and trailing punctuation
    are ignored."""
    text = re.sub(r"\s+", " ", str(prompt or "").strip()).lower().rstrip(" .!?,;:")
    if not text:
        return None
    if text.startswith("/"):
        return "command"
    if _CHORE_GIT.fullmatch(text):
        return "git"
    if _CHORE_ACK.fullmatch(text):
        return "ack"
    for pattern in extra or ():
        try:
            if re.fullmatch(pattern, text, re.IGNORECASE):
                return "custom"
        except re.error:
            continue
    return None


def _session_has_turns(transcript_path) -> bool:
    """Has this session answered before? (An assistant turn in the transcript's last 64 KB.)"""
    try:
        path = Path(transcript_path)
        with path.open("rb") as fh:
            fh.seek(max(0, path.stat().st_size - 65536))
            tail = fh.read().decode("utf-8", errors="ignore")
    except (OSError, TypeError, ValueError):
        return False
    return re.search(r'"type"\s*:\s*"assistant"', tail) is not None


def hook_skips(project: Project, prompt: str) -> Optional[str]:
    """The chore kind the inject hook skips ``prompt`` for (``chore_kind`` with the project's ``skip_prompts``), or
    ``None`` — also ``None`` with ``[memory] skip_chores = false``. An ``"ack"`` is skipped only once the session has
    answered (``_skip_memory``)."""
    return chore_kind(prompt or "", project.skip_prompts) if project.skip_chores else None


def _skip_memory(project: Project, payload: dict) -> bool:
    """No memory for a chore prompt — except a bare acknowledgement that opens a session ("continue"
    after a restart is exactly when memory helps)."""
    kind = hook_skips(project, payload.get("prompt") or "")
    if kind is None:
        return False
    return kind != "ack" or _session_has_turns(payload.get("transcript_path"))


INJECT_STATE_FILE = "inject-state.json"     # per session: what the inject hook already gave it (v0.107)
INJECT_STATE_DAYS = 14                       # forget sessions not seen for this long


def _inject_state(project: Project) -> dict:
    path = project.state_dir / INJECT_STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_inject_state(project: Project, state: dict) -> None:
    cutoff = time.time() - INJECT_STATE_DAYS * 86400
    state = {sid: s for sid, s in state.items() if isinstance(s, dict) and s.get("updated", 0) >= cutoff}
    path = project.state_dir / INJECT_STATE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _reset_injected(project: Project, session_id) -> None:
    """A compaction or ``/clear`` dropped the earlier injections from the agent's context → give it everything
    again (the next prompt injects in full)."""
    state = _inject_state(project)
    if str(session_id or "") in state:
        state.pop(str(session_id))
        _save_inject_state(project, state)


INJECT_HEADER = ("Relevant memory from earlier sessions (OpenWiki Second Brain) — use if helpful; "
                 "this is not the user's current message:\n\n")


def hook_probes(project: Project, prompt: str) -> Optional[list]:
    """P1 cue-trigger probes for the inject hook — ``None`` unless ``[memory] probes``; bounded so the 30 s hook still
    injects (``_memory_probes``)."""
    if not project.memory_probes:
        return None
    return _memory_probes(prompt, project.setting("models", "chat", DEFAULT_CHAT),
                          project.setting("models", "host", DEFAULT_HOST))


def _world_overlay(project):
    """The read-time overlay (Path C, C1.6) for a prompt's context — the accepted bindings — or ``None``. Never
    raises: a broken world configuration costs the overlay, not the prompt."""
    if project is None or not getattr(project, "world_enabled", False) or not project.memory_enabled:
        return None
    try:
        from .world.observe import Overlay, read_accepted
        accepted = read_accepted(project.state_dir)
        if not accepted:                       # nothing accepted: no sensor setup (a git call) on the hook path
            return None
        from .world.bindings import load_world
        overlay = Overlay(load_world(project), accepted, project.state_dir, journal=journal_path(project.graph_path),
                          host=project.setting("models", "host", DEFAULT_HOST))
        return overlay if overlay.active else None
    except Exception:
        return None


def _world_slice(project, force: bool = False):
    """The world slice (Path C, C2.7) for a prompt's context — with ``[world] slice`` on (``force``: on for this
    call, the world model still required) — or ``None``. Never raises: a broken world configuration costs the slice,
    not the prompt."""
    if project is None or not project.memory_enabled or not getattr(project, "world_enabled", False):
        return None
    if not (force or project.world_slice):
        return None
    try:
        from .world.bindings import load_world
        from .world.observe import read_accepted
        from .world.slice import WorldSlice
        return WorldSlice(load_world(project), read_accepted(project.state_dir), project.state_dir)
    except Exception:
        return None


def inject_context(project: Project, graph, embedder, prompt: str, probes=None, exclude=None,
                   report: Optional[dict] = None, slice_: Optional[bool] = None) -> str:
    """The memory context the inject hook gives ``prompt``: ``context_for`` with the project's identity, fact count,
    budget and recall aids, the world model's read-time overlay, and — with ``[world] slice`` (``slice_`` overrides
    it) — the world slice. Shared with the web UI's hook preview (M4), so the preview shows what the hook does."""
    world = (_world_slice(project, force=bool(slice_)) if slice_ is not False else None)
    return graph.context_for(prompt, embedder, identity=project.identity, k=project.context_k,
                             max_chars=project.context_budget, probes=probes,
                             lexical=project.lexical_weight, temporal=project.temporal_weight,
                             exclude=exclude, report=report, overlay=_world_overlay(project), world=world)


def _hook_inject(project: Project, payload: dict) -> None:
    """UserPromptSubmit → assemble the three-tier memory context for the prompt and print
    it (Claude Code adds a hook's stdout to the prompt context). Chore prompts get none
    (``_skip_memory``)."""
    prompt = str(payload.get("prompt") or "").strip()
    if _skip_memory(project, payload):
        runlog.note(skipped="chore")
        return
    embedder = _hook_embedder(project) if prompt else None
    if not embedder or not project.graph_path.exists():
        runlog.note(skipped="no prompt" if not prompt else "no index or graph")
        return
    probes = hook_probes(project, prompt)
    graph = _open_reader(project.graph_path, wait=5.0)   # a writer applies in seconds
    if graph is None:
        runlog.note(skipped="graph busy")
        return
    # each fact, theme and the identity once per stretch — the earlier injection is still in the agent's
    # context until a compaction or /clear (55 % of injected facts were repeats, v0.107)
    sid = str(payload.get("session_id") or "")
    state = _inject_state(project) if sid and not project.repeat_facts else {}
    given = state.get(sid) or {}
    used: dict = {}
    try:
        context = inject_context(project, graph, embedder, prompt, probes=probes,
                                 exclude=given if given else None, report=used)
    finally:
        graph.close()
    if sid and not project.repeat_facts and (used.get("facts") or used.get("themes") or used.get("identity")
                                             or used.get("world")):
        state[sid] = {"facts": sorted(set(given.get("facts") or ()) | set(used.get("facts") or ())),
                      "themes": sorted(set(given.get("themes") or ()) | set(used.get("themes") or ())),
                      "identity": bool(given.get("identity") or used.get("identity")),
                      "world": sorted(set(given.get("world") or ()) | set(used.get("world") or ())),
                      "updated": int(time.time())}
        _save_inject_state(project, state)
    overlay = used.get("overlay") or {}
    sliced = used.get("slice") or {}
    runlog.note(chars=len(context.strip()), facts=len(used.get("facts") or ()),
                **({"overlay_ms": overlay.get("ms"), "overlaid": len(overlay.get("replaced") or ()),
                    "sensors_read": len(overlay.get("read") or ())} if overlay else {}),
                **({"slice_ms": sliced.get("ms"), "slice_lines": len(used.get("world") or ()),
                    "touched": len(sliced.get("touched") or ())} if sliced else {}))
    if context.strip():
        sys.stdout.write(INJECT_HEADER + context + "\n")


HANDOFF_EMBED_TIMEOUT = 8.0   # s — the resume hook embeds the next task under a 30 s limit


def _hook_resume(project: Project, payload: dict) -> None:
    """SessionStart → inject the brief of the project's latest session handoff (``owiki handoff``):
    on a new session (``startup``) or after ``/clear`` — a resumed or compacted session still has its
    context. Only a handoff written for this repository; bounded (``HOOK_BRIEF_CHARS``) and fail-soft.
    The session is noted in ``handoff.json``, so the next one sees it was already picked up."""
    from . import handoff as ho
    if str(payload.get("source") or "") in ("clear", "compact"):
        _reset_injected(project, payload.get("session_id"))   # the context was dropped or summarized
    if str(payload.get("source") or "startup") not in ("startup", "clear"):
        return
    repo = Path(payload.get("cwd") or os.getcwd())
    found = ho.load_handoff(project.root / ho.HANDOFF_DIR)
    if found is None or not ho.same_repo(found, repo):
        return
    env = _handoff_env(project, repo, embed_timeout=HANDOFF_EMBED_TIMEOUT)
    try:
        brief = ho.resume(env, max_chars=ho.HOOK_BRIEF_CHARS,
                          record_session=str(payload.get("session_id") or "") or None)
    finally:
        _close_handoff_env(env)
    if brief:
        sys.stdout.write(ho.HOOK_HEADER + brief + "\n")


PROBE_TIMEOUT = 12.0     # s — the inject hook runs under a 30 s limit (embed + recall + this call)


def _memory_probes(query: str, model, host) -> list:
    """P1 cue-trigger: the constraint probes for a memory read — one short deterministic call,
    **bounded** (``PROBE_TIMEOUT``, capped output) and **fail-soft** (a cold / unreachable model →
    ``[]``, and the read proceeds unprobed rather than injecting nothing)."""
    from .graph.memory import constraint_probes
    chat = OllamaChat(model=model, host=str(host).rstrip("/"), temperature=0.0,
                      timeout=PROBE_TIMEOUT, options={"num_predict": 160})
    return constraint_probes(chat, query)


def _capture_chat(model, host) -> OllamaChat:
    """The chat model for session capture (hook worker + backfill): a generous timeout — a
    20k-char window takes ~1 min on a local 30B — and an output cap, so a sampling repetition
    loop ends in bounded time instead of running into the timeout."""
    return OllamaChat(model=model, host=host, temperature=0.2, timeout=900.0,
                      options={"num_predict": 4096})


def _spawn_capture(project: Project, payload: dict) -> bool:
    """Hand the capture to a **detached** worker process and return at once: a capture is one
    ~1-min LLM call, longer than a host hook may run (SessionEnd/PreCompact are killed after their
    timeout). The event is parked under the project's ``.openwiki/``; the worker logs to
    ``.openwiki/hook.log``. Returns ``False`` if the spawn failed (→ capture inline instead)."""
    return _spawn_worker(project, "capture", payload)


def _spawn_worker(project: Project, event: str, payload: Optional[dict] = None) -> bool:
    """Run ``owiki hook <event>`` as a **detached** worker for ``project`` (its payload parked under
    ``.openwiki/``, its output in ``.openwiki/hook.log``) and return at once."""
    import subprocess
    try:
        state = project.state_dir
        state.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "openwiki", "hook", event, "--project", str(project.root)]
        if payload is not None:
            job = state / f"{event}-{os.getpid()}-{int(time.time() * 1000)}.json"
            job.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            cmd += ["--payload", str(job)]
        log = (state / "hook.log").open("a", encoding="utf-8")
        kw = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "close_fds": True}
        if os.name == "nt":
            kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        subprocess.Popen(cmd, **kw)
        return True
    except Exception as exc:       # never let the hook fail — the caller falls back
        print(f"openwiki hook: could not spawn the {event} worker ({exc})", file=sys.stderr)
        return False


CAPTURE_WINDOW_CHARS = 20000     # one capture call per window, as in `backfill`
CAPTURE_FIRST_WINDOWS = 8         # a session first seen with a long history keeps its most recent windows
CAPTURE_LOCK_STALE_S = 6 * 3600   # a capture lock older than this is a crashed worker's — taken over


def _capture_state_path(project: Project) -> Path:
    return project.state_dir / CAPTURE_STATE_FILE


def _capture_watermark(project: Project, sid: str) -> str:
    """The timestamp of the last turn of session ``sid`` already captured (``""`` = none yet)."""
    return capture_watermark(project.state_dir, sid)


def _capture_lock_name(sid: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", sid)[:80] or "session"


def _save_capture_watermark(project: Project, sid: str, ts: str) -> None:
    path = _capture_state_path(project)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    state[sid] = ts
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _acquire_capture_lock(project: Project, sid: str) -> Optional[Path]:
    """One capture worker per session at a time: a second worker would capture the same turns.
    Returns the lock file, or ``None`` when another live worker holds it (it picks up the new turns
    before it exits). A lock older than ``CAPTURE_LOCK_STALE_S`` is a crashed worker's and is taken over."""
    return _acquire_worker_lock(project, f"capture-{_capture_lock_name(sid)}")


def _acquire_worker_lock(project: Project, name: str, wait: float = 0.0) -> Optional[Path]:
    """The worker lock ``.openwiki/<name>.lock`` (an exclusive create), waiting up to ``wait`` seconds
    for a live holder to finish — or ``None``. A lock older than ``CAPTURE_LOCK_STALE_S`` is a crashed
    worker's and is taken over."""
    lock = project.state_dir / f"{name}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return lock
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime >= CAPTURE_LOCK_STALE_S:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.5)


def _write_captured(project: Project, sid: str, facts, embedder, wdate: int,
                    model: str, host: str) -> None:
    """Remember one window's facts in two phases (``_write_memory``) — the model checks run on a
    read-only connection, the write lock is held only to apply — and fold pending journal ops; queued
    to the journal when the graph stays locked."""
    if not project.graph_path.exists():
        return
    res = _write_memory(project.graph_path, embedder, session_id=sid, facts=facts, session_date=wdate,
                        coexist=_coexist_check(model, host), resolve=_attribute_resolver(model, host),
                        authority=_world_authority(project))
    if res is None:
        print(f"openwiki hook: graph locked — {len(facts)} fact(s) of session {sid} queued to the journal",
              file=sys.stderr)
    else:
        print(f"openwiki hook: wrote session {sid} (write lock held {res['lock_s']} s)", file=sys.stderr)


def _hook_capture(project: Project, payload: dict) -> None:
    """SessionEnd/PreCompact → capture the session into the remembered tier (best-effort).
    The hook itself only **spawns a detached worker** and returns (capture outlives a hook's
    timeout). The worker captures **every turn since the session's watermark** — the last turn it
    captured, kept in ``.openwiki/capture-state.json`` — in bounded windows (``capture_windows``),
    each dated by its first turn, and advances the watermark after each window; before v0.97 it read
    only the transcript's last 20,000 characters, so a long session was mostly never captured. Each
    window is captured *first* and only then written (the exclusive Kuzu lock is held for the short
    write, not the LLM call); a locked graph means the facts are **queued** to the journal. One
    worker per session at a time; turns that arrive while it runs are picked up before it exits. A
    session first seen with a long history keeps only its last ``CAPTURE_FIRST_WINDOWS`` windows
    (older turns: ``openwiki backfill``)."""
    from .claude_code_template import capture_windows

    if not payload.get("_worker") and str(payload.get("hook_event_name") or "") == "PreCompact":
        _reset_injected(project, payload.get("session_id"))   # the compaction drops earlier injections
    if not payload.get("_worker") and _spawn_capture(project, payload):
        runlog.note(spawned=True)
        return
    tpath = payload.get("transcript_path")
    embedder = _hook_embedder(project)
    if not tpath or not Path(tpath).is_file() or embedder is None or not project.graph_path.exists():
        return
    sid = str(payload.get("session_id") or "session")
    lock = _acquire_capture_lock(project, sid)
    if lock is None:
        print(f"openwiki hook: a capture worker for session {sid} is already running; "
              "it captures these turns too", file=sys.stderr)
        return
    model = project.setting("models", "chat", DEFAULT_CHAT)
    host = project.setting("models", "host", DEFAULT_HOST)
    wrote = False
    counts = {"windows": 0, "failed": 0, "facts": 0}
    try:
        chat = _capture_chat(model, host)
        for _ in range(4):                       # a few rounds: turns may arrive while capturing
            mark = _capture_watermark(project, sid)
            text = Path(tpath).read_text(encoding="utf-8", errors="ignore")
            windows = capture_windows(text, mark, CAPTURE_WINDOW_CHARS)
            if not windows:
                break
            if not mark and len(windows) > CAPTURE_FIRST_WINDOWS:
                print(f"openwiki hook: session {sid} first seen with {len(windows)} windows — capturing "
                      f"the last {CAPTURE_FIRST_WINDOWS} (older turns: `openwiki backfill`)",
                      file=sys.stderr)
                windows = windows[-CAPTURE_FIRST_WINDOWS:]
            for first, last, window in windows:
                wdate = parse_date(first[:19]) or int(time.time())
                rep: dict = {}
                try:
                    facts, dropped = capture_session_detailed(chat, window, session_date=wdate, report=rep)
                except Exception as exc:           # one bad window must not block the session
                    print(f"openwiki hook: capture of session {sid} window from {first} failed "
                          f"({exc}); skipped", file=sys.stderr)
                    facts, dropped = [], []
                    counts["failed"] += 1
                counts["windows"] += 1
                counts["facts"] += len(facts)
                for f in dropped:                  # logged to .openwiki/hook.log by the worker
                    print(f"openwiki hook: scrubbed instruction-like fact: {f.subject} | "
                          f"{f.predicate} | {f.object}", file=sys.stderr)
                if rep.get("redacted"):
                    print(f"openwiki hook: redacted {rep['redacted']} credential(s) from session {sid} "
                          f"window from {first} before capture", file=sys.stderr)
                if facts:
                    _write_captured(project, sid, facts, embedder, wdate, model, host)
                    wrote = True
                _save_capture_watermark(project, sid, last)
        if not wrote and pending_journal(journal_path(project.graph_path)):
            _write_captured(project, sid, [], embedder, int(time.time()), model, host)  # fold queued ops
        if project.world_enabled:              # Path C (C1.5): a session's end observes, slow sensors too
            try:
                seen = _world_observe(project, project.graph_path, project.index_dir, host, slow=True)
                if seen.get("written") and not seen.get("skipped"):
                    print(f"openwiki hook: world — {seen['written']}", file=sys.stderr)
            except Exception as exc:          # a sensor problem never costs the capture
                print(f"openwiki hook: world observe failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        runlog.note(**counts)
        try:
            lock.unlink()
        except OSError:
            pass


def _handoff_project(args: argparse.Namespace, repo: Path) -> Optional[Project]:
    """The project a session handoff belongs to: ``--project``; else the one the repository's Claude
    Code hooks are bound to (a code repo keeps its memory in a separate project); else the project
    around the repository; else the registry's active one."""
    from .handoff import bound_project, git
    if getattr(args, "project", None) is not None:
        return getattr(args, "project_obj", None)
    top = git(repo, "rev-parse", "--show-toplevel")
    for base in ([Path(top)] if top else []) + [repo]:
        bound = bound_project(base)
        if bound is not None and (bound / MANIFEST).is_file():
            return Project.load(bound)
    return Project.find(repo) or getattr(args, "project_obj", None)


def _handoff_env(project: Project, repo: Path, embed_timeout: Optional[float] = None):
    """Open what a handoff reads: the project's graph **read-only** (a capture worker, `serve --sync`
    or a build may hold it writable — then none, and the reason is noted) and its index + embedder."""
    from .handoff import HandoffEnv
    userconfig = UserConfig.load()

    def model(key: str, default: str) -> str:
        return str(project.setting("models", key, None) or userconfig.setting("models", key, None)
                   or default)
    host = model("host", DEFAULT_HOST).rstrip("/")
    graph, note = None, ""
    if project.graph_path.exists():
        graph = _open_reader(project.graph_path, wait=5.0)
        if graph is None:
            note = "locked by a writer (a build, `serve --sync` or a long `sleep`)"
    index = None
    if (project.index_dir / "index.json").is_file():
        try:
            index = SemanticIndex.load(project.index_dir)
            if isinstance(index.embedder, OllamaEmbedder):
                index.embedder.host = host
                if embed_timeout:
                    index.embedder.timeout = embed_timeout
        except Exception:
            index = None
    return HandoffEnv(repo=Path(repo), project=project, graph=graph,
                      embedder=index.embedder if index is not None else None, index=index,
                      graph_note=note, chat_model=model("chat", DEFAULT_CHAT),
                      embed_model=model("embed", DEFAULT_EMBED), host=host)


def _close_handoff_env(env) -> None:
    if env.graph is not None:
        try:
            env.graph.close()
        except Exception:
            pass


def _handoff_capture(project: Project, data: dict) -> str:
    """Start capturing the session's turns since its last capture in the background, so its facts
    land before the next session starts (the SessionEnd capture then only takes what is left)."""
    session = data.get("session") or {}
    pending = (((data.get("memory") or {}).get("capture")) or {}).get("pending_turns", 0)
    if not project.memory_enabled or not session.get("id") or not session.get("transcript"):
        return ""
    if not pending:
        return "every turn of this session is already captured"
    safe = _capture_lock_name(session["id"])
    if any(w.get("session") == safe for w in (data.get("env") or {}).get("workers") or []):
        return f"a capture worker for this session is running — it picks up the remaining {pending} turn(s)"
    ok = _spawn_capture(project, {"session_id": session["id"], "transcript_path": session["transcript"],
                                  "cwd": data.get("cwd"), "hook_event_name": "Handoff"})
    return (f"capturing the {pending} turn(s) since the last capture in the background "
            f"(log: {project.state_dir / 'hook.log'})" if ok else "could not start the capture worker")


def _handoff_report(project: Project, data: dict, path: Path, capture: bool) -> list:
    """What `handoff prepare` / `wiki_handoff` report after writing: the file, the repository and
    memory at a glance, the capture started, the first Next item, and lines the policy left out."""
    from .handoff import _dirty_text, _queued_text, _sync_text, next_query
    repo = data.get("repo") or {}
    out = [f"Handoff written → {path}  (+ handoff.json and archive/ beside it)"]
    if repo:
        out.append(f"  repository: {repo.get('branch')} at {str(repo.get('head'))[:7]}"
                   + (f" ({repo['describe']})" if repo.get("describe") else "")
                   + f" — {_dirty_text(repo)}, {_sync_text(repo)}")
    mem = data.get("memory")
    if mem is not None:
        ch = mem.get("changes")
        learned = (f"{ch['new_count']} fact(s) learned {data.get('since_label')}, "
                   f"{ch['closed_count']} closed · " if ch else "")
        out.append(f"  memory: {learned}{_queued_text(mem.get('queued') or {})}")
    if capture:
        note = _handoff_capture(project, data)
        if note:
            out.append(f"  capture: {note}")
    nxt = next_query(data.get("note") or {})
    out.append(f"  next: {nxt}" if nxt else "  next: (the note names no next step)")
    if data.get("carried_from"):
        out.append("  note: none given — Next, Open threads and prompts carried over from the last handoff")
    if data.get("redacted"):
        out.append(f"  note: {data['redacted']} credential(s) redacted")
    for line in data.get("dropped") or []:
        out.append(f"  left out by the memory policy (security-sensitive): {line[:120]}")
    return out


def _cmd_handoff(args: argparse.Namespace) -> int:
    from . import handoff as ho
    repo = Path(args.repo or os.getcwd()).resolve()
    project = _handoff_project(args, repo)
    if project is None:
        print("error: no OpenWiki project for this repository — pass --project, or bind one with "
              "`owiki claude-code --hooks --into <repo>` (run inside the project).", file=sys.stderr)
        return 2
    if project is not getattr(args, "project_obj", None):
        print(f"[openwiki] handoff project '{project.name}'  ({project.root})", file=sys.stderr)
    note = None
    if args.mode == "prepare" and args.note:
        try:
            note = sys.stdin.read() if str(args.note) == "-" else Path(args.note).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"error: can't read the note: {exc}", file=sys.stderr)
            return 2
    if args.mode == "prepare" and not args.dry_run and project.world_enabled:   # Path C (C1.5): observe first
        try:
            seen = _world_observe(project, project.graph_path, project.index_dir,
                                  project.setting("models", "host", DEFAULT_HOST), slow=True)
            if seen.get("written") and not seen.get("skipped"):
                print(f"[openwiki] world — {seen['written']}", file=sys.stderr)
        except Exception as exc:              # a sensor problem never costs the handoff
            print(f"[openwiki] world observe failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    env = _handoff_env(project, repo)
    try:
        if args.mode == "resume":
            print(ho.resume(env, out=args.out, max_chars=args.max_chars)
                  or "No handoff yet — `owiki handoff prepare` at the end of a session writes one.")
            return 0
        data = ho.prepare(env, note, transcript=args.transcript, session_id=args.session, out=args.out)
    finally:
        _close_handoff_env(env)
    if args.dry_run:
        print(ho.render_handoff(data))
        return 0
    path = ho.save_handoff(ho.handoff_dir(project, args.out), data)
    print("\n".join(_handoff_report(project, data, path, capture=not args.no_capture)))
    return 0


def _mcp_handoff(project: Project, graph, index, model: str, host: str, writes: bool):
    """``wiki_handoff`` for the MCP server — over the server's own (read-only) graph and index. The
    session's repository is the server's working directory (Claude Code starts it there) unless the
    call names one. Writing a handoff is an agent write, so ``prepare`` needs ``[memory] agent_writes``."""
    from . import handoff as ho
    embed = str(project.setting("models", "embed", None) or DEFAULT_EMBED)

    def run(mode: str, note=None, repo=None) -> str:
        env = ho.HandoffEnv(repo=Path(repo or os.getcwd()), project=project, graph=graph,
                            embedder=index.embedder if index is not None else None, index=index,
                            graph_note="" if graph is not None else "not loaded by the MCP server",
                            chat_model=model, embed_model=embed, host=host)
        if mode == "resume":
            return (ho.resume(env)
                    or "No handoff yet — `wiki_handoff` with mode 'prepare' at the end of a session writes one.")
        if mode not in ("preview", "prepare"):
            return f"Unknown mode '{mode}' — use resume, preview or prepare."
        if mode == "prepare" and not writes:
            return ("Writing a handoff through MCP needs `[memory] agent_writes = true` in openwiki.toml — "
                    "or run `owiki handoff prepare --note FILE` in a shell.")
        data = ho.prepare(env, note)
        if mode == "preview":
            return ho.render_handoff(data)
        path = ho.save_handoff(ho.handoff_dir(project), data)
        return "\n".join(_handoff_report(project, data, path, capture=True))
    return run


FOLD_DEBOUNCE_S = 5.0     # s — a burst of wiki_remember calls lands in one fold


def _hook_fold(project: Project, payload: dict) -> None:
    """Fold queued memory writes now — spawned by the MCP server after ``wiki_remember`` queues one,
    so an agent's writes land within seconds instead of at session end. Two phases
    (``_write_memory``): the model checks run on a read-only connection, the write lock is held only
    to apply. One fold worker at a time (a second waits for the first, then folds what is left); a
    short debounce lets a burst of writes land in one fold."""
    lock = _acquire_worker_lock(project, "fold", wait=120.0)
    if lock is None:
        return
    try:
        time.sleep(FOLD_DEBOUNCE_S)
        embedder = _hook_embedder(project)
        if embedder is None or not project.graph_path.exists():
            return
        model = project.setting("models", "chat", DEFAULT_CHAT)
        host = project.setting("models", "host", DEFAULT_HOST)
        for _ in range(3):                          # writes may arrive while folding
            queued = pending_journal(journal_path(project.graph_path))
            if not queued:
                break
            res = _write_memory(project.graph_path, embedder, fold=True,
                                coexist=_coexist_check(model, host),
                                resolve=_attribute_resolver(model, host),
                                authority=_world_authority(project))
            if res is None:
                print(f"openwiki hook: graph locked — {queued} queued op(s) stay in the journal",
                      file=sys.stderr)
                break
            folded = res.get("folded") or {}
            runlog.note(folded=folded.get("records", 0), lock_s=res.get("lock_s"))
            reviewed = "".join(f", {folded[k]} {label}" for k, label in (
                ("confirmed", "confirmed"), ("forgotten", "forgotten"), ("decided", "decision(s) with preconditions"),
                ("resolved", "event(s) resolved"), ("reviewed", "law(s) reviewed")) if folded.get(k))
            print(f"openwiki hook: folded {folded.get('records', 0)} queued op(s) "
                  f"({folded.get('remembered', 0)} fact(s) added, {folded.get('retired', 0)} closed{reviewed}) — "
                  f"write lock held {res['lock_s']} s", file=sys.stderr)
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def _fold_pending_usage(graph) -> None:
    """B1: when a writable process starts, fold any read-path usage logged since the
    last writer into the graph (best-effort). No-op on a read-only/None graph or empty log."""
    if graph is None or not getattr(graph, "writable", False):
        return
    try:
        folded = graph.fold_usage()
        if folded["records"]:
            print(f"(folded in {folded['records']} pending read-usage record(s) → "
                  f"{folded['reinforced']} reinforcement(s))", file=sys.stderr)
    except Exception:
        pass


def _serve_app(args: argparse.Namespace) -> tuple:
    """The web app for the project ``args`` were filled from — at serve start and when the browser switches project
    (v0.120). Folds the project's queued writes first (a read-only serve), as a start always did. → ``(app, graph,
    embedder, sync)``."""
    index = None
    if (args.index / "index.json").is_file():
        index = SemanticIndex.load(args.index)
        if isinstance(index.embedder, OllamaEmbedder):
            index.embedder.host = args.host.rstrip("/")
    embedder = index.embedder if index else None
    project = getattr(args, "project_obj", None)
    mem = bool(project is not None and project.memory_enabled)

    # Default: open the graph READ-ONLY so other processes (ask / MCP / recall / context,
    # a second reader) run concurrently while serving — Kuzu is reader-XOR-writer, so a
    # writable serve blocks them all. Agent edits still write page files; their graph
    # re-sync is deferred to the write-ahead journal, folded at start & shutdown. --sync
    # restores the old exclusive-writable mode (live graph sync, but blocks other access).
    sync = getattr(args, "sync", False) and index is not None and not args.dry_run
    if sync:
        graph = _open_graph(args.graph, writable=True, retries=6)
        _fold_pending_usage(graph)
        if graph is not None and getattr(graph, "writable", False) and embedder is not None:
            try:
                graph.fold_journal(embedder)
            except Exception:
                pass
    else:
        _transient_fold(args.graph, embedder, authority=_world_authority(getattr(args, "project_obj", None)))      # absorb pending deferred writes first
        # opened per request (LazyGraph): a running server no longer locks out writers — captures,
        # wiki_remember folds and `sleep` land while it serves
        graph = LazyGraph(args.graph, log_usage=mem) if args.graph.exists() else None

    tools = WikiTools(args.wiki, index=index, graph=graph, embedder=embedder, dry_run=args.dry_run)
    chat = OllamaChat(model=args.model, host=args.host, temperature=args.temperature)
    agent = WikiAgent(chat, tools, wiki_summary=summarize_wiki(args.wiki))
    project = getattr(args, "project_obj", None)
    sessions = None
    if project is not None and project.memory_enabled:   # the Memory tab shows where a fact was said (M3)
        from .sessions import SessionCorpus
        sessions = SessionCorpus(_session_files(project))
    app = WikiWebApp(args.wiki, index=index, agent=agent, tools=tools, graph=graph, project=project,
                     on_approved=(lambda: _spawn_worker(project, "fold")) if project is not None else None,
                     sessions=sessions, dry_run=args.dry_run)
    return app, graph, embedder, sync


def _project_switcher(args: argparse.Namespace, current: dict, folds: list):
    """The browser's project switch for ``serve`` (v0.120) → ``switch(root, old_app)``: the next project's app, built
    from the flags as given — paths excepted, they belong to the project they were given for — and that project's
    manifest. The old project's queued writes (read-path usage, agent edits' re-syncs) are folded in the background
    (``folds`` holds the threads); ``current`` follows the project served, whose graph ``serve`` folds at shutdown."""
    def switch(root, old) -> WikiWebApp:
        target = Project.load(root)
        nargs = copy.copy(getattr(args, "raw_args", None) or args)
        for attr in ("wiki", "index", "graph"):
            setattr(nargs, attr, None)
        nargs.project_obj = target
        _apply_project(nargs, target, UserConfig.load())
        new, _, new_embedder, _ = _serve_app(nargs)
        done = threading.Thread(target=_transient_fold, args=(current["graph"], current["embedder"]))
        done.start()                                  # the switch shouldn't wait for the old project's fold
        folds.append(done)
        current.update(graph=nargs.graph, embedder=new_embedder)
        print(f"[openwiki] switched to project '{target.name}'  ({target.root})", file=sys.stderr)
        return new
    return switch


def _cmd_serve(args: argparse.Namespace) -> int:
    from .web.server import AppHolder
    app, graph, embedder, sync = _serve_app(args)
    graph_feat = ("graph+sync" if graph and getattr(graph, "writable", False) else
                  ("graph (read-only, concurrent)" if graph else None))
    features = ["search" if app.index else None, "chat", graph_feat]
    print(f"Serving wiki '{args.wiki}' — {', '.join(f for f in features if f)}.", file=sys.stderr)
    current = {"graph": args.graph, "embedder": embedder}    # the project served now — folded at shutdown
    folds: list = []
    # --sync holds the graph writable for the whole run: no switching
    holder = AppHolder(app, factory=None if sync else _project_switcher(args, current, folds))
    try:
        serve(holder, host=args.bind, port=args.port)
    finally:
        if graph is not None:
            graph.close()
        for t in folds:
            t.join()
        if not sync:
            _transient_fold(current["graph"], current["embedder"])   # fold what accumulated this session
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    from . import __version__

    index = None
    if (args.index / "index.json").is_file():
        index = SemanticIndex.load(args.index)
        if isinstance(index.embedder, OllamaEmbedder):
            index.embedder.host = args.host.rstrip("/")
    graph = None
    project = getattr(args, "project_obj", None)
    if args.graph.exists():
        # read-only and opened per call (LazyGraph): the server no longer holds the graph for the whole
        # session, so hook captures, folds and `sleep` can write while it runs. B1: read-path usage is
        # logged in Second Brain mode (folded in by the next writer).
        graph = LazyGraph(args.graph, log_usage=bool(project is not None and project.memory_enabled))

    agent = None
    if index is not None and not args.no_ask:
        chat = OllamaChat(model=args.model, host=args.host, temperature=args.temperature)
        agent = RAGAgent(index, chat, graph=graph)

    project = getattr(args, "project_obj", None)
    identity = project.identity if (project is not None and project.memory_enabled) else ""
    budget = project.context_budget if (project is not None and project.memory_enabled) else None
    writes = bool(project is not None and project.memory_enabled and project.agent_writes)
    handoff = (_mcp_handoff(project, graph, index, args.model, args.host.rstrip("/"), writes)
               if project is not None else None)
    # an agent's write lands within seconds: a detached worker folds the queue (two phases)
    on_remember = (lambda: _spawn_worker(project, "fold")) if writes else None
    sessions = None
    if project is not None and project.memory_enabled:
        from .sessions import SessionCorpus
        sessions = SessionCorpus(_session_files(project))
    server = build_server(args.wiki, index=index, graph=graph, agent=agent,
                          version=__version__, identity=identity, context_budget=budget,
                          context_k=project.context_k if project is not None else 16,
                          memory_probes=bool(project is not None and project.memory_enabled
                                             and project.memory_probes),
                          memory_lexical=project.lexical_weight if project is not None else RECALL_WEIGHT,
                          memory_temporal=project.temporal_weight if project is not None else WINDOW_WEIGHT,
                          memory_writes=writes, handoff=handoff, on_remember=on_remember, sessions=sessions,
                          approve_writes=bool(writes and project.approve_writes),
                          world_values=_world_values(project, args.host)
                          if project is not None and project.world_enabled else None,
                          world=_world_reader(project, graph, args.host))
    server.serve()   # blocks on stdio (JSON-RPC)
    return 0


SCHEDULE_LOG = "schedule.log"
SCHEDULE_LOG_BYTES = 1_000_000        # past this, the log starts over (the previous one kept as schedule.1.log)


def _schedule_log(project: Project, argv: Sequence[str] = ()) -> None:
    """A scheduled run (``--trigger schedule``) writes its output to ``.openwiki/schedule.log`` — it runs windowless
    (``pythonw``, no console) or from cron, where stdout goes nowhere. Best-effort."""
    path = project.state_dir / SCHEDULE_LOG
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > SCHEDULE_LOG_BYTES:
            path.replace(path.with_name("schedule.1.log"))
        log = path.open("a", encoding="utf-8", buffering=1)
    except OSError:
        return
    log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} · openwiki {' '.join(argv)}\n")
    sys.stdout = sys.stderr = log


def _cmd_schedule(args: argparse.Namespace) -> int:
    """Track O, O.1: install, remove or check the project's scheduled tasks. A task runs this interpreter (pinned, as
    the hooks are) with ``--trigger schedule`` — the run log marks the run, its output goes to
    ``.openwiki/schedule.log``."""
    project = getattr(args, "project_obj", None)
    if project is None:
        print("error: not in an OpenWiki project — run it in one or pass --project.", file=sys.stderr)
        return 2
    sched = Scheduler(project.name, project.root)
    if args.action == "status":
        _print_schedule(project, sched, [args.task] if args.task else sorted(SCHEDULE_TASKS))
        return 0
    tasks = [args.task or "sleep"] if args.action == "install" else ([args.task] if args.task else
                                                                    sorted(SCHEDULE_TASKS))
    if args.action == "install":
        task = tasks[0]
        if task == "sleep" and not project.memory_enabled:
            print("error: memory is disabled (Wiki mode) — sleep would do nothing; set [memory] enabled = true.",
                  file=sys.stderr)
            return 2
        try:
            definition = sched.definition(task, args.at)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if args.dry_run:
            print(f"Would register {task} for {project.name} (dry run — nothing changed):\n{definition}")
            return 0
        try:
            name = sched.install(task, args.at)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"error: could not register the task: {exc}", file=sys.stderr)
            return 1
        at = args.at or SCHEDULE_TASKS[task].get("at")
        print(f"Scheduled {task} for {project.name}: daily at {at} → {name}")
        print(f"  runs   : {sched.python} {subprocess.list2cmdline(task_arguments_of(project, task))}")
        print(f"  output : {project.state_dir / SCHEDULE_LOG}; each run in the run log "
              f"(`openwiki status`, the System tab)")
        return 0
    removed = []
    for task in tasks:
        if args.dry_run:
            print(f"Would remove {task} for {project.name} (dry run).")
        elif sched.remove(task):
            removed.append(task)
    if not args.dry_run:
        print(f"Removed {', '.join(removed)} for {project.name}." if removed else
              f"(no scheduled task of {project.name} to remove)")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    """Track O, O.2: check the project and the machine — pass / warn / fail per line; exit 1 on a failure."""
    from . import doctor
    from .handoff import ollama_state
    project = getattr(args, "project_obj", None)
    if project is None:
        print("error: not in an OpenWiki project — run it in one or pass --project.", file=sys.stderr)
        return 2
    probes = doctor.Probes(which=shutil.which, version_of=doctor.program_version, ollama=ollama_state,
                           open_graph=lambda path: _open_reader(path, wait=5.0), scheduler=Scheduler)
    checks = doctor.run_checks(project, probes, repos=doctor.candidate_repos(project, Path.cwd()))
    if args.json:
        print(json.dumps(doctor.to_json(project, checks), ensure_ascii=False, indent=2))
    else:
        print(doctor.render(project, checks))
    return 1 if any(c.level == "fail" for c in checks) else 0


def _world_facts(graph_path, project: Project) -> Optional[list]:
    """The current remembered facts, read-only — what the sensors govern (``None``: Wiki mode, no graph, locked)."""
    if not project.memory_enabled:
        return None
    graph = _open_reader(graph_path, wait=5.0)
    if graph is None:
        return None
    try:
        return [f for f in graph.list_assertions(limit=10 ** 9) if f.get("status") == "current"]
    except Exception:
        return None
    finally:
        graph.close()


def _world_authority(project):
    """The accepted bindings as the graph store's authority (Path C — rules 3 to 5), or ``None``: world model off,
    nothing accepted, a broken configuration. Never raises — a memory write must not fail on it."""
    if project is None or not getattr(project, "world_enabled", False) or not project.memory_enabled:
        return None
    try:
        from .world.observe import Authority, active_bindings, read_accepted
        accepted = read_accepted(project.state_dir)
        if not accepted:
            return None
        from .world.bindings import load_world
        active = active_bindings(load_world(project), accepted)
        return Authority(active) if active else None
    except Exception:
        return None


def _read_bindings(world, bindings, host) -> dict:
    from .world import sensors as world_sensors
    out = {}
    for b in bindings:
        env = world.environment(b.environment)
        out[b.id] = world_sensors.read(b.id, b.type, b.params, root=env.root if env else None, host=host)
    return out


def _world_observe(project, graph_path, index_dir, host, sensors=None, due: bool = False, slow: bool = True,
                   dry_run: bool = False, sync: bool = False, graph=None, embedder=None) -> dict:
    """The observe pass (C1.5, C2.2, C2.3): read the accepted sensors (``sensors`` = ids; ``due`` = only those whose
    period has passed) and the ones a law reads — a law only reports, so its sensors need no acceptance —, keep the
    readings in the world cache, check the laws, plan on a read-only graph, and write only when something changed: a
    new value, a governed belief to close, a variable, a law's result (``sync`` — the ``sleep`` pass — also writes the
    re-affirmations: ``last_seen``, a law's check time). A locked graph gets the observations through the journal.
    ``graph`` + ``embedder`` = a writable graph the caller holds (``sleep``): written on directly. Returns
    ``{"observations", "planned", "result", "variables", "laws", "law_results", "written", "skipped"}``."""
    from .world.bindings import load_world
    from .world.observe import (Authority, active_bindings, changes, due as is_due, observation, read_accepted,
                                read_cache, update_cache)
    out = {"observations": [], "planned": None, "result": None, "written": "", "skipped": ""}
    if not project.world_enabled:
        out["skipped"] = "[world] enabled = false"
        return out
    if not project.memory_enabled:
        out["skipped"] = "[world] needs [memory] enabled"
        return out
    world = load_world(project)
    accepted = read_accepted(project.state_dir)
    active = active_bindings(world, accepted)
    held = _graph_laws(graph, graph_path)              # C2.4 / C2.5: decisions' preconditions, accepted proposals
    if not active and not world.laws and not held:
        out["skipped"] = "no accepted binding — check `owiki world status`, then `owiki world accept ID`"
        return out
    named = _law_names(world, held)
    for_laws = [b for b in world.bindings if b not in active and (b.id in named or b.id.replace("-", "_") in named)]
    now = int(time.time())
    cache = read_cache(project.state_dir)

    def pick(b) -> bool:
        return (not sensors or b.id in sensors) and (slow or not b.slow) and (not due or is_due(b, cache, now, slow=slow))
    chosen = [b for b in active if pick(b)]
    readings = _read_bindings(world, chosen + [b for b in for_laws if pick(b)], host)
    update_cache(project.state_dir, readings)
    obs = [observation(b, readings[b.id]) for b in chosen if readings[b.id].quality == "complete"]
    out["observations"] = obs
    if not obs and not world.laws and not held:
        out["written"] = "Nothing to write (no complete reading)."
        return out
    authority = Authority(active)
    variables = [b.variable() for b in active + for_laws]    # C2.2: one Variable per binding the pass reads
    law_inputs = _law_inputs(project, world, readings, read_cache(project.state_dir), host, now, held)

    def laws_of() -> list:
        out["law_results"] = _law_rows(world, law_inputs, accepted, held)
        return out["law_results"]

    def events_of(g, dry: bool = False) -> dict:      # C2.6: what the accepted laws' results raise or resolve
        raise_, resolve = _law_events(out["law_results"], law_inputs)
        return {"raised": g.raise_events(raise_, now=now, dry_run=dry)["raised"],
                "resolved": g.resolve_events(keys=resolve, resolution="holds again", now=now, dry_run=dry)}
    if graph is not None:                              # the caller's writable graph (sleep)
        out["variables"] = graph.upsert_variables(variables, now=now)
        out["laws"] = graph.upsert_laws(laws_of(), now=now, sync=True)
        out["events"] = events_of(graph)
        r = out["result"] = graph.observe(obs, embedder, authority, now=now)
        out["written"] = (f"observed {len(obs)} sensor(s): {r['added']} new value(s), {r['closed']} belief(s) "
                          f"closed, {r['agreed']} agreeing{_variables_note(out['variables'])}"
                          f"{_laws_note(out['law_results'])}{_events_note(out['events'], r)}")
        return out
    reader = _open_reader(graph_path, wait=5.0)
    if reader is None:
        out["skipped"] = f"the graph can't be read ({graph_path})"
        return out
    try:
        out["planned"] = reader.observe(obs, None, authority, now=now, dry_run=True)
        out["variables"] = reader.upsert_variables(variables, now=now, dry_run=True)
        out["laws"] = reader.upsert_laws(laws_of(), now=now, sync=sync, dry_run=True)
        out["events"] = events_of(reader, dry=True)
    finally:
        reader.close()
    new_variables = out["variables"]["added"] + out["variables"]["updated"]
    new_laws = out["laws"]["added"] + out["laws"]["changed"] + out["laws"]["retired"]
    new_events = out["events"]["raised"] + out["events"]["resolved"]
    resync = sync and (out["planned"]["unchanged"] or out["laws"]["unchanged"])
    if dry_run or not (changes(out["planned"]) or new_variables or new_laws or new_events or resync):
        out["result"] = out["planned"]
        written = "Dry run — nothing written." if dry_run else "Nothing changed — nothing written."
        out["written"] = written + _laws_note(out["law_results"])
        return out
    index = SemanticIndex.load(index_dir) if (Path(index_dir) / "index.json").is_file() else None
    if index is None and out["planned"]["added"]:
        out["skipped"] = f"no index at {index_dir} (its embedder embeds new observations)"
        return out
    if index is not None and isinstance(index.embedder, OllamaEmbedder) and host:
        index.embedder.host = str(host).rstrip("/")
    graph = _open_writer(graph_path, wait=30.0)
    if graph is None:
        n = append_observe(journal_path(graph_path), obs, now=now) if obs else 0
        out["result"] = out["planned"]
        out["written"] = (f"The graph is locked — {n} observation(s) queued for the next writer; variables and laws "
                          f"wait for the next pass.") + _laws_note(out["law_results"])
        return out
    try:
        out["variables"] = graph.upsert_variables(variables, now=now)
        out["laws"] = graph.upsert_laws(laws_of(), now=now, sync=sync)
        out["events"] = events_of(graph)
        out["result"] = graph.observe(obs, index.embedder if index is not None else None, authority, now=now)
    finally:
        graph.close()
    r = out["result"]
    out["written"] = (f"Written: {r['added']} new observation(s), {r['unchanged']} confirmed; {r['closed']} belief(s) "
                      f"closed ({r['discrepancies']} discrepanc{'y' if r['discrepancies'] == 1 else 'ies'}), "
                      f"{r['agreed']} agreeing{_variables_note(out['variables'])}{_laws_note(out['law_results'])}"
                      f"{_events_note(out['events'], r)}.")
    return out


def _world_reader(project, graph, host=None):
    """The world model's read verbs (Path C, C2.8 — ``world.api.WorldReader``) for a project with the world model on,
    else ``None``."""
    if project is None or not project.memory_enabled or not getattr(project, "world_enabled", False):
        return None
    from .world.api import WorldReader
    return WorldReader(project, graph, host=host)


def _world_values(project, host):
    """``wiki_remember``'s ``depends_on`` (C2.5): ``names -> (values, missing)`` — each sensor's latest complete
    reading (the world cache; a fast sensor not cached yet is read now, light) and the built-in variables."""
    def values(names):
        from .world import sensors
        from .world.bindings import load_world
        from .world.builtin import BUILTIN, read_builtin
        from .world.observe import read_cache
        world = load_world(project)
        by_id = {b.id: b for b in world.bindings}
        cache = read_cache(project.state_dir)
        got, missing, builtins = {}, [], []
        for name in names:
            bid = name if name in by_id else name.replace("_", "-") if name.replace("_", "-") in by_id else None
            if bid is None:
                (builtins if name in BUILTIN else missing).append(name)
                continue
            entry = cache.get(bid) or {}
            if entry.get("quality") == "complete":
                got[bid] = entry.get("value")
                continue
            b = by_id[bid]
            env = world.environment(b.environment)
            if not b.slow:
                r = sensors.read(b.id, b.type, b.params, root=env.root if env else None, host=host, light=True)
                if r.quality == "complete":
                    got[bid] = r.value
                    continue
            missing.append(name)
        if builtins:
            repo = next((e.root for e in world.environments if e.kind == "repository" and e.root), None)
            models = [project.setting("models", "chat", DEFAULT_CHAT), project.setting("models", "embed", DEFAULT_EMBED)]
            for name, r in read_builtin(project, repo, host, models, builtins).items():
                if r["quality"] == "complete":
                    got[name] = r["value"]
                else:
                    missing.append(name)
        return got, missing
    return values


def _graph_law_rows(graph_path) -> list:
    """The graph's ``Law`` rows (read-only, for the call), ``[]`` without a graph."""
    if not graph_path or not Path(graph_path).exists():
        return []
    reader = _open_reader(graph_path, wait=5.0)
    if reader is None:
        return []
    try:
        return reader.laws()
    finally:
        reader.close()


def _world_write(graph_path, op: str, ids: list, what: str = "") -> str:
    """A person's action on the world model's events or laws (``resolve-event`` / ``accept-law`` / ``reject-law`` /
    ``propose`` — a law back to proposed): written at once when the graph can be opened writable, else queued in the
    journal for the next writer (``journal.append_ids``). Returns what happened."""
    graph = _open_writer(graph_path, wait=10.0) if graph_path and Path(graph_path).exists() else None
    if graph is not None:
        try:
            if op == "resolve-event":
                n = graph.resolve_events(ids, resolution=what)
            else:
                n = graph.review_laws(ids, {"accept-law": "accepted", "reject-law": "rejected"}.get(op, "proposed"))
        finally:
            graph.close()
        return f"{n} written"
    if op == "propose":
        return "the graph is locked — try again when it is free"
    n = append_ids(journal_path(graph_path), op, ids, reason=what if op == "resolve-event" else None)
    return f"the graph is locked — {n} queued for the next writer"


def _world_read(args, project) -> int:
    """``owiki world entities [QUERY]`` / ``state ID`` / ``history ID`` — the world model's read verbs (C2.8), the
    same text the ``world_*`` MCP tools give an agent."""
    from .world import api
    if args.action != "entities" and not args.ids:
        print(f"error: name the variable — `owiki world {args.action} release` (`owiki world entities` lists them).",
              file=sys.stderr)
        return 2
    graph = _open_reader(args.graph, wait=5.0) if args.graph and Path(args.graph).exists() else None
    try:
        reader = api.WorldReader(project, graph, host=args.host)
        if args.action == "entities":
            out = reader.entities(" ".join(args.ids or []))
            text = api.format_entities(out)
        elif args.action == "state":
            out = reader.state(args.ids[0], as_of=args.as_of)
            text = api.format_state(out)
        else:
            out = reader.history(args.ids[0], since=args.since, until=args.until)
            text = api.format_history(out)
    finally:
        if graph is not None:
            graph.close()
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str) if args.json else text)
    return 1 if out.get("error") and "value" not in out else 0


def _world_events(args, project) -> int:
    """``owiki world events``: the world model's events, newest first — open ones (``--all``: every one)."""
    reader = _open_reader(args.graph, wait=5.0) if args.graph and Path(args.graph).exists() else None
    if reader is None:
        print("World events: no readable graph.")
        return 0
    try:
        rows = reader.events(open_only=not args.all, limit=200)
    finally:
        reader.close()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        return 0
    from .graph.temporal import format_date
    print(f"World events — {project.name}   {len(rows)} {'open' if not args.all else 'in all'}")
    for r in rows:
        state = f"resolved {format_date(r['resolved_at'])}: {r.get('resolution')}" if r.get("resolved_at") else "open"
        print(f"  {r['kind']:<12}{format_date(r.get('at'))}   {r.get('detail') or ''}")
        print(f"  {'':<12}{r['id']}   {state}")
    if not rows:
        print("  none" + ("" if args.all else " open — `owiki world events --all` lists resolved ones"))
    return 0


def _world_propose(args, project, world) -> int:
    """``owiki world propose`` (C2.4): candidate laws — from the co-change history of each repository and, with
    ``--documents``, from the wiki's pages (the sentences that read like rules and name a variable, one model call per
    page, at most ``--limit`` pages; opt-in — on openwiki-dev's own docs none of 74 candidates was a law) — validated
    like a manifest law and written as *proposed* laws for a person to review (`owiki world laws`, `owiki world
    accept / reject ID`, the Pflege panel). Never proposes a law the graph already holds — a rejected one stays
    rejected."""
    from .graph.cochange import git_commits
    from .world.builtin import BUILTIN
    from .world.laws import check_key, cochange_candidates, extract_laws, law_from_row, rule_sentences, variable_terms
    held_rows = _graph_law_rows(args.graph)
    existing = {law["id"] for law in held_rows} | {law.id for law in world.laws}
    declared = {(law.when, law.then) for law in world.laws if law.kind == "co-change"}   # by content, not id
    proposals = []                                  # (law, page slugs)
    if not args.no_cochange:
        for env in world.environments:
            if env.kind == "repository" and env.root:
                proposals += [(law, []) for law in cochange_candidates(git_commits(env.root, 500),
                                                                       environment=env.name,
                                                                       skip=existing | declared)]
    if args.documents:
        now, _ = _world_values(project, args.host)([b.id for b in world.bindings])   # the model sees what holds now
        variables = [dict(b.variable(), name=b.id.replace("-", "_"), value=now.get(b.id)) for b in world.bindings]
        terms = variable_terms(variables)
        known = {b.id for b in world.bindings} | set(BUILTIN)
        pages = sorted(Path(args.wiki).glob("pages/*.md")) if args.wiki and Path(args.wiki).is_dir() else []
        asked, dropped = 0, {}
        seen = {check_key(law.tree) for law in list(world.laws) + [law_from_row(r) for r in held_rows]
                if law.tree is not None}                # the same check, already declared or held: once
        chat = OllamaChat(model=args.model or project.setting("models", "chat", DEFAULT_CHAT),
                          host=args.host or project.setting("models", "host", DEFAULT_HOST), temperature=0.0)
        for page in pages:
            if asked >= max(0, args.limit):
                break
            sentences = rule_sentences(page.read_text(encoding="utf-8", errors="replace"), list(terms))
            if not sentences:
                continue
            asked += 1
            proposals += [(law, [page.stem]) for law in extract_laws(chat, page.stem, sentences, variables, known,
                                                                     report=dropped, seen=seen)]
        why = {"invalid": "invalid", "pinned": "only pinning a variable to a constant",
               "constant": "comparing constants", "unrelated": "checking what their text doesn't name",
               "violated_now": "violated by the current values",
               "unknown_now": "not checkable on the current values",
               "duplicate": "already declared, held or proposed"}
        print(f"Asked the model about {asked} page(s) with rule-like sentences naming a variable"
              + (f"; dropped {', '.join(f'{n} {why[k]}' for k, n in dropped.items())}" if dropped else "") + ".")
    new = [(law, slugs) for law, slugs in proposals if law.id not in existing]
    for law, slugs in new:
        print(f"  proposed {law.id}: {law.described}\n    {law.text}" + (f"   (from {', '.join(slugs)})" if slugs else ""))
    if not new:
        print("No new law to propose.")
        return 0
    if args.dry_run:
        print(f"Dry run — {len(new)} proposal(s), nothing written.")
        return 0
    graph = _open_writer(args.graph, wait=30.0)
    if graph is None:
        print("error: the graph is locked — try again when it is free.", file=sys.stderr)
        return 1
    try:
        rows = [dict(law.row(), last_result="unknown", detail="proposed — not checked yet", variables=[],
                     pages=slugs) for law, slugs in new]
        graph.upsert_laws(rows, retire_missing=False)
    finally:
        graph.close()
    print(f"Proposed {len(new)} law(s) — `owiki world laws` checks them, `owiki world accept ID` / `reject ID` "
          f"decides.")
    return 0


def _law_names(world, held=()) -> set:
    """The names the trusted laws read — the manifest's and those held in the graph."""
    return {n for law in list(world.laws) + list(held) if law.health == "ok" for n in law.names}


def _graph_laws(graph, graph_path) -> list:
    """The laws held in the graph (C2.4, C2.5) — decisions' preconditions and proposals from documents or the
    co-change history — that are accepted or proposed, as ``world.laws.Law`` (``graph`` = an open store, else the graph
    at ``graph_path`` opened read-only for the call)."""
    from .world.laws import law_from_row
    rows = []
    if graph is not None:
        rows = graph.laws()
    elif graph_path and Path(graph_path).exists():
        reader = _open_reader(graph_path, wait=5.0)
        if reader is not None:
            try:
                rows = reader.laws()
            finally:
                reader.close()
    return [law_from_row(r) for r in rows if r.get("origin") not in (None, "manifest")
            and r.get("status") in ("accepted", "proposed")]


def _law_inputs(project, world, readings: dict, cache: dict, host, now: int, held=()) -> dict:
    """What the laws read (C2.3): ``values`` and ``ages`` of the sensors — this pass's readings, else the cached ones
    —, the built-in variables a law names (C2.14) and the git history of each environment a co-change law watches."""
    from .graph.cochange import git_commits
    from .world.builtin import BUILTIN, read_builtin
    from .world.sensors import render
    values, ages, commits_of = {}, {}, {}
    for bid, entry in cache.items():
        if entry.get("quality") == "complete":
            values[bid] = entry.get("value")
            commits_of[f"sensor:{bid}"] = entry.get("commit") or ""
            if entry.get("changed_at"):
                ages[bid] = max(0, now - int(entry["changed_at"]))
    for bid, r in readings.items():
        if r.quality == "complete":
            values[bid] = r.value
            commits_of[f"sensor:{bid}"] = r.commit or ""
            entry = cache.get(bid) or {}            # undated by its source: since the cache first saw this value,
            same = entry.get("quality") == "complete" and entry.get("rendered") == render(r.value)   # else now
            when = r.changed_at or (entry.get("changed_at") if same else None) or r.time
            ages[bid] = max(0, now - int(when))
    named = _law_names(world, held)
    builtins = [n for n in BUILTIN if n in named]
    if builtins:
        repo = next((e.root for e in world.environments if e.kind == "repository" and e.root), None)
        models = [project.setting("models", "chat", DEFAULT_CHAT), project.setting("models", "embed", DEFAULT_EMBED)]
        for name, r in read_builtin(project, repo, host, models, builtins, now).items():
            if r["quality"] == "complete":
                values[name] = r["value"]
    commits = {e.name: git_commits(e.root, 200) for e in world.environments if e.root and any(
        law.kind == "co-change" and law.environment == e.name and law.health == "ok"
        for law in list(world.laws) + list(held))}
    return {"values": values, "ages": ages, "commits": commits, "commits_of": commits_of}


def _law_rows(world, inputs: dict, accepted: Optional[dict] = None, held=()) -> list:
    """Every law — the manifest's and those held in the graph — with its result now, as ``GraphStore.upsert_laws``
    takes them. A manifest law's status comes from a person's acceptance (proposed until accepted — decision 5), a
    held law's from the graph (a proposal a person reviews; a decision's precondition, accepted with it). A co-change
    law reports over the git history until it is accepted — its dry run — and watches the commits after its
    acceptance from then on."""
    from .world.laws import check_laws
    from .world.observe import LAW_KEY, law_acceptance
    accepted = accepted or {}
    laws = list(world.laws) + list(held)
    statuses = {law.id: law_acceptance(law, accepted) for law in world.laws}
    statuses.update({law.id: law.status for law in held})
    since = {law.id: int(accepted[LAW_KEY + law.id].get("accepted_at") or 0) for law in world.laws
             if statuses[law.id] == "accepted"}
    since.update({law.id: int(law.accepted_at) for law in held if law.status == "accepted" and law.accepted_at})
    results = check_laws(laws, inputs["values"], inputs["ages"], inputs["commits"], since)
    rows = []
    for law in laws:
        result, detail = results[law.id]
        reads = [f"sensor:{b.id}" for b in world.bindings if b.id in law.names or b.id.replace("-", "_") in law.names]
        rows.append(dict(law.row(), status=statuses[law.id], last_result=result, detail=detail, variables=reads))
    return rows


def _law_events(rows, inputs: dict) -> tuple:
    """C2.6: ``(events to raise, keys to resolve)`` from the accepted laws' results — a violated law raises a
    *violation* (a decision's precondition: *drift*), an *exogenous* one when a variable it reads changed outside any
    commit (§3.4.3 — until C3's action log, a commit is the only action); a law that holds again resolves its event."""
    raise_, resolve = [], []
    for r in rows:
        if r.get("status") != "accepted" or r.get("health") != "ok":
            continue
        key = f"law:{r['id']}"
        if r.get("last_result") == "violated":
            outside = any(inputs.get("commits_of", {}).get(v) == "uncommitted" for v in r.get("variables") or ())
            kind = "exogenous" if outside else ("drift" if r.get("kind") == "precondition" else "violation")
            raise_.append({"kind": kind, "key": key, "law": r["id"], "concerns": r.get("variables") or [],
                           "detail": f"{r['id']}: {r.get('detail') or r.get('check')}"})
        elif r.get("last_result") == "holds":
            resolve.append(key)
    return raise_, resolve


def _events_note(events: Optional[dict], observed: Optional[dict] = None) -> str:
    """``"; events: 1 raised, 1 resolved"`` — the events this pass (C2.6): the laws' and the observations' own."""
    raised = (events or {}).get("raised", 0) + ((observed or {}).get("events") or {}).get("raised", 0)
    resolved = (events or {}).get("resolved", 0)
    parts = [f"{raised} raised" if raised else "", f"{resolved} resolved" if resolved else ""]
    parts = [x for x in parts if x]
    return f"; events: {', '.join(parts)} — `owiki world events`" if parts else ""


def _laws_note(rows) -> str:
    """``"; laws: 2 hold, 1 violated (release-tagged)"`` — the laws' results this pass (C2.3)."""
    rows = list(rows or ())
    if not rows:
        return ""
    count = {k: sum(1 for r in rows if r["last_result"] == k) for k in ("holds", "violated", "unknown")}
    parts = [f"{n} {'hold' if k == 'holds' else k}" for k, n in count.items() if n]
    violated = [r["id"] for r in rows if r["last_result"] == "violated"]
    return f"; laws: {', '.join(parts)}" + (f" ({', '.join(violated)})" if violated else "")


def _variables_note(counts: Optional[dict]) -> str:
    """``"; 2 variable(s) new, 1 updated"`` — what the observe pass wrote of the world model's variables (C2.2)."""
    counts = counts or {}
    parts = [f"{counts[k]} {'new' if k == 'added' else k}" for k in ("added", "updated") if counts.get(k)]
    return f"; variable(s): {', '.join(parts)}" if parts else ""


def _cmd_world(args: argparse.Namespace) -> int:
    """Path C: ``owiki world status | observe | accept | revoke | laws``. ``status`` reads every sensor now and shows
    each reading, the fact it would write, the current facts it governs and whether a person accepted it — the dry
    run; ``accept`` / ``revoke`` record that decision for bindings and laws; ``observe`` writes what the accepted
    sensors read and the laws' results; ``laws`` checks every law now. Exit 1 on a configuration problem."""
    from .world.bindings import load_world
    from .world.laws import format_laws
    from .world.observe import (LAW_KEY, accept, accept_laws, format_observe, read_accepted, read_cache,
                                revoke)
    from .world.status import format_report, world_report

    project = getattr(args, "project_obj", None)
    if project is None:
        print("error: owiki world needs a project — its openwiki.toml declares [world] and [[environments]].",
              file=sys.stderr)
        return 2
    world = load_world(project)
    known = {b.id for b in world.bindings}
    held_ids = {law["id"] for law in _graph_law_rows(args.graph)}
    law_ids = {law.id for law in world.laws} | held_ids
    unknown = sorted(set(args.sensor or []) - known)
    if args.action in ("accept", "revoke", "reject"):
        unknown += sorted(set(args.ids or []) - known - law_ids)
    if unknown:
        print(f"error: unknown sensor(s) or law(s): {', '.join(unknown)} "
              f"(known: {', '.join(sorted(known | law_ids))}).", file=sys.stderr)
        return 2
    if args.action == "observe":
        res = _world_observe(project, args.graph, args.index, args.host, sensors=args.sensor, due=args.due,
                             slow=not args.fast, dry_run=args.dry_run)
        if res["skipped"]:
            print(f"World observe: {res['skipped']}.")
            return 0
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        else:
            print(format_observe(res["result"] or {}, res["observations"], res["written"], project=project.name))
            if res.get("law_results"):
                print(format_laws(res["law_results"]))
        return 1 if world.problems else 0
    held = _graph_laws(None, args.graph)
    if args.action == "laws":                       # Path C (C2.3): every law, checked now
        named = _law_names(world, held)
        chosen = [b for b in world.bindings if (b.id in named or b.id.replace("-", "_") in named)
                  and not (args.fast and b.slow)]
        inputs = _law_inputs(project, world, _read_bindings(world, chosen, args.host), read_cache(project.state_dir),
                             args.host, int(time.time()), held)
        rows = _law_rows(world, inputs, read_accepted(project.state_dir), held)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            print(format_laws(rows, project=project.name))
        return 1 if world.problems else 0
    if args.action == "events":                     # Path C (C2.6)
        return _world_events(args, project)
    if args.action in ("entities", "state", "history"):   # Path C (C2.8): the read verbs, as the world_* MCP tools
        return _world_read(args, project)
    if args.action == "resolve":
        if not args.ids:
            print("error: name the event(s) to resolve (ids from `owiki world events`).", file=sys.stderr)
            return 2
        how = _world_write(args.graph, "resolve-event", list(args.ids), args.note or "resolved by a person")
        print(f"Resolved: {how}.")
        return 0
    if args.action == "propose":                    # Path C (C2.4)
        return _world_propose(args, project, world)
    if args.action in ("accept", "revoke", "reject"):
        if not args.ids and not args.all:
            print(f"error: name the binding(s) or law(s) to {args.action} (or --all).", file=sys.stderr)
            return 2
        mine = [i for i in (args.ids or []) if i in held_ids and i not in {law.id for law in world.laws}]
        if mine:                                     # laws held in the graph: a person's review, written there
            status = {"accept": "accepted", "reject": "rejected", "revoke": "proposed"}[args.action]
            how = _world_write(args.graph, {"accepted": "accept-law", "rejected": "reject-law"}.get(status, "propose"),
                               mine, status)
            print(f"{status.capitalize()}: law {', law '.join(mine)} — {how}.")
            args.ids = [i for i in args.ids if i not in mine]
            if not args.ids:
                return 0
        if args.action == "reject":
            print(f"error: only a proposed law held in the graph can be rejected — {', '.join(args.ids)} "
                  f"{'is' if len(args.ids) == 1 else 'are'} declared in the manifest (remove it there, or revoke it).",
                  file=sys.stderr)
            return 2
        chosen = [b for b in world.bindings if args.all or b.id in args.ids]
        chosen_laws = [law for law in world.laws if args.all or law.id in args.ids]
        if args.action == "revoke":
            gone = revoke(project.state_dir, [b.id for b in chosen] + [LAW_KEY + law.id for law in chosen_laws])
            print(f"Revoked: {', '.join(g.replace(LAW_KEY, 'law ') for g in gone) or 'nothing was accepted'} — those "
                  f"bindings are read, never written; those laws are checked, never acted on.")
            return 0
        if chosen_laws:                              # Path C (C2.3): a person accepts a trusted law
            untrusted = [law for law in chosen_laws if law.health != "ok"]
            for law in untrusted:
                print(f"Not accepted: law {law.id} — {law.health}.")
            trusted = [law for law in chosen_laws if law.health == "ok"]
            named = {n for law in trusted for n in law.names}
            reads = [b for b in world.bindings if b.id in named or b.id.replace("-", "_") in named]
            inputs = _law_inputs(project, world, _read_bindings(world, reads, args.host),
                                 read_cache(project.state_dir), args.host, int(time.time()))
            rows = {r["id"]: r for r in _law_rows(world, inputs, read_accepted(project.state_dir))}
            accept_laws(project.state_dir, trusted, {i: (r["last_result"], r["detail"]) for i, r in rows.items()})
            for law in trusted:
                r = rows[law.id]
                print(f"Accepted law {law.id}: {r['last_result']} now ({law.described})"
                      + (f" — {r['detail']}" if r.get("detail") else ""))
            if untrusted and not chosen:
                return 1
            if not chosen:
                return 0
        report = world_report(world, _read_bindings(world, chosen, args.host), _world_facts(args.graph, project),
                              only={b.id for b in chosen})
        counts = {s["id"]: {"governed": len((s["governed"] or {}).get("facts") or []),
                            "differs": (s["governed"] or {}).get("differs", 0)} for s in report["sensors"]}
        accept(project.state_dir, chosen, counts)
        for b in chosen:
            c = counts.get(b.id) or {}
            print(f"Accepted {b.id}: governs {c.get('governed', 0)} current fact(s), {c.get('differs', 0)} differing "
                  f"— `owiki world observe` writes the observation and closes those.")
        if not project.world_enabled:
            print("Note: [world] enabled = false — nothing is observed until it is on.")
        return 0
    chosen = [b for b in world.bindings if not args.sensor or b.id in args.sensor]
    if args.fast:
        chosen = [b for b in chosen if not b.slow]
    report = world_report(world, _read_bindings(world, chosen, args.host), _world_facts(args.graph, project),
                          only={b.id for b in chosen}, accepted=read_accepted(project.state_dir))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report, project=project.name, show_all=args.all))
    return 1 if world.problems else 0


def task_arguments_of(project: Project, task: str) -> list:
    from .schedule import task_arguments
    return task_arguments(project.root, task)


def _print_schedule(project: Project, sched: Scheduler, tasks: list) -> None:
    """``schedule status``: per task — installed? what it runs, the next and last run (the scheduler's word and the
    run log's), and whether the pinned interpreter still exists."""
    print(f"Scheduled tasks of {project.name} ({project.root}):")
    now = time.time()
    for task in tasks:
        info = sched.status(task)
        if not info.get("installed"):
            print(f"  {task:<8} not installed — `openwiki schedule install --task {task}`")
            continue
        when = f"every {info['interval']}" if info.get("interval") else f"daily at {info.get('at') or '?'}"
        print(f"  {task:<8} installed · {when} · {info.get('name')}")
        print(f"           runs: {info.get('command')} {info.get('arguments', '')}".rstrip())
        if not info.get("interpreter_ok"):
            print("           WARNING: that interpreter no longer exists — `openwiki schedule install` again")
        if info.get("next_run"):
            print(f"           next: {time.strftime('%Y-%m-%d %H:%M', time.localtime(info['next_run']))}")
        if info.get("last_run"):
            print(f"           last: {time.strftime('%Y-%m-%d %H:%M', time.localtime(info['last_run']))} "
                  f"({info.get('last_result') or '?'})")
        runs = [r for r in runlog.read_runs(project.state_dir, name=" ".join(SCHEDULE_TASKS[task]["args"]))
                if r.get("trigger") == "schedule"]
        if runs:
            r = runs[-1]
            print(f"           run log: last scheduled run {runlog.format_age(now - r['t'])} ago, "
                  f"{runlog.format_duration(r.get('duration_s'))}: {r.get('outcome', 'ok')}")
        else:
            print("           run log: no scheduled run recorded yet")


_DISPATCH = {
    "build": _cmd_build,
    "status": _cmd_status,
    "project": _cmd_project,
    "opencode": _cmd_opencode,
    "claude-code": _cmd_claude_code,
    "ontology": _cmd_ontology,
    "ingest": _cmd_ingest,
    "build-wiki": _cmd_build_wiki,
    "index": _cmd_index,
    "search": _cmd_search,
    "eval": _cmd_eval,
    "ask": _cmd_ask,
    "chat": _cmd_chat,
    "serve": _cmd_serve,
    "mcp": _cmd_mcp,
    "handoff": _cmd_handoff,
    "graph-build": _cmd_graph_build,
    "references": _cmd_references,
    "backfill": _cmd_backfill,
    "communities": _cmd_communities,
    "decay": _cmd_decay,
    "consolidate": _cmd_consolidate,
    "sleep": _cmd_sleep,
    "schedule": _cmd_schedule,
    "doctor": _cmd_doctor,
    "world": _cmd_world,
    "memory": _cmd_memory,
    "cochange": _cmd_cochange,
    "sessions": _cmd_sessions,
    "remember": _cmd_remember,
    "recall": _cmd_recall,
    "context": _cmd_context,
    "analyze": _cmd_analyze,
    "hook": _cmd_hook,
}


def _utf8_stdio() -> None:
    """UTF-8 on every stdio stream, whatever the Windows code page. Output, so German umlauts and
    symbols print; input, because the MCP server and the Claude Code hooks read JSON their host sends
    as UTF-8 — decoded with the locale's cp1252, "Lautstärke" arrived as "LautstÃ¤rke" (v0.96.1).
    Undecodable input bytes become U+FFFD instead of ending the read."""
    for stream, errors in ((sys.stdin, "replace"), (sys.stdout, None), (sys.stderr, None)):
        try:
            if errors:
                stream.reconfigure(encoding="utf-8", errors=errors)
            else:
                stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    _utf8_stdio()

    args = _build_argparser().parse_args(argv)

    if args.command == "init":
        return _cmd_init(args)

    # Resolve the active project (location-first, then registry) and fill unset
    # defaults from its manifest and the user-global config.
    try:
        project = _resolve_project(getattr(args, "project", None))
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if project is not None and args.command != "project":
        print(f"[openwiki] project '{project.name}'  ({project.root})", file=sys.stderr)
    args.project_obj = project
    if args.command == "serve":        # the browser's project switch re-applies another project to the flags as given
        args.raw_args = copy.copy(args)
    if getattr(args, "trigger", None) == "schedule" and project is not None:
        _schedule_log(project, sys.argv[1:] if argv is None else list(argv))
    _apply_project(args, project, UserConfig.load())

    handler = _DISPATCH.get(args.command)
    if handler is None:
        return 1
    name = _run_name(args)
    if name is None or project is None:
        return handler(args)
    with runlog.run(name, project.state_dir, trigger=getattr(args, "trigger", None)) as run:
        code = handler(args)
        run.exit(code)
    return code


# The commands the run log records (track O, O.3): the write passes and the maintenance runs — the ones that run in
# the background or on a schedule, or take long enough that their timings matter later. Hooks record themselves
# (`_run_hook`): they resolve their project from the session, not from the command line.
_LOGGED_RUNS = {"build", "sleep", "consolidate", "decay", "communities", "remember", "backfill", "cochange",
                "references", "graph-build", "index"}
_LOGGED_SUBRUNS = {("memory", "memory_cmd"): {"export", "import", "approve", "reject"},
                   ("handoff", "mode"): {"prepare"}, ("world", "action"): {"observe", "accept", "revoke"}}


def _run_name(args: argparse.Namespace) -> Optional[str]:
    """The run log's name for this command (``"sleep"``, ``"memory export"``), or ``None`` if it isn't logged."""
    cmd = args.command
    if cmd in _LOGGED_RUNS:
        return cmd
    for (top, dest), subs in _LOGGED_SUBRUNS.items():
        if cmd == top and getattr(args, dest, None) in subs:
            return f"{cmd} {getattr(args, dest)}"
    return None


if __name__ == "__main__":
    sys.exit(main())
