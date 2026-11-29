"""Path C (C2.7) — the world slice (``docs/path-c-world-model.md`` §9): what a prompt touches of the world model, for
its memory context. A prompt touches a variable when it names it (its id, subject or file), when the value is being
changed — the line its sensor reads is uncommitted — or when a recalled fact is one its binding governs; it touches a
co-change law when it names a file the law watches or the working tree changes one. (A variable is not touched just
because its file changed: measured on this repository's working tree, that put the context budget, the probes and
the tab count into every prompt of a session that edited ``project.py``, ``memory.py`` and ``index.html`` for other
reasons.) For what it touches the slice shows the observed state (value,
age, the commit behind it), the accepted laws with their last result, the open events and the decisions that rest on
it — at most a third of the budget (``memory.assemble_context``), nothing when the prompt touches nothing the model
knows: the context is then exactly today's. Only what a person accepted counts (decision 5): accepted bindings, the
variables accepted laws read, accepted laws and decisions' preconditions.

Pure apart from reading the world cache and ``git status``; no Kuzu (the graph is passed in)."""

from __future__ import annotations

import fnmatch
import re
import time
from typing import Optional

from ..graph.temporal import format_date
from .laws import UNKNOWN, VIOLATED, law_from_row, variable_terms
from .observe import Authority, _ago, active_bindings, law_acceptance, read_cache
from .sensors import SensorError, render, run_command

SLICE_SHARE = 1 / 3            # of the context budget left after the identity (WM §9 — a start C2.11 measures)
SLICE_HEADER = "## The world now — observed state and rules for what this request touches"
GIT_TIMEOUT = 2.0              # s — `git status` on the hook path
SENSOR = "sensor:"
# a file named in a prompt: "openwiki/cli.py", "pyproject.toml", "__init__.py" (an extension, no URL scheme)
_PATH = re.compile(r"(?<![\w./:-])((?:[\w.-]+/)*[\w.-]*\w\.[A-Za-z][A-Za-z0-9]{0,5})(?![\w/-])")


def named_paths(text: str) -> list:
    """The file paths a prompt names (``/`` separators)."""
    return sorted({m.group(1).replace("\\", "/") for m in _PATH.finditer(str(text or "").replace("\\", "/"))})


def changed_files(root, runner=run_command, timeout: float = GIT_TIMEOUT) -> list:
    """The working tree's changed files, repository-relative (renames by their new name, untracked ones included) —
    ``[]`` when git can't tell."""
    try:
        code, out = runner(["git", "-C", str(root), "status", "--porcelain"], timeout=timeout)
    except (SensorError, OSError):
        return []
    if code != 0:
        return []
    files = []
    for line in out.splitlines():
        if len(line) < 4 or line[2] != " ":
            continue
        path = line[3:].split(" -> ", 1)[-1].strip().strip('"')
        if path:
            files.append(path.replace("\\", "/"))
    return files


def _same_file(a: str, b: str) -> bool:
    """``openwiki/__init__.py`` and ``__init__.py`` name the same file; ``a/x.py`` and ``b/x.py`` do not."""
    a, b = a.strip("/"), b.strip("/")
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def _text(f: dict) -> str:
    return f"{f.get('subject')} | {f.get('predicate')} | {f.get('object')}"


class WorldSlice:
    """The slice as ``GraphStore.context_for(…, world=)`` calls it: ``slice(query, facts, graph)`` →
    ``[(id, line)]`` in the order they should be kept — open events, broken rules and drifted decisions, the
    touched variables' state, then the rules and decisions that hold. An id changes with what the line says
    (``var:<binding>:<value>``, ``law:<id>:<result>``, ``event:<id>``), so the inject hook gives each once per
    stretch and a change again. ``report``: what was touched and why, the laws and events shown, ms. Fail-soft:
    any error gives ``[]`` — the context is then today's."""

    def __init__(self, world, accepted: dict, state_dir, now: Optional[int] = None, changed=None,
                 runner=None) -> None:
        self.world = world
        self.accepted = accepted or {}
        self.state_dir = state_dir
        self.now = now
        self._changed = None if changed is None else set(changed)
        self.runner = runner or run_command
        self.report: dict = {"touched": {}, "laws": [], "events": [], "lines": 0, "ms": 0}

    def __call__(self, query: str, facts, graph) -> list:
        t0 = time.perf_counter()
        try:
            return self._slice(str(query or ""), list(facts or ()), graph)
        except Exception:
            return []
        finally:
            self.report["ms"] = round((time.perf_counter() - t0) * 1000)

    def _changed_files(self) -> set:
        if self._changed is None:
            self._changed = set()
            for env in self.world.environments:
                if getattr(env, "kind", "") == "repository" and getattr(env, "root", None):
                    self._changed |= set(changed_files(env.root, self.runner))
        return self._changed

    def _accepted_laws(self, graph) -> list:
        """The laws a person accepted, as the graph holds them (with their last result): a manifest law by its
        acceptance (decision 5), a law held in the graph — a decision's precondition, a reviewed proposal — by its
        status."""
        manifest = {law.id: law for law in self.world.laws}
        out = []
        for r in graph.laws() if graph is not None else []:
            if r.get("origin") == "manifest":
                law = manifest.get(r["id"])
                if law is None or law_acceptance(law, self.accepted) != "accepted":
                    continue
            elif r.get("status") != "accepted":
                continue
            if r.get("health") not in (None, "", "ok"):
                continue
            out.append(r)
        return out

    def _slice(self, query: str, facts: list, graph) -> list:
        now = int(self.now if self.now is not None else time.time())
        by_id = {b.id: b for b in self.world.bindings}
        laws = self._accepted_laws(graph)
        reads = {v[len(SENSOR):] for r in laws for v in r.get("variables") or () if v.startswith(SENSOR)}
        eligible = {b.id: b for b in active_bindings(self.world, self.accepted)}
        eligible.update({i: by_id[i] for i in reads if i in by_id})
        if not eligible and not laws:
            return []
        touched: dict = {}                       # binding id → why
        authority = Authority(list(eligible.values()))
        for f in facts:
            for bid in authority.governing(_text(f)):
                touched.setdefault(bid, "a recalled fact it governs")
        variables = [dict(b.variable(), name=b.id.replace("-", "_")) for b in eligible.values()]
        name_of = {b.id.replace("-", "_"): b.id for b in eligible.values()}
        for term, name in variable_terms(variables).items():
            if len(term) >= 3 and re.search(r"(?<![\w-])" + re.escape(term) + r"(?![\w-])", query, re.I):
                touched.setdefault(name_of[name], f"named: {term}")
        named = named_paths(query)
        rules = [(r, law_from_row(r)) for r in laws]
        cache = read_cache(self.state_dir)
        for bid, b in eligible.items():
            if (cache.get(bid) or {}).get("commit") == "uncommitted":
                touched.setdefault(bid, "being changed (uncommitted)")
            for p in b.variable()["paths"]:
                if any(_same_file(p, q) for q in named):
                    touched.setdefault(bid, f"named: {p}")
        changed = self._changed_files() if any(law.kind == "co-change" for _, law in rules) else set()
        hit_laws: dict = {}                      # law id → why
        pending: dict = {}                       # co-change law id → (the changed file, what should follow)
        for r, law in rules:
            if law.kind == "co-change":
                def watched(f, globs):
                    return any(fnmatch.fnmatch(f, g) or _same_file(g, f) for g in globs)
                said = [f for f in named if watched(f, law.when)]
                moved = [f for f in sorted(changed) if watched(f, law.when)]
                if said:
                    hit_laws[r["id"]] = f"named: {said[0]}"
                elif moved and not any(watched(f, law.then) for f in changed):   # its other side still to come
                    hit_laws[r["id"]] = f"changed: {moved[0]}"
                    pending[r["id"]] = (moved[0], ", ".join(law.then))
            elif {v[len(SENSOR):] for v in r.get("variables") or () if v.startswith(SENSOR)} & set(touched):
                hit_laws[r["id"]] = "on a touched variable"
        if not touched and not hit_laws:
            return []
        concern = {SENSOR + b for b in touched}
        events = [e for e in (graph.events(open_only=True, limit=50) if graph is not None else [])
                  if set(e.get("concerns") or ()) & concern or e.get("law") in hit_laws]
        shown = {str(f.get("id"))[4:].split(":", 1)[0] for f in facts if str(f.get("id") or "").startswith("obs:")}
        shown |= {str(f.get("session_id"))[len(SENSOR):] for f in facts
                  if f.get("source") == "observed" and str(f.get("session_id") or "").startswith(SENSOR)}
        row = {r["id"]: r for r in laws}
        lines = [(f"event:{e['id']}", f"- open event — {e.get('kind')} since {format_date(e['at'])}: "
                                      f"{e.get('detail') or ''}".rstrip()) for e in events]
        broken = [i for i in sorted(hit_laws) if row[i].get("last_result") == VIOLATED]
        lines += [self._law_line(row[i]) for i in broken]
        for bid in sorted(touched):
            entry = cache.get(bid) or {}
            if bid in shown or entry.get("quality") != "complete":
                continue                          # the facts show it already / nothing read yet
            s, p, o = eligible[bid].fact(entry.get("value"))
            when = [f"observed {_ago(max(0, now - int(entry['time'])))}"] if entry.get("time") else []
            if entry.get("commit") == "uncommitted":
                when.append("changed outside any commit")
            elif entry.get("changed_at"):
                when.append(f"since {format_date(entry['changed_at'])}")
            src = str(entry.get("source") or "")
            tail = ", ".join(when) + (f"; {src}" if src else "")
            lines.append((f"var:{bid}:{entry.get('rendered') or render(entry.get('value'))}",
                          f"- {' '.join(x for x in (s, p, o) if x)}" + (f" ({tail})" if tail else "")))
        rest = sorted((i for i in hit_laws if i not in broken), key=lambda i: (row[i].get("origin") == "decision", i))
        for i in rest:
            lid, line = self._law_line(row[i])
            if i in pending:                     # a reminder: the working tree changed one side, not the other
                lid, line = f"{lid}:pending", line + f" — {pending[i][0]} changed, {pending[i][1]} not yet"
            lines.append((lid, line))
        self.report.update(touched=dict(sorted(touched.items())), laws=sorted(hit_laws), why_laws=hit_laws,
                           events=[e["id"] for e in events], lines=len(lines))
        return lines

    @staticmethod
    def _law_line(r: dict) -> tuple:
        law = law_from_row(r)
        result = r.get("last_result") or UNKNOWN
        what = (r.get("text") or "").strip() or law.described
        if law.origin == "decision":
            line = f"- decision: {what} — {'its precondition no longer holds' if result == VIOLATED else result}"
        else:
            line = f"- rule {r['id']}: {what} — {result}"
            if result == VIOLATED and r.get("detail"):
                line += f" ({r['detail']})"
        return f"law:{r['id']}:{result}", line
