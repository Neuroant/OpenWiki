"""The merge's trail and its audit (v0.129; memory-systems-review.md §21, path-b-memory.md §13.38) — pure apart from
one sidecar file, no Kuzu.

**The trail.** ``GraphStore.remember`` appends one line per rival it judged to ``<graph>.merges.jsonl``: the record it
closed, retracted or kept, the new one that did it, and what decided — ``check`` (the coexistence check), ``tags``
(the capture's cardinality tags, when no checker ran), ``membership`` (a membership relation within one capture,
``memory.membership_relation``), ``correct`` (an explicit correction), ``observation`` (rule 5) — and whether both came
from one capture. Before, the verdicts were not kept (path-b-memory §12.3), so which mechanism closed a fact could not
be told afterwards. ``sleep``'s reopenings are logged there too (``by`` = ``audit``).

**The audit.** ``structural_audit`` is free arithmetic over the supersession edges: negative intervals, a fact
superseding itself, two facts superseding each other, a superseding fact that starts before what it supersedes.
``reopen_candidates`` finds the closings the membership rule says were wrong: within one capture, of a membership
relation on both sides, closed where it began — measured on 46 hand-labeled closings, it names 26 of the 37 that
closed a fact that still holds and none of the 9 real changes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Iterable, Optional

from ..policy import redact_secrets
from .memory import OBSERVED, membership_relation
from .temporal import status as temporal_status

EXAMPLES = 5                       # problem ids shown per structural check


def merges_path(db_path) -> Path:
    """The merge trail's sidecar for a graph DB file (next to the journal; survives a rebuild)."""
    p = Path(db_path)
    return p.with_name(p.name + ".merges.jsonl")


def fact_line(rec: dict) -> str:
    return f"{rec.get('subject')} | {rec.get('predicate')} | {rec.get('object')}"


def append_merges(path, records: Iterable[dict]) -> int:
    """Append merge verdicts, one JSON line each (credentials redacted). Fail-soft: a trail that can't be written never
    breaks a merge — returns how many lines were written."""
    lines = []
    for rec in records:
        rec = {k: (redact_secrets(v)[0] if isinstance(v, str) else v) for k, v in rec.items()}
        lines.append(json.dumps(rec, ensure_ascii=False))
    if not lines:
        return 0
    try:
        with Path(path).open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        return 0
    return len(lines)


def read_merges(path) -> list:
    """The merge trail's records, oldest first; unreadable lines are skipped."""
    out = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def structural_audit(recs: Iterable[dict], edges: Iterable[tuple]) -> dict:
    """Free checks over the believed history (Auto Ontology's arithmetic audit): counts of ``negative`` intervals,
    ``self`` supersession, ``two_way`` supersession and ``backwards`` (the superseding fact starts before what it
    supersedes) — each with up to ``EXAMPLES`` ids — plus, as information, how many supersessions there are, how many
    are ``same_session`` and how many ``same_capture`` (both created in one ``remember`` call)."""
    by_id = {r["id"]: r for r in recs}
    pairs = {(str(a), str(b)) for a, b in edges}
    problems = {"negative": [], "self": [], "two_way": [], "backwards": []}
    for r in by_id.values():
        vf, vt = r.get("valid_from"), r.get("valid_to")
        if vf is not None and vt is not None and vt < vf:
            problems["negative"].append(r["id"])
    same_session = same_capture = 0
    for a, b in sorted(pairs):
        if a == b:
            problems["self"].append(a)
            continue
        if (b, a) in pairs and a < b:
            problems["two_way"].append(f"{a}<->{b}")
        ra, rb = by_id.get(a), by_id.get(b)
        if ra is None or rb is None:
            continue
        if (ra.get("valid_from") is not None and rb.get("valid_from") is not None and ra["valid_from"] < rb["valid_from"]
                and ra.get("source") != OBSERVED):     # rule 5: an observation supersedes a belief said after it began
            problems["backwards"].append(f"{a}->{b}")
        if ra.get("session_id") == rb.get("session_id"):
            same_session += 1
            same_capture += ra.get("created_at") == rb.get("created_at")
    out = {k: {"count": len(v), "examples": v[:EXAMPLES]} for k, v in problems.items()}
    out.update(supersessions=len(pairs), same_session=same_session, same_capture=same_capture,
               damaged=sum(len(v) for v in problems.values()))
    return out


def reopen_candidates(recs: Iterable[dict], edges: Iterable[tuple], key: Callable[[dict], str],
                      okey: Callable[[dict], str], now: Optional[int] = None) -> list:
    """Closings to undo: ``(newer)-[:SUPERSEDES]->(older)`` where both were created in the same ``remember`` call (one
    session, one ``created_at``), the older's interval is zero-length (closed where it began), it is neither retracted
    nor forgotten, both predicates are membership relations, and no other believed record of the older's attribute
    holds its value now (it wasn't said again since). ``key`` / ``okey`` = the store's attribute key and normalized
    object. Returns ``[{"older", "newer", "older_text", "newer_text"}]``, ordered by the older's id."""
    import time

    now = int(now if now is not None else time.time())
    by_id = {r["id"]: r for r in recs}
    current: dict = {}
    for r in by_id.values():
        if temporal_status(r, now) == "current":
            current.setdefault((key(r), okey(r)), set()).add(r["id"])
    out = []
    for a, b in sorted({(str(a), str(b)) for a, b in edges}):
        newer, older = by_id.get(a), by_id.get(b)
        if newer is None or older is None or a == b:
            continue
        if older.get("session_id") != newer.get("session_id") or older.get("created_at") != newer.get("created_at"):
            continue
        if older.get("valid_to") is None or older.get("valid_to") != older.get("valid_from"):
            continue
        if older.get("expired_at") is not None or older.get("forgotten_at") is not None:
            continue
        if not (membership_relation(older.get("predicate")) and membership_relation(newer.get("predicate"))):
            continue
        if current.get((key(older), okey(older)), set()) - {older["id"]}:
            continue                               # said again since: the copy holds it
        out.append({"older": older["id"], "newer": newer["id"], "older_text": fact_line(older),
                    "newer_text": fact_line(newer)})
    out.sort(key=lambda c: c["older"])
    return out


def format_audit(structural: dict) -> str:
    """One line for ``sleep``: the structural audit's verdict."""
    head = (f"{structural['supersessions']} supersession(s), {structural['same_capture']} within one capture")
    if not structural["damaged"]:
        return f"{head} — no structural damage"
    parts = [f"{structural[k]['count']} {k.replace('_', '-')}" for k in ("negative", "self", "two_way", "backwards")
             if structural[k]["count"]]
    return f"{head} — DAMAGE: {', '.join(parts)}"
