"""Path C (C2.8) — the world model's read verbs (``docs/path-c-world-model.md`` §10.1) for one project:
``entities``, ``state``, ``history`` and ``laws`` — what the ``world_*`` MCP tools (decision 10), ``owiki world
entities / state / history`` and the web UI's Welt tab ask. Read-only: the manifest, the world cache, the
acceptances and the graph (passed in — a ``LazyGraph`` or a ``GraphStore``). Each verb returns a dict; ``format_*``
renders it as text for an agent or a terminal.

A variable is named by its sensor's id (``release``, ``tests``), by ``sensor:<id>`` or with ``_`` for ``-``; the
built-in variables (``git_dirty``, ``ollama_models`` …) by their names. Only an accepted sensor writes observations
(decision 5), so only its variable has a history in the graph; every sensor keeps its latest reading in the cache."""

from __future__ import annotations

import time
from typing import Optional

from ..graph.temporal import format_date
from .builtin import BUILTIN
from .observe import _ago, acceptance, law_acceptance, read_accepted, read_cache

SENSOR = "sensor:"


class WorldReader:
    """The read verbs over a project's world model. ``graph`` = the project's graph (read-only is enough), or
    ``None`` — then only the manifest and the cache answer."""

    def __init__(self, project, graph=None, now: Optional[int] = None, host: Optional[str] = None) -> None:
        self.project = project
        self.graph = graph
        self.now = now
        self.host = host

    def _now(self) -> int:
        return int(self.now if self.now is not None else time.time())

    def _world(self):
        from .bindings import load_world
        return load_world(self.project)

    def _binding(self, world, name: str):
        name = str(name or "").strip()
        if name.startswith(SENSOR):
            name = name[len(SENSOR):]
        for b in world.bindings:
            if name in (b.id, b.id.replace("-", "_")):
                return b
        return None

    def _unknown(self, world, name: str) -> dict:
        return {"error": f"unknown variable {name!r}",
                "known": sorted(b.id for b in world.bindings) + sorted(BUILTIN)}

    def _observations(self, binding_id: str) -> list:
        """The observations an accepted sensor wrote (current and past), oldest first."""
        if self.graph is None:
            return []
        try:
            rows = self.graph.list_assertions(limit=10 ** 9)
        except Exception:
            return []
        return sorted((r for r in rows if r.get("session_id") == SENSOR + binding_id and r.get("source") == "observed"
                       and r.get("status") in ("current", "past")), key=lambda r: r.get("valid_from") or 0)

    def _events(self) -> list:
        if self.graph is None:
            return []
        try:
            return self.graph.events(limit=500)
        except Exception:
            return []

    # -- the verbs --------------------------------------------------------------------------------------------

    def entities(self, query: str = "") -> dict:
        """The environments, every sensor's variable (its sensor, the files it reads, whether a person accepted it,
        its latest reading) and the built-in variables — ``query`` keeps those whose id, label, sensor, files or
        description contain it (any of its words)."""
        world, now = self._world(), self._now()
        accepted, cache = read_accepted(self.project.state_dir), read_cache(self.project.state_dir)
        words = [w for w in str(query or "").lower().split() if w]

        def keep(*texts) -> bool:
            hay = " ".join(str(t or "") for t in texts).lower()
            return not words or any(w in hay for w in words)
        variables = []
        for b in world.bindings:
            v, entry = b.variable(), cache.get(b.id) or {}
            if not keep(b.id, v["id"], v["label"], v["sensor"], " ".join(v["paths"]), b.environment):
                continue
            variables.append({"id": v["id"], "binding": b.id, "label": v["label"], "kind": v["kind"],
                              "sensor": v["sensor"], "paths": v["paths"], "environment": b.environment,
                              "acceptance": acceptance(b, accepted), "every": b.every, "slow": b.slow,
                              "value": entry.get("rendered"), "quality": entry.get("quality"),
                              "read_at": entry.get("time"),
                              "age": _ago(max(0, now - int(entry["time"]))) if entry.get("time") else None})
        builtins = [{"name": n, "description": d} for n, d in BUILTIN.items() if keep(n, d)]
        environments = [{"name": e.name, "kind": e.kind, "where": e.describe(), "subject": e.subject}
                        for e in world.environments]
        return {"environments": environments, "variables": variables, "builtins": builtins,
                "problems": list(world.problems)}

    def state(self, variable: str, as_of: Optional[int] = None) -> dict:
        """A variable's state now — its latest reading (value, when observed, the sensor, quality, the commit) and
        the interval its observation holds in memory — or, with ``as_of``, the observation valid then."""
        world, now = self._world(), self._now()
        if variable in BUILTIN:
            if as_of is not None:
                return {"variable": variable, "builtin": True,
                        "error": "a built-in variable keeps no history — it is read when asked"}
            from .builtin import read_builtin
            repo = next((e.root for e in world.environments if e.kind == "repository" and e.root), None)
            models = [self.project.setting("models", "chat", ""), self.project.setting("models", "embed", "")]
            r = read_builtin(self.project, repo, self.host, [m for m in models if m], [variable], now).get(variable)
            r = r or {}
            return {"variable": variable, "builtin": True, "value": r.get("value"), "quality": r.get("quality"),
                    "source": r.get("source"), "observed_at": r.get("time")}
        b = self._binding(world, variable)
        if b is None:
            return self._unknown(world, variable)
        out = {"variable": SENSOR + b.id, "binding": b.id, "label": b.variable()["label"],
               "acceptance": acceptance(b, read_accepted(self.project.state_dir))}
        observations = self._observations(b.id)
        if as_of is not None:
            held = [o for o in observations if (o.get("valid_from") or 0) <= as_of
                    and (o.get("valid_to") is None or as_of < o["valid_to"])]
            if not held:
                out["error"] = (f"no observation held on {format_date(as_of)}"
                                + ("" if out["acceptance"] == "accepted"
                                   else " — the sensor isn't accepted, so it keeps no history"))
                return out
            o = held[-1]
            out.update({"as_of": as_of, "value": o.get("object"), "valid_from": o.get("valid_from"),
                        "valid_to": o.get("valid_to")})
            return out
        entry = read_cache(self.project.state_dir).get(b.id) or {}
        if not entry:
            out["error"] = "not read yet — `owiki world status` reads it"
            return out
        current = next((o for o in reversed(observations) if o.get("valid_to") is None), None)
        out.update({"value": entry.get("rendered"), "quality": entry.get("quality"), "source": entry.get("source"),
                    "observed_at": entry.get("time"), "changed_at": entry.get("changed_at"),
                    "commit": entry.get("commit"), "detail": entry.get("detail"),
                    "age": _ago(max(0, now - int(entry["time"]))) if entry.get("time") else None,
                    "valid_from": (current or {}).get("valid_from"), "in_memory": current is not None})
        return out

    def history(self, variable: str, since: Optional[int] = None, until: Optional[int] = None) -> dict:
        """A variable's value changes (the observations an accepted sensor wrote) and the events about it, in a
        period."""
        world = self._world()
        b = self._binding(world, variable)
        if b is None:
            if variable in BUILTIN:
                return {"variable": variable, "builtin": True, "changes": [], "events": [],
                        "note": "a built-in variable keeps no history — it is read when asked"}
            return self._unknown(world, variable)
        lo, hi = since if since is not None else -(10 ** 12), until if until is not None else 10 ** 12

        def overlaps(o) -> bool:
            return (o.get("valid_from") or 0) <= hi and (o.get("valid_to") is None or o["valid_to"] >= lo)
        changes = [{"value": o.get("object"), "valid_from": o.get("valid_from"), "valid_to": o.get("valid_to")}
                   for o in self._observations(b.id) if overlaps(o)]
        events = [{"id": e["id"], "kind": e.get("kind"), "at": e.get("at"), "detail": e.get("detail"),
                   "resolved_at": e.get("resolved_at"), "resolution": e.get("resolution")}
                  for e in self._events() if SENSOR + b.id in (e.get("concerns") or ()) and lo <= (e.get("at") or 0) <= hi]
        out = {"variable": SENSOR + b.id, "binding": b.id, "label": b.variable()["label"], "changes": changes,
               "events": sorted(events, key=lambda e: e.get("at") or 0),
               "acceptance": acceptance(b, read_accepted(self.project.state_dir))}
        if out["acceptance"] != "accepted" and not changes:
            out["note"] = "the sensor isn't accepted, so it keeps no history — only its latest reading"
        return out

    def laws(self, target: str = "") -> dict:
        """The rules over the world model's variables — each one's check, whether a person accepted it, its last
        result and why — the manifest's and those held in the graph (decisions' preconditions, reviewed proposals);
        ``target`` = a variable (the laws on it) or a law's id. Retired laws are left out."""
        world = self._world()
        accepted = read_accepted(self.project.state_dir)
        try:
            stored = {r["id"]: r for r in (self.graph.laws() if self.graph is not None else [])}
        except Exception:
            stored = {}
        rows = []
        for law in world.laws:
            r = stored.get(law.id) or {}
            rows.append({"id": law.id, "text": law.text, "kind": law.kind, "check": law.described,
                         "origin": "manifest", "status": law_acceptance(law, accepted), "health": law.health,
                         "last_result": r.get("last_result"), "detail": r.get("detail"),
                         "last_checked": r.get("last_checked"),
                         "variables": r.get("variables") or sorted(n if n in BUILTIN else SENSOR + n.replace("_", "-")
                                                                   for n in law.names)})
        declared = {law.id for law in world.laws}
        for lid, r in stored.items():
            if lid in declared or r.get("origin") == "manifest" or r.get("status") == "retired":
                continue
            rows.append({"id": lid, "text": r.get("text"), "kind": r.get("kind"), "check": r.get("check"),
                         "origin": r.get("origin"), "status": r.get("status"), "health": r.get("health"),
                         "last_result": r.get("last_result"), "detail": r.get("detail"),
                         "last_checked": r.get("last_checked"), "variables": r.get("variables") or []})
        target = str(target or "").strip()
        if target:
            b = self._binding(world, target)
            want = SENSOR + b.id if b is not None else None
            rows = [r for r in rows if r["id"] == target or (want and want in r["variables"])
                    or target in (r.get("variables") or ())]
        return {"target": target, "laws": sorted(rows, key=lambda r: (r["origin"] != "manifest", r["id"]))}


# -- as text ----------------------------------------------------------------------------------------------------

def _when(epoch) -> str:
    return format_date(epoch) if epoch else "—"


def format_entities(d: dict) -> str:
    lines = []
    if d.get("environments"):
        lines.append("Environments: " + "; ".join(f"{e['name']} ({e['kind']}, {e['where']})"
                                                for e in d["environments"]))
    lines.append(f"Variables ({len(d.get('variables') or [])}):")
    for v in d.get("variables") or []:
        reading = (f" = {v['value']} (read {v['age']})" if v.get("value") not in (None, "") and v.get("age")
                   else " — not read yet")
        files = f"; reads {', '.join(v['paths'])}" if v.get("paths") else ""
        lines.append(f"  {v['id']} — {v['label']} [{v['kind']}; {v['sensor']}{files}; {v['acceptance']}]{reading}")
    if d.get("builtins"):
        lines.append("Built-in variables (read when asked, no acceptance — they write no fact):")
        lines += [f"  {b['name']} — {b['description']}" for b in d["builtins"]]
    lines += [f"Problem: {p}" for p in d.get("problems") or []]
    return "\n".join(lines)


def format_state(d: dict) -> str:
    if d.get("error") and "value" not in d:
        known = f" (known: {', '.join(d['known'])})" if d.get("known") else ""
        return f"{d.get('variable') or ''}: {d['error']}{known}".lstrip(": ")
    if d.get("builtin"):
        return f"{d['variable']} = {d.get('value')} ({d.get('quality')}; {d.get('source') or 'read now'})"
    if d.get("as_of") is not None:
        until = f" until {_when(d['valid_to'])}" if d.get("valid_to") else " (still current)"
        return (f"{d['variable']} ({d['label']}) on {_when(d['as_of'])}: {d['value']} — "
                f"observed from {_when(d.get('valid_from'))}{until}")
    parts = [f"observed {d['age']}" if d.get("age") else "", d.get("source") or "",
             f"quality {d.get('quality')}" if d.get("quality") not in (None, "complete") else ""]
    if d.get("commit") == "uncommitted":
        parts.append("changed outside any commit")
    elif d.get("changed_at"):
        parts.append(f"since {_when(d['changed_at'])}" + (f" ({d['commit']})" if d.get("commit") else ""))
    memory = (f"in memory since {_when(d['valid_from'])}" if d.get("in_memory")
              else "not written to memory (the sensor isn't accepted)" if d.get("acceptance") != "accepted"
              else "not in memory yet — the next `owiki world observe` writes it")
    return f"{d['variable']} ({d['label']}) = {d.get('value')} — {'; '.join(p for p in parts if p)}; {memory}"


def format_history(d: dict) -> str:
    if d.get("error"):
        return format_state(d)
    lines = [f"{d['variable']} ({d.get('label') or d['variable']}) — {len(d.get('changes') or [])} value(s), "
             f"{len(d.get('events') or [])} event(s)"]
    for c in d.get("changes") or []:
        lines.append(f"  {_when(c['valid_from'])} → {_when(c['valid_to']) if c.get('valid_to') else 'now'}: "
                     f"{c['value']}")
    for e in d.get("events") or []:
        state = f"resolved {_when(e['resolved_at'])}: {e.get('resolution')}" if e.get("resolved_at") else "open"
        lines.append(f"  event {_when(e['at'])} {e['kind']}: {e.get('detail') or ''} ({state})")
    if d.get("note"):
        lines.append(f"  ({d['note']})")
    return "\n".join(lines)


def format_world_laws(d: dict) -> str:
    rows = d.get("laws") or []
    head = f"Laws{' on ' + d['target'] if d.get('target') else ''} — {len(rows)}"
    lines = [head]
    for r in rows:
        result = r.get("last_result") or "not checked yet"
        trust = "" if r.get("health") in (None, "", "ok") else f"; not trusted: {r['health']}"
        lines.append(f"  {r['id']} [{r.get('origin')}, {r.get('status')}] {r.get('check') or ''} — {result}"
                     + (f" ({r['detail']})" if r.get("detail") and result == "violated" else "") + trust)
        if r.get("text"):
            lines.append(f"    {r['text']}")
    return "\n".join(lines)
