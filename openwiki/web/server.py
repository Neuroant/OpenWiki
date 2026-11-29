"""A zero-dependency web UI over the wiki and the agent (stdlib ``http.server``).

`WikiWebApp` holds the app state (wiki dir, search index, editing agent) and
exposes plain methods; the request handler is a thin JSON/static wrapper around
them. `ThreadingHTTPServer` keeps the UI responsive while a chat turn waits on
Ollama; a lock serializes the (stateful, single-user) agent.
"""

from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..chat_agent import WikiAgent
from ..search import SemanticIndex
from ..tools import WikiTools, _first_heading

STATIC_DIR = Path(__file__).parent / "static"

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".md": "text/markdown; charset=utf-8",
}


class WikiWebApp:
    def __init__(self, wiki_dir, index: Optional[SemanticIndex] = None,
                 agent: Optional[WikiAgent] = None, tools: Optional[WikiTools] = None,
                 graph=None, dry_run: bool = False, project=None, on_approved=None, sessions=None) -> None:
        self.wiki_dir = Path(wiki_dir)
        self.on_approved = on_approved   # starts a fold after memory writes were queued (approvals; M7 maintenance)
        self.sessions = sessions         # a sessions.SessionCorpus: where a fact was said (Memory tab, M3)
        self.dry_run = dry_run           # no writes: agent edits are previewed, the maintenance panel is read-only
        self._sess_lock = threading.Lock()
        self._map_lock = threading.Lock()    # the memory map's layout (M6): t-SNE takes seconds, computed once per set
        self._map_cache = None
        self.index = index
        self.tools = tools or WikiTools(wiki_dir, index=index, dry_run=dry_run)
        self.agent = agent
        self.graph = graph  # optional GraphStore
        self.project = project  # optional Project (serves its build status in the UI)
        self._lock = threading.Lock()
        self._ans_lock = threading.Lock()          # guards the answer-eval job state
        self._runs_cache: tuple = ((), {})         # (the run-log files' signature, the last answer)
        self._ans_job = {"status": "idle"}

    _MAIN_BOOK = "(Hauptverzeichnis)"

    def manifest(self) -> dict:
        manifest_path = self.wiki_dir / "wiki.json"
        if manifest_path.is_file():
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        else:
            pages = [
                {"slug": f.stem, "title": _first_heading(f), "parent": None, "children": []}
                for f in sorted((self.wiki_dir / "pages").glob("*.md"))
            ]
            data = {"title": self.wiki_dir.name, "pages": pages}
        self._annotate_provenance(data)
        return data

    @staticmethod
    def _book_label(path) -> str:
        """The ``sources/`` subfolder a source file lives in (its 'book'), or '' for a
        top-level source — used to group merged multi-source corpora by origin."""
        m = re.search(r"(?:^|/)sources/([^/]+)/", str(path).replace("\\", "/"))
        return m.group(1) if m else ""

    def _annotate_provenance(self, data: dict) -> None:
        """Tag each page with its ``source`` (top-level-ancestor title, i.e. the source file it
        came from after the multi-source merge) and — when a project maps the per-source
        top-level nodes to their files, in order — a ``book`` (the ``sources/`` subfolder, else
        ``(Hauptverzeichnis)``). Adds ``sources`` (+ ``books``) lists. Best-effort: leaves pages
        untagged on any mismatch (single-source passthrough, count mismatch, no project)."""
        pages = data.get("pages") or []
        by_slug = {p["slug"]: p for p in pages}

        def root_of(page):
            seen = set()
            while page.get("parent") and page["parent"] in by_slug and page["slug"] not in seen:
                seen.add(page["slug"])
                page = by_slug[page["parent"]]
            return page

        roots = [p for p in pages if not p.get("parent")]
        book_of_root = {}
        if self.project is not None:
            try:
                paths = self.project.source_paths()   # doc sources, manifest order
                if len(paths) == len(roots):           # order-aligned with merge output
                    book_of_root = {r["slug"]: (self._book_label(p) or self._MAIN_BOOK)
                                    for r, p in zip(roots, paths)}
            except Exception:
                book_of_root = {}
        sources, books = [], []
        for p in pages:
            r = root_of(p)
            p["source"] = r.get("title", r["slug"])
            if p["source"] not in sources:
                sources.append(p["source"])
            if book_of_root:
                p["book"] = book_of_root.get(r["slug"], self._MAIN_BOOK)
                if p["book"] not in books:
                    books.append(p["book"])
        data["sources"] = sources
        if books:
            data["books"] = books

    def get_page(self, slug: str) -> dict:
        markdown = self.tools.read_page(slug)
        if markdown.startswith("ERROR"):
            raise KeyError(markdown)
        return {"slug": slug, "markdown": markdown}

    # The graph connectivity a page's prose doesn't hyperlink, surfaced as a "See also"
    # panel: outgoing cross-references + backlinks (#1) and semantic neighbours (#2). The
    # structural spine (parent/child/prev/next) is already linked in the page, so it's omitted.
    _RELATED_GROUPS = [
        ("references", "Verweise"), ("referenced_by", "Erwähnt in"),
        ("relation", "Verwandte Themen"), ("co_changed", "Oft zusammen geändert"), ("similar", "Ähnliche Seiten"),
        ("shared_entity", "Gemeinsame Begriffe"),
    ]

    def related(self, slug: str) -> dict:
        """Related pages for the **Verwandte Seiten** panel under a wiki page — the graph's
        connectivity (references + backlinks + typed relations + similar + shared-entity) as
        clickable links. Read-only; ``available: false`` without a graph or for an unknown page."""
        if self.graph is None:
            return {"available": False, "reason": "no_graph"}
        try:
            nb = self.graph.neighborhood(slug)
        except Exception:                       # KeyError (unknown page) or a graph hiccup
            return {"available": False, "reason": "not_in_graph"}
        by_rel: dict = {}
        for n in nb.get("nodes", []):
            rel = n.get("rel")
            if rel and rel != "center":
                by_rel.setdefault(rel, []).append({"slug": n["slug"], "title": n["title"]})
        # the citation phrases behind each outgoing reference ("Abschnitt 1.6" → page) — linked
        # inline by the client (#1) and shown on the "Verweise" chips
        try:
            citations = self.graph.citations(slug)
        except Exception:
            citations = []
        cited_as: dict = {}
        for c in citations:
            cited_as.setdefault(c["slug"], []).append(c["label"])
        for page in by_rel.get("references", []):
            if cited_as.get(page["slug"]):
                page["cited_as"] = sorted(cited_as[page["slug"]])
        groups = [{"key": k, "label": label, "pages": by_rel[k]}
                  for k, label in self._RELATED_GROUPS if by_rel.get(k)]
        # canonical entities mentioned on the page — for client-side auto-linking (#3)
        entities = []
        try:
            if self.graph.has_entities():
                entities = [{"name": e["name"], "aliases": e.get("aliases", [])}
                            for e in self.graph.entities_for_page(slug)]
        except Exception:
            pass
        return {"available": True, "groups": groups, "entities": entities,
                "citations": citations}

    def search(self, query: str, k: int = 8, hybrid: bool = False) -> dict:
        if self.index is None:
            raise RuntimeError("No search index is loaded. Run `openwiki index` first.")
        results = self.index.search_hybrid(query, k=k) if hybrid else self.index.search(query, k=k)
        return {"hybrid": bool(hybrid), "results": [
            {"score": r.score, "slug": r.page_slug, "title": r.page_title,
             "pdf_page_start": r.pdf_page_start, "pdf_page_end": r.pdf_page_end,
             "text": r.text}
            for r in results
        ]}

    def graph_neighborhood(self, slug: str) -> dict:
        if self.graph is None:
            raise RuntimeError("No graph is loaded. Run `openwiki graph-build` first.")
        return self.graph.neighborhood(slug)

    def graph_explore(self, slug: str) -> dict:
        if self.graph is None:
            raise RuntimeError("No graph is loaded. Run `openwiki graph-build` first.")
        return self.graph.explore(slug)

    def graph_expand(self, node_type: str, node_id: str) -> dict:
        if self.graph is None:
            raise RuntimeError("No graph is loaded. Run `openwiki graph-build` first.")
        return self.graph.expand(node_type, node_id)

    def _source_info(self, source) -> dict:
        """Display info for a declared source (file, directory/repo, or URL)."""
        from ..sources import is_url, source_exists, source_type
        if is_url(source):
            return {"path": str(source), "exists": True, "type": "web"}
        path = Path(str(source))
        try:
            shown = str(path.relative_to(self.project.root))
        except ValueError:
            shown = str(path)
        return {"path": shown, "exists": source_exists(source), "type": source_type(source)}

    def project_info(self) -> dict:
        """Active project's identity, sources, per-stage build status, and the
        registered-project list (for the UI 'Projekt' tab). ``{"project": null}``
        when the server wasn't started inside an OpenWiki project."""
        if self.project is None:
            return {"project": None, "registry": []}
        from ..pipeline import STAGES, BuildState, compute_fingerprints
        from ..userconfig import Registry

        from ..sources import source_stem
        p = self.project
        sources = p.source_paths()
        multi = len(sources) > 1
        stem = source_stem(sources[0]) if sources else ""
        fingerprints = compute_fingerprints(p, sources) if sources else {}
        state = BuildState.load(p)
        ingest_out = (p.parsed_dir / "_corpus.json") if multi else (p.parsed_dir / f"{stem}.json")
        exists = {
            "ingest": bool(sources) and ingest_out.is_file(),
            "wiki": (p.wiki_dir / "wiki.json").is_file(),
            "index": (p.index_dir / "index.json").is_file(),
            "graph": p.graph_path.exists(),
            "memory": p.graph_path.exists(),   # the remembered tier lives in the graph
        }
        stages = []
        for stage in STAGES:
            record = state.get(stage)
            if not exists.get(stage):
                status = "missing"
            elif not sources or state.fingerprint(stage) != fingerprints.get(stage):
                status = "stale"
            else:
                status = "up_to_date"
            stages.append({"name": stage, "status": status,
                           "stats": record.get("stats", {}), "built": record.get("built", ""),
                           "duration_s": record.get("duration_s"), "llm": record.get("llm")})

        registry_obj = Registry.load()
        active = registry_obj.active()
        registry = [{"name": name, "path": path, "active": name == active}
                    for name, path in sorted(registry_obj.projects().items())]
        # Full settings, per section (every parameter used across the pipeline).
        settings = {
            "build": {"split_level": p.setting("build", "split_level", 2),
                      "tables": p.setting("build", "tables", True),
                      "synthesize_outline": p.setting("build", "synthesize_outline", True),
                      "chunk_size": p.setting("build", "chunk_size", 180),
                      "overlap": p.setting("build", "overlap", 30)},
            "models": {"embed": p.setting("models", "embed", "bge-m3"),
                       "chat": p.setting("models", "chat", ""),
                       "host": p.setting("models", "host", "")},
            "graph": {"similar_k": p.setting("graph", "similar_k", 6),
                      "references": p.setting("graph", "references", True),
                      "entities": p.setting("graph", "entities", False),
                      "relations": p.setting("graph", "relations", False),
                      "resolve_entities": p.setting("graph", "resolve_entities", False),
                      "entity_max_chars": p.setting("graph", "entity_max_chars", 8000)},
            "serve": {"port": p.setting("serve", "port", 8000),
                      "bind": p.setting("serve", "bind", "127.0.0.1"),
                      "temperature": p.setting("serve", "temperature", 0.2)},
            "memory": {"enabled": p.memory_enabled},
        }

        # The entity ontology (parsed "Name: description" list), if any.
        ontology = []
        for entry in (p.setting("graph", "entity_types", None) or []):
            name, sep, desc = str(entry).partition(":")
            ontology.append({"name": name.strip(), "description": desc.strip() if sep else ""})

        # Semantic index details (model + embedding dim + chunk count).
        index_info = None
        if self.index is not None:
            try:
                index_info = {"model": self.index.model_name,
                              "dim": int(self.index.embeddings.shape[1]),
                              "chunks": len(self.index.chunks)}
            except Exception:
                index_info = None
        elif (p.index_dir / "index.json").is_file():
            try:
                meta = json.loads((p.index_dir / "index.json").read_text(encoding="utf-8"))
                index_info = {"model": meta.get("model"), "dim": meta.get("dim"),
                              "chunks": meta.get("count")}
            except (ValueError, OSError):
                index_info = None

        # Live knowledge-graph statistics (nodes / edges / entity-type distribution).
        graph_stats = None
        if self.graph is not None:
            try:
                graph_stats = self.graph.stats()
            except Exception:
                graph_stats = None

        return {
            "project": {
                "name": p.name,
                "root": str(p.root),
                "description": p.description,
                "sources": [self._source_info(s) for s in sources],
                "stages": stages,
                "settings": settings,
                "ontology": ontology,
                "index": index_info,
                "graph": graph_stats,
                "communities": self.communities(),
            },
            "registry": registry,
        }

    def communities(self) -> list:
        """The graph's topical communities + LLM summaries (empty without a graph or
        before ``openwiki communities`` has run). For the Projekt tab / ``/api/communities``."""
        if self.graph is None:
            return []
        try:
            return self.graph.communities()
        except Exception:
            return []

    def ask_global(self, question: str) -> dict:
        """Global search: answer a thematic question from the community summaries
        (one chat call). The answer's ``[n]`` markers index the returned communities
        (same size-desc order as the CLI ``ask --global``). Read-only."""
        from ..graph.community import answer_global

        question = (question or "").strip()
        if not question:
            raise RuntimeError("empty question")
        comms = self.communities()
        if not comms:
            raise RuntimeError("No communities in the graph. Run `openwiki communities` first.")
        chat = getattr(self.agent, "chat", None)
        if chat is None:
            raise RuntimeError("No chat model is available.")
        answer = answer_global(chat, question, [(c["label"], c["summary"]) for c in comms])
        cited = sorted({int(m) for m in re.findall(r"\[(\d+)\]", answer)})
        return {
            "question": question, "answer": answer, "cited": cited,
            "communities": [{"marker": i + 1, "label": c["label"], "size": c["size"]}
                            for i, c in enumerate(comms)],
        }

    def _eval_root(self) -> Path:
        return self.project.root if self.project is not None else self.wiki_dir.parent

    def eval_sets(self) -> list:
        """Available eval-set files (``*.jsonl``) in the project root."""
        return sorted(p.name for p in self._eval_root().glob("*.jsonl"))

    def eval_set_path(self, name=None) -> Optional[Path]:
        """Resolve an eval set by bare filename (default ``eval.jsonl``)."""
        root = self._eval_root()
        if name:
            candidate = root / Path(str(name)).name    # strip any directory (no traversal)
            if candidate.suffix == ".jsonl" and candidate.is_file():
                return candidate
        return root / "eval.jsonl"

    def run_eval(self, top_k: int = 5, expand_k: int = 3, eval_set=None) -> dict:
        """Run the retrieval benchmark (RAG vs GraphRAG) over the chosen eval set at
        the given budget, for the Evaluation tab. Read-only."""
        from ..eval import evaluate, load_eval_set, make_retrievers

        top_k = max(1, min(int(top_k), 20))
        expand_k = max(0, min(int(expand_k), 10))
        path = self.eval_set_path(eval_set)
        if self.index is None:
            return {"error": "No search index is loaded.", "exists": bool(path and path.is_file())}
        if path is None or not path.is_file():
            return {"exists": False, "path": str(path) if path else None,
                    "top_k": top_k, "expand_k": expand_k, "reports": []}
        items = load_eval_set(path)
        budget = top_k + expand_k
        rag_fn, graphrag_fn = make_retrievers(self.index, self.graph, top_k, expand_k)

        def report(name: str, retrieve) -> dict:
            rep = evaluate(items, retrieve, budget)
            return {
                "name": name, "mrr": rep.mrr, "hit_rate": rep.hit_rate, "recall": rep.recall,
                "items": [{"question": r.question, "expected": r.expected,
                           "ranked": r.ranked[:budget], "hit": bool(r.hit), "rr": r.rr}
                          for r in rep.items],
            }

        reports = [report("RAG", rag_fn)]
        if graphrag_fn is not None:
            reports.append(report("GraphRAG", graphrag_fn))
        return {"exists": True, "path": str(path), "eval_set": path.name, "count": len(items),
                "top_k": top_k, "expand_k": expand_k, "budget": budget, "reports": reports}

    def compare(self, question: str, top_k: int = 5, expand_k: int = 3,
                answers: bool = False) -> dict:
        """Side-by-side RAG vs GraphRAG for one question (Evaluation tab, live A/B).
        Always returns the retrieved pages per side; with ``answers`` it also
        generates both answers (2 chat-model calls — slow). Read-only."""
        from ..agent import RAGAgent

        question = (question or "").strip()
        if not question:
            raise RuntimeError("empty question")
        if self.index is None:
            raise RuntimeError("No search index is loaded.")
        top_k = max(1, min(int(top_k), 20))
        expand_k = max(0, min(int(expand_k), 10))
        chat = getattr(self.agent, "chat", None)
        want_answers = bool(answers) and chat is not None

        def side(graph) -> dict:
            agent = RAGAgent(self.index, chat, top_k=top_k, graph=graph, expand_k=expand_k)
            if want_answers:
                result = agent.answer(question)
                sources, answer, cited = result.sources, result.answer, sorted(result.cited_markers())
            else:
                sources, answer, cited = agent.retrieve(question), None, []
            return {
                "answer": answer, "cited": cited,
                "sources": [{"marker": s.marker, "slug": s.page_slug, "title": s.page_title,
                             "kind": s.kind, "score": round(float(s.score), 3)} for s in sources],
            }

        return {
            "question": question, "top_k": top_k, "expand_k": expand_k,
            "answers": want_answers, "graph_available": self.graph is not None,
            "answers_available": chat is not None,
            "rag": side(None),
            "graphrag": side(self.graph) if self.graph is not None else None,
        }

    def health_stats(self) -> dict:
        """Knowledge-base quality signals for the Evaluation tab's health panel."""
        if self.graph is None:
            return {"graph": False}
        try:
            return {"graph": True, **self.graph.health()}
        except Exception as exc:  # never crash the tab on a graph hiccup
            return {"graph": True, "error": str(exc)}

    def answer_eval_status(self) -> dict:
        with self._ans_lock:
            return dict(self._ans_job)

    def start_answer_eval(self, top_k: int = 5, expand_k: int = 3,
                          judge: bool = False, limit=None, eval_set=None) -> dict:
        """Kick off (in a background thread) an answer-quality run over ``eval.jsonl``
        — RAG vs GraphRAG answers scored by citation grounding + optional LLM judge.
        Slow, so it runs async; poll ``answer_eval_status()``. Read-only."""
        from ..eval import load_eval_set
        from ..llm import OllamaChat

        with self._ans_lock:
            if self._ans_job.get("status") == "running":
                return dict(self._ans_job)
            if self.index is None or self.graph is None:
                return {"status": "error", "error": "Answer eval needs both an index and a graph."}
            chat = getattr(self.agent, "chat", None)
            if chat is None:
                return {"status": "error", "error": "No chat model configured."}
            path = self.eval_set_path(eval_set)
            if path is None or not path.is_file():
                return {"status": "error", "error": f"No eval set at {path}."}
            items = load_eval_set(path)
            if limit:
                items = items[: max(1, int(limit))]
            if not items:
                return {"status": "error", "error": "Eval set is empty."}
            top_k = max(1, min(int(top_k), 20))
            expand_k = max(1, min(int(expand_k), 10))
            judge_chat = (OllamaChat(model=chat.model, host=chat.host, temperature=0.0)
                          if judge and isinstance(chat, OllamaChat) else None)
            set_name = path.name
            self._ans_job = {"status": "running", "done": 0, "total": len(items), "eval_set": set_name,
                             "judged": bool(judge_chat), "top_k": top_k, "expand_k": expand_k}

        def worker():
            from ..eval import run_answer_eval
            try:
                def progress(done, total):
                    with self._ans_lock:
                        if self._ans_job.get("status") == "running":
                            self._ans_job["done"] = done
                result = run_answer_eval(items, self.index, self.graph, chat,
                                         top_k, expand_k, judge=judge_chat, on_progress=progress)
                with self._ans_lock:
                    self._ans_job = {"status": "done", "done": len(items), "total": len(items),
                                     "eval_set": set_name, "top_k": top_k, "expand_k": expand_k,
                                     "result": result}
            except Exception as exc:  # never let the worker thread crash silently
                with self._ans_lock:
                    self._ans_job = {"status": "error", "error": str(exc)}

        threading.Thread(target=worker, daemon=True).start()
        with self._ans_lock:
            return dict(self._ans_job)

    def metrics(self, limit: int = 50) -> dict:
        """Runtime observability snapshot (recent LLM/embed/HTTP events + aggregates)
        for the System tab / ``/api/metrics``."""
        from .. import metrics as m
        return m.COLLECTOR.snapshot(limit=limit)

    def runs(self, days: int = 7, limit: int = 40) -> dict:
        """The saved run log (track O, O.3) for the System tab / ``/api/runs``: per run name over the last ``days``
        days (count, median / p95 duration, failures, model spend, the last run) and the newest ``limit`` runs.
        Re-read only when a log file changed — the tab polls every 2 s."""
        if self.project is None:
            return {"available": False, "reason": "no_project"}
        from .. import runlog
        state_dir = self.project.state_dir
        sig = []
        for name in (runlog.ROTATED_FILE, runlog.RUNS_FILE):
            try:
                st = (state_dir / name).stat()
                sig.append((name, st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((name, 0, 0))
        key = (tuple(sig), days, limit, int(time.time() // 60))   # the minute keeps "since" current
        if self._runs_cache[0] == key:
            return self._runs_cache[1]
        runs = runlog.read_runs(state_dir, since=time.time() - days * 86400)
        out = {"available": True, "days": days, "path": str(runlog.runs_path(state_dir)),
               "summary": runlog.summarize(runs), "recent": runs[-limit:][::-1], "total": len(runs)}
        self._runs_cache = (key, out)
        return out

    # -- world-model analysis (Analyse tab) ----------------------------------

    def analyze(self, k: int = 8, method: str = "auto", max_edges: int = 400) -> dict:
        """Graph↔semantic coupling metrics + a 2-D semantic map for the Analyse tab
        (``/api/analyze``). Read-only + offline (stored embeddings). ``available: false``
        (with a ``reason``) when the index or graph is missing."""
        if self.index is None:
            return {"available": False, "reason": "no_index"}
        if self.graph is None:
            return {"available": False, "reason": "no_graph"}
        from ..analysis.coupling import analyze_coupling, page_vectors
        from ..analysis.projection import project_2d

        coupling = analyze_coupling(self.index, self.graph, k=k)
        slugs, vecs = page_vectors(self.index)
        coords, used = project_2d(vecs, method=method)
        titles = {p["slug"]: p.get("title", p["slug"]) for p in self.manifest().get("pages", [])}
        community_of = {s: cid for cid, members in self.graph.community_members().items()
                        for s in members}
        points = [{
            "slug": s, "title": titles.get(s, s),
            "x": round(float(coords[i][0]), 4), "y": round(float(coords[i][1]), 4),
            "community": community_of.get(s),
        } for i, s in enumerate(slugs)]
        present = set(slugs)
        edges = {}
        for kind, pairs in self.graph.coupling_edges().items():
            kept = [[a, b] for a, b in pairs if a in present and b in present]
            edges[kind] = kept[:max_edges]           # cap per kind so the overlay stays light
        communities = [{"id": c["id"], "label": c["label"]} for c in self.communities()]
        return {"available": True, "coupling": coupling,
                "projection": {"method": used, "points": points},
                "edges": edges, "communities": communities}

    def analyze_gaps(self, top: int = 15) -> dict:
        """P3 gap-mining for the Analyse tab (`/api/analyze/gaps`): missing cross-refs,
        near-duplicates, isolated pages, entity-merge candidates. Read-only + offline;
        ``available: false`` (with a reason) when the index or graph is missing."""
        if self.index is None:
            return {"available": False, "reason": "no_index"}
        if self.graph is None:
            return {"available": False, "reason": "no_graph"}
        from ..analysis.gaps import analyze_gaps
        return {"available": True, **analyze_gaps(self.index, self.graph, top=top)}

    def analyze_memory(self) -> dict:
        """P4 memory-tier dynamics for the Analyse tab (`/api/analyze/memory`): revision,
        consolidation, temperature, breadth, growth. Read-only; ``available: false`` when
        there is no graph or no remembered tier."""
        if self.graph is None:
            return {"available": False, "reason": "no_graph"}
        from ..analysis.memory import analyze_memory
        from ..world.observe import governed_predicate
        return analyze_memory(self.graph, governed=governed_predicate(self.project))

    def memory_period(self, start, bucket: str = "day") -> dict:
        """The facts behind one period of the Dynamik chart (`/api/analyze/memory/period`, M5): learned in it, or
        closed / retracted / forgotten in it — ``start`` an epoch (the period's first second), ``bucket`` ``day`` or
        ``week``. Read-only."""
        if self.graph is None:
            raise RuntimeError("no graph loaded")
        from ..analysis.memory import DAY, period_events
        start = int(start)
        facts = self.graph.list_assertions(limit=10**9, include_superseded=True)
        return dict(period_events(facts, start, start + (7 if bucket == "week" else 1) * DAY), bucket=bucket)

    def ask_stream(self, question: str, use_graph: bool = True, hybrid: bool = False,
                   rerank: bool = False, k: int = 5, expand_k: int = 3):
        """Streaming Ask (RAG) for `/api/ask/stream` — a generator of SSE event dicts:
        ``{type:"sources",…}`` then ``{type:"delta",text}``… then ``{type:"done",…}``.
        Fail-soft (yields ``{type:"error"}`` instead of raising). The graph lock is held only
        around retrieval (the first generator step); the token stream runs lock-free so other
        readers aren't blocked during the (long) generation."""
        from ..agent import RAGAgent
        from .. import metrics as m

        question = (question or "").strip()
        if not question:
            yield {"type": "error", "error": "empty question"}; return
        if self.index is None:
            yield {"type": "error", "error": "No search index is loaded."}; return
        chat = getattr(self.agent, "chat", None)
        if chat is None:
            yield {"type": "error", "error": "No chat model is available."}; return
        k = max(1, min(int(k), 20))
        expand_k = max(0, min(int(expand_k), 10))
        graph = self.graph if (use_graph and self.graph is not None) else None
        opts = {"graph": graph is not None, "hybrid": bool(hybrid),
                "rerank": bool(rerank), "k": k, "expand_k": expand_k}
        start = m.COLLECTOR.seq
        agent = RAGAgent(self.index, chat, top_k=k, graph=graph, expand_k=expand_k,
                         hybrid=bool(hybrid), rerank=bool(rerank))
        try:
            gen = agent.stream(question)
            with self._lock:                # retrieval touches the graph → hold the lock here
                ev = next(gen)              # ("sources", [...])
            while True:
                if ev[0] == "sources":
                    yield {"type": "sources", "options": opts,
                           "sources": [{"marker": s.marker, "slug": s.page_slug, "title": s.page_title,
                                        "kind": s.kind, "score": round(float(s.score), 3)} for s in ev[1]]}
                elif ev[0] == "delta":
                    yield {"type": "delta", "text": ev[1]}
                elif ev[0] == "done":
                    yield {"type": "done", "answer": ev[1], "cited": ev[2],
                           "stats": _turn_stats(m.COLLECTOR.since(start))}
                try:
                    ev = next(gen)
                except StopIteration:
                    break
        except Exception as exc:            # network/model failure mid-stream
            yield {"type": "error", "error": str(exc)}

    # -- entity/concept browser (Begriffe tab) -------------------------------

    def entities(self, query: str = "", etype: str = "", limit: int = 200) -> dict:
        """Browse canonical entities for the Begriffe tab (`/api/entities`): a filtered,
        mention-ranked list + the available types (for the filter). Read-only; ``available:
        false`` when there is no graph or no entity layer."""
        if self.graph is None:
            return {"available": False, "reason": "no_graph"}
        if not self.graph.has_entities():
            return {"available": False, "reason": "no_entities"}
        types = [t["type"] for t in self.graph.stats().get("entity_types", [])]
        return {"available": True, "types": types,
                "has_relations": self.graph.has_relations(),
                "entities": self.graph.list_entities(query, etype, limit)}

    def entity(self, name: str) -> dict:
        """Full record for one canonical entity (`/api/entity/{name}`): description, aliases,
        the pages that mention it, and its typed relations. Read-only."""
        if self.graph is None or not self.graph.has_entities():
            raise RuntimeError("No entity layer in the graph.")
        detail = self.graph.entity_detail(name)
        if detail is None:
            raise KeyError(f"entity '{name}' not found")
        return detail

    # -- memory tier (Path B / Second Brain) ---------------------------------

    def _memory_embedder(self):
        return self.index.embedder if self.index is not None else None

    def memory_info(self) -> dict:
        """Overview for the Memory (Gedächtnis) tab: identity + counts + themes + a
        browsable assertion list. ``available: false`` (with a ``reason``) when there is
        no graph, no remembered content, or the project is in Wiki mode. Read-only."""
        mode = bool(self.project is not None and self.project.memory_enabled)
        if self.graph is None:
            return {"available": False, "reason": "no_graph", "mode": mode}
        try:
            if not self.graph.has_memory():
                return {"available": False, "reason": "empty", "mode": mode}
        except Exception:
            return {"available": False, "reason": "no_graph", "mode": mode}
        identity = self.project.identity if self.project is not None else ""
        return {
            "available": True,
            "mode": mode,
            "identity": identity,
            "has_embedder": self._memory_embedder() is not None,
            "stats": self.graph.memory_overview(),
            "themes": self.graph.memory_concepts(),
            "assertions": self.graph.list_assertions(limit=200),
            "approve_writes": bool(self.project is not None and self.project.approve_writes),
            "staged": self.memory_staged(),
        }

    def memory_facts(self, q: str = "", status: str = "current", source: str = "", session: str = "",
                     kind: str = "", theme=None, sort: str = "recent", offset: int = 0, limit: int = 50,
                     with_ids: bool = False) -> dict:
        """The Memory tab's facts browser (Direction K, M2): every remembered fact, searched, filtered, sorted and
        paged server-side (``memory_browse.filter_facts``); ``with_ids`` adds every match's id (the map, M6).
        Read-only."""
        if self.graph is None:
            raise RuntimeError("no graph")
        from ..memory_browse import filter_facts
        rows = self.graph.list_assertions(limit=10 ** 9)
        return filter_facts(rows, q=q, status=status, source=source, session=session, kind=kind,
                            theme=None if theme in (None, "") else int(theme),
                            assignment=self.graph.concept_assignment(), sort=sort, offset=offset, limit=limit,
                            with_ids=with_ids)

    MAP_METHODS = ("auto", "tsne", "pca")

    def memory_map(self, method: str = "auto") -> dict:
        """The memory map (Direction K, M6): every fact with an embedding projected to 2-D — ``auto`` = t-SNE
        (scikit-learn, the ``[analysis]`` extra), which keeps neighbourhoods; PCA, the fallback, does not
        (measured on the dev memory: 51 % vs 4 % of a fact's 10 nearest neighbours kept). ``{"method", "kept",
        "points"}`` — ``kept`` = ``projection.neighbourhood_kept``, each point with its theme, status, kind,
        source and text (``memory_browse.map_points``). The layout is cached per set of facts and method (t-SNE
        takes seconds); the attributes are read fresh. Read-only."""
        if self.graph is None:
            raise RuntimeError("no graph")
        from ..analysis.projection import neighbourhood_kept, project_2d
        from ..memory_browse import map_points
        method = method if method in self.MAP_METHODS else "auto"
        rows = self.graph.list_assertions(limit=10 ** 9)
        key = (method, hash(frozenset(r["id"] for r in rows)))
        with self._map_lock:
            if self._map_cache is None or self._map_cache[0] != key:
                ids, vecs = self.graph.assertion_vectors()
                coords, used = project_2d(vecs, "tsne" if method == "auto" else method)
                self._map_cache = (key, dict(zip(ids, coords.tolist())), used,
                                   neighbourhood_kept(vecs, coords) if len(ids) else 0.0)
            _, positions, used, kept = self._map_cache
        return {"method": used, "kept": kept,
                "points": map_points(rows, positions, self.graph.concept_assignment())}

    def memory_fact(self, fact_id: str) -> dict:
        """One fact's detail (Direction K, M3): ``GraphStore.fact_detail`` — the fact, its attribute's history,
        supersession links, its theme — plus the session turns it was most likely said in: a full-text search
        for the fact among the turns around when it was said, else anywhere (``in_window`` false). KeyError for
        an unknown id. Read-only."""
        if self.graph is None:
            raise RuntimeError("no graph")
        detail = self.graph.fact_detail(fact_id)
        if detail is None:
            raise KeyError(f"unknown fact: {fact_id}")
        detail["said"] = self._fact_said(detail["fact"])
        return detail

    def _fact_said(self, fact: dict) -> dict:
        from ..memory_browse import fact_text, said_at
        when = said_at(fact)
        out = {"at": when, "available": self.sessions is not None, "in_window": False, "excerpts": []}
        if self.sessions is None:
            return out
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))   # noqa: E731
        try:
            with self._sess_lock:                  # the corpus re-reads growing transcripts — one reader at a time
                index = self.sessions.index()
            text = fact_text(fact)
            if when is not None:
                out["excerpts"] = index.search(text, k=2, context=1, since=iso(when - 86400), until=iso(when + 2 * 86400))
                out["in_window"] = bool(out["excerpts"])
            if not out["excerpts"]:
                out["excerpts"] = index.search(text, k=2, context=1)
        except Exception:                          # fail-soft: the detail works without its excerpts
            out["available"] = False
        return out

    SESSION_WINDOW_MAX = 200     # turns per request of the session viewer (M8)

    def _session_index(self):
        if self.sessions is None:
            raise RuntimeError("no session transcripts — session search belongs to Second Brain projects")
        with self._sess_lock:                      # the corpus re-reads growing transcripts — one reader at a time
            return self.sessions.index()

    def sessions_overview(self) -> dict:
        """The Memory tab's session list (Direction K, M8): the conversation by day (``sessions.session_days``) —
        the turns said, how many by the user, the stretches of each transcript — with the facts learned that day
        (``memory_browse.learned_at``, as the Dynamik chart counts them; a day with facts but no transcript, e.g.
        an agent's writes, is listed too); undated sessions per file. ``available: false`` without session
        transcripts. Read-only."""
        if self.sessions is None:
            return {"available": False}
        from ..graph.temporal import format_date
        from ..memory_browse import learned_at
        from ..sessions import session_days
        index = self._session_index()
        out = session_days(index.turns)
        learned: dict = {}
        if self.graph is not None:
            try:
                for f in self.graph.list_assertions(limit=10 ** 9):
                    t = learned_at(f)
                    if t is not None:
                        day = format_date(t)
                        learned[day] = learned.get(day, 0) + 1
            except Exception:                      # fail-soft: the list works without the fact counts
                learned = {}
        known = {d["day"] for d in out["days"]}
        out["days"] += [{"day": day, "turns": 0, "user": 0, "ranges": []} for day in learned if day not in known]
        for d in out["days"]:
            d["facts"] = learned.get(d["day"], 0)
        out["days"].sort(key=lambda d: d["day"], reverse=True)
        return dict(out, available=True, turns=len(index), sessions=len(index.bounds))

    def session_turns(self, session: str, start: int, end: int, full: bool = False) -> dict:
        """A stretch of one session's turns for the session viewer (M8): ``start``…``end`` (at most
        ``SESSION_WINDOW_MAX``), redacted and screened, long turns cut unless ``full``
        (``SessionIndex.window``). ``KeyError`` for an unknown session. Read-only."""
        index = self._session_index()
        start, end = sorted((int(start), int(end)))
        window = index.window(str(session), start, min(end, start + self.SESSION_WINDOW_MAX - 1), full=bool(full))
        if window["first"] is None:
            raise KeyError(f"unknown session {session!r}")
        return window

    def sessions_search(self, query: str, k: int = 8) -> dict:
        """Full-text search over the session transcripts (M8, as ``openwiki sessions search``): the best turns
        with one turn of context, verbatim and dated (``SessionIndex.search``). Read-only."""
        query = (query or "").strip()
        if not query:
            raise ValueError("empty query")
        index = self._session_index()
        return {"query": query, "excerpts": index.search(query, k=max(1, min(int(k), 30)), context=1)}

    def _graph_db_path(self):
        path = getattr(self.graph, "db_path", None)
        if path is None and self.project is not None:
            path = self.project.graph_path
        return path

    def memory_staged(self) -> list:
        """v0.110: the agent's memory writes awaiting approval — what each adds and the facts it would
        close (as memory prints them). Read-only."""
        path = self._graph_db_path()
        if path is None:
            return []
        from ..graph.journal import read_staged, staged_path
        recs = read_staged(staged_path(path))
        ids = {i for r in recs for i in r.get("retire") or []}
        lines: dict = {}
        if ids and self.graph is not None:
            try:
                from ..graph.memory import fact_line
                lines = {a["id"]: fact_line(a) for a in self.graph.list_assertions(limit=1_000_000)
                         if a["id"] in ids}
            except Exception:
                lines = {}
        return [{"id": r["id"], "t": r.get("t"), "session": r.get("session", ""),
                 "facts": [f"{f[0]} {f[1]} {f[2]}" for f in r.get("facts", [])],
                 "closes": [lines.get(i, f"fact {i}") for i in r.get("retire") or []]} for r in recs]

    def memory_decide(self, decision: str, ids=None) -> dict:
        """Approve or reject staged memory writes (``ids`` None = all of them). Approved writes move into the
        journal — a fold applies them (started right away when the server belongs to a project, else at the
        next write pass); rejected ones go to the audit log."""
        path = self._graph_db_path()
        if path is None:
            raise RuntimeError("no graph")
        from ..graph.journal import approve_staged, journal_path, reject_staged, rejected_path, staged_path
        if decision == "approve":
            done = approve_staged(staged_path(path), journal_path(path), ids)
            folding = False
            if done and self.on_approved is not None:
                try:
                    folding = self.on_approved() is not False
                except Exception:
                    folding = False
            return {"approved": [r["id"] for r in done], "folding": folding}
        done = reject_staged(staged_path(path), rejected_path(path), ids)
        return {"rejected": [r["id"] for r in done]}

    MAINTAIN_ACTIONS = ("close", "confirm", "forget", "resolve-event", "accept-law", "reject-law")

    def _governed(self):
        """Path C (C1.8): the facts an accepted sensor governs leave the review list (``None`` = none)."""
        from ..world.observe import governed_predicate
        return governed_predicate(self.project)

    def memory_maintenance(self, offset: int = 0, limit: int = 20) -> dict:
        """The Memory tab's maintenance panel (M7): what needs a person's look, together — ``staged`` agent
        writes awaiting approval, ``review`` (current facts of a kind that goes stale, the most likely stale
        kinds first, least recently confirmed first — ``memory_browse.review_queue``, paged), ``forget`` (what
        the sleep pass would forget — ``forget_candidates``) and ``queued`` (ids already queued per action,
        until the fold applies them). Read-only."""
        path = self._graph_db_path()
        if self.graph is None or path is None:
            raise RuntimeError("no graph loaded")
        from ..graph.journal import journal_path, queued_ids
        from ..memory_browse import review_queue
        rows = self.graph.list_assertions(limit=10**9, include_superseded=True)
        status = {r["id"]: r["status"] for r in rows}
        forget = [dict(c, status=status.get(c["id"])) for c in self.graph.forget_candidates()]
        return {"staged": self.memory_staged(), "review": review_queue(rows, offset, limit, governed=self._governed()),
                "forget": forget, "queued": queued_ids(journal_path(path)),
                "events": self.graph.events(open_only=True, limit=50),          # Path C (C2.6)
                "laws": self._laws_to_review(),                                  # Path C (C2.4)
                "writable": not self.dry_run and (self.project is None or self.project.memory_enabled)}

    def _laws_to_review(self) -> list:
        """The laws waiting for a person (C2.4): proposals held in the graph and the manifest's laws not accepted —
        each with its check, its last result and where it came from."""
        rows = [r for r in self.graph.laws() if r.get("status") == "proposed" and r.get("origin") != "manifest"]
        if self.project is not None and getattr(self.project, "world_enabled", False):
            try:
                from ..world.bindings import load_world
                from ..world.observe import law_acceptance, read_accepted
                accepted = read_accepted(self.project.state_dir)
                stored = {r["id"]: r for r in self.graph.laws()}
                for law in load_world(self.project).laws:
                    state = law_acceptance(law, accepted)
                    if law.health == "ok" and state in ("proposed", "changed"):
                        rows.append(dict(stored.get(law.id) or {}, **law.row(), status=state))
            except Exception:              # a broken manifest costs the list, not the panel
                pass
        return [{k: r.get(k) for k in ("id", "text", "kind", "check", "origin", "status", "last_result", "detail")}
                for r in rows]

    def memory_maintain(self, action: str, ids) -> dict:
        """Act on facts from the maintenance panel (M7): ``close`` (no longer true — its valid time ends now),
        ``confirm`` (still true — re-affirmed as if said again) or ``forget`` (archived, reason ``reviewed``).
        Each goes through the journal, pinned by id, and a fold is started (as after an approval), so it lands
        in seconds. ``ValueError`` for an unknown action or no ids; ``RuntimeError`` without a graph, in a dry
        run or in Wiki mode."""
        if action not in self.MAINTAIN_ACTIONS:
            raise ValueError(f"unknown action {action!r} (one of {', '.join(self.MAINTAIN_ACTIONS)})")
        if action in ("accept-law", "reject-law") and self.project is not None:   # a manifest law: no graph write
            from ..world.bindings import load_world
            from ..world.observe import accept_laws
            declared = {law.id: law for law in load_world(self.project).laws}
            mine = [declared[i] for i in ids or () if i in declared]
            if mine:
                if action == "reject-law":
                    raise ValueError("a law declared in openwiki.toml is removed there, not rejected")
                if any(law.health != "ok" for law in mine):
                    raise ValueError("a law that isn't trusted can't be accepted")
                if self.dry_run:
                    raise RuntimeError("dry run: nothing is accepted")
                accept_laws(self.project.state_dir, mine)
                ids = [i for i in ids if i not in declared]
                if not ids:
                    return {"action": action, "queued": [], "accepted": [law.id for law in mine], "folding": False}
        ids = [str(i).strip() for i in (ids or []) if str(i).strip()]
        if not ids:
            raise ValueError("name the facts (ids)")
        path = self._graph_db_path()
        if self.graph is None or path is None:
            raise RuntimeError("no graph loaded")
        if self.dry_run:
            raise RuntimeError("dry run: the memory is not changed")
        if self.project is not None and not self.project.memory_enabled:
            raise RuntimeError("Wiki mode: the memory is off ([memory] enabled = false)")
        from ..graph.journal import append_ids, append_remember, journal_path
        journal = journal_path(path)
        if action == "close":            # a retire-only record: the fold closes them at its time
            append_remember(journal, f"review-{time.strftime('%Y-%m-%d', time.gmtime())}", [], retire=ids,
                            agent=True)
        else:
            reason = {"forget": "reviewed", "resolve-event": "resolved in the Pflege panel"}.get(action)
            append_ids(journal, action, ids, reason=reason)
        folding = False
        if self.on_approved is not None:  # starts a fold worker — the same as after an approval
            try:
                folding = self.on_approved() is not False
            except Exception:
                folding = False
        return {"action": action, "queued": ids, "folding": folding}

    # -- the Welt tab (Path C, C2.9 — decision 15) -------------------------------------------------------------

    def _world_project(self):
        project = self.project
        if project is None:
            return None, "no project — the world model belongs to a project (openwiki.toml)"
        if not project.memory_enabled:
            return None, "Wiki mode — the world model needs [memory] enabled"
        if not project.world_enabled:
            return None, "the world model is off ([world] enabled = false)"
        return project, ""

    def world_info(self, read: bool = False) -> dict:
        """The Welt tab: the environments; every sensor with its latest reading (``read``: the fast ones read now,
        written nowhere), whether a person accepted it and its dry run — the current facts it governs, agreeing,
        differing or unclear; the built-in variables; every law with its status and last result; the events, open
        ones first. Read-only. ``{"enabled": False, "reason"}`` outside a world-model project."""
        project, why = self._world_project()
        if project is None:
            return {"enabled": False, "reason": why}
        from ..world.api import WorldReader
        from ..world.bindings import load_world
        from ..world.builtin import BUILTIN
        from ..world.observe import _ago, read_accepted, read_cache
        from ..world.sensors import Reading, read as read_sensor
        from ..world.status import world_report
        world, now = load_world(project), int(time.time())
        cache = read_cache(project.state_dir)
        host = project.setting("models", "host", "http://localhost:11434")
        readings = {}
        for b in world.bindings:
            entry = cache.get(b.id) or {}
            if read and not b.slow:
                env = world.environment(b.environment)
                readings[b.id] = read_sensor(b.id, b.type, b.params, root=env.root if env else None, host=host)
            elif entry:
                readings[b.id] = Reading(b.id, entry.get("value"), int(entry.get("time") or 0),
                                         quality=entry.get("quality") or "complete",
                                         changed_at=entry.get("changed_at"), source=entry.get("source") or "",
                                         detail=entry.get("detail") or "", commit=entry.get("commit") or "")
        facts = None
        if self.graph is not None:
            try:
                facts = [f for f in self.graph.list_assertions(limit=10 ** 9) if f.get("status") == "current"]
            except Exception:
                facts = None
        report = world_report(world, readings, facts, accepted=read_accepted(project.state_dir))
        by_id = {b.id: b for b in world.bindings}
        sensors = []
        for row in report["sensors"]:
            b, gov = by_id[row["id"]], row.get("governed")
            reading = row.get("reading") or {}
            sensors.append(dict(row, label=b.variable()["label"], variable=f"sensor:{b.id}",
                                paths=b.variable()["paths"], kind=b.variable()["kind"],
                                age=_ago(max(0, now - int(reading["time"]))) if reading.get("time") else None,
                                governed=None if gov is None else {
                                    "count": len(gov["facts"]), "differs": gov.get("differs", 0),
                                    "agrees": gov.get("agrees", 0), "unclear": gov.get("unclear", 0),
                                    "facts": [f for f in gov["facts"] if f.get("verdict") == "differs"][:20]}))
        events = []
        if self.graph is not None:
            try:
                events = self.graph.events(limit=100)
            except Exception:
                events = []
        events.sort(key=lambda e: (e.get("resolved_at") is not None, -(e.get("at") or 0)))
        return {"enabled": True, "slice": project.world_slice, "writable": not self.dry_run, "read": read,
                "environments": report["environments"], "sensors": sensors, "facts_read": report["facts_read"],
                "builtins": [{"name": n, "description": d} for n, d in BUILTIN.items()],
                "laws": WorldReader(project, self.graph).laws()["laws"], "events": events,
                "problems": report["problems"]}

    WORLD_ACTIONS = ("accept", "revoke", "reject", "resolve")

    def world_act(self, action: str, ids) -> dict:
        """A person's decision in the Welt tab (decision 5): ``accept`` a sensor's dry run or a law, ``revoke`` it,
        ``reject`` a proposed law, ``resolve`` an event. A sensor's acceptance records the dry run the tab showed (the
        cached readings) and is pinned to its fingerprint, as ``owiki world accept``; laws held in the graph and
        events go through the journal (``memory_maintain``). ``ValueError`` for bad input; ``RuntimeError`` in a dry
        run or outside a world-model project."""
        if action not in self.WORLD_ACTIONS:
            raise ValueError(f"unknown action {action!r} (one of {', '.join(self.WORLD_ACTIONS)})")
        ids = [str(i).strip() for i in (ids or []) if str(i).strip()]
        if not ids:
            raise ValueError("name the sensors, laws or events (ids)")
        project, why = self._world_project()
        if project is None:
            raise RuntimeError(why)
        if self.dry_run:
            raise RuntimeError("dry run: nothing is changed")
        if action == "resolve":
            return dict(self.memory_maintain("resolve-event", ids), action=action)
        from ..world.bindings import load_world
        from ..world.observe import LAW_KEY, accept, revoke
        world = load_world(project)
        bindings = {b.id: b for b in world.bindings}
        declared = {law.id for law in world.laws}
        sensors = [bindings[i] for i in ids if i in bindings]
        laws = [i for i in ids if i not in bindings]
        out: dict = {"action": action, "sensors": [], "laws": [], "queued": [], "folding": False}
        if action == "accept":
            if sensors:
                seen = {s["id"]: s.get("governed") or {} for s in self.world_info()["sensors"]}
                accept(project.state_dir, sensors, {b.id: {"governed": seen.get(b.id, {}).get("count", 0),
                                                           "differs": seen.get(b.id, {}).get("differs", 0)}
                                                    for b in sensors})
                out["sensors"] = [b.id for b in sensors]
            if laws:
                res = self.memory_maintain("accept-law", laws)
                out.update(laws=res.get("accepted", []), queued=res.get("queued", []), folding=res.get("folding"))
        elif action == "revoke":
            gone = revoke(project.state_dir, [b.id for b in sensors] + [LAW_KEY + i for i in laws if i in declared])
            out["sensors"] = [g for g in gone if not g.startswith(LAW_KEY)]
            out["laws"] = [g[len(LAW_KEY):] for g in gone if g.startswith(LAW_KEY)]
            held = [i for i in laws if i not in declared]     # a reviewed law held in the graph: rejected again
            if held:
                res = self.memory_maintain("reject-law", held)
                out.update(queued=res.get("queued", []), folding=res.get("folding"))
        else:
            if sensors:
                raise ValueError("a sensor is revoked, not rejected")
            res = self.memory_maintain("reject-law", laws)
            out.update(queued=res.get("queued", []), folding=res.get("folding"))
        return out

    def memory_recall(self, query: str, k: int = 8, include_superseded: bool = False,
                      as_of=None, known_at=None) -> dict:
        """The remembered facts most relevant to a query (decay-weighted, B6 activation tier),
        optionally at a point in time (B7 ``as_of`` valid time / ``known_at`` transaction time —
        ISO dates or epochs), each with the parts of its score (``parts``) and ``explain`` — the weights,
        the query's time window, the facts the recall aids pushed out (M4). Needs a graph with memory +
        a search index. Read-only."""
        embedder = self._memory_embedder()
        if self.graph is None or embedder is None:
            raise RuntimeError("Recall needs a graph with memory and a search index.")
        query = (query or "").strip()
        if not query:
            raise RuntimeError("empty query")
        k = max(1, min(int(k), 30))
        from ..graph.temporal import parse_date
        explain: dict = {}
        facts = self.graph.recall(query, embedder, k=k, include_superseded=bool(include_superseded),
                                  as_of=parse_date(as_of), known_at=parse_date(known_at),
                                  lexical=self._lexical_weight(), temporal=self._temporal_weight(), report=explain)
        return {"query": query, "k": k, "facts": facts, "explain": explain}

    def _lexical_weight(self) -> float:
        """Hybrid recall's BM25 weight — the project's ``[memory] lexical_weight``, else the default."""
        from ..lexical import RECALL_WEIGHT
        return self.project.lexical_weight if self.project is not None else RECALL_WEIGHT

    def _temporal_weight(self) -> float:
        """The time-window bonus — the project's ``[memory] temporal_weight``, else the default."""
        from ..graph.temporal import WINDOW_WEIGHT
        return self.project.temporal_weight if self.project is not None else WINDOW_WEIGHT

    def memory_timeline(self, query: str, groups: int = 3) -> dict:
        """B7: the full history (every validity interval, when recorded, by which session) of
        the subject+predicate pairs best matching ``query``. Read-only."""
        embedder = self._memory_embedder()
        if self.graph is None or embedder is None:
            raise RuntimeError("Timeline needs a graph with memory and a search index.")
        query = (query or "").strip()
        if not query:
            raise RuntimeError("empty query")
        return {"query": query,
                "groups": self.graph.timeline(query, embedder, groups=max(1, min(int(groups), 10)))}

    def memory_context(self, query: str, as_of=None) -> dict:
        """The assembled three-tier session context for a query (identity + activation +
        attractors, B6), budgeted by the project's ``context_budget``; ``as_of`` (B7, ISO date)
        assembles the memory as it was true then. In a project and for now it is the **hook
        preview** (M4): what the inject hook would add to this prompt at the start of a stretch —
        the hook's own assembly (``cli.inject_context``), whether it skips the prompt as a chore
        (``chore``), its header, and every recalled fact with its score explained and whether it
        made it into the text (``shown``) or the budget cut it. Read-only."""
        embedder = self._memory_embedder()
        if self.graph is None or embedder is None:
            raise RuntimeError("Context needs a graph with memory and a search index.")
        query = (query or "").strip()
        if not query:
            raise RuntimeError("empty query")
        identity = self.project.identity if self.project is not None else ""
        budget = self.project.context_budget if self.project is not None else None
        k = self.project.context_k if self.project is not None else 16
        from ..graph.temporal import parse_date
        when = parse_date(as_of)
        report: dict = {}
        hook = self.project is not None and when is None      # the hook always assembles for now
        chore, header = None, ""
        if hook:
            from ..cli import INJECT_HEADER, hook_probes, hook_skips, inject_context
            chore, header = hook_skips(self.project, query), INJECT_HEADER
            probes = hook_probes(self.project, query)        # P1 cue-trigger, as the hook calls it; fail-soft
            context = inject_context(self.project, self.graph, embedder, query, probes=probes, report=report)
        else:
            probes = None
            chat = getattr(self.agent, "chat", None)
            if chat is not None and self.project is not None and self.project.memory_probes:
                from ..graph.memory import constraint_probes
                probes = constraint_probes(chat, query)      # P1 cue-trigger; fail-soft → []
            context = self.graph.context_for(query, embedder, identity=identity, k=k, max_chars=budget,
                                             as_of=when, probes=probes, lexical=self._lexical_weight(),
                                             temporal=self._temporal_weight(), report=report)
        shown = set(report.get("facts") or ())
        labels = report.get("theme_labels") or {}
        overlay = report.get("overlay") or {}
        replaced = {r.get("was"): r.get("now") or "" for r in overlay.get("replaced") or ()}

        def recalled(f):                    # Path C (C1.6): a fact the overlay replaced isn't "cut by the budget"
            row = dict(f, shown=f["id"] in shown)
            was = f"{f.get('subject')} | {f.get('predicate')} | {f.get('object')}"
            if was in replaced:
                row["replaced_by"] = replaced[was]       # "" — dropped: its observation is shown already
            return row
        return {"query": query, "context": context, "identity": identity, "budget": budget, "k": k,
                "hook": hook, "chore": chore, "header": header if context.strip() else "",
                "recalled": [recalled(f) for f in report.get("recalled") or ()],
                "overlay": {"read": overlay.get("read") or [], "ms": overlay.get("ms")} if overlay else None,
                "themes": [{"id": t, "label": labels.get(t)} for t in report.get("themes") or ()],
                "identity_shown": bool(report.get("identity")), "probes": probes or [],
                "explain": report.get("recall") or {}}

    def chat(self, message: str) -> dict:
        if self.agent is None:
            raise RuntimeError("Chat is unavailable (no agent configured).")
        from .. import metrics as m
        start = m.COLLECTOR.seq
        with self._lock:
            turn = self.agent.send(message)
        return {
            "reply": turn.reply,
            "tool_calls": [
                {"name": c.name, "arguments": c.arguments, "result": c.result}
                for c in turn.tool_calls
            ],
            "stats": _turn_stats(m.COLLECTOR.since(start)),
        }

    def ask(self, question: str, use_graph: bool = True, hybrid: bool = False,
            rerank: bool = False, k: int = 5, expand_k: int = 3) -> dict:
        """RAG question-answering for the chat pane's **Ask** mode: retrieve → cited answer,
        with the measured retrieval options chosen *per request* (GraphRAG / hybrid / re-rank /
        ``k``). Builds a one-shot `RAGAgent` (like `compare`), read-only (never edits), and
        returns the answer + its cited sources (seed vs graph-expanded) + per-turn stats. The
        browser twin of the CLI ``ask``; the **Global** mode routes to `ask_global` instead."""
        from ..agent import RAGAgent
        from .. import metrics as m

        question = (question or "").strip()
        if not question:
            raise RuntimeError("empty question")
        if self.index is None:
            raise RuntimeError("No search index is loaded.")
        chat = getattr(self.agent, "chat", None)
        if chat is None:
            raise RuntimeError("No chat model is available.")
        k = max(1, min(int(k), 20))
        expand_k = max(0, min(int(expand_k), 10))
        graph = self.graph if (use_graph and self.graph is not None) else None
        start = m.COLLECTOR.seq
        with self._lock:
            agent = RAGAgent(self.index, chat, top_k=k, graph=graph, expand_k=expand_k,
                             hybrid=bool(hybrid), rerank=bool(rerank))
            result = agent.answer(question)
        return {
            "question": question,
            "answer": result.answer,
            "cited": sorted(result.cited_markers()),
            "sources": [{"marker": s.marker, "slug": s.page_slug, "title": s.page_title,
                         "kind": s.kind, "score": round(float(s.score), 3)}
                        for s in result.sources],
            "options": {"graph": graph is not None, "hybrid": bool(hybrid),
                        "rerank": bool(rerank), "k": k, "expand_k": expand_k},
            "graph_available": self.graph is not None,
            "stats": _turn_stats(m.COLLECTOR.since(start)),
        }


def _turn_stats(events) -> Optional[dict]:
    """Aggregate the chat-model calls made during one agent turn (a tool loop can make
    several) into a compact per-turn stat line. ``None`` when nothing was recorded (e.g.
    a fake model in tests, or a non-Ollama backend)."""
    chat_evs = [e for e in events if e.kind == "chat"]
    if not chat_evs:
        return None
    dur = sum(e.duration_ms for e in chat_evs)
    eval_tok = sum(e.eval_tokens or 0 for e in chat_evs)
    prompt_tok = sum(e.prompt_tokens or 0 for e in chat_evs)
    return {
        "calls": len(chat_evs),
        "duration_ms": round(dur, 1),
        "eval_tokens": eval_tok,
        "prompt_tokens": prompt_tok,
        "tokens_per_sec": round(eval_tok / (dur / 1000.0), 1) if dur > 0 and eval_tok else None,
    }


class AppHolder:
    """The project the web UI serves — switchable from the browser (v0.120). Each request reads ``app`` once and
    keeps it to its end, so a switch (the next project's app built first, then swapped in) never mixes two projects
    within a request: requests in flight finish on the old one. ``factory(root, old_app)`` builds the next app —
    ``None`` when this server can't switch (it holds its graph writable: ``serve --sync``)."""

    def __init__(self, app, factory=None) -> None:
        self.app = app
        self.factory = factory
        self._lock = threading.Lock()

    def switch(self, root=None, name: str = "", remember: bool = False) -> dict:
        """Serve another project from now on — by folder (``root``) or by its registered ``name``; ``remember``
        registers it (``~/.openwiki/registry.toml``) under a name not yet taken. ``FileNotFoundError`` without an
        ``openwiki.toml`` there (or an unknown name), ``RuntimeError`` when this server can't switch."""
        from ..project import MANIFEST, Project
        from ..userconfig import Registry
        if self.factory is None:
            raise RuntimeError("this server can't switch projects: it holds its graph writable (serve --sync) — "
                               "restart it in the other project")
        reg = Registry.load()
        if name and not root:
            root = reg.projects().get(name)
            if root is None:
                raise FileNotFoundError(f"no registered project {name!r}")
        root = Path(str(root or "")).expanduser()
        if not str(root).strip() or not (root / MANIFEST).is_file():
            raise FileNotFoundError(f"no {MANIFEST} in {root}")
        root = root.resolve()
        project = Project.load(root)                     # a broken manifest fails here, before anything changes
        with self._lock:                                 # one switch at a time
            self.app = self.factory(root, self.app)
        registered = _registered_name(reg, root)
        if remember and registered is None:
            registered = _free_name(reg, project.name)
            reg.add(registered, root)
        return {"name": project.name, "root": str(root), "registered": registered}

    def projects(self) -> dict:
        """The switcher's list: the project served now, the registered ones and those found next to them
        (``project.find_projects`` — the parent and grandparent folders of each, two levels down; never a drive's
        root or the home folder) — each ``{"name", "root", "current", "registered", "built", "memory", "sources",
        "description"}`` (``error`` when its manifest can't be read). ``switchable`` false under ``--sync``."""
        from ..project import Project, find_projects
        from ..userconfig import Registry
        cur = getattr(self.app, "project", None)
        reg = Registry.load()
        anchors = ([cur.root] if cur is not None else [Path.cwd()]) + [Path(p) for p in reg.projects().values()]
        roots: list = []
        for anchor in anchors:
            folder = Path(anchor).resolve()
            for up in (folder.parent, folder.parent.parent):
                if up != Path(up.anchor) and up != Path.home() and up not in roots:
                    roots.append(up)
        paths: dict = {}
        for p in ([cur.root] if cur is not None else []) + [Path(p) for p in reg.projects().values()] \
                + find_projects(roots):
            paths.setdefault(_path_key(p), Path(p))
        out = []
        for key, root in paths.items():
            entry = {"root": str(root), "current": cur is not None and key == _path_key(cur.root),
                     "registered": _registered_name(reg, root)}
            try:
                p = Project.load(root)
                entry.update(name=p.name, description=p.description, memory=p.memory_enabled,
                             sources=len(p.doc_sources()),
                             built=(p.wiki_dir / "wiki.json").is_file() and (p.index_dir / "index.json").is_file())
            except (OSError, ValueError) as exc:             # gone, or a manifest that doesn't parse
                entry.update(name=entry["registered"] or root.name, error=str(exc))
            out.append(entry)
        out.sort(key=lambda e: (not e["current"], e["name"].lower(), e["root"].lower()))
        return {"projects": out, "switchable": self.factory is not None}


def _path_key(path) -> str:
    import os
    return os.path.normcase(str(Path(path).resolve()))


def _registered_name(reg, root) -> Optional[str]:
    key = _path_key(root)
    return next((name for name, p in reg.projects().items() if _path_key(p) == key), None)


def _free_name(reg, name: str) -> str:
    taken = reg.projects()
    if name not in taken:
        return name
    n = 2
    while f"{name}-{n}" in taken:
        n += 1
    return f"{name}-{n}"


def make_handler(app):
    holder = app if isinstance(app, AppHolder) else AppHolder(app)

    class Handler(BaseHTTPRequestHandler):
        server_version = "OpenWiki"

        def log_message(self, *args):  # keep the console quiet
            pass

        # -- responders --

        def _json(self, obj, status=200):
            self._status = status
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            # the project that answered — an open page notices when another one switched the server (v0.120)
            served = getattr(getattr(self, "_app", None), "project", None)
            self.send_header("X-OpenWiki-Project", quote(served.name if served is not None else "", safe=""))
            self.end_headers()
            self.wfile.write(body)

        def _bytes(self, data, content_type, status=200):
            self._status = status
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")  # always serve fresh static assets
            self.end_headers()
            self.wfile.write(data)

        def _body_json(self) -> dict:
            length = int(self.headers.get("Content-Length", 0) or 0)
            if not length:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _static(self, rel: str):
            target = (STATIC_DIR / rel).resolve()
            root = STATIC_DIR.resolve()
            if target != root and root not in target.parents:
                return self._json({"error": "forbidden"}, 403)
            if not target.is_file():
                return self._json({"error": "not found"}, 404)
            self._bytes(target.read_bytes(), _CONTENT_TYPES.get(target.suffix, "application/octet-stream"))

        # -- routes --

        def do_GET(self):
            t0 = time.perf_counter()
            self._status = 200
            app = self._app = holder.app          # one project for the whole request, even if it switches meanwhile
            path = urlparse(self.path).path
            try:
                if path == "/":
                    return self._static("index.html")
                if path.startswith("/static/"):
                    return self._static(path[len("/static/"):])
                if path == "/api/wiki":
                    return self._json(app.manifest())
                if path == "/api/project":
                    return self._json(app.project_info())
                if path == "/api/projects":
                    return self._json(holder.projects())
                if path == "/api/eval-sets":
                    return self._json({"sets": app.eval_sets(), "default": "eval.jsonl"})
                if path == "/api/eval":
                    query = parse_qs(urlparse(self.path).query)
                    top_k = int(query.get("top_k", ["5"])[0])
                    expand_k = int(query.get("expand_k", ["3"])[0])
                    eval_set = query.get("eval_set", [None])[0]
                    return self._json(app.run_eval(top_k, expand_k, eval_set))
                if path == "/api/health":
                    return self._json(app.health_stats())
                if path == "/api/metrics":
                    query = parse_qs(urlparse(self.path).query)
                    limit = int(query.get("limit", ["50"])[0])
                    return self._json(app.metrics(limit))
                if path == "/api/runs":
                    query = parse_qs(urlparse(self.path).query)
                    days = max(1, min(90, int(query.get("days", ["7"])[0])))
                    return self._json(app.runs(days))
                if path == "/api/memory":
                    return self._json(app.memory_info())
                if path == "/api/memory/facts":
                    # keep blanks: status= is "every state", not the default (current)
                    query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                    arg = lambda name, default="": query.get(name, [default])[0]   # noqa: E731
                    try:
                        return self._json(app.memory_facts(
                            q=arg("q"), status=arg("status", "current"), source=arg("source"),
                            session=arg("session"), kind=arg("kind"), theme=arg("theme") or None,
                            sort=arg("sort", "recent"), offset=int(arg("offset", "0")),
                            limit=int(arg("limit", "50")), with_ids=arg("ids") == "1"))
                    except RuntimeError as exc:  # no graph loaded
                        return self._json({"error": str(exc)}, 503)
                if path.startswith("/api/memory/fact/"):
                    try:
                        return self._json(app.memory_fact(unquote(path[len("/api/memory/fact/"):])))
                    except KeyError as exc:
                        return self._json({"error": str(exc)}, 404)
                    except RuntimeError as exc:  # no graph loaded
                        return self._json({"error": str(exc)}, 503)
                if path == "/api/sessions":
                    return self._json(app.sessions_overview())
                if path == "/api/sessions/turns":
                    query = parse_qs(urlparse(self.path).query)
                    try:
                        return self._json(app.session_turns(query.get("session", [""])[0],
                                                            int(query.get("from", ["0"])[0]),
                                                            int(query.get("to", ["0"])[0]),
                                                            full=query.get("full", [""])[0] == "1"))
                    except ValueError:
                        return self._json({"error": "from and to must be numbers"}, 400)
                    except KeyError as exc:
                        return self._json({"error": str(exc)}, 404)
                    except RuntimeError as exc:  # no session transcripts
                        return self._json({"error": str(exc)}, 503)
                if path == "/api/sessions/search":
                    query = parse_qs(urlparse(self.path).query)
                    try:
                        return self._json(app.sessions_search(query.get("q", [""])[0],
                                                              int(query.get("k", ["8"])[0])))
                    except ValueError as exc:     # empty query / bad k
                        return self._json({"error": str(exc)}, 400)
                    except RuntimeError as exc:   # no session transcripts
                        return self._json({"error": str(exc)}, 503)
                if path == "/api/memory/map":
                    query = parse_qs(urlparse(self.path).query)
                    try:
                        return self._json(app.memory_map(query.get("method", ["auto"])[0]))
                    except RuntimeError as exc:  # no graph loaded
                        return self._json({"error": str(exc)}, 503)
                if path == "/api/memory/maintenance":
                    query = parse_qs(urlparse(self.path).query)
                    try:
                        return self._json(app.memory_maintenance(int(query.get("offset", ["0"])[0]),
                                                                 int(query.get("limit", ["20"])[0])))
                    except ValueError:
                        return self._json({"error": "offset and limit must be numbers"}, 400)
                    except RuntimeError as exc:  # no graph loaded
                        return self._json({"error": str(exc)}, 503)
                if path == "/api/world":              # Path C (C2.9): the Welt tab
                    query = parse_qs(urlparse(self.path).query)
                    return self._json(app.world_info(read=query.get("read", ["0"])[0] in ("1", "true")))
                if path == "/api/communities":
                    return self._json({"communities": app.communities()})
                if path == "/api/analyze":
                    query = parse_qs(urlparse(self.path).query)
                    k = int(query.get("k", ["8"])[0])
                    method = query.get("method", ["auto"])[0]
                    return self._json(app.analyze(k=k, method=method))
                if path == "/api/analyze/gaps":
                    query = parse_qs(urlparse(self.path).query)
                    return self._json(app.analyze_gaps(top=int(query.get("top", ["15"])[0])))
                if path == "/api/analyze/memory":
                    return self._json(app.analyze_memory())
                if path == "/api/analyze/memory/period":
                    query = parse_qs(urlparse(self.path).query)
                    try:
                        return self._json(app.memory_period(int(query.get("start", ["0"])[0]),
                                                            query.get("bucket", ["day"])[0]))
                    except ValueError:
                        return self._json({"error": "start must be an epoch"}, 400)
                    except RuntimeError as exc:  # no graph loaded
                        return self._json({"error": str(exc)}, 503)
                if path == "/api/entities":
                    query = parse_qs(urlparse(self.path).query)
                    return self._json(app.entities(
                        query.get("q", [""])[0], query.get("type", [""])[0],
                        int(query.get("limit", ["200"])[0])))
                if path.startswith("/api/entity/"):
                    name = unquote(path[len("/api/entity/"):])
                    try:
                        return self._json(app.entity(name))
                    except KeyError as exc:
                        return self._json({"error": str(exc)}, 404)
                    except RuntimeError as exc:
                        return self._json({"error": str(exc)}, 503)
                if path == "/api/answer-eval":
                    return self._json(app.answer_eval_status())
                if path.startswith("/api/pages/"):
                    slug = unquote(path[len("/api/pages/"):])
                    try:
                        return self._json(app.get_page(slug))
                    except KeyError as exc:
                        return self._json({"error": str(exc)}, 404)
                if path.startswith("/api/related/"):
                    return self._json(app.related(unquote(path[len("/api/related/"):])))
                if path.startswith("/api/graph/"):
                    slug = unquote(path[len("/api/graph/"):])
                    try:
                        return self._json(app.graph_explore(slug))
                    except KeyError as exc:
                        return self._json({"error": str(exc)}, 404)
                    except RuntimeError as exc:  # no graph loaded
                        return self._json({"error": str(exc)}, 503)
                return self._json({"error": "not found"}, 404)
            except Exception as exc:  # never let the handler thread crash
                return self._json({"error": str(exc)}, 500)
            finally:
                _observe_request("GET", path, self._status, (time.perf_counter() - t0) * 1000.0)

        def _stream_ask(self, t0):
            """Server-Sent-Events stream for POST /api/ask/stream (bypasses the JSON path):
            emit `data: {event}` lines as the RAG answer generates. Fail-soft on a dropped
            client (BrokenPipe)."""
            app = self._app
            path = "/api/ask/stream"
            try:
                data = self._body_json()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Accel-Buffering", "no")   # disable proxy buffering
                self.end_headers()
                for event in app.ask_stream(
                    (data.get("question") or "").strip(),
                    bool(data.get("graph", True)), bool(data.get("hybrid", False)),
                    bool(data.get("rerank", False)), int(data.get("k", 5)),
                    int(data.get("expand_k", 3))):
                    self.wfile.write(("data: " + json.dumps(event, ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass                                          # client navigated away
            except Exception as exc:                          # pragma: no cover
                try:
                    self.wfile.write(("data: " + json.dumps({"type": "error", "error": str(exc)}) + "\n\n").encode("utf-8"))
                except Exception:
                    pass
            finally:
                _observe_request("POST", path, self._status, (time.perf_counter() - t0) * 1000.0)

        # the POSTs that carry a person's decision: switching the served project, approving or rejecting the agent's
        # memory writes, the maintenance panel's actions, the Welt tab's acceptances (decision 5)
        DECISIONS = ("/api/projects/switch", "/api/memory/approve", "/api/memory/reject", "/api/memory/maintain",
                     "/api/world/act")

        def do_POST(self):
            t0 = time.perf_counter()
            self._status = 200
            app = self._app = holder.app          # one project for the whole request, even if it switches meanwhile
            path = urlparse(self.path).path
            if path == "/api/ask/stream":
                return self._stream_ask(t0)
            try:
                if path in self.DECISIONS and not (self.headers.get("Content-Type") or "").startswith("application/json"):
                    # a person's decision is JSON only: a cross-site form can't send it without a CORS preflight,
                    # which this server never grants
                    return self._json({"error": "send JSON (Content-Type: application/json)"}, 415)
                data = self._body_json()
                if path == "/api/projects/switch":
                    try:
                        return self._json({"switched": holder.switch(data.get("root"), str(data.get("name") or ""),
                                                                     bool(data.get("remember")))})
                    except FileNotFoundError as exc:      # no manifest there / unknown name
                        return self._json({"error": str(exc)}, 400)
                    except RuntimeError as exc:           # this server can't switch (--sync)
                        return self._json({"error": str(exc)}, 409)
                if path == "/api/search":
                    query = (data.get("query") or "").strip()
                    return self._json(app.search(query, int(data.get("k", 8)), bool(data.get("hybrid", False)))
                                      if query else {"results": []})
                if path == "/api/chat":
                    message = (data.get("message") or "").strip()
                    if not message:
                        return self._json({"error": "empty message"}, 400)
                    return self._json(app.chat(message))
                if path == "/api/ask":
                    question = (data.get("question") or "").strip()
                    if not question:
                        return self._json({"error": "empty question"}, 400)
                    return self._json(app.ask(
                        question,
                        use_graph=bool(data.get("graph", True)),
                        hybrid=bool(data.get("hybrid", False)),
                        rerank=bool(data.get("rerank", False)),
                        k=int(data.get("k", 5)),
                        expand_k=int(data.get("expand_k", 3))))
                if path == "/api/compare":
                    question = (data.get("question") or "").strip()
                    if not question:
                        return self._json({"error": "empty question"}, 400)
                    return self._json(app.compare(
                        question, int(data.get("top_k", 5)), int(data.get("expand_k", 3)),
                        bool(data.get("answers", False))))
                if path == "/api/global":
                    question = (data.get("question") or "").strip()
                    if not question:
                        return self._json({"error": "empty question"}, 400)
                    return self._json(app.ask_global(question))
                if path == "/api/recall":
                    query = (data.get("query") or "").strip()
                    if not query:
                        return self._json({"error": "empty query"}, 400)
                    return self._json(app.memory_recall(
                        query, int(data.get("k", 8)), bool(data.get("include_superseded", False)),
                        as_of=data.get("as_of"), known_at=data.get("known_at")))
                if path == "/api/context":
                    query = (data.get("query") or "").strip()
                    if not query:
                        return self._json({"error": "empty query"}, 400)
                    return self._json(app.memory_context(query, as_of=data.get("as_of")))
                if path in ("/api/memory/approve", "/api/memory/reject"):
                    ids = data.get("ids")
                    if not data.get("all") and not ids:
                        return self._json({"error": "name the staged writes (ids) or pass all"}, 400)
                    return self._json(app.memory_decide(path.rsplit("/", 1)[1],
                                                        None if data.get("all") else [str(i) for i in ids]))
                if path == "/api/world/act":          # Path C (C2.9): accept / revoke / reject / resolve
                    try:
                        return self._json(app.world_act(str(data.get("action") or ""), data.get("ids")))
                    except ValueError as exc:     # unknown action / no ids / a manifest law rejected
                        return self._json({"error": str(exc)}, 400)
                    except RuntimeError as exc:   # dry run / Wiki mode / world model off / no graph
                        return self._json({"error": str(exc)}, 409)
                if path == "/api/memory/maintain":
                    try:
                        return self._json(app.memory_maintain(str(data.get("action") or ""), data.get("ids")))
                    except ValueError as exc:     # unknown action / no ids
                        return self._json({"error": str(exc)}, 400)
                    except RuntimeError as exc:   # no graph / dry run / Wiki mode
                        return self._json({"error": str(exc)}, 409)
                if path == "/api/timeline":
                    query = (data.get("query") or "").strip()
                    if not query:
                        return self._json({"error": "empty query"}, 400)
                    return self._json(app.memory_timeline(query, int(data.get("groups", 3))))
                if path == "/api/answer-eval":
                    return self._json(app.start_answer_eval(
                        int(data.get("top_k", 5)), int(data.get("expand_k", 3)),
                        bool(data.get("judge", False)), data.get("limit"), data.get("eval_set")))
                if path == "/api/graph/expand":
                    node_id = (data.get("id") or "").strip()
                    if not node_id:
                        return self._json({"error": "missing id"}, 400)
                    try:
                        return self._json(app.graph_expand(data.get("type", "page"), node_id))
                    except KeyError as exc:
                        return self._json({"error": str(exc)}, 404)
                return self._json({"error": "not found"}, 404)
            except RuntimeError as exc:  # service not configured (no index/agent)
                return self._json({"error": str(exc)}, 503)
            except Exception as exc:
                return self._json({"error": str(exc)}, 500)
            finally:
                _observe_request("POST", path, self._status, (time.perf_counter() - t0) * 1000.0)

    return Handler


def _observe_request(method: str, path: str, status: int, ms: float) -> None:
    """Record an API request as an ``http`` metrics event. Skips static assets and the
    metrics-poll itself so the System tab doesn't drown in its own traffic. Best-effort."""
    if not path.startswith("/api/") or path in ("/api/metrics", "/api/runs"):
        return
    try:
        from .. import metrics as m
        m.COLLECTOR.record("http", f"{method} {path}", duration_ms=ms, status=status)
    except Exception:  # pragma: no cover
        pass


def serve(app, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve ``app`` — a ``WikiWebApp``, or an ``AppHolder`` whose project the browser can switch."""
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    url = f"http://{host}:{port}"
    print(f"OpenWiki web UI running at {url}   (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        httpd.server_close()
