"""Path C, v0.128 (C2.8) — the world model's read verbs: ``world.api.WorldReader``, the ``world_*`` MCP tools
(decision 10) and ``owiki world entities / state / history``."""
from __future__ import annotations

import json

import pytest

from openwiki.graph.temporal import parse_date
from openwiki.world import api

from test_events import _repo_project
from test_observe import _git


def _call(server, name, args):
    res = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": name, "arguments": args}})
    return res["result"]["content"][0]["text"]


def test_the_read_verbs_over_a_repository(tmp_path, monkeypatch, capsys):
    pytest.importorskip("kuzu")
    from openwiki.graph import GraphStore
    from openwiki.project import Project
    from test_observe import _Emb
    cli, repo, root = _repo_project(tmp_path, monkeypatch)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-02T00:00:00+0000")   # 1.2.0 long ago: its own interval
    _git(repo, "commit", "-q", "--amend", "--no-edit")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    project = Project.load(root)
    graph_path = root / "output" / "graph"
    (root / "output" / "index").mkdir()
    (root / "output" / "index" / "index.json").write_text("{}", encoding="utf-8")

    class _Index:                                  # the observe pass embeds new observations with it
        embedder = _Emb()
    monkeypatch.setattr(cli.SemanticIndex, "load", staticmethod(lambda path: _Index()))

    def reader():
        return api.WorldReader(project, GraphStore(graph_path))
    r = reader()
    try:
        ents = r.entities()
        assert [e["kind"] for e in ents["environments"]] == ["repository"]
        ids = {v["id"]: v for v in ents["variables"]}
        assert {"sensor:version", "sensor:code-version", "sensor:release"} <= set(ids)
        assert ids["sensor:version"]["paths"] == ["pyproject.toml"] and ids["sensor:version"]["acceptance"] == \
            "not accepted"
        assert {b["name"] for b in ents["builtins"]} >= {"git_dirty", "ollama_models"}
        assert {v["binding"] for v in r.entities("py-constant")["variables"]} == {"code-version"}
        assert "not read yet" in r.state("version")["error"]
        unknown = r.state("nope")
        assert unknown["error"] == "unknown variable 'nope'" and "version" in unknown["known"]
        assert api.format_state(unknown).startswith("unknown variable 'nope'")
    finally:
        r.graph.close()

    def run(*argv):
        code = cli.main(["world", *argv, "--project", str(root)])
        return code, capsys.readouterr().out
    run("accept", "version")
    run("observe")
    r = reader()
    try:
        now = r.state("sensor:version")
        assert (now["value"], now["in_memory"], now["acceptance"]) == ("1.2.0", True, "accepted")
        before = now["valid_from"]                           # the first observation's start
        text = api.format_state(now)
        assert text.startswith("sensor:version (demo has version) = 1.2.0") and "in memory since" in text
    finally:
        r.graph.close()
    (repo / "pyproject.toml").write_text('[project]\nname = "demo"\nversion = "1.3.0"\n', encoding="utf-8")
    _git(repo, "commit", "-qam", "release 1.3.0")
    run("observe")
    r = reader()
    try:
        hist = r.history("version")
        assert [c["value"] for c in hist["changes"]] == ["1.2.0", "1.3.0"]
        assert hist["changes"][0]["valid_to"] is not None and hist["changes"][1]["valid_to"] is None
        assert r.state("version", as_of=before)["value"] == "1.2.0"
        assert "no observation held" in r.state("version", as_of=parse_date("2000-01-01"))["error"]
        laws = r.laws("version")["laws"]
        assert [x["id"] for x in laws] == ["version-in-code"] and laws[0]["status"] == "proposed"
        assert laws[0]["last_result"] in ("holds", "violated")
        assert r.laws("version-in-code")["laws"][0]["check"] == "version == code_version"
        assert r.history("code-version")["note"].startswith("the sensor isn't accepted")
        built = r.state("git_dirty")
        assert built["builtin"] and built["quality"] in ("complete", "partial", "failed")
    finally:
        r.graph.close()

    code, out = run("state", "version")
    assert code == 0 and "= 1.3.0" in out
    code, out = run("history", "version", "--since", "2000-01-01")
    assert code == 0 and "2 value(s)" in out and "→ now: 1.3.0" in out
    code, out = run("entities", "py-constant", "--json")
    assert code == 0 and [v["binding"] for v in json.loads(out)["variables"]] == ["code-version"]
    assert run("state", "nope")[0] == 1 and run("state")[0] == 2


def test_the_world_tools_over_mcp(tmp_path):
    from openwiki.mcp_server import build_server
    wiki = tmp_path / "wiki"
    (wiki / "pages").mkdir(parents=True)

    class _Reader:
        def entities(self, query=""):
            return {"environments": [{"name": "repo", "kind": "repository", "where": "/r", "subject": ""}],
                    "variables": [{"id": "sensor:release", "binding": "release", "label": "X current release is",
                                   "kind": "version", "sensor": "git latest-tag", "paths": [], "acceptance": "accepted",
                                   "value": "v1.0.0", "age": "just now"}], "builtins": [], "problems": []}

        def state(self, variable, as_of=None):
            return {"variable": "sensor:release", "label": "X current release is", "value": "v1.0.0",
                    "age": "5 min ago", "source": "git tags", "acceptance": "accepted", "in_memory": True,
                    "valid_from": 86_400, "as_of": as_of, "valid_to": None} if as_of else {
                "variable": "sensor:release", "label": "X current release is", "value": "v1.0.0", "age": "5 min ago",
                "source": "git tags", "acceptance": "accepted", "in_memory": True, "valid_from": 86_400}

        def history(self, variable, since=None, until=None):
            return {"variable": "sensor:release", "label": "X", "changes": [{"value": "v1.0.0", "valid_from": 0,
                                                                            "valid_to": None}],
                    "events": [], "since": since}

        def laws(self, target=""):
            return {"target": target, "laws": [{"id": "release-tagged", "origin": "manifest", "status": "accepted",
                                                "check": "ver(version) == ver(release)", "last_result": "holds",
                                                "text": "Every release has a tag.", "health": "ok"}]}
    server = build_server(wiki, world=_Reader())
    names = {t["name"] for t in server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert {"world_entities", "world_state", "world_history", "world_laws"} <= names
    assert "sensor:release — X current release is" in _call(server, "world_entities", {})
    assert "= v1.0.0 — observed 5 min ago; git tags; in memory since 1970-01-02" in _call(server, "world_state",
                                                                                          {"variable": "release"})
    assert "on 1970-01-11: v1.0.0" in _call(server, "world_state", {"variable": "release", "as_of": "1970-01-11"})
    assert "→ now: v1.0.0" in _call(server, "world_history", {"variable": "release", "since": "2026-01-01"})
    assert "release-tagged [manifest, accepted] ver(version) == ver(release) — holds" in _call(
        server, "world_laws", {})
    plain = build_server(wiki).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert not [t["name"] for t in plain if t["name"].startswith("world_")]       # no world model: no world tools
