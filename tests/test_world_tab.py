"""Path C, v0.128 (C2.9) — the web UI's Welt tab: sensors with their dry run, laws, events, and a person's
decisions (decision 5) through ``/api/world`` and ``/api/world/act``."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from test_events import _repo_project


def _app(tmp_path, monkeypatch, dry_run=False):
    pytest.importorskip("kuzu")
    from openwiki.graph import GraphStore
    from openwiki.project import Project
    from openwiki.web.server import WikiWebApp
    cli, repo, root = _repo_project(tmp_path, monkeypatch)
    project = Project.load(root)
    wiki = root / "output" / "wiki"
    (wiki / "pages").mkdir(parents=True, exist_ok=True)
    folds = []
    app = WikiWebApp(wiki, graph=GraphStore(project.graph_path), project=project, dry_run=dry_run,
                     on_approved=lambda: folds.append(1))
    return app, project, folds


def test_the_welt_tab_shows_sensors_laws_and_events(tmp_path, monkeypatch):
    app, project, _ = _app(tmp_path, monkeypatch)
    try:
        d = app.world_info()
        assert d["enabled"] and d["writable"] and d["slice"] is False and not d["read"]
        sensors = {s["id"]: s for s in d["sensors"]}
        assert {"version", "code-version", "release"} <= set(sensors)
        assert sensors["version"]["acceptance"] == "not accepted" and sensors["version"]["reading"] is None
        assert sensors["version"]["label"] == "demo has version" and sensors["version"]["paths"] == ["pyproject.toml"]
        assert [law["id"] for law in d["laws"]] == ["version-in-code"] and d["laws"][0]["status"] == "proposed"
        assert d["events"] == [] and {b["name"] for b in d["builtins"]} >= {"git_dirty"}
        fresh = app.world_info(read=True)
        assert fresh["read"] and {s["id"]: s["reading"]["rendered"] for s in fresh["sensors"]}["version"] == "1.2.0"
    finally:
        app.graph.close()


def test_a_person_accepts_revokes_and_resolves_in_the_welt_tab(tmp_path, monkeypatch):
    from openwiki.graph import GraphStore
    from openwiki.world.observe import LAW_KEY, read_accepted
    app, project, folds = _app(tmp_path, monkeypatch)
    try:
        res = app.world_act("accept", ["version", "version-in-code"])
        assert res["sensors"] == ["version"] and res["laws"] == ["version-in-code"]
        acc = read_accepted(project.state_dir)
        assert acc["version"]["governed"] == 0 and LAW_KEY + "version-in-code" in acc
        res = app.world_act("revoke", ["version", "version-in-code"])
        assert res["sensors"] == ["version"] and res["laws"] == ["version-in-code"]
        assert read_accepted(project.state_dir) == {}
        with pytest.raises(ValueError):
            app.world_act("reject", ["version-in-code"])            # declared in the manifest: removed there
        with pytest.raises(ValueError):
            app.world_act("reject", ["version"])                    # a sensor is revoked, not rejected
        with pytest.raises(ValueError):
            app.world_act("bogus", ["x"])
        with pytest.raises(ValueError):
            app.world_act("accept", [" "])
    finally:
        app.graph.close()
    g = GraphStore(project.graph_path, writable=True)
    try:
        eid = g.raise_events([{"kind": "violation", "key": "law:x", "detail": "x broke"}])["ids"][0]
    finally:
        g.close()
    app.graph = GraphStore(project.graph_path)
    try:
        assert [e["id"] for e in app.world_info()["events"]] == [eid]
        res = app.world_act("resolve", [eid])
        assert res["queued"] == [eid] and folds                      # through the journal; a fold was started
    finally:
        app.graph.close()
    from test_observe import _Emb
    g = GraphStore(project.graph_path, writable=True)
    try:
        assert g.fold_journal(_Emb())["resolved"] == 1
    finally:
        g.close()


def test_the_welt_tab_refuses_outside_its_project_and_in_a_dry_run(tmp_path, monkeypatch):
    from openwiki.project import Project
    from openwiki.web.server import WikiWebApp
    app, project, _ = _app(tmp_path, monkeypatch, dry_run=True)
    try:
        with pytest.raises(RuntimeError):
            app.world_act("accept", ["version"])
        assert app.world_info()["writable"] is False
    finally:
        app.graph.close()
    root = tmp_path / "wiki-mode"
    (root / "output" / "wiki" / "pages").mkdir(parents=True)
    (root / "openwiki.toml").write_text('[project]\nname = "w"\n', encoding="utf-8")
    plain = WikiWebApp(root / "output" / "wiki", project=Project.load(root))
    assert plain.world_info() == {"enabled": False, "reason": "Wiki mode — the world model needs [memory] enabled"}
    with pytest.raises(RuntimeError):
        plain.world_act("accept", ["x"])


def test_http_world_endpoints(tmp_path, monkeypatch):
    from http.server import ThreadingHTTPServer
    from openwiki.web.server import make_handler
    app, project, _ = _app(tmp_path, monkeypatch)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(path, body, kind="application/json"):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": kind}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    try:
        with urllib.request.urlopen(base + "/api/world", timeout=10) as r:
            assert json.loads(r.read().decode("utf-8"))["enabled"] is True
        for path in ("/api/world/act", "/api/memory/maintain", "/api/memory/approve"):
            with pytest.raises(urllib.error.HTTPError) as err:      # a cross-site form can't carry a decision
                post(path, {"action": "accept", "ids": ["version"]}, kind="text/plain")
            assert err.value.code == 415
        assert post("/api/world/act", {"action": "accept", "ids": ["version"]})["sensors"] == ["version"]
        with pytest.raises(urllib.error.HTTPError) as err:
            post("/api/world/act", {"action": "bogus", "ids": ["version"]})
        assert err.value.code == 400
        app.dry_run = True
        with pytest.raises(urllib.error.HTTPError) as err:
            post("/api/world/act", {"action": "revoke", "ids": ["version"]})
        assert err.value.code == 409
    finally:
        httpd.shutdown()
        httpd.server_close()
        app.graph.close()
