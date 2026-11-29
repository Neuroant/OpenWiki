"""Path C, v0.128 (C2.7) — the world slice: what a prompt touches of the world model, in the memory context."""
from __future__ import annotations

import pytest

from openwiki.graph.memory import assemble_context
from openwiki.world.bindings import Binding, Environment, World
from openwiki.world.laws import Law, law_health, parse_check, precondition_law
from openwiki.world.observe import LAW_KEY, accept, accept_laws, read_accepted, update_cache
from openwiki.world.sensors import Reading
from openwiki.world.slice import SLICE_HEADER, WorldSlice, _same_file, changed_files, named_paths

RELEASE = Binding("release", "repo", "git", params={"read": "latest-tag"}, subject="OpenWiki",
                  predicate="current release is", governs=r"current release is", every=60)
VERSION = Binding("version", "repo", "toml-key", params={"path": "pyproject.toml", "key": "project.version"},
                  subject="OpenWiki", predicate="version file says", every=60)
CODE = Binding("code-version", "repo", "py-constant", params={"path": "pkg/__init__.py", "name": "__version__"},
               subject="OpenWiki", predicate="code version is", every=60)
TABS = Binding("tabs", "repo", "count", params={"paths": "web/index.html", "pattern": "tab"}, subject="web UI",
               predicate="has", object="{value} tabs", every=60)


class _Graph:
    def __init__(self, laws=(), events=()):
        self._laws, self._events = list(laws), list(events)

    def laws(self):
        return [dict(r) for r in self._laws]

    def events(self, open_only=False, limit=500):
        return [dict(e) for e in self._events if not open_only or e.get("resolved_at") is None][:limit]


def _law_row(law: Law, result="holds", variables=(), status=None, detail=""):
    law.health = law_health(law)
    return dict(law.row(), last_result=result, detail=detail, variables=list(variables),
                status=status or law.status, last_checked=900)


def _expr(**kw) -> Law:
    law = Law(**kw)
    law.tree, law.names = parse_check(law.check)
    law.health = law_health(law)
    return law


VERSION_LAW = _expr(id="version-in-code", kind="equality", text="The version file equals __version__.",
                    check="version == code_version", origin="manifest",
                    violation={"version": "1", "code_version": "2"})
COCHANGE = Law(id="cli-docs", kind="co-change", text="A CLI change is documented.", when=("pkg/cli.py",),
               then=("CLAUDE.md",), window=3, origin="manifest", violation={"commits": [["x"], ["x"], ["pkg/cli.py"]]})


def _world(tmp_path, accepted=(RELEASE,), laws=(), readings=None, changed=(), laws_accepted=True):
    world = World(bindings=[RELEASE, VERSION, CODE, TABS], environments=[Environment("repo", root=tmp_path)],
                  laws=list(laws))
    if accepted:
        accept(tmp_path, list(accepted))
    for law in laws:
        law.health = law_health(law)
    if laws and laws_accepted:
        accept_laws(tmp_path, list(laws))
    update_cache(tmp_path, readings if readings is not None else {
        "release": Reading("release", "v1.2.0", 1_000, changed_at=500, source="git tags", commit="abc release"),
        "version": Reading("version", "1.3.0", 1_000, source="pyproject.toml:3", commit="uncommitted"),
        "code-version": Reading("code-version", "1.2.0", 1_000, changed_at=400, source="pkg/__init__.py:1"),
        "tabs": Reading("tabs", 11, 1_000, changed_at=300, source="web/index.html")})
    return WorldSlice(world, read_accepted(tmp_path), tmp_path, now=1_000 + 7_200, changed=changed)


def test_paths_and_changed_files():
    assert named_paths("edit openwiki/cli.py and pyproject.toml, see https://x.org/a.html or v0.12 and 3.5") == [
        "openwiki/cli.py", "pyproject.toml"]
    assert _same_file("openwiki/__init__.py", "__init__.py") and not _same_file("a/x.py", "b/x.py")

    def runner(args, timeout=None):
        return 0, " M openwiki/cli.py\n?? docs/new.md\nR  old.py -> pkg/new.py\nbad\n"
    assert changed_files("/repo", runner) == ["openwiki/cli.py", "docs/new.md", "pkg/new.py"]
    assert changed_files("/repo", lambda a, timeout=None: (128, "fatal: not a git repository")) == []


def test_a_prompt_that_names_an_accepted_variable_gets_its_state_rules_and_events(tmp_path):
    tagged = _expr(id="release-tagged", kind="convention", text="Every release has a tag.",
                   check="ver(version) == ver(release)", origin="manifest", violation={"version": "2", "release": "1"})
    ws = _world(tmp_path, laws=[tagged])
    graph = _Graph(laws=[_law_row(tagged, "violated", ["sensor:release", "sensor:version"], "accepted",
                                  detail="version 1.3.0, release v1.2.0")],
                   events=[{"id": "e1", "kind": "violation", "at": 900, "detail": "release-tagged: 1.3.0 untagged",
                            "concerns": ["sensor:release"], "law": "release-tagged"}])
    lines = ws("prepare the release notes", [], graph)
    assert [i for i, _ in lines] == ["event:e1", "law:release-tagged:violated", "var:release:v1.2.0",
                                     "var:version:1.3.0"]           # the law reads it, and it is being changed
    text = dict(lines)
    assert text["var:release:v1.2.0"] == ("- OpenWiki current release is v1.2.0 (observed 2 h ago, since 1970-01-01; "
                                          "git tags)")
    assert text["law:release-tagged:violated"].endswith("violated (version 1.3.0, release v1.2.0)")
    assert ws.report["touched"] == {"release": "named: release", "version": "being changed (uncommitted)"}
    assert "changed outside any commit" in text["var:version:1.3.0"]


def test_nothing_touched_or_nothing_accepted_gives_nothing(tmp_path):
    ws = _world(tmp_path)
    assert ws("fix the parser's table detection", [], _Graph()) == []
    assert ws.report["lines"] == 0
    ws = _world(tmp_path / "b", accepted=())                   # tabs named, but no person accepted anything
    assert ws("the web UI has eleven tabs now", [], _Graph()) == []


def test_files_named_or_changed_touch_variables_and_cochange_laws(tmp_path):
    ws = _world(tmp_path, accepted=(RELEASE, TABS, VERSION), laws=[COCHANGE], changed=["web/index.html"])
    graph = _Graph(laws=[_law_row(COCHANGE, "holds", status="accepted")])
    lines = dict(ws("tidy up pkg/cli.py", [], graph))
    # the version's own line is uncommitted: being changed; index.html changed for some other reason: not touched
    assert set(lines) == {"var:version:1.3.0", "law:cli-docs:holds"}
    assert ws.report["touched"] == {"version": "being changed (uncommitted)"}
    assert ws.report["why_laws"] == {"cli-docs": "named: pkg/cli.py"}
    assert lines["law:cli-docs:holds"].startswith("- rule cli-docs: A CLI change is documented.")
    ws = _world(tmp_path / "b", accepted=(TABS,), laws=[COCHANGE], changed=["pkg/cli.py"])
    lines = dict(ws("look at web/index.html", [], graph))
    assert set(lines) == {"var:tabs:11", "law:cli-docs:holds:pending"}          # a reminder: its other side is due
    assert lines["law:cli-docs:holds:pending"].endswith("— holds — pkg/cli.py changed, CLAUDE.md not yet")
    assert ws.report["touched"] == {"tabs": "named: index.html"}
    assert ws.report["why_laws"] == {"cli-docs": "changed: pkg/cli.py"}
    ws = _world(tmp_path / "c", accepted=(TABS,), laws=[COCHANGE], changed=["pkg/cli.py", "CLAUDE.md"])
    assert ws("look at the parser", [], graph) == []                              # both sides changed: nothing due


def test_a_governed_recalled_fact_touches_its_variable_unless_the_overlay_shows_it(tmp_path):
    ws = _world(tmp_path)
    fact = {"id": "f1", "subject": "OpenWiki", "predicate": "current release is", "object": "v1.1.0"}
    assert [i for i, _ in ws("what is new?", [fact], _Graph())] == ["var:release:v1.2.0"]
    shown = dict(fact, id="obs:release:v1.2.0", source="observed", session_id="sensor:release")
    assert ws("what is new?", [shown], _Graph()) == []          # the facts show the observation already


def test_decisions_and_manifest_laws_count_only_once_accepted(tmp_path):
    decision = precondition_law("context_k stays at 16", {"version": "1.2.0"}, ["f1"])
    ws = _world(tmp_path, accepted=(), laws=[VERSION_LAW], laws_accepted=False)
    graph = _Graph(laws=[_law_row(decision, "violated", ["sensor:version"]),
                         _law_row(VERSION_LAW, "holds", ["sensor:version", "sensor:code-version"], "accepted")])
    lines = dict(ws("bump the version", [], graph))
    assert list(lines) == [f"law:{decision.id}:violated", "var:version:1.3.0"]      # the manifest law: not accepted
    assert lines[f"law:{decision.id}:violated"] == (
        "- decision: context_k stays at 16 — made while version = '1.2.0' — its precondition no longer holds")
    accept_laws(tmp_path, [VERSION_LAW])
    ws = WorldSlice(ws.world, read_accepted(tmp_path), tmp_path, now=8_200, changed=())
    assert "law:version-in-code:holds" in dict(ws("bump the version", [], graph))
    assert LAW_KEY + "version-in-code" in read_accepted(tmp_path)


def test_a_broken_world_never_costs_the_context(tmp_path):
    class _Broken(_Graph):
        def laws(self):
            raise RuntimeError("locked")
    ws = _world(tmp_path)
    assert ws("the release", [], _Broken()) == [] and ws.report["ms"] >= 0


def test_the_slice_takes_at_most_a_third_of_the_budget_after_the_identity():
    facts = [{"id": f"f{i}", "subject": "s", "predicate": "p", "object": "o" * 40} for i in range(8)]
    world = [(f"var:{i}", "- " + "w" * 120) for i in range(10)]
    plain = assemble_context("me", facts, [], max_facts=8, max_chars=1_200)
    report: dict = {}
    text = assemble_context("me", facts, [], max_facts=8, max_chars=1_200, world=world, report=report)
    block = text.split("\n\n")[1]
    assert block.startswith(SLICE_HEADER) and len(block) <= (1_200 - len("## Who I am\nme") - 2) // 3
    assert 0 < len(report["world"]) < 10 and len(text) <= 1_200
    assert assemble_context("me", facts, [], max_facts=8, max_chars=1_200, world=[]) == plain    # nothing: as before
    unbounded = assemble_context("me", facts, [], max_facts=8, world=world)
    assert unbounded.count("- www") == 10


def test_context_for_shows_each_world_line_once_per_stretch(tmp_path):
    from test_observe import _Emb, _graph
    g = _graph(tmp_path)
    try:
        def world(query, facts, graph):
            assert graph is g
            return [("var:release:v1.2.0", "- OpenWiki current release is v1.2.0"), ("law:x:holds", "- rule x — holds")]
        report: dict = {}
        text = g.context_for("the release", _Emb(), identity="me", max_chars=3_000, world=world, report=report)
        assert SLICE_HEADER in text and report["world"] == ["var:release:v1.2.0", "law:x:holds"]
        again = g.context_for("the release", _Emb(), identity="me", max_chars=3_000, world=world,
                              exclude={"world": report["world"]})
        assert SLICE_HEADER not in again

        def broken(query, facts, graph):
            raise ValueError("boom")
        assert g.context_for("the release", _Emb(), identity="me", world=broken) == g.context_for(
            "the release", _Emb(), identity="me")
    finally:
        g.close()


def test_the_slice_is_off_by_default_and_needs_the_world_model(tmp_path):
    from openwiki import cli
    from openwiki.project import Project
    root = tmp_path / "p"
    (root / "repo").mkdir(parents=True)
    manifest = ('[project]\nname = "p"\n\n[[sources]]\ntype = "code"\npath = "repo"\n\n[memory]\nenabled = true\n')
    (root / "openwiki.toml").write_text(manifest, encoding="utf-8")
    project = Project.load(root)
    assert project.world_enabled and not project.world_slice and cli._world_slice(project) is None
    assert isinstance(cli._world_slice(project, force=True), WorldSlice)
    (root / "openwiki.toml").write_text(manifest + "\n[world]\nslice = true\n", encoding="utf-8")
    assert Project.load(root).world_slice and isinstance(cli._world_slice(Project.load(root)), WorldSlice)
    (root / "openwiki.toml").write_text(manifest + "\n[world]\nenabled = false\nslice = true\n", encoding="utf-8")
    assert not Project.load(root).world_slice and cli._world_slice(Project.load(root), force=True) is None


class _SliceGraph:
    """Gives one world line per prompt and honours ``exclude["world"]`` / ``report`` like the store."""
    calls: list = []

    def context_for(self, prompt, embedder, exclude=None, report=None, world=None, **kw):
        type(self).calls.append(world)
        given = set((exclude or {}).get("world") or ())
        lines = [w for w in [("var:release:v1.2.0", "- OpenWiki current release is v1.2.0")] if w[0] not in given]
        if report is not None:
            report.update({"facts": [], "themes": [], "identity": False, "world": [i for i, _ in lines],
                           "slice": {"ms": 3, "touched": {"release": "named: release"}}})
        return "".join(line + "\n" for _, line in lines)

    def close(self):
        pass


def test_the_hook_gives_each_world_line_once_per_stretch(tmp_path, monkeypatch, capsys):
    import json
    from openwiki import cli
    from test_inject_once import _project
    project = _project(tmp_path, "\n[world]\nenabled = true\nslice = true\n")
    monkeypatch.setattr(cli, "_hook_embedder", lambda p: object())
    monkeypatch.setattr(cli, "_open_reader", lambda *a, **kw: _SliceGraph())
    _SliceGraph.calls = []

    def inject():
        cli._hook_inject(project, {"prompt": "prepare the release", "session_id": "s1"})
        return capsys.readouterr().out
    assert "current release is v1.2.0" in inject() and isinstance(_SliceGraph.calls[-1], WorldSlice)
    assert inject() == ""                                         # given in this stretch already
    state = json.loads((project.state_dir / cli.INJECT_STATE_FILE).read_text(encoding="utf-8"))
    assert state["s1"]["world"] == ["var:release:v1.2.0"]
