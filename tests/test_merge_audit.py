"""The merge's trail and audit (v0.129, memory-systems-review.md §21): the membership rule, ``plan_merge(keep=)``, the
structural audit, the closings to reopen, the trail ``remember`` writes, ``GraphStore.reopen`` and ``sleep``'s step."""
from __future__ import annotations

import numpy as np
import pytest

from openwiki.graph.audit import (
    append_merges, format_audit, merges_path, read_merges, reopen_candidates, structural_audit,
)
from openwiki.graph.memory import MemoryFact, membership_relation
from openwiki.graph.temporal import plan_merge


# -- pure: the membership rule ----------------------------------------------------------------------------

@pytest.mark.parametrize("predicate", ["uses", "includes", "applies to", "has", "has not built", "depends on",
                                       "has measured", "contains", "Uses", "nutzt"])
def test_bare_membership_verbs_are_many_valued(predicate):
    assert membership_relation(predicate)


@pytest.mark.parametrize("predicate", ["has release", "is set to", "has timeout", "listens on", "version is",
                                       "has version", "resolves active project by", "", None, "is", "to"])
def test_a_verb_with_a_noun_names_a_property(predicate):
    assert not membership_relation(predicate)


# -- pure: plan_merge(keep=) -------------------------------------------------------------------------------

def _r(rid, okey, vf, card="one"):
    return {"id": rid, "okey": okey, "valid_from": vf, "valid_to": None, "expired_at": None, "created_at": vf,
            "cardinality": card}


def test_plan_merge_keep_coexists_before_tags_and_check():
    asked = []
    plan = plan_merge([_r("a", "kuzu", 100)], "ollama", 100, batch={"a"}, keep=lambda r: True)
    assert plan["close"] == [] and plan["expire"] == [] and plan["coexist"] == ["a"]
    plan = plan_merge([_r("a", "kuzu", 100)], "ollama", 100, batch={"a"}, keep=lambda r: True,
                      coexists=lambda r: asked.append(r["id"]) or False)
    assert plan["coexist"] == ["a"] and asked == []                 # kept without asking the model
    plan = plan_merge([_r("a", "kuzu", 100)], "ollama", 100, batch={"a"}, keep=lambda r: False)
    assert plan["close"] == [("a", 100)]                            # not kept → the same-capture change
    plan = plan_merge([_r("a", "kuzu", 100)], "ollama", 100, correct=True, keep=lambda r: True)
    assert plan["expire"] == ["a"]                                  # an explicit correction wins


# -- pure: the audits ---------------------------------------------------------------------------------------

def _a(rid, pred, obj, created=100, vf=100, vt=None, sid="s", **kw):
    return dict({"id": rid, "subject": "B7", "predicate": pred, "object": obj, "session_id": sid,
                 "created_at": created, "valid_from": vf, "valid_to": vt, "expired_at": None,
                 "forgotten_at": None}, **kw)


def test_structural_audit_counts_damage_and_spares_observations():
    recs = [_a("n", "uses", "x", vf=200, vt=150), _a("a", "uses", "y"), _a("b", "uses", "z", vf=50),
            _a("o", "reads", "1", vf=10, source="observed", sid="sensor:t"), _a("p", "reads", "2", vf=300)]
    edges = [("a", "a"), ("a", "b"), ("b", "a"), ("o", "p")]
    out = structural_audit(recs, edges)
    assert out["negative"]["count"] == 1 and out["self"]["count"] == 1 and out["two_way"]["count"] == 1
    assert out["backwards"]["count"] == 1                           # b (from 50) supersedes a (from 100); o is spared
    assert out["damaged"] == 4 and out["supersessions"] == 4
    assert "DAMAGE" in format_audit(out)
    clean = structural_audit([_a("a", "uses", "y"), _a("b", "uses", "z")], [("b", "a")])
    assert clean["damaged"] == 0 and clean["same_capture"] == 1
    assert format_audit(clean).endswith("no structural damage")


def _key(r):
    return f"{r['subject'].lower()}\x1f{r['predicate'].lower()}"


def _okey(r):
    return r["object"].lower()


def test_reopen_candidates_only_wrong_same_capture_membership_closings():
    older = _a("o", "uses", "cardinality", vt=100)
    newer = _a("n", "uses", "record time fallback")
    cands = reopen_candidates([older, newer], [("n", "o")], _key, _okey, now=1000)
    assert [(c["older"], c["newer"]) for c in cands] == [("o", "n")]
    assert cands[0]["older_text"] == "B7 | uses | cardinality"
    for o, n in ((dict(older, predicate="has release"), dict(newer, predicate="has release")),   # a property
                 (older, dict(newer, created_at=200)),                                           # a later capture
                 (dict(older, valid_to=150), newer),                                             # not zero-length
                 (dict(older, expired_at=120), newer),                                           # retracted
                 (dict(older, forgotten_at=120), newer),                                         # forgotten
                 (older, dict(newer, session_id="t"))):                                          # another session
        assert reopen_candidates([o, n], [("n", "o")], _key, _okey, now=1000) == []
    copy = _a("c", "uses", "Cardinality", created=300, vf=300)                                    # said again since
    assert reopen_candidates([older, newer, copy], [("n", "o")], _key, _okey, now=1000) == []


def test_merge_trail_round_trip_redacts(tmp_path):
    path = merges_path(tmp_path / "graph")
    assert path.name == "graph.merges.jsonl"
    assert append_merges(path, []) == 0
    assert append_merges(path, [{"older_text": "key | is | sk-ant-api03-" + "a" * 40, "action": "close"}]) == 1
    rows = read_merges(path)
    assert rows[0]["action"] == "close" and "sk-ant" not in rows[0]["older_text"]


# -- Kuzu-gated: the store ------------------------------------------------------------------------------------

class _Emb:
    VOCAB = ["b7", "uses", "server", "port", "kuzu", "ollama"]
    name = "fake:audit"

    def _vec(self, text):
        low = text.lower()
        v = np.array([float(low.count(w)) for w in self.VOCAB], dtype=np.float32)
        return v if v.any() else v + 1e-6

    def embed_documents(self, texts):
        return np.vstack([self._vec(t) for t in texts])

    def embed_query(self, text):
        return self._vec(text)


def _build(graph_path):
    pytest.importorskip("kuzu")
    from openwiki.graph import GraphBuilder
    from openwiki.search import SemanticIndex
    from openwiki.wiki import Wiki, WikiPage

    pages = [WikiPage(slug="000-a", title="A", level=1, order=0, pdf_page_start=1, pdf_page_end=1,
                      text="b7 uses server port")]
    wiki = Wiki(title="T", pages=pages, source="x.pdf", split_level=1)
    GraphBuilder(graph_path).build(wiki, SemanticIndex.build(wiki, _Emb(), size_words=50, overlap_words=10))


def _open(graph_path):
    from openwiki.graph import GraphStore
    return GraphStore(graph_path, writable=True)


MEMBERS = [MemoryFact("B7", "uses", "cardinality"), MemoryFact("B7", "uses", "record time fallback")]


def _close_as_before(store):
    """What a merge before v0.129 left: the earlier member closed where it began, superseded by the later one."""
    rows = {r["object"]: r["id"] for r in store.list_assertions()}
    store._exec("MATCH (a:Assertion {id:$id}) SET a.valid_to = a.valid_from;", {"id": rows["cardinality"]})
    store._exec("MATCH (n:Assertion {id:$n}),(o:Assertion {id:$o}) CREATE (n)-[:SUPERSEDES]->(o);",
                {"n": rows["record time fallback"], "o": rows["cardinality"]})


def test_remember_keeps_members_of_one_capture_and_logs_its_verdicts(tmp_path):
    _build(tmp_path / "graph")
    store, emb = _open(tmp_path / "graph"), _Emb()
    try:
        r = store.remember("s1", MEMBERS, emb, now=1000, coexist=lambda o, n, subjects=None: False)
        assert r["superseded"] == 0
        assert {a["status"] for a in store.list_assertions()} == {"current"}
        ports = [MemoryFact("the server", "listens on", "port 8137"), MemoryFact("the server", "listens on", "port 9000")]
        assert store.remember("s2", ports, emb, now=2000)["superseded"] == 1   # a property still changes
        r = store.remember("s3", [MemoryFact("B7", "uses", "Kuzu")], emb, now=3000,
                           coexist=lambda o, n, subjects=None: False)      # another capture: the check decides
        assert r["superseded"] == 2
        store.remember("s4", [MemoryFact("B7", "uses", "Ollama")], emb, now=4000, dry_run=True)
    finally:
        store.close()
    trail = read_merges(merges_path(tmp_path / "graph"))
    got = [(t["action"], t["by"], t["same_capture"], t["older_text"].split(" | ")[-1]) for t in trail]
    assert got[0] == ("keep", "membership", True, "cardinality")
    assert ("close", "tags", True, "port 8137") in got
    assert sorted(g for g in got if g[0] == "close" and g[1] == "check") == [
        ("close", "check", False, "cardinality"), ("close", "check", False, "record time fallback")]
    assert len(trail) == 4                                                 # the dry run wrote nothing


def test_reopen_undoes_a_wrong_same_capture_closing(tmp_path):
    _build(tmp_path / "graph")
    store, emb = _open(tmp_path / "graph"), _Emb()
    try:
        store.remember("s1", MEMBERS, emb, now=1000)
        _close_as_before(store)
        assert {a["object"]: a["status"] for a in store.list_assertions()}["cardinality"] == "past"
        audit = store.merge_audit()
        assert audit["structural"]["damaged"] == 0 and audit["structural"]["same_capture"] == 1
        assert [c["older_text"] for c in audit["reopen"]] == ["B7 | uses | cardinality"]
        assert store.reopen(audit["reopen"]) == 1
        assert {a["status"] for a in store.list_assertions()} == {"current"}
        assert store.reopen(audit["reopen"]) == 0                         # already open: nothing to undo
        assert store.merge_audit()["reopen"] == [] and store.merge_audit()["structural"]["supersessions"] == 0
        objs = sorted(h["object"] for h in store.recall("b7 uses", emb, k=5, now=2000))
        assert objs == ["cardinality", "record time fallback"]
    finally:
        store.close()
    trail = read_merges(merges_path(tmp_path / "graph"))
    assert [(t["action"], t["by"]) for t in trail][-1] == ("reopen", "audit")


def test_reopen_needs_a_writable_store(tmp_path):
    _build(tmp_path / "graph")
    from openwiki.graph import GraphStore
    store = GraphStore(tmp_path / "graph")
    try:
        with pytest.raises(RuntimeError):
            store.reopen([{"older": "x", "newer": "y"}])
    finally:
        store.close()


def _project(tmp_path):
    root = tmp_path / "brain"
    root.mkdir()
    (root / "openwiki.toml").write_text('[project]\nname = "brain"\n\n[memory]\nenabled = true\n', encoding="utf-8")
    return root


def test_sleep_reports_and_reopens(tmp_path, capsys):
    from openwiki import cli

    proj = _project(tmp_path)
    graph = proj / "output" / "graph"
    _build(graph)
    store, emb = _open(graph), _Emb()
    try:
        store.remember("s1", MEMBERS, emb, now=1000)
        _close_as_before(store)
    finally:
        store.close()
    assert cli.main(["sleep", "--dry-run", "--project", str(proj)]) == 0
    out = capsys.readouterr().out
    assert "no structural damage" in out and "Would reopen 1 fact(s)" in out
    assert "B7 | uses | cardinality   (closed by: B7 | uses | record time fallback)" in out
    args = ["sleep", "--project", str(proj), "--no-consolidate", "--no-backup"]
    assert cli.main(args + ["--no-reopen"]) == 0
    assert "1 wrongly closed fact(s) found (--no-reopen)" in capsys.readouterr().out
    assert cli.main(args) == 0
    assert "reopened 1 fact(s)" in capsys.readouterr().out
    store = _open(graph)
    try:
        assert {a["status"] for a in store.list_assertions()} == {"current"}
    finally:
        store.close()
