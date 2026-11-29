"use strict";

const $ = (sel) => document.querySelector(sel);
const state = { manifest: null, pages: {}, firstSlug: null, currentSlug: null,
                tab: "wiki", wikiMarkdown: null, docs: {} };
const WRITE_TOOLS = new Set(["create_page", "edit_page", "append_section"]);

async function getJSON(url) {
  const r = await fetch(url);
  noticeProject(r);
  const data = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
async function postJSON(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  noticeProject(r);
  const data = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

// Every API answer names the project that gave it (v0.120). If another window switched the server, this page still
// shows the old project — say so instead of mixing two projects.
let servedProject = null;
function noticeProject(r) {
  const h = r.headers.get("X-OpenWiki-Project");
  if (h == null) return;
  let name = h;
  try { name = decodeURIComponent(h); } catch (_) { /* keep raw */ }
  if (servedProject === null) { servedProject = name; return; }
  if (name === servedProject || document.getElementById("proj-changed")) return;
  const bar = document.createElement("div");
  bar.id = "proj-changed";
  bar.className = "proj-changed";
  bar.innerHTML = `Der Server zeigt jetzt das Projekt <b>${escapeHtml(name || "ohne Projekt")}</b> — diese Seite gehört noch zum vorigen.
    <button id="proj-reload">neu laden</button>`;
  document.body.prepend(bar);
  bar.querySelector("#proj-reload").addEventListener("click", () => { location.href = "/"; });
}
function escapeHtml(s) { const d = document.createElement("div"); d.textContent = s; return d.innerHTML; }

// -- navigation tree --------------------------------------------------------

function renderNav() {
  const pages = state.manifest.pages || [];
  pages.forEach((p) => (state.pages[p.slug] = p));
  const build = (page) => {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = "#" + page.slug;
    a.textContent = page.title;
    a.dataset.slug = page.slug;
    a.addEventListener("click", (e) => { e.preventDefault(); loadPage(page.slug); });
    li.appendChild(a);
    const kids = (page.children || []).map((s) => state.pages[s]).filter(Boolean);
    if (kids.length) {
      const ul = document.createElement("ul");
      kids.forEach((k) => ul.appendChild(build(k)));
      li.appendChild(ul);
    }
    return li;
  };
  const ul = document.createElement("ul");
  pages.filter((p) => !p.parent && inSourceFilter(p)).forEach((r) => ul.appendChild(build(r)));
  const nav = $("#nav");
  nav.innerHTML = "";
  if (!ul.children.length) ul.innerHTML = `<li class="muted">keine Seiten für diese Quelle</li>`;
  nav.appendChild(ul);
  setActive(state.currentSlug);
}

// Source/book provenance filter (multi-source corpora): which field to filter on and the
// active value; a page passes when unfiltered or its field matches.
function inSourceFilter(p) {
  return !state.filterValue || p[state.filterField] === state.filterValue;
}

function buildSourceFilter() {
  const sel = $("#source-filter");
  if (!sel) return;
  const m = state.manifest || {};
  const books = m.books || [];
  state.filterField = books.length ? "book" : "source";
  const opts = books.length ? books : (m.sources || []);
  if (opts.length <= 1) { sel.hidden = true; return; }   // nothing to filter
  const label = books.length ? "alle Bücher" : "alle Quellen";
  sel.innerHTML = `<option value="">${label}</option>` +
    opts.map((o) => `<option value="${escapeHtml(o)}">${escapeHtml(o)}</option>`).join("");
  sel.value = state.filterValue || "";
  sel.hidden = false;
  sel.onchange = () => { state.filterValue = sel.value; renderNav(); };
}
function setActive(slug) {
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.slug === slug));
}

// -- page view --------------------------------------------------------------

function slugFromHref(href) {
  const path = href.split("#")[0].split("?")[0];
  const base = path.substring(path.lastIndexOf("/") + 1);
  if (!base.endsWith(".md")) return null;
  const name = base.slice(0, -3);
  return name === "index" ? state.firstSlug : name;
}
function interceptLinks() {
  document.querySelectorAll("#content a").forEach((a) => {
    const slug = slugFromHref(a.getAttribute("href") || "");
    if (slug) a.addEventListener("click", (e) => { e.preventDefault(); loadPage(slug); });
  });
}
async function loadPage(slug) {
  try {
    const { markdown } = await getJSON("/api/pages/" + encodeURIComponent(slug));
    state.currentSlug = slug;
    state.wikiMarkdown = markdown;
    activateTab("wiki");            // renders the page and highlights the Wiki tab
    setActive(slug);
    history.replaceState(null, "", "#" + slug);
  } catch (e) {
    $("#content").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  }
}

// "Verwandte Seiten": the graph connectivity a page's prose doesn't hyperlink — its
// cross-references + backlinks + semantic/typed-relation neighbours — appended as clickable
// links under the page (read-only; silently absent when there's no graph or no neighbours).
async function renderRelated(slug) {
  let data;
  try {
    data = await getJSON("/api/related/" + encodeURIComponent(slug));
  } catch (e) { return; }
  if (state.tab !== "wiki" || state.currentSlug !== slug) return;   // navigated away mid-fetch
  if (!data.available) return;
  linkCitations(data.citations);                                    // #1: "Abschnitt 1.6" → its page
  autolinkEntities(data.entities);                                  // #3: link first mentions in the prose
  if (!(data.groups || []).length) return;
  const groups = data.groups.map((g) =>
    `<div class="rel-group"><span class="rel-label">${escapeHtml(g.label)}</span>` +
    g.pages.map((p) => `<button class="rel-link" data-slug="${escapeHtml(p.slug)}"${(p.cited_as || []).length
      ? ` title="zitiert als: ${escapeHtml(p.cited_as.join(", "))}"` : ""}>${escapeHtml(p.title || p.slug)}</button>`).join("") +
    `</div>`).join("");
  const el = document.createElement("aside");
  el.className = "related";
  el.innerHTML = `<h2 class="related-h">Verwandte Seiten</h2>${groups}`;
  el.querySelectorAll(".rel-link").forEach((b) =>
    b.addEventListener("click", () => loadPage(b.dataset.slug)));
  $("#content").appendChild(el);
}

// #1 Inline citations: the text's own cross-references ("Abschnitt 1.6", "Seite 42", "Kapitel 2") become
// links to the page the graph resolved them to — every occurrence (each is a real pointer), whitespace-
// tolerant (a phrase may wrap), never inside a longer number ("1.6" ≠ "1.62" / "1.6.2"). Runs before
// entity auto-linking, which then skips these links. Source .md untouched (ADR-28).
function _reEsc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
function linkCitations(citations) {
  const root = $("#content");
  if (!root || !(citations || []).length) return 0;
  const items = citations.map((c) => ({ ...c, re: new RegExp(
    "(?<![A-Za-zÀ-ÿ0-9])" + c.label.split(/\s+/).map(_reEsc).join("\\s+") + "(?![0-9]|\\.[0-9])") }));
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      let p = node.parentElement;
      while (p && p !== root) {
        if (_AUTOLINK_SKIP.has(p.tagName) || p.classList.contains("related")) return NodeFilter.FILTER_REJECT;
        p = p.parentElement;
      }
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const nodes = [];
  let node;
  while ((node = walker.nextNode())) nodes.push(node);            // collect first, then mutate
  let linked = 0;
  for (let cur of nodes) {
    while (cur) {
      let best = null;                                              // earliest match; ties → longest label
      for (const it of items) {
        const m = it.re.exec(cur.nodeValue);
        if (m && (!best || m.index < best.m.index)) best = { m, it };
      }
      if (!best) break;
      const mid = cur.splitText(best.m.index);
      const rest = mid.splitText(best.m[0].length);
      const slug = best.it.slug;
      const a = document.createElement("a");
      a.className = "cite-link";
      a.href = "#" + slug;
      a.title = "Verweis → " + (best.it.title || slug);
      a.textContent = mid.nodeValue;
      a.addEventListener("click", (e) => { e.preventDefault(); loadPage(slug); });
      mid.replaceWith(a);
      linked += 1;
      cur = rest;
    }
  }
  return linked;
}

// #3 Entity auto-linking: link the *first* mention of each canonical entity (or alias) in the
// page prose to its Begriffe entry — Wikipedia-style, without touching the source .md. Longest
// terms first (so a longer name isn't shadowed by a shorter alias); each entity linked once;
// skips links/headings/code and the "Verwandte Seiten" panel.
function autolinkEntities(entities) {
  const root = $("#content");
  if (!root || !(entities || []).length) return;
  const terms = [];
  entities.forEach((e) => [e.name, ...(e.aliases || [])].forEach((t) => {
    if (t && t.length >= 3) terms.push({ term: t, name: e.name });
  }));
  terms.sort((a, b) => b.term.length - a.term.length);
  const linked = new Set();
  for (const { term, name } of terms) {
    if (!linked.has(name) && _linkFirstMention(root, term, name)) linked.add(name);
  }
}
const _AUTOLINK_SKIP = new Set(["A", "H1", "H2", "H3", "H4", "CODE", "PRE", "BUTTON"]);
function _isWordChar(c) { return c && /[A-Za-zÀ-ÿ0-9]/.test(c); }
function _linkFirstMention(root, term, name) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      let p = node.parentElement;
      while (p && p !== root) {
        if (_AUTOLINK_SKIP.has(p.tagName) || p.classList.contains("related")) return NodeFilter.FILTER_REJECT;
        p = p.parentElement;
      }
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  let node;
  while ((node = walker.nextNode())) {
    const s = node.nodeValue;
    const i = s.indexOf(term);
    if (i < 0) continue;
    if (_isWordChar(s[i - 1]) || _isWordChar(s[i + term.length])) continue;   // whole-word only
    const mid = node.splitText(i);
    mid.splitText(term.length);                                                // mid = just the term
    const a = document.createElement("a");
    a.className = "entity-link";
    a.href = "#";
    a.dataset.entity = name;
    a.title = "Begriff öffnen: " + name;
    a.textContent = term;
    a.addEventListener("click", (e) => { e.preventDefault(); openEntity(name); });
    mid.parentNode.replaceChild(a, mid);
    return true;
  }
  return false;
}
function openEntity(name) {
  entState.pending = name;      // renderEntities loads it once the tab is built
  activateTab("entities");
}

// -- tabs: Wiki / Hilfe / Tutorial -----------------------------------------

function activateTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  renderActiveTab();
}
function renderActiveTab() {
  const content = $("#content");
  stopSim();  // pause any running graph layout when switching tabs
  stopMetricsPoll();  // stop the System-tab metrics poll when switching away
  if (state.tab === "wiki") {
    content.innerHTML = state.wikiMarkdown
      ? marked.parse(state.wikiMarkdown)
      : `<p class="muted">Keine Seite ausgewählt.</p>`;
    interceptLinks();
    content.scrollTop = 0;
    if (state.currentSlug) renderRelated(state.currentSlug);   // append "Verwandte Seiten"
  } else if (state.tab === "graph") {
    renderGraph();
  } else if (state.tab === "project") {
    renderProject();
  } else if (state.tab === "eval") {
    renderEval();
  } else if (state.tab === "memory") {
    renderMemory();
  } else if (state.tab === "system") {
    renderSystem();
  } else if (state.tab === "analyse") {
    renderAnalyse();
  } else if (state.tab === "entities") {
    renderEntities();
  } else if (state.tab === "world") {
    renderWorld();
  } else {
    renderDoc(state.tab);
  }
}

// -- Welt tab (Path C, C2.9 — decision 15) ------------------------------------------
// What the sensors read, the rules over it and what the world model noticed. A person decides here (decision 5): a
// sensor writes and corrects memory only once accepted, a law reports only once accepted, an event is resolved.

const WORLD_RESULT = { holds: ["gilt", "conf"], violated: ["verletzt", "sup"], unknown: ["unbekannt", "fgt"] };
const WORLD_STATUS = { accepted: ["angenommen", "conf"], "not accepted": ["nicht angenommen", "fgt"],
                       changed: ["geändert seit Annahme", "kind"], proposed: ["vorgeschlagen", "plan"],
                       rejected: ["abgelehnt", "fgt"], retired: ["zurückgezogen", "fgt"] };
const WORLD_ORIGIN = { manifest: "openwiki.toml", decision: "Entscheidung", "co-change": "Git-Geschichte",
                       document: "Dokument" };
const worldState = { showResolved: false, timer: null };

function worldBadge(map, key, title = "") {
  const [label, cls] = map[key] || [key || "?", ""];
  return `<span class="mem-badge ${cls}"${title ? ` title="${escapeHtml(title)}"` : ""}>${escapeHtml(label)}</span>`;
}

function worldAge(epoch) {
  if (!epoch) return "";
  const s = Math.max(0, Date.now() / 1000 - epoch);
  if (s < 90) return "gerade eben";
  if (s < 5400) return `vor ${Math.round(s / 60)} Min.`;
  if (s < 129600) return `vor ${Math.round(s / 3600)} Std.`;
  return `vor ${Math.round(s / 86400)} Tagen`;
}

function worldBtn(act, id, label, title, cls = "") {
  return `<button class="care-btn world-btn${cls ? " " + cls : ""}" data-act="${act}" data-id="${escapeHtml(id)}" title="${escapeHtml(title)}">${label}</button>`;
}

function worldSensorsHtml(d) {
  const rows = d.sensors.map((s) => {
    const r = s.reading || {};
    const ok = r.quality && r.quality !== "failed";
    const value = ok ? `<b>${escapeHtml(String(r.rendered ?? ""))}</b>${r.quality === "partial" ? ` <span class="muted">(teilweise)</span>` : ""}`
                     : `<span class="muted">${r.quality === "failed" ? escapeHtml(r.detail || "Lesefehler") : "noch nicht gelesen"}</span>`;
    const commit = r.commit === "uncommitted" ? "außerhalb jedes Commits geändert" : (r.commit ? `seit ${escapeHtml(r.commit)}` : "");
    const when = ok ? `<div class="muted">${[worldAge(r.time), escapeHtml(r.source || ""), commit].filter(Boolean).join(" · ")}</div>` : "";
    const g = s.governed;
    const dry = g == null ? `<span class="muted">—</span>`
      : g.count === 0 ? `<span class="muted">regiert keine Fakten</span>`
      : `<details><summary>regiert ${g.count} · <b>${g.differs}</b> abweichend</summary>${g.facts.length
          ? g.facts.map((f) => `<div class="world-fact">≠ ${escapeHtml(`${f.subject} ${f.predicate} ${f.object}`)}${f.valid_from ? ` <span class="mem-when">${memDate(f.valid_from)}</span>` : ""}</div>`).join("")
          : `<div class="muted">keiner weicht ab</div>`}</details>`;
    const act = !d.writable ? "" : s.acceptance === "accepted"
      ? worldBtn("revoke", s.id, "zurücknehmen", "Der Sensor wird dann nur noch gelesen, nie geschrieben", "secondary")
      : worldBtn("accept", s.id, "annehmen", g && g.differs
          ? `Annehmen: der Sensor schreibt dann, was er liest, und schließt ${g.differs} abweichende Fakten (sie bleiben als Geschichte)`
          : "Annehmen: der Sensor schreibt dann, was er liest");
    return `<tr><td><code>${escapeHtml(s.id)}</code><div class="muted">${escapeHtml(s.label)} · ${escapeHtml(s.type)} ${escapeHtml(s.target || "")}${s.slow ? " · langsam" : ""}</div></td>
      <td>${value}${when}</td><td>${worldBadge(WORLD_STATUS, s.acceptance)}</td><td>${dry}</td><td class="world-act">${act}</td></tr>`;
  }).join("");
  return `<h3>Sensoren und Variablen <span class="muted">· ${d.sensors.length}</span></h3>
    <p class="muted">Ein Sensor liest einen Wert aus der Umgebung. Er schreibt ihn ins Gedächtnis und schließt die Erinnerungen, die etwas anderes behaupten, erst, wenn ein Mensch seinen Probelauf annimmt.</p>
    <table class="eval-table world-table"><thead><tr><th>Sensor</th><th>Wert</th><th>Status</th><th>Probelauf</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
}

function worldLawsHtml(d) {
  if (!d.laws.length) return `<h3>Gesetze</h3><p class="muted">Keine — <code>[[world.laws]]</code> in openwiki.toml deklariert sie, <code>owiki world propose</code> schlägt welche aus der Git-Geschichte vor.</p>`;
  const rows = d.laws.map((l) => {
    const res = l.last_result ? worldBadge(WORLD_RESULT, l.last_result, l.detail || "") : `<span class="muted">noch nicht geprüft</span>`;
    const trust = l.health && l.health !== "ok" ? `<div class="muted">nicht vertrauenswürdig: ${escapeHtml(l.health)}</div>` : "";
    let act = "";
    if (d.writable && (!l.health || l.health === "ok")) {
      if (l.status === "accepted") act = worldBtn("revoke", l.id, "zurücknehmen", "Das Gesetz wird dann nur noch geprüft, es meldet nichts", "secondary");
      else if (l.status === "proposed" || l.status === "changed")
        act = worldBtn("accept", l.id, "annehmen", "Annehmen: ein Verstoß wird dann zum Ereignis")
            + (l.origin !== "manifest" ? worldBtn("reject", l.id, "ablehnen", "Ablehnen: wird nicht wieder vorgeschlagen", "secondary") : "");
    }
    return `<tr><td><code>${escapeHtml(l.id)}</code><div class="muted">${escapeHtml(l.text || "")}</div>${trust}</td>
      <td><code>${escapeHtml(l.check || "")}</code></td><td>${escapeHtml(WORLD_ORIGIN[l.origin] || l.origin || "")}</td>
      <td>${worldBadge(WORLD_STATUS, l.status)}</td><td>${res}${l.last_checked ? `<div class="muted">${worldAge(l.last_checked)}</div>` : ""}</td>
      <td class="world-act">${act}</td></tr>`;
  }).join("");
  return `<h3>Gesetze <span class="muted">· ${d.laws.length}</span></h3>
    <p class="muted">Regeln über die Variablen. Jedes muss an einem eingepflanzten Verstoß scheitern, bevor es zählt, und meldet erst, wenn ein Mensch es annimmt.</p>
    <table class="eval-table world-table"><thead><tr><th>Gesetz</th><th>Prüfung</th><th>Herkunft</th><th>Status</th><th>Ergebnis</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
}

function worldEventsHtml(d) {
  const open = d.events.filter((e) => e.resolved_at == null);
  const done = d.events.filter((e) => e.resolved_at != null);
  const row = (e, act) => `<div class="care-row" data-id="${escapeHtml(e.id)}"><span class="care-fact">${worldBadge(Object.fromEntries(Object.entries(CARE_EVENT).map(([k, v]) => [k, [v[0], "kind"]])), e.kind, (CARE_EVENT[e.kind] || ["", ""])[1])} ${escapeHtml(e.detail || "")} <span class="mem-when">${memDate(e.at)}</span>${e.resolved_at ? ` <span class="muted">— erledigt ${memDate(e.resolved_at)}: ${escapeHtml(e.resolution || "")}</span>` : ""}</span>
    <span class="care-act">${act}</span></div>`;
  const openHtml = open.length
    ? `<div class="care-list">${open.map((e) => row(e, d.writable ? worldBtn("resolve", e.id, "erledigt", "als erledigt markieren — es bleibt als Geschichte") : "")).join("")}</div>`
    : `<p class="muted">Keine offenen Ereignisse.</p>`;
  const doneHtml = done.length
    ? `<details${worldState.showResolved ? " open" : ""} id="world-done"><summary>${done.length} erledigte</summary><div class="care-list">${done.map((e) => row(e, "")).join("")}</div></details>` : "";
  return `<h3>Ereignisse <span class="muted">· ${open.length} offen</span></h3>${openHtml}${doneHtml}`;
}

function worldHtml(d) {
  const accepted = d.sensors.filter((s) => s.acceptance === "accepted").length;
  const lawsAccepted = d.laws.filter((l) => l.status === "accepted").length;
  const open = d.events.filter((e) => e.resolved_at == null).length;
  const chips = [
    `<span class="mem-chip">Umgebungen <b>${d.environments.length}</b></span>`,
    `<span class="mem-chip">Sensoren <b>${d.sensors.length}</b> · angenommen <b>${accepted}</b></span>`,
    `<span class="mem-chip">Gesetze <b>${d.laws.length}</b> · angenommen <b>${lawsAccepted}</b></span>`,
    `<span class="mem-chip">offene Ereignisse <b>${open}</b></span>`,
    `<span class="mem-chip" title="[world] slice in openwiki.toml: der Weltausschnitt im Gedächtniskontext jeder Anfrage">Weltausschnitt <b>${d.slice ? "an" : "aus"}</b></span>`].join("");
  const envs = d.environments.map((e) => `<div><b>${escapeHtml(e.name)}</b> <span class="muted">${escapeHtml(e.kind)} · ${escapeHtml(e.where || "")}</span></div>`).join("");
  const problems = d.problems.length ? `<div class="world-problems">${d.problems.map((x) => `<div>⚠ ${escapeHtml(x)}</div>`).join("")}</div>` : "";
  const builtins = `<details><summary>Eingebaute Variablen · ${d.builtins.length}</summary><p class="muted">Ohne Annahme gelesen — sie schreiben keinen Fakt; Gesetze und die Übergabe lesen sie.</p>${d.builtins.map((b) => `<div><code>${escapeHtml(b.name)}</code> <span class="muted">${escapeHtml(b.description)}</span></div>`).join("")}</details>`;
  const note = d.writable ? "" : `<p class="muted">Nur lesend — der Server läuft mit <code>--dry-run</code>.</p>`;
  return `<div class="mem-head"><strong>Welt</strong>
      <button class="care-btn secondary" id="world-read" title="die schnellen Sensoren jetzt lesen (langsame wie pytest nur beim Beobachten)">jetzt lesen</button></div>
    <p class="muted">Was die Sensoren lesen, welche Regeln darüber gelten und was das Weltmodell bemerkt hat${d.read ? " — gerade gelesen, nirgends gespeichert" : " — die zuletzt gespeicherten Messwerte"}. Vorhersagen (C3) und Zwillinge (C2.13) kommen hinzu.</p>
    <div class="mem-chips">${chips}</div>${envs}${problems}${note}
    ${worldEventsHtml(d)}${worldSensorsHtml(d)}${worldLawsHtml(d)}${builtins}`;
}

async function renderWorld(read = false) {
  const content = $("#content");
  content.innerHTML = `<p class="muted">Wird geladen…</p>`;
  let d;
  try {
    d = await getJSON("/api/world" + (read ? "?read=1" : ""));
  } catch (e) {
    content.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (state.tab !== "world") return;           // switched away meanwhile
  if (!d.enabled) {
    content.innerHTML = `<div class="mem-head"><strong>Welt</strong></div><p class="muted">${escapeHtml(d.reason || "Das Weltmodell ist aus.")}</p>`;
    return;
  }
  content.innerHTML = worldHtml(d);
  wireWorld();
}

function wireWorld() {
  const content = $("#content");
  $("#world-read")?.addEventListener("click", () => renderWorld(true));
  $("#world-done")?.addEventListener("toggle", (e) => { worldState.showResolved = e.target.open; });
  content.querySelectorAll(".world-btn[data-act]").forEach((btn) => btn.addEventListener("click", async () => {
    const { act, id } = btn.dataset;
    if (act === "accept" && btn.title && !confirm(`${btn.title}. Fortfahren?`)) return;
    btn.disabled = true;
    try {
      const d = await postJSON("/api/world/act", { action: act, ids: [id] });
      const queued = (d.queued || []).length;
      btn.closest("td, .care-act").innerHTML = `<span class="mem-badge in">${queued ? `eingereiht${d.folding ? "" : " · beim nächsten Schreibdurchlauf"}` : "erledigt"}</span>`;
      clearTimeout(worldState.timer);
      worldState.timer = setTimeout(() => { if (state.tab === "world") renderWorld(); }, queued && d.folding ? 9000 : 600);
    } catch (e) {
      btn.disabled = false;
      alert(`Fehler: ${e.message}`);
    }
  }));
}

// -- System / observability tab ---------------------------------------------

function fmtMs(ms) {
  if (ms == null) return "";
  return ms >= 1000 ? (ms / 1000).toFixed(2) + " s" : Math.round(ms) + " ms";
}
function startMetricsPoll(fn) { stopMetricsPoll(); state.metricsTimer = setInterval(fn, 2000); }
function stopMetricsPoll() { if (state.metricsTimer) { clearInterval(state.metricsTimer); state.metricsTimer = 0; } }

const KIND_LABEL = { chat: "Chat-Modell", embed: "Embeddings", http: "API-Anfragen" };

function renderMetrics(data) {
  const sum = data.summary || {};
  const kinds = Object.keys(sum);
  const cards = kinds.length ? kinds.map((k) => {
    const s = sum[k];
    const tok = (s.eval_tokens || s.prompt_tokens)
      ? `<div class="m-row"><span>Tokens</span><b>${s.prompt_tokens} ein / ${s.eval_tokens} aus</b></div>` : "";
    return `<div class="m-card"><div class="m-card-h">${KIND_LABEL[k] || k}</div>
      <div class="m-row"><span>Aufrufe</span><b>${s.count}</b></div>
      <div class="m-row"><span>p50 / p95</span><b>${fmtMs(s.p50_ms)} / ${fmtMs(s.p95_ms)}</b></div>
      <div class="m-row"><span>Gesamtzeit</span><b>${fmtMs(s.total_ms)}</b></div>${tok}</div>`;
  }).join("") : `<p class="muted">Noch keine Aktivität — stelle dem Agenten eine Frage oder durchsuche das Wiki.</p>`;
  const rows = (data.events || []).map((e) => {
    const tps = e.tokens_per_sec ? `${e.tokens_per_sec} tok/s` : "";
    let tok = "";
    if (e.eval_tokens != null) tok = `${e.prompt_tokens ?? 0} / ${e.eval_tokens}`;
    else if (e.prompt_tokens != null) tok = `${e.prompt_tokens} / –`;
    const when = new Date(e.t * 1000).toLocaleTimeString();
    return `<tr><td class="num">${when}</td><td><span class="m-kind ${e.kind}">${e.kind}</span></td>
      <td class="m-name">${escapeHtml(e.name)}</td><td class="num">${fmtMs(e.duration_ms)}</td>
      <td class="num">${tok}</td><td class="num">${tps}</td></tr>`;
  }).join("");
  return `<div class="m-head"><strong>System &amp; Observability</strong>
      <span class="muted">Live-Telemetrie · ${data.total_events || 0} Ereignisse im Puffer · alle 2 s aktualisiert</span></div>
    <div class="m-cards">${cards}</div>
    <h3 class="m-h3">Letzte Ereignisse</h3>
    <table class="m-table"><thead><tr><th>Zeit</th><th>Art</th><th>Name</th><th>Dauer</th><th>Tokens (ein/aus)</th><th>Rate</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="6" class="muted">—</td></tr>`}</tbody></table>`;
}

// The saved run log (track O, O.3): hooks, workers, scheduled and write runs of this project, kept beyond their
// processes — the live telemetry above only covers the server's own process.
const RUN_NOTES = { chars: "Zeichen", facts: "Fakten", skipped: "übersprungen", windows: "Fenster", failed: "fehlgeschlagen",
  folded: "eingearbeitet", forgotten: "vergessen", themes: "Themen", spawned: "Worker gestartet", lock_s: "Sperre (s)" };

function fmtSec(s) { return s == null ? "" : fmtMs(s * 1000); }

function renderRuns(r) {
  if (!r || !r.available) {
    return `<h3 class="m-h3">Gespeicherte Läufe</h3><p class="muted">Kein Projekt — der Lauf-Log
      (<code>.openwiki/runs.jsonl</code>) gehört zu einem Projekt.</p>`;
  }
  const sum = (r.summary || []).map((s) => {
    const last = s.last || {};
    const ok = last.outcome === "ok";
    return `<tr><td class="m-name">${escapeHtml(s.name)}</td><td class="num">${s.count}</td>
      <td class="num">${fmtSec(s.p50_s)}</td><td class="num">${fmtSec(s.p95_s)}</td>
      <td class="num">${s.failures || ""}</td>
      <td class="num">${s.calls ? `${s.calls} · ${(s.eval_tokens || 0).toLocaleString()} tok` : ""}</td>
      <td class="num">${new Date(last.t * 1000).toLocaleString()}</td>
      <td class="${ok ? "" : "m-bad"}">${escapeHtml(last.outcome || "")}</td></tr>`;
  }).join("");
  const recent = (r.recent || []).map((x) => {
    const notes = Object.entries(x.notes || {}).map(([k, v]) => `${RUN_NOTES[k] || k}: ${v === true ? "ja" : v}`).join(" · ");
    const llm = x.llm ? `${x.llm.calls} Aufruf(e), ${x.llm.eval_tokens} tok` : "";
    const ok = (x.outcome || "ok") === "ok";
    return `<tr><td class="num">${new Date(x.t * 1000).toLocaleString()}</td><td class="m-name">${escapeHtml(x.name)}${x.trigger ? ` <span class="muted">(${escapeHtml(x.trigger)})</span>` : ""}</td>
      <td class="num">${fmtSec(x.duration_s)}</td><td class="${ok ? "" : "m-bad"}">${escapeHtml(x.outcome || "ok")}</td>
      <td class="num">${llm}</td><td class="muted">${escapeHtml(notes)}</td></tr>`;
  }).join("");
  return `<h3 class="m-h3">Gespeicherte Läufe <span class="muted">· letzte ${r.days} Tage · ${r.total} Läufe ·
      <code title="${escapeHtml(r.path)}">.openwiki/runs.jsonl</code></span></h3>
    <div class="m-scroll"><table class="m-table"><thead><tr><th>Lauf</th><th>Anzahl</th><th>p50</th><th>p95</th>
      <th>Fehler</th><th>Modell</th><th>Zuletzt</th><th>Ergebnis</th></tr></thead>
    <tbody>${sum || `<tr><td colspan="8" class="muted">Noch keine Läufe aufgezeichnet — Hooks, Worker, <code>sleep</code>
      und Schreibläufe tragen sich hier ein.</td></tr>`}</tbody></table></div>
    ${recent ? `<details class="m-details"><summary>Letzte Läufe</summary>
    <div class="m-scroll"><table class="m-table"><thead><tr><th>Zeit</th><th>Lauf</th><th>Dauer</th><th>Ergebnis</th>
      <th>Modell</th><th>Notizen</th></tr></thead>
    <tbody>${recent}</tbody></table></div></details>` : ""}`;
}

async function renderSystem() {
  const content = $("#content");
  content.innerHTML = `<div id="sys"><p class="muted">Wird geladen…</p></div>`;
  const draw = async () => {
    let data, runs = null;
    try {
      [data, runs] = await Promise.all([getJSON("/api/metrics?limit=60"),
                                        getJSON("/api/runs?days=7").catch(() => null)]);
    } catch (e) {
      const sys = $("#sys");
      if (sys) sys.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
      return;
    }
    const sys = $("#sys");
    if (!sys) return;                              // the tab was switched away mid-fetch
    const open = !!sys.querySelector("details.m-details[open]");
    sys.innerHTML = renderMetrics(data) + renderRuns(runs);
    if (open) sys.querySelector("details.m-details")?.setAttribute("open", "");   // keep it open across polls
  };
  await draw();
  startMetricsPoll(draw);
}

// -- Analyse tab: world-model (graph↔semantic) coupling ---------------------

// Edge kinds on the semantic map, with a fixed colour + label. references/relation
// (the non-semantic "reach" edges) are shown by default; the bulkier / redundant ones
// (similar, shared-entity, structural) are opt-in toggles.
const AN_KINDS = [
  { key: "references",    label: "REFERENCES",    color: "#ffa94d", on: true },
  { key: "relation",      label: "RELATED_TO",    color: "#da77f2", on: true },
  { key: "co_changed",    label: "CO_CHANGED",    color: "#5c940d", on: true },   // git co-changes (code corpora, v0.112)
  { key: "shared_entity", label: "shared-entity", color: "#adb5bd", on: false },
  { key: "similar",       label: "SIMILAR_TO",    color: "#4dabf7", on: false },
  { key: "child_of",      label: "CHILD_OF",      color: "#63e6be", on: false },
  { key: "next",          label: "NEXT",          color: "#82c91e", on: false },
];
const AN_LABEL = Object.fromEntries(AN_KINDS.map((k) => [k.key, k.label]));
const analyse = { data: null, colorMap: {}, show: {}, colorByTheme: true };
AN_KINDS.forEach((k) => (analyse.show[k.key] = k.on));

function analyseUnavailable(data) {
  const why = data.reason === "no_index"
    ? `Kein Suchindex geladen — starte den Server mit <code>-i/--index</code> (oder baue ihn mit <code>openwiki index</code>).`
    : `Kein Wissensgraph geladen — starte den Server mit <code>--graph</code> (oder baue ihn mit <code>openwiki graph-build</code>).`;
  return `<div class="an-head"><strong>Weltmodell-Analyse</strong></div><p class="muted">${why}</p>`;
}

function analyseMetrics(c) {
  const prof = c.edge_profile || {}, ov = c.neighbor_overlap || {};
  const order = ["similar", "references", "shared_entity", "relation", "co_changed", "child_of", "next"];
  const rows = order.map((k) => {
    const p = prof[k] || {};
    const ovs = ov[k] == null ? "—" : ov[k].toFixed(2);
    if (!p.n) return `<tr class="an-dim"><td>${AN_LABEL[k]}</td><td class="num">0</td>
      <td class="num">—</td><td class="num">—</td><td class="num">${ovs}</td></tr>`;
    const lift = (p.lift >= 0 ? "+" : "") + p.lift.toFixed(3);
    return `<tr><td>${AN_LABEL[k]}</td><td class="num">${p.n}</td>
      <td class="num">${p.mean.toFixed(3)}</td><td class="num">${lift}</td><td class="num">${ovs}</td></tr>`;
  }).join("");
  const nul = prof._null || {};
  const coh = c.community_coherence || {};
  const cohLine = coh.available
    ? `Silhouette <b>${coh.silhouette >= 0 ? "+" : ""}${coh.silhouette.toFixed(3)}</b> · ARI vs. k-means <b>${coh.ari >= 0 ? "+" : ""}${coh.ari.toFixed(3)}</b> <span class="muted">(${coh.communities} Communities)</span>`
    : `<span class="muted">n/a — ${escapeHtml(coh.reason || "nicht verfügbar")}</span>`;
  const r = c.graph_reach || {};
  let headline;
  if (r.non_semantic_fraction == null) {
    headline = `<p class="muted">Keine Nicht-Ähnlichkeitskanten (REFERENCES/shared-entity/RELATED_TO/CO_CHANGED) —
      baue Entitäten/Relationen (<code>graph-build --relations</code>) für die Reichweiten-Kennzahl.</p>`;
  } else {
    headline = `<div class="an-big">${Math.round(r.non_semantic_fraction * 100)}%</div>
      <p>der <b>${r.pairs}</b> Nicht-Ähnlichkeitsverbindungen des Graphen verknüpfen Seiten, die der
      Embedder <b>nicht</b> als Nachbarn einstufen würde (Cosinus ≤ Median eines Zufallspaars,
      ${r.null_median.toFixed(3)}). → so viel Struktur kodiert der Graph, die reine Ähnlichkeit verpasst.</p>`;
  }
  return `<div class="an-metrics">
    <div class="an-panel">
      <h3>Kanten im semantischen Raum</h3>
      <table class="m-table an-tbl"><thead><tr><th>Kantentyp</th><th class="num">n</th>
        <th class="num">Cos(⌀)</th><th class="num">vs. Null</th><th class="num">kNN-Overlap</th></tr></thead>
        <tbody>${rows}</tbody></table>
      <p class="muted an-note">Zufallspaar-Cosinus ≈ ${(nul.mean || 0).toFixed(3)} · SIMILAR_TO ist der Anker
        (Cosinus-abgeleitet); der Abstand nach unten ist die nicht-semantische Reichweite eines Kantentyps.</p>
      <div class="an-coh">Community-Kohärenz: ${cohLine}</div>
    </div>
    <div class="an-panel an-headline">
      <h3>Graph-Reichweite</h3>${headline}
    </div>
  </div>`;
}

function analyseControls(data) {
  const toggles = AN_KINDS.map((k) => {
    const n = (data.edges[k.key] || []).length;
    return `<label class="an-tog"><input type="checkbox" data-edge="${k.key}"
      ${analyse.show[k.key] ? "checked" : ""} ${n ? "" : "disabled"}>
      <span class="an-sw" style="background:${k.color}"></span>${k.label}
      <span class="muted">(${n})</span></label>`;
  }).join("");
  const legend = (data.communities || []).map((cm) =>
    `<span class="an-leg"><span class="an-sw" style="background:${analyse.colorMap[cm.id]}"></span>${escapeHtml(cm.label || ("#" + cm.id))}</span>`
  ).join("");
  const themeTog = (data.communities || []).length
    ? `<label class="an-tog"><input type="checkbox" id="an-theme" ${analyse.colorByTheme ? "checked" : ""}>
        Themenfarben</label>` : "";
  return `<div class="an-controls">
      <div class="an-toggles">${toggles}</div>
      ${themeTog}
    </div>
    <div class="an-legend">${legend}</div>`;
}

function analyseMapControls(data) {
  const actual = (data.projection.method || "").toLowerCase();
  const projBtns = ["pca", "umap"].map((m) =>
    `<button class="an-proj${actual === m ? " active" : ""}" data-method="${m}">${m.toUpperCase()}</button>`).join("");
  const focusSel = (data.communities || []).length
    ? `<label class="an-focus-l">Fokus <select id="an-focus"><option value="">alle Themen</option>` +
      data.communities.map((c) =>
        `<option value="${c.id}"${String(analyse.focus) === String(c.id) ? " selected" : ""}>${escapeHtml(c.label || ("#" + c.id))}</option>`).join("") +
      `</select></label>` : "";
  return `<div class="an-mapctl"><span class="an-projtog">Projektion: ${projBtns}</span>${focusSel}</div>`;
}

function analyseLayout(data) {
  return `<div class="an-head"><strong>Weltmodell-Analyse</strong>
      <span class="muted">Graph ↔ semantischer Raum · ${data.projection.points.length} Seiten ·
      Projektion: ${data.projection.method.toUpperCase()}</span></div>
    ${analyseMetrics(data.coupling)}
    <h3 class="an-maph">Semantische Karte <span class="muted">— Seiten im Embedding-Raum, Graphkanten überlagert</span></h3>
    ${analyseMapControls(data)}
    ${analyseControls(data)}
    <div id="an-map" class="an-map"></div>`;
}

function anPointColor(community) {
  if (analyse.colorByTheme && community != null && analyse.colorMap[community]) return analyse.colorMap[community];
  return "#4dabf7";
}

function drawSemanticMap() {
  const host = $("#an-map");
  if (!host || !analyse.data) return;
  const data = analyse.data, pad = 26;
  const pts = data.projection.points;
  const focus = analyse.focus;   // "" = all; else a community id to isolate
  const inFocus = (p) => !focus || String(p.community) === String(focus);
  const svg = svgEl("svg", { viewBox: `0 0 ${GW} ${GH}`, class: "an-svg" });
  const px = (x) => pad + x * (GW - 2 * pad);
  const py = (y) => pad + (1 - y) * (GH - 2 * pad);   // flip: y up
  const at = {};
  pts.forEach((p) => (at[p.slug] = p));
  // edges first (under the points), only the toggled kinds
  AN_KINDS.forEach((k) => {
    if (!analyse.show[k.key]) return;
    (data.edges[k.key] || []).forEach(([a, b]) => {
      const pa = at[a], pb = at[b];
      if (!pa || !pb) return;
      const dim = focus && !(inFocus(pa) && inFocus(pb));
      svg.appendChild(svgEl("line", {
        x1: px(pa.x), y1: py(pa.y), x2: px(pb.x), y2: py(pb.y),
        stroke: k.color, "stroke-width": 1, "stroke-opacity": dim ? 0.05 : 0.35,
      }));
    });
  });
  // points on top
  pts.forEach((p) => {
    const c = svgEl("circle", {
      cx: px(p.x), cy: py(p.y), r: 5, fill: anPointColor(p.community),
      stroke: "#1b1e24", "stroke-width": 1, class: "an-node", "data-slug": p.slug,
      opacity: inFocus(p) ? 1 : 0.12,
    });
    const t = svgEl("title", {});
    t.textContent = p.title + (p.community != null ? "  ·  Community " + p.community : "");
    c.appendChild(t);
    svg.appendChild(c);
  });
  svg.addEventListener("click", (e) => {
    const slug = e.target && e.target.getAttribute && e.target.getAttribute("data-slug");
    if (slug) loadPage(slug);
  });
  host.innerHTML = "";
  host.appendChild(svg);
}

function wireAnalyse() {
  document.querySelectorAll('#an-view input[data-edge]').forEach((cb) =>
    cb.addEventListener("change", () => { analyse.show[cb.dataset.edge] = cb.checked; drawSemanticMap(); }));
  const theme = $("#an-theme");
  if (theme) theme.addEventListener("change", () => { analyse.colorByTheme = theme.checked; drawSemanticMap(); });
  // U11: projection (PCA/UMAP) refetches; community focus is a client-side redraw
  document.querySelectorAll('#an-view .an-proj').forEach((b) =>
    b.addEventListener("click", () => { analyse.method = b.dataset.method; renderCoupling(); }));
  const focus = $("#an-focus");
  if (focus) focus.addEventListener("change", () => { analyse.focus = focus.value; drawSemanticMap(); });
}

const AN_VIEWS = [
  { key: "coupling", label: "Kopplung" },
  { key: "gaps", label: "Lücken" },
  { key: "memory", label: "Dynamik" },
];

function renderAnalyse() {
  const content = $("#content");
  if (!analyse.view) analyse.view = "coupling";
  content.innerHTML =
    `<div class="an-subtabs">` +
    AN_VIEWS.map((v) => `<button class="an-subtab" data-view="${v.key}">${v.label}</button>`).join("") +
    `</div><div id="an-view"><p class="muted">Wird geladen…</p></div>`;
  document.querySelectorAll(".an-subtab").forEach((b) =>
    b.addEventListener("click", () => { analyse.view = b.dataset.view; renderAnalyseView(); }));
  renderAnalyseView();
}

function renderAnalyseView() {
  document.querySelectorAll(".an-subtab").forEach((b) => b.classList.toggle("active", b.dataset.view === analyse.view));
  if (analyse.view === "gaps") return renderGaps();
  if (analyse.view === "memory") return renderDynamics();
  return renderCoupling();
}

async function renderCoupling() {
  const host = $("#an-view");
  host.innerHTML = `<p class="muted">Kopplung wird berechnet…</p>`;
  let data;
  try {
    data = await getJSON("/api/analyze?method=" + (analyse.method || "auto"));
  } catch (e) {
    if ($("#an-view")) $("#an-view").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (!$("#an-view") || analyse.view !== "coupling") return;   // switched away mid-fetch
  if (!data.available) { $("#an-view").innerHTML = analyseUnavailable(data); return; }
  analyse.data = data;
  analyse.colorMap = {};
  (data.communities || []).forEach((cm) => (analyse.colorMap[cm.id] = COMMUNITY_PALETTE[cm.id % COMMUNITY_PALETTE.length]));
  analyse.colorByTheme = (data.communities || []).length > 0;
  $("#an-view").innerHTML = analyseLayout(data);
  wireAnalyse();
  drawSemanticMap();
}

// -- Analyse · Lücken (P3 gap-mining) ---------------------------------------

function gapPage(slug, title) {
  return `<button class="gap-page" data-slug="${escapeHtml(slug)}" title="Seite öffnen">${escapeHtml(title || slug)}</button>`;
}

function gapsLayout(d) {
  const rows = (arr, fn) => (arr && arr.length ? arr.map(fn).join("") : `<p class="muted">keine</p>`);
  const links = rows(d.link_candidates, (c) =>
    `<div class="gap-row"><span class="gap-metric">${c.shared_entities} geteilt · cos ${c.cosine.toFixed(2)}</span>` +
    `${gapPage(c.a, c.a_title)} <span class="muted">↔</span> ${gapPage(c.b, c.b_title)}</div>`);
  const red = (d.redundant_pages && d.redundant_pages.length)
    ? d.redundant_pages.map((c) =>
        `<div class="gap-row"><span class="gap-metric">cos ${c.cosine.toFixed(3)}</span>` +
        `${gapPage(c.a, c.a_title)} <span class="muted">↔</span> ${gapPage(c.b, c.b_title)}</div>`).join("")
    : `<p class="muted">keine über dem Schwellwert</p>`;
  const iso = d.isolated_pages || {};
  const outliers = rows(iso.semantic_outliers, (p) =>
    `<div class="gap-row"><span class="gap-metric">nn-cos ${p.nn_cosine.toFixed(3)}</span> ${gapPage(p.slug, p.title)}</div>`);
  const orphans = rows(iso.structural_orphans, (o) => `<div class="gap-row">${gapPage(o.slug, o.title)}</div>`);
  const ents = rows(d.entity_merge_candidates, (e) =>
    `<div class="gap-row"><span class="gap-metric">sim ${e.similarity.toFixed(2)} · ${escapeHtml(e.type)}</span>` +
    `<b>${escapeHtml(e.a)}</b> <span class="muted">≈</span> <b>${escapeHtml(e.b)}</b></div>`);
  return `<div class="an-head"><strong>Lücken &amp; Hygiene</strong> ` +
    `<span class="muted">— umsetzbare Verbesserungsvorschläge (nur lesend)</span></div>` +
    `<div class="gap-panel"><h3>Fehlende Querverweise <span class="muted">(teilen Begriffe, zitieren sich aber nicht)</span></h3>${links}</div>` +
    `<div class="gap-panel"><h3>Beinahe-Duplikate <span class="muted">(sehr ähnliche Einbettungen)</span></h3>${red}</div>` +
    `<div class="gap-panel"><h3>Isolierte Seiten</h3>` +
    `<div class="muted an-note">semantische Ausreißer (nächster Nachbar ist fern):</div>${outliers}` +
    `<div class="muted an-note">strukturelle Waisen (keine Ähnlich-/Verweis-/Begriffskante):</div>${orphans}</div>` +
    `<div class="gap-panel"><h3>Zusammenführbare Begriffe <span class="muted">(gleicher Typ, ähnliche Namen — Kandidaten für <code>--resolve-entities</code>)</span></h3>${ents}</div>`;
}

async function renderGaps() {
  const host = $("#an-view");
  host.innerHTML = `<p class="muted">Lücken werden ermittelt…</p>`;
  let d;
  try {
    d = await getJSON("/api/analyze/gaps");
  } catch (e) {
    if ($("#an-view")) $("#an-view").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (!$("#an-view") || analyse.view !== "gaps") return;
  if (!d.available) { $("#an-view").innerHTML = analyseUnavailable(d); return; }
  $("#an-view").innerHTML = gapsLayout(d);
  document.querySelectorAll("#an-view .gap-page").forEach((el) =>
    el.addEventListener("click", () => loadPage(el.dataset.slug)));
}

// -- Analyse · Dynamik (P4 memory-tier dynamics) ----------------------------

function dynamicsLayout(d) {
  const c = d.counts, rev = d.revision, con = d.consolidation, t = d.temperature, b = d.breadth;
  const total = (t.hot + t.warm + t.cold) || 1;
  const seg = (n, cls) => n ? `<span class="temp-seg ${cls}" style="width:${(100 * n / total).toFixed(1)}%" title="${n}"></span>` : "";
  const tops = (b.top_predicates || []).map((p) => `${escapeHtml(p.predicate)}×${p.count}`).join(", ");
  const peak = Math.max(1, ...(d.growth || []).map((g) => g.facts));
  const growth = (d.growth || []).map((g) =>
    `<div class="gap-row"><span class="gap-metric" title="${escapeHtml(g.session_id)}">${g.date ? memDate(g.date) + " · " : ""}${escapeHtml(g.session_id.length > 24 ? g.session_id.slice(0, 12) + "…" : g.session_id)}</span>` +
    `<span class="grow-bar" style="width:${Math.max(4, Math.round(140 * g.facts / peak))}px"></span> ${g.facts}</div>`).join("") ||
    `<p class="muted">—</p>`;
  return `<div class="an-head"><strong>Gedächtnis-Dynamik</strong> ` +
    `<span class="muted">— ${c.sessions} Sitzungen · ${c.current} aktuelle Fakten (${c.superseded} überholt) · ${c.themes} Themen</span></div>` +
    `<div class="an-metrics">` +
    `<div class="an-panel"><h3>Revision & Konsolidierung</h3>` +
    `<div class="m-row"><span>Überschrieben (superseded)</span><b>${(rev.revision_rate * 100).toFixed(0)}% · ${rev.superseded}</b></div>` +
    `<div class="m-row"><span>In Themen konsolidiert</span><b>${(con.coverage * 100).toFixed(0)}% · ⌀ ${con.avg_theme_size}/Thema</b></div>` +
    `<div class="m-row"><span>Themengrößen</span><b>${con.theme_sizes.min}–${con.theme_sizes.max}</b></div></div>` +
    `<div class="an-panel"><h3>Temperatur <span class="muted">(heiß = jung/oft bestätigt)</span></h3>` +
    `<div class="temp-bar">${seg(t.hot, "hot")}${seg(t.warm, "warm")}${seg(t.cold, "cold")}</div>` +
    `<div class="muted an-note">${t.hot} heiß · ${t.warm} warm · ${t.cold} kalt · Halbwertszeit ${t.half_life_days}d</div>` +
    `<div class="m-row"><span>⌀ Konfidenz</span><b>${t.mean_confidence}</b></div>` +
    `<div class="m-row"><span>Wiederbestätigt (&gt;1)</span><b>${(t.reaffirmed_fraction * 100).toFixed(0)}%</b></div></div></div>` +
    `<div class="gap-panel"><h3>Breite</h3><div class="muted">${b.distinct_subjects} Subjekte · ${b.distinct_predicates} Prädikate` +
    `${tops ? " · top: " + tops : ""}</div></div>` +
    memOverTimePanel(d.over_time) +
    `<details class="gap-panel"><summary><b>Wachstum je Sitzung</b> <span class="muted">(Fakten je Sitzung, älteste zuerst)</span></summary>${growth}</details>`;
}

// -- Analyse · Dynamik · memory over time (Direction K, M5) -----------------
// Per day (per week over a long span): facts learned above the line, facts that stopped being current below it —
// closed (the world changed), retracted (corrected), forgotten — and the current facts as a line (right axis).
// The days are when things were said (a backfilled day keeps its date), not when they were recorded.

const OT_CAUSES = [["closed", "geschlossen", "die Welt hat sich geändert (Gültigkeit beendet)"],
                   ["retracted", "zurückgezogen", "korrigiert — war nie wahr"],
                   ["forgotten", "vergessen", "vom Schlaf-Durchlauf archiviert"]];

function memOverTimePanel(ot) {
  if (!ot || !(ot.periods || []).length) return "";
  const t = ot.totals, unit = ot.bucket === "week" ? "Woche" : "Tag";
  return `<div class="gap-panel"><h3>Gedächtnis über die Zeit <span class="muted">(je ${unit}, nach dem Zeitpunkt, an dem es gesagt wurde)</span></h3>
    <div class="muted an-note">${t.learned} gelernt · ${t.closed} geschlossen · ${t.retracted} zurückgezogen · ${t.forgotten} vergessen
      → ${t.current} aktuell. Ein Klick auf einen ${unit} zeigt seine Fakten.</div>
    ${memOverTimeSvg(ot)}
    <div class="ot-legend"><span class="ot-key ot-learn"></span>gelernt
      ${OT_CAUSES.map(([k, l, title]) => `<span class="ot-key ot-${k}" title="${title}"></span><span title="${title}">${l}</span>`).join("")}
      <span class="ot-key ot-line"></span>aktuelle Fakten (rechte Achse)</div>
    <div id="ot-period"></div></div>`;
}

function memOverTimeSvg(ot) {
  const ps = ot.periods, n = ps.length;
  const W = 860, H = 236, L = 44, R = 50, T = 10, B = 202;      // plot box: x L…W−R, y T…B
  const up = Math.max(1, ...ps.map((p) => p.learned));
  const down = Math.max(0, ...ps.map((p) => p.closed + p.retracted + p.forgotten));
  const scale = (B - T) / (up + down), zero = T + up * scale;
  const slot = (W - L - R) / n, bw = Math.max(1, Math.min(18, slot * 0.72));
  const x = (i) => L + slot * i + (slot - bw) / 2;
  const cmax = Math.max(1, ...ps.map((p) => p.current));
  const cy = (c) => B - (c / cmax) * (B - T);
  const bars = ps.map((p, i) => {
    let s = `<rect class="ot-learn" x="${x(i).toFixed(1)}" y="${(zero - p.learned * scale).toFixed(1)}" width="${bw.toFixed(1)}" height="${(p.learned * scale).toFixed(1)}"/>`;
    let y = zero;
    for (const [k] of OT_CAUSES) {
      if (!p[k]) continue;
      s += `<rect class="ot-${k}" x="${x(i).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${(p[k] * scale).toFixed(1)}"/>`;
      y += p[k] * scale;
    }
    return s;
  }).join("");
  const line = ps.map((p, i) => `${(L + slot * (i + 0.5)).toFixed(1)},${cy(p.current).toFixed(1)}`).join(" ");
  const every = ot.bucket === "week" ? 4 : 7;
  const ticks = ps.map((p, i) => (i % every ? "" :
    `<line class="ot-tick" x1="${(L + slot * (i + 0.5)).toFixed(1)}" x2="${(L + slot * (i + 0.5)).toFixed(1)}" y1="${B}" y2="${B + 4}"/>
     <text class="ot-ax" x="${(L + slot * (i + 0.5)).toFixed(1)}" y="${B + 16}" text-anchor="middle">${p.label.slice(5)}</text>`)).join("");
  const hits = ps.map((p, i) => `<rect class="ot-hit" data-t="${p.t}" x="${(L + slot * i).toFixed(1)}" y="${T}" width="${slot.toFixed(1)}" height="${B - T}">
    <title>${p.label}${ot.bucket === "week" ? " (Woche)" : ""} · +${p.learned} gelernt · ${p.closed} geschlossen · ${p.retracted} zurückgezogen · ${p.forgotten} vergessen · ${p.current} aktuell</title></rect>`).join("");
  return `<svg class="ot-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Gedächtnis über die Zeit">
    <line class="ot-zero" x1="${L}" x2="${W - R}" y1="${zero.toFixed(1)}" y2="${zero.toFixed(1)}"/>
    <text class="ot-ax" x="${L - 6}" y="${T + 8}" text-anchor="end">+${up}</text>
    <text class="ot-ax" x="${L - 6}" y="${(zero + 4).toFixed(1)}" text-anchor="end">0</text>
    ${down ? `<text class="ot-ax" x="${L - 6}" y="${B}" text-anchor="end">−${down}</text>` : ""}
    <text class="ot-ax ot-ax-r" x="${W - R + 6}" y="${T + 8}">${cmax}</text>
    <text class="ot-ax ot-ax-r" x="${W - R + 6}" y="${B}">0</text>
    ${bars}<polyline class="ot-cur" points="${line}"/>${ticks}${hits}</svg>`;
}

function memPeriodHtml(d) {
  const range = d.bucket === "week" ? `Woche ab ${memDate(d.start)}` : memDate(d.start);
  const group = (key, title, note) => {
    const rows = d[key] || [], total = d.counts[key];
    if (!total) return "";
    return `<h4 class="mem-h4">${title} <span class="muted">· ${total}${note ? " — " + note : ""}${total > rows.length ? ` (die ersten ${rows.length})` : ""}</span></h4>
      <div class="ot-list">${rows.map((f) => `<div class="ot-fact mem-click" data-fact="${escapeHtml(f.id)}" title="Details im Reiter Gedächtnis">
        <b>${escapeHtml(f.subject)}</b> ${escapeHtml(f.predicate)} <b>${escapeHtml(f.object)}</b>
        <span class="mem-when">${memInterval(f)}</span> ${memStatusBadge(f.status)}${memSourceBadge(f)}</div>`).join("")}</div>`;
  };
  const any = d.counts.learned + d.counts.closed + d.counts.retracted + d.counts.forgotten;
  const talk = d.bucket === "day"                // M8: the conversation of that day, in the Gedächtnis tab
    ? ` <button class="linkish" data-goto-day="${memDate(d.start)}" title="das Gespräch dieses Tages im Reiter Gedächtnis öffnen">Gespräch dieses Tages</button>` : "";
  return `<div class="ot-period-h"><span><b>${range}</b>${talk}</span> <button class="linkish" id="ot-close" title="Schließen">✕</button></div>` + (any
    ? group("learned", "Gelernt", "") + OT_CAUSES.map(([k, l, note]) => group(k, l[0].toUpperCase() + l.slice(1), note)).join("")
    : `<p class="muted">Nichts gelernt oder beendet.</p>`);
}

async function loadPeriod(t, bucket) {
  const box = $("#ot-period");
  if (!box) return;
  document.querySelectorAll(".ot-hit").forEach((r) => r.classList.toggle("sel", r.dataset.t === String(t)));
  box.innerHTML = `<p class="muted">Wird geladen…</p>`;
  try {
    box.innerHTML = memPeriodHtml(await getJSON(`/api/analyze/memory/period?start=${t}&bucket=${bucket}`));
  } catch (e) {
    box.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  }
}

function wireOverTime(ot) {
  const host = $("#an-view");
  if (!host || !ot) return;
  analyse.otBucket = ot.bucket;
  if (host.dataset.otWired) return;           // #an-view outlives the sub-views: one listener per element
  host.dataset.otWired = "1";
  host.addEventListener("click", (e) => {
    const hit = e.target.closest(".ot-hit");
    if (hit) return loadPeriod(hit.dataset.t, analyse.otBucket);
    if (e.target.closest("#ot-close")) {
      $("#ot-period").innerHTML = "";
      document.querySelectorAll(".ot-hit.sel").forEach((r) => r.classList.remove("sel"));
      return;
    }
    const fact = e.target.closest(".ot-fact[data-fact]");
    if (fact) { memState.pendingFact = fact.dataset.fact; activateTab("memory"); }   // the detail lives in Gedächtnis
    const talk = e.target.closest("[data-goto-day]");
    if (talk) { memState.pendingDay = talk.dataset.gotoDay; activateTab("memory"); }   // … and the session viewer
  });
}

async function renderDynamics() {
  const host = $("#an-view");
  host.innerHTML = `<p class="muted">Gedächtnis-Dynamik wird berechnet…</p>`;
  let d;
  try {
    d = await getJSON("/api/analyze/memory");
  } catch (e) {
    if ($("#an-view")) $("#an-view").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (!$("#an-view") || analyse.view !== "memory") return;
  if (!d.available) {
    $("#an-view").innerHTML = `<div class="an-head"><strong>Gedächtnis-Dynamik</strong></div>` +
      `<p class="muted">Kein Gedächtnis-Tier — im <b>Second-Brain-Modus</b> mit <code>openwiki remember</code> ` +
      `erfassten Sitzungen wird es gefüllt (siehe Reiter <b>Gedächtnis</b>).</p>`;
    return;
  }
  $("#an-view").innerHTML = dynamicsLayout(d);
  wireOverTime(d.over_time);
}

// -- Begriffe (entity / concept browser) ------------------------------------

const entState = { types: [], hasRelations: false, q: "", type: "", timer: 0 };

function entUnavailable(reason) {
  const msg = reason === "no_graph"
    ? `Kein Wissensgraph geladen — starte den Server mit <code>--graph</code>.`
    : `Der Graph enthält keine Begriffe — baue ihn mit <code>graph-build --entities</code> ` +
      `(kanonisch + Aliasse mit <code>--resolve-entities</code>).`;
  return `<div class="ent-head"><strong>Begriffe</strong></div><p class="muted">${msg}</p>`;
}

function entCard(e) {
  const n = (e.aliases || []).length;
  const al = n ? ` · ${n} Alias${n > 1 ? "se" : ""}` : "";
  return `<button class="ent-card" data-name="${escapeHtml(e.name)}">` +
    `<span class="ent-name">${escapeHtml(e.name)}</span>` +
    `<span class="ent-meta"><span class="ent-type">${escapeHtml(e.type)}</span> ${e.mentions}×${al}</span></button>`;
}

function renderEntList(data) {
  const list = $("#ent-list");
  if (!list) return;
  const items = data.entities || [];
  list.innerHTML = items.length ? items.map(entCard).join("") : `<p class="muted">keine Treffer</p>`;
  list.querySelectorAll(".ent-card").forEach((el) =>
    el.addEventListener("click", () => {
      list.querySelectorAll(".ent-card").forEach((c) => c.classList.remove("active"));
      el.classList.add("active");
      loadEntity(el.dataset.name);
    }));
}

async function fetchEntities() {
  const list = $("#ent-list");
  if (list) list.innerHTML = `<p class="muted">Lädt…</p>`;
  try {
    const qs = `?q=${encodeURIComponent(entState.q)}&type=${encodeURIComponent(entState.type)}`;
    const data = await getJSON("/api/entities" + qs);
    if (state.tab !== "entities" || !data.available) return;
    entState.hasRelations = data.has_relations;
    renderEntList(data);
  } catch (e) {
    if (list) list.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  }
}

function entRelRow(r) {
  const arrow = r.direction === "out" ? "→" : "←";
  return `<div class="gap-row"><span class="gap-metric">${escapeHtml(r.predicate)} <span class="muted">(${r.weight})</span></span>` +
    `<span class="muted">${arrow}</span> <button class="ent-rel" data-name="${escapeHtml(r.other)}">${escapeHtml(r.other)}</button></div>`;
}

function renderEntDetail(d) {
  const detail = $("#ent-detail");
  if (!detail) return;
  const desc = d.description ? `<p class="ent-desc">${escapeHtml(d.description)}</p>` : "";
  const aliases = (d.aliases || []).length
    ? `<div class="ent-aliases">${d.aliases.map((a) => `<span class="ent-alias">${escapeHtml(a)}</span>`).join("")}</div>` : "";
  const pages = (d.pages || []).map((p) =>
    `<button class="gap-page" data-slug="${escapeHtml(p.slug)}">${escapeHtml(p.title || p.slug)}</button>`).join("") || `<span class="muted">—</span>`;
  const rels = (d.relations || []).length
    ? d.relations.map(entRelRow).join("") : `<p class="muted">keine typisierten Beziehungen</p>`;
  detail.innerHTML =
    `<div class="ent-dhead"><h3>${escapeHtml(d.name)}</h3> <span class="ent-type">${escapeHtml(d.type)}</span> ` +
    `<span class="muted">${d.mentions}× erwähnt</span></div>${desc}${aliases}` +
    `<h4>Erwähnt auf ${(d.pages || []).length} Seite(n)</h4><div class="ent-pages">${pages}</div>` +
    `<h4>Beziehungen</h4><div class="ent-rels">${rels}</div>`;
  detail.querySelectorAll(".gap-page").forEach((el) => el.addEventListener("click", () => loadPage(el.dataset.slug)));
  detail.querySelectorAll(".ent-rel").forEach((el) => el.addEventListener("click", () => loadEntity(el.dataset.name)));
}

async function loadEntity(name) {
  const detail = $("#ent-detail");
  if (detail) detail.innerHTML = `<p class="muted">Lädt…</p>`;
  try {
    renderEntDetail(await getJSON("/api/entity/" + encodeURIComponent(name)));
  } catch (e) {
    if (detail) detail.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  }
}

async function renderEntities() {
  const content = $("#content");
  content.innerHTML = `<p class="muted">Begriffe werden geladen…</p>`;
  let data;
  try {
    data = await getJSON(`/api/entities?q=${encodeURIComponent(entState.q)}&type=${encodeURIComponent(entState.type)}`);
  } catch (e) {
    content.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (state.tab !== "entities") return;
  if (!data.available) { content.innerHTML = entUnavailable(data.reason); return; }
  entState.types = data.types || [];
  entState.hasRelations = data.has_relations;
  const typeOpts = `<option value="">alle Typen</option>` + entState.types.map((t) =>
    `<option value="${escapeHtml(t)}"${t === entState.type ? " selected" : ""}>${escapeHtml(t)}</option>`).join("");
  content.innerHTML =
    `<div class="ent-head"><strong>Begriffe</strong> <span class="muted">— kanonische Entitäten aus dem ` +
    `Wissensgraphen (Auflösung + Beziehungen)</span></div>` +
    `<div class="ent-controls"><input id="ent-search" type="search" placeholder="Begriff oder Alias suchen…" ` +
    `value="${escapeHtml(entState.q)}"><select id="ent-type">${typeOpts}</select></div>` +
    `<div class="ent-layout"><div id="ent-list" class="ent-list"></div>` +
    `<div id="ent-detail" class="ent-detail"><p class="muted">Wähle links einen Begriff, um Beschreibung, ` +
    `Aliasse, Seiten und Beziehungen zu sehen.</p></div></div>`;
  renderEntList(data);
  $("#ent-search").addEventListener("input", (e) => {
    entState.q = e.target.value;
    clearTimeout(entState.timer);
    entState.timer = setTimeout(fetchEntities, 250);
  });
  $("#ent-type").addEventListener("change", (e) => { entState.type = e.target.value; fetchEntities(); });
  if (entState.pending) {                       // arrived via an auto-linked entity in a page
    const name = entState.pending;
    entState.pending = null;
    loadEntity(name);
  }
}

// -- Memory (Gedächtnis / Second Brain) tab ---------------------------------

function memReasonHtml(data) {
  if (data.reason === "no_graph")
    return `<p class="muted">Kein Wissensgraph geladen — starte den Server mit <code>--graph</code> (oder baue ihn mit <code>openwiki graph-build</code>).</p>`;
  if (data.mode)   // reason "empty", Second Brain mode on
    return `<p class="muted"><b>Second-Brain-Modus aktiv</b>, aber noch keine Sitzungen erfasst.<br>
      Erfasse eine Sitzung mit <code>openwiki remember &lt;transkript&gt;</code> — sie erscheint dann hier.</p>`;
  return `<p class="muted"><b>Wiki-Modus</b> — das Gedächtnis (Path B) ist deaktiviert.<br>
    Aktiviere den Second-Brain-Modus mit <code>[memory] enabled = true</code> in <code>openwiki.toml</code>.</p>`;
}

// B7 bi-temporal: epoch seconds → YYYY-MM-DD (UTC), a fact's validity interval, its status badge
function memDate(s) { return s == null ? "" : new Date(s * 1000).toISOString().slice(0, 10); }
function memInterval(f) {
  if (f.valid_from == null) return "";
  return f.valid_to == null ? `seit ${memDate(f.valid_from)}` : `${memDate(f.valid_from)} → ${memDate(f.valid_to)}`;
}
const MEM_STATUS = {
  past: ["sup", "überholt", "Gültigkeit beendet — die Welt hat sich geändert"],
  retracted: ["ret", "zurückgezogen", "korrigiert — war nie wahr"],
  future: ["plan", "geplant", "gilt erst ab dem Startdatum"],
  forgotten: ["fgt", "vergessen", "vom Schlaf-Durchlauf archiviert — ein einmaliges Sitzungsereignis (nicht gelöscht)"],
};
// P0 provenance: a claim from a pasted document / email / web page under discussion — not a decision
const MEM_MATERIAL_BADGE = `<span class="mem-badge mat" title="aus besprochenem Material (Dokument, E-Mail, Webseite) — keine Entscheidung">Material</span>`;
// Path C: read by a sensor (owiki world observe), not said by anyone — it outranks what memory believed
const MEM_OBSERVED_BADGE = `<span class="mem-badge obs" title="von einem Sensor beobachtet (owiki world observe) — nicht gesagt, sondern gelesen">beobachtet</span>`;
function memSourceBadge(f) {
  return f.source === "material" ? " " + MEM_MATERIAL_BADGE : f.source === "observed" ? " " + MEM_OBSERVED_BADGE : "";
}
function memStatusBadge(status) {
  const b = MEM_STATUS[status];
  return b ? `<span class="mem-badge ${b[0]}" title="${b[2]}">${b[1]}</span>` : "";
}

function memFactRow(f, extra = "") {
  const out = f.in_view === false || (f.in_view == null && f.superseded);   // outside the requested view
  const badges = extra ? [extra] : [];
  if (out) badges.push(memStatusBadge(f.status || "past"));
  if (f.confidence > 1) badges.push(`<span class="mem-badge conf" title="mehrfach bestätigt">×${f.confidence}</span>`);
  if (f.source === "material") badges.push(MEM_MATERIAL_BADGE);
  if (f.source === "observed") badges.push(MEM_OBSERVED_BADGE);
  const sc = (f.score != null) ? `<span class="mem-score" title="Relevanz (cos ${f.cos})">${memNum(f.score)}</span>` : "";
  const when = memInterval(f);
  return `<div class="mem-fact mem-click${out ? " is-sup" : ""}" data-fact="${escapeHtml(f.id || "")}" title="Details">${sc}
    <span class="mem-triple"><b>${escapeHtml(f.subject)}</b> ${escapeHtml(f.predicate)} <b>${escapeHtml(f.object)}</b></span>
    ${when ? `<span class="mem-when">${when}</span>` : ""}
    <span class="mem-src">[${escapeHtml(f.session_id || "?")}]</span> ${badges.join(" ")}</div>`;
}

// -- Memory · recall explained + the hook preview (Direction K, M4) ---------
// A hit's score is cos × confidence × recency (only for the kinds that go stale) × provenance; BM25 and the
// question's time window may then swap facts from the dense pool into the top k, never reorder them.

function memNum(x, digits = 3) { return x == null ? "—" : Number(x).toFixed(digits); }

function memParts(p, k, w) {
  if (!p) return "";
  const one = (v) => (v === 1 ? " is-one" : "");
  const kind = p.kind ? MF_KIND_LABEL[p.kind] || p.kind : null;
  const hl = w && w.half_life_days ? w.half_life_days : 30;
  const terms = [
    `<span class="mp-f" title="Ähnlichkeit von Anfrage und Fakt (Embedding)">cos <b>${memNum(p.cos)}</b></span>`,
    `<span class="mp-f${one(p.confidence)}" title="mehrfach bestätigt → leicht höher (log-skaliert, ein Gleichstandsbrecher)">× Konfidenz <b>${memNum(p.confidence, 2)}</b></span>`,
    kind
      ? `<span class="mp-f" title="${kind}: eine Art, die von selbst veraltet — die Aktualität zählt (Halbwertszeit ${hl} Tage, mindestens 0.9)">× Aktualität <b>${memNum(p.recency)}</b> <i>${kind}, ${p.age_days != null ? `${Math.round(p.age_days)} ${Math.round(p.age_days) === 1 ? "Tag" : "Tage"}` : "?"} alt</i></span>`
      : `<span class="mp-f is-one" title="zeitlos — das Alter zählt im Abruf nicht">× Aktualität <b>1</b> <i>zeitlos</i></span>`,
    `<span class="mp-f${one(p.material)}" title="aus besprochenem Material (keine Entscheidung) → × 0.75">× Herkunft <b>${p.material === 1 ? "1" : memNum(p.material, 2)}</b></span>`,
    `<span class="mp-eq">= <b>${memNum(p.score)}</b></span>`,
  ];
  if (p.lexical_boost) terms.push(`<span class="mp-aid" title="Stichwort-Treffer (BM25, 0–1) × Gewicht">+ BM25 <b>${memNum(p.lexical_boost)}</b></span>`);
  if (p.window_boost) terms.push(`<span class="mp-aid" title="liegt im Zeitraum, den die Frage nennt (× Gewicht)">+ Zeitraum <b>${memNum(p.window_boost)}</b></span>`);
  if (p.lexical_boost || p.window_boost) terms.push(`<span class="mp-eq" title="zählt nur für die Auswahl — die Reihenfolge bleibt die nach Score">→ Auswahl <b>${memNum(p.selection)}</b></span>`);
  const rank = p.rank == null ? "" : p.swapped_in
    ? `<span class="mp-rank swapped" title="nach Score erst Platz ${p.rank} — von den Abrufhilfen unter die ersten ${k} geholt">hereingeholt · #${p.rank}</span>`
    : `<span class="mp-rank" title="Platz nach Score">#${p.rank}</span>`;
  return `<div class="mem-parts">${rank}${terms.join(" ")}</div>`;
}

function memExplainHead(ex) {
  if (!ex || !ex.weights) return "";
  const w = ex.weights;
  const aids = [w.lexical ? `Stichwörter (BM25) × ${w.lexical}` : "",
                ex.window ? `Zeitraum der Frage <b>${memDate(ex.window.start)} – ${memDate(ex.window.end - 1)}</b> × ${w.temporal}` : ""]
    .filter(Boolean);
  return `<div class="mem-ctx-h muted">Score = cos × Konfidenz × Aktualität (nur bei Arten, die veralten) × Herkunft.
    ${aids.length ? `Abrufhilfen: ${aids.join(" · ")} — sie tauschen nur unter den ersten ${ex.pool} nach Score aus, die Reihenfolge bleibt.`
                  : "Keine Abrufhilfe hat gewirkt."} ${ex.candidates} Kandidaten.</div>`;
}

function memHitsHtml(facts, ex, k, extra) {
  const w = (ex && ex.weights) || {};
  const row = (f, more) => `<div class="mem-hit${f.shown === false ? " is-cut" : ""}">${memFactRow(f, more ? more(f) : "")}${memParts(f.parts, k, w)}</div>`;
  const displaced = (ex && ex.displaced) || [];
  return `<div class="mem-facts">${facts.map((f) => row(f, extra)).join("")}</div>` + (displaced.length
    ? `<div class="mem-ctx-h muted mem-disp-h">Verdrängt — nach Score unter den ersten ${k}, von den Abrufhilfen ersetzt:</div>
       <div class="mem-facts is-displaced">${displaced.map((f) => row(f)).join("")}</div>` : "");
}

const MEM_CHORE = { git: "eine Git-Routine (push, commit, tag …)", command: "ein Slash-Befehl",
                    custom: "eine eigene Regel (<code>[memory] skip_prompts</code>)" };

function memHookHtml(d) {
  const recalled = d.recalled || [];
  const shown = recalled.filter((f) => f.shown).length;
  const replaced = recalled.filter((f) => !f.shown && f.replaced_by !== undefined).length;
  const len = (d.context || "").length;
  let banner = "";
  if (d.chore === "ack") banner = "Eine bloße Bestätigung bekommt nur als erste Eingabe einer Sitzung Gedächtnis — danach fügt der Hook nichts ein.";
  else if (d.chore) banner = `Der Hook fügt hier <b>nichts</b> ein: ${MEM_CHORE[d.chore] || d.chore} braucht kein Gedächtnis. So sähe der Kontext sonst aus:`;
  const counts = `${len}${d.budget ? " / " + d.budget : ""} Zeichen (≈ ${Math.round(len / 4)} Tokens) · ${recalled.length} Fakten abgerufen, ${shown} im Text`
    + (replaced ? `, ${replaced} durch eine Beobachtung ersetzt` : "")
    + (recalled.length > shown + replaced ? `, ${recalled.length - shown - replaced} vom Budget gekürzt` : "")
    + ` · ${(d.themes || []).length} Themen${d.identity_shown ? " · Identität" : ""}`;
  const head = d.hook
    ? `<div class="mem-ctx-h"><b>Was der Hook jetzt einfügt</b> <span class="muted">· ${counts}</span></div>
       <div class="mem-ctx-h muted">Wie am Anfang einer Sitzung oder nach einer Verdichtung — danach gibt der Hook jeden Fakt, jedes Thema und die Identität nur einmal.</div>`
    : `<div class="mem-ctx-h"><b>Zusammengesetzter Kontext</b> <span class="muted">· ${counts}</span></div>`;
  const probes = (d.probes || []).length
    ? `<div class="mem-ctx-h muted">Hinweis-Sonden: ${d.probes.map((p) => `„${escapeHtml(p)}“`).join(" · ")}</div>` : "";
  const badge = (f) => (f.shown ? `<span class="mem-badge in" title="steht im eingefügten Text">im Text</span>`
    : f.replaced_by !== undefined
      ? `<span class="mem-badge obs" title="${f.replaced_by ? "im Text steht stattdessen, was ein Sensor gerade liest: " + escapeHtml(f.replaced_by) : "die Beobachtung, die ihm widerspricht, steht schon im Text"}">ersetzt</span>`
      : `<span class="mem-badge cut" title="abgerufen, aber das Zeichenbudget war aufgebraucht">gekürzt</span>`)
    + (f.probe ? ` <span class="mem-badge probe" title="über die Hinweis-Sonde „${escapeHtml(f.probe)}“ geholt">Sonde</span>` : "");
  return (banner ? `<div class="mem-banner">${banner}</div>` : "") + head + probes
    + `<pre class="mem-context">${d.header ? `<span class="mem-hdr">${escapeHtml(d.header)}</span>` : ""}${escapeHtml(d.context || "(leer)")}</pre>`
    + (recalled.length ? `<h4 class="mem-h4">Abgerufene Fakten</h4>${memExplainHead(d.explain)}${memHitsHtml(recalled, d.explain, d.k, badge)}` : "");
}

function memTimelineHtml(groups) {
  if (!groups.length) return `<p class="muted">Keine passenden Erinnerungen.</p>`;
  const mark = { current: "●", past: "○", future: "◌", retracted: "✗", forgotten: "·" };
  return groups.map((g) => `
    <div class="mem-tl"><div class="mem-tl-h"><b>${escapeHtml(g.subject)}</b> ${escapeHtml(g.predicate)} …
      <span class="muted">· Treffer ${g.cos}</span></div>
      ${g.records.map((r) => `<div class="mem-tl-row mem-click st-${r.status}" data-fact="${escapeHtml(r.id || "")}" title="Details">
        <span class="mem-tl-mark" title="${r.status}">${mark[r.status] || "?"}</span>
        <span class="mem-tl-when">${memInterval(r) || "?"}</span>
        <b class="mem-tl-obj">${escapeHtml(r.object)}</b>
        <span class="mem-src">erfasst ${memDate(r.created_at)}${r.expired_at != null ? ", zurückgezogen " + memDate(r.expired_at) : ""} · ${escapeHtml(r.session_id || "?")}</span>
        ${memStatusBadge(r.status)}</div>`).join("")}</div>`).join("") +
    `<div class="muted mem-tl-legend">● aktuell · ○ überholt · ◌ geplant · ✗ zurückgezogen · · vergessen</div>`;
}

function renderMemoryView(data) {
  const s = data.stats || {};
  const identity = data.identity
    ? `<div class="mem-identity"><span class="mem-k">Identität</span> ${escapeHtml(data.identity)}</div>` : "";
  const chips = `<div class="mem-chips">
    <span class="mem-chip"><b>${s.sessions || 0}</b> Sitzungen</span>
    <span class="mem-chip"><b>${s.assertions || 0}</b> Fakten</span>
    <span class="mem-chip"><b>${s.superseded || 0}</b> überholt</span>
    ${s.retracted ? `<span class="mem-chip"><b>${s.retracted}</b> zurückgezogen</span>` : ""}
    ${s.planned ? `<span class="mem-chip"><b>${s.planned}</b> geplant</span>` : ""}
    ${s.forgotten ? `<span class="mem-chip" title="vom Schlaf-Durchlauf (owiki sleep) archiviert"><b>${s.forgotten}</b> vergessen</span>` : ""}
    <span class="mem-chip"><b>${s.themes || 0}</b> Themen</span></div>`;

  const recallBox = data.has_embedder ? `
    <div class="mem-recall">
      <input id="mem-q" type="text" placeholder="Woran soll ich mich erinnern? (z. B. welche Modelle nutzen wir?)" />
      <button id="mem-recall-btn">Abrufen</button>
      <button id="mem-context-btn" class="secondary" title="${data.mode ? "Was der Hook für diese Eingabe jetzt in den Prompt einfügen würde — mit den Einstellungen des Projekts" : "Den Drei-Stufen-Kontext für diese Anfrage zusammensetzen"}">${data.mode ? "Hook-Vorschau" : "Kontext bauen"}</button>
      <button id="mem-timeline-btn" class="secondary" title="Alle Gültigkeitsintervalle der passendsten Fakten">Verlauf</button>
      <button id="mem-sess-btn" class="secondary" title="Volltextsuche in den Protokollen früherer Sitzungen — wörtlich, mit dem Gespräch drumherum">Sitzungen</button>
    </div>
    <div class="mem-when-ctl">
      <label title="Welche Fakten galten an diesem Tag? (Gültigkeitszeit)">Stand am
        <input type="date" id="mem-asof" /></label>
      <label title="Was hatte OpenWiki an diesem Tag gespeichert — vor späteren Korrekturen? (Transaktionszeit)">Wissensstand vom
        <input type="date" id="mem-knownat" /></label>
      <button id="mem-when-clear" class="linkish" type="button">heute</button>
    </div>
    <div id="mem-out" class="mem-out" hidden></div>`
    : `<p class="muted">Kein Suchindex geladen — Abruf und Kontext sind nicht verfügbar (starte den Server mit <code>-i</code>).</p>`;

  memState.themes = data.themes || [];
  const staged = data.staged || [];
  const stagedBox = staged.length || data.approve_writes ? `
    <h3 class="mem-h3"><span>Zur Freigabe <span class="muted">· ${staged.length} ${staged.length === 1 ? "Schreibvorgang" : "Schreibvorgänge"} des Agenten</span></span>
      ${staged.length > 1 ? `<button class="mem-decide linkish" data-decision="approve" data-all="1">alle freigeben</button>
      <button class="mem-decide linkish" data-decision="reject" data-all="1">alle verwerfen</button>` : ""}</h3>
    ${staged.length ? staged.map((w) => `
      <div class="mem-staged"><div class="mem-staged-h"><code>${escapeHtml(w.id)}</code>
        <span class="muted">${w.t ? new Date(w.t * 1000).toLocaleString() : ""} · ${escapeHtml(w.session || "")}</span>
        <button class="mem-decide" data-decision="approve" data-id="${escapeHtml(w.id)}">Freigeben</button>
        <button class="mem-decide secondary" data-decision="reject" data-id="${escapeHtml(w.id)}">Verwerfen</button></div>
        ${w.facts.map((f) => `<div class="mem-staged-add">+ ${escapeHtml(f)}</div>`).join("")}
        ${w.closes.map((f) => `<div class="mem-staged-del">− ${escapeHtml(f.replace(/^- /, ""))}</div>`).join("")}</div>`).join("")
      : `<p class="muted">Keine Schreibvorgänge warten auf Freigabe.</p>`}` : "";

  return `<div id="mem-root"><div class="mem-head"><strong>Gedächtnis</strong>
      <span class="muted">Path B · Second Brain — was frühere Sitzungen hinterlassen haben</span></div>
    ${identity}${chips}
    <details id="mem-care" class="mem-care"${staged.length ? " open" : ""}>
      <summary><b>Pflege</b> <span class="muted" id="care-sum">${staged.length ? `· ${staged.length} zur Freigabe` : ""}</span></summary>
      ${stagedBox}<div id="care-world"></div><div id="care-review"></div><div id="care-forget"></div></details>
    <details id="mem-sess" class="mem-care">
      <summary><b>Sitzungen</b> <span class="muted" id="sess-sum"></span></summary>
      <div id="sess-body"><p class="muted">Wird geladen…</p></div></details>
    <h3 class="mem-h3">Abruf &amp; Kontext</h3>
    ${recallBox}
    <h3 class="mem-h3" id="mf-anchor">Fakten <span class="muted" id="mf-count"></span>
      <span class="mf-views" role="group" aria-label="Ansicht"><button class="mf-view" data-view="list" title="als Tabelle">Liste</button><button class="mf-view" data-view="map" title="alle Fakten als Karte — Nähe heißt ähnliche Bedeutung, Farbe das Thema">Karte</button></span></h3>
    ${memBrowseControls()}
    <div id="mf-theme"></div>
    <div id="mf-list"><p class="muted">Wird geladen…</p></div>
    <div id="mf-pager" class="mf-pager"></div>
    <div id="mf-map" hidden></div>
    ${memThemesBlock(memState.themes)}
    <div id="mem-detail" class="mem-detail" hidden></div></div>`;
}

// -- Memory · maintenance panel (Direction K, M7) ----------------------------
// What needs a person's look, together: the agent's staged writes (above), the facts of kinds that go stale
// (confirm or close them) and what the sleep pass would forget. Every action goes through the journal, pinned to the
// fact's id, and starts a fold — it lands in seconds.

const careState = { offset: 0, limit: 15, timer: 0, staged: 0 };
const CARE_REASON = { ephemeral: ["einmaliges Ereignis", "ein einmaliges Sitzungsereignis (gepusht, getaggt, ein Commit-Hash …)"],
                      unsafe: ["Sicherheitsregel", "die Gedächtnis-Sicherheitsregel (P0) behält so etwas nicht"] };

function careRow(f, actions, queued, writable, extra = "") {
  const q = queued[f.id];
  const acts = !writable ? "" : q
    ? `<span class="mem-badge in" title="eingereiht — die Faltung wendet es in Sekunden an">eingereiht · ${q}</span>`
    : actions.map(([act, label, cls, title]) => `<button class="care-btn${cls ? " " + cls : ""}" data-act="${act}" title="${title}">${label}</button>`).join("");
  return `<div class="care-row${q ? " is-queued" : ""}" data-id="${escapeHtml(f.id)}">
    <span class="care-fact mem-click" data-fact="${escapeHtml(f.id)}" title="Details"><b>${escapeHtml(f.subject)}</b> ${escapeHtml(f.predicate)} <b>${escapeHtml(f.object)}</b></span>
    ${extra}<span class="care-act">${acts}</span></div>`;
}

// Path C (C2.4, C2.6): the world model's events and the laws waiting for a person
const CARE_EVENT = { discrepancy: ["Widerspruch", "eine Erinnerung widerspricht der Beobachtung"],
                     violation: ["Verstoß", "ein angenommenes Gesetz gilt nicht mehr"],
                     drift: ["Drift", "die Voraussetzung einer Entscheidung hat sich geändert"],
                     exogenous: ["von außen", "eine Änderung außerhalb jedes Commits verletzt ein Gesetz oder eine Entscheidung"],
                     contested: ["umkämpft", "ein Wert springt binnen eines Tages zurück"] };

const LAW_RESULT = { holds: "gilt", violated: "verletzt", unknown: "unbekannt" };   // the law's result now

function careItem(id, html, actions, queued, writable) {
  const q = queued[id];
  const acts = !writable ? "" : q
    ? `<span class="mem-badge in" title="eingereiht — die Faltung wendet es in Sekunden an">eingereiht · ${q}</span>`
    : actions.map(([act, label, cls, title]) => `<button class="care-btn${cls ? " " + cls : ""}" data-act="${act}" title="${title}">${label}</button>`).join("");
  return `<div class="care-row${q ? " is-queued" : ""}" data-id="${escapeHtml(id)}"><span class="care-fact">${html}</span>
    <span class="care-act">${acts}</span></div>`;
}

function careWorldHtml(d, queued, w) {
  const evs = d.events || [], laws = d.laws || [];
  const events = evs.length ? `
    <h4 class="mem-h4">Ereignisse <span class="muted">· ${evs.length} offen — was das Weltmodell bemerkt hat; erledigt heißt: angesehen, es bleibt als Geschichte</span></h4>
    <div class="care-list">${evs.map((e) => careItem(e.id,
      `<span class="mem-badge kind" title="${(CARE_EVENT[e.kind] || ["", ""])[1]}">${(CARE_EVENT[e.kind] || [e.kind])[0]}</span> ${escapeHtml(e.detail || "")} <span class="mem-when">${memDate(e.at)}</span>`,
      [["resolve-event", "erledigt", "", "als erledigt markieren"]], queued, w)).join("")}</div>` : "";
  const review = laws.length ? `
    <h4 class="mem-h4">Gesetze prüfen <span class="muted">· ${laws.length} vorgeschlagen — ein Gesetz meldet Verstöße erst, wenn ein Mensch es annimmt</span></h4>
    <div class="care-list">${laws.map((l) => careItem(l.id,
      `${escapeHtml(l.text || l.id)}${l.kind === "co-change" || !l.check ? "" : ` <code>${escapeHtml(l.check)}</code>`} <span class="mem-badge" title="${escapeHtml(l.detail || "das Ergebnis jetzt")}">${LAW_RESULT[l.last_result] || "?"}</span> <span class="muted">${escapeHtml(l.origin === "manifest" ? "openwiki.toml" : l.origin === "document" ? "aus einem Dokument" : l.origin === "co-change" ? "aus der Git-Geschichte" : l.origin || "")}</span>`,
      [["accept-law", "annehmen", "", "annehmen — ein Verstoß wird dann zum Ereignis"],
       ...(l.origin !== "manifest" ? [["reject-law", "ablehnen", "secondary", "ablehnen — wird nicht wieder vorgeschlagen"]] : [])], queued, w)).join("")}</div>` : "";
  const link = (evs.length || laws.length)
    ? `<p class="muted"><a href="#" class="world-link">→ Sensoren, Gesetze und Ereignisse im Welt-Tab</a></p>` : "";
  return events + review + link;
}

function careHtml(d) {
  const queued = {};
  for (const [act, label] of [["close", "schließen"], ["confirm", "bestätigen"], ["forget", "vergessen"],
                              ["resolve-event", "erledigt"], ["accept-law", "annehmen"], ["reject-law", "ablehnen"]])
    for (const id of d.queued[act] || []) queued[id] = label;
  const r = d.review, w = d.writable;
  const kinds = Object.entries(r.by_kind || {}).map(([k, n]) => `${MF_KIND_LABEL[k] || k} ${n}`).join(" · ");
  const review = r.count ? `
    <h4 class="mem-h4">Zu prüfen <span class="muted">· ${r.count} — Arten, die von selbst veralten (${kinds}); die wahrscheinlich veralteten Arten zuerst, darin die am längsten nicht bestätigten</span></h4>
    <div class="care-list">${r.facts.map((f) => careRow(f, [
      ["confirm", "stimmt noch", "", "gilt weiter — als neu bestätigt merken (rückt ans Ende)"],
      ["close", "nicht mehr wahr", "secondary", "gilt nicht mehr — die Gültigkeit endet jetzt; der Fakt bleibt als Geschichte"]], queued, w,
      `<span class="mem-badge kind">${MF_KIND_LABEL[f.kind] || f.kind}</span> <span class="mem-when" title="zuletzt gesagt oder bestätigt">${memDate(f.last_seen || f.created_at)}</span>`)).join("")}</div>
    ${r.count > r.limit ? `<div class="mf-pager"><button class="secondary" id="care-prev" ${r.offset ? "" : "disabled"}>‹ zurück</button>
      <span class="muted">${r.offset + 1}–${Math.min(r.offset + r.limit, r.count)} von ${r.count}</span>
      <button class="secondary" id="care-next" ${r.offset + r.limit < r.count ? "" : "disabled"}>weiter ›</button></div>` : ""}`
    : `<h4 class="mem-h4">Zu prüfen <span class="muted">· nichts — keine aktuellen Fakten einer Art, die von selbst veraltet</span></h4>`;
  const open = d.forget.filter((f) => !queued[f.id]);
  const forget = d.forget.length ? `
    <h4 class="mem-h4">Zum Vergessen <span class="muted">· ${d.forget.length} — was der Schlaf-Durchlauf (<code>owiki sleep</code>) vergäße; vergessen heißt archiviert, nicht gelöscht</span>
      ${w && open.length > 1 ? `<button class="care-btn linkish" id="care-forget-all">alle vergessen</button>` : ""}</h4>
    <div class="care-list">${d.forget.map((f) => careRow(f, [["forget", "vergessen", "secondary", "archivieren — verlässt Abruf, Kontext und Themen"]], queued, w,
      `<span class="mem-badge fgt" title="${(CARE_REASON[f.reason] || ["", ""])[1]}">${(CARE_REASON[f.reason] || [f.reason])[0]}</span> ${memStatusBadge(f.status)}`)).join("")}</div>`
    : `<h4 class="mem-h4">Zum Vergessen <span class="muted">· nichts</span></h4>`;
  return { review, forget, world: careWorldHtml(d, queued, w),
           note: w ? "" : `<p class="muted">Nur lesend — der Server läuft mit <code>--dry-run</code> oder das Gedächtnis ist aus (Wiki-Modus).</p>` };
}

async function loadCare() {
  if (!$("#mem-care")) return;
  let d;
  try {
    d = await getJSON(`/api/memory/maintenance?offset=${careState.offset}&limit=${careState.limit}`);
  } catch (e) {
    if ($("#care-review")) $("#care-review").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (!$("#mem-care")) return;
  const h = careHtml(d);
  $("#care-world").innerHTML = h.world;
  $("#care-review").innerHTML = h.note + h.review;
  $("#care-forget").innerHTML = h.forget;
  const parts = [d.staged.length ? `${d.staged.length} zur Freigabe` : "",
                 (d.events || []).length ? `${d.events.length} Ereignis${d.events.length === 1 ? "" : "se"}` : "",
                 (d.laws || []).length ? `${d.laws.length} Gesetz${d.laws.length === 1 ? "" : "e"} zu prüfen` : "",
                 `${d.review.count} zu prüfen`, `${d.forget.length} zum Vergessen`].filter(Boolean);
  $("#care-sum").textContent = "· " + parts.join(" · ");
}

async function careAct(action, ids, rows) {
  rows.forEach((r) => r.querySelectorAll(".care-btn").forEach((b) => { b.disabled = true; }));
  try {
    const d = await postJSON("/api/memory/maintain", { action, ids });
    rows.forEach((r) => {
      r.classList.add("is-queued");
      r.querySelector(".care-act").innerHTML = `<span class="mem-badge in">eingereiht${d.folding ? "" : " · beim nächsten Schreibdurchlauf"}</span>`;
    });
    clearTimeout(careState.timer);
    careState.timer = setTimeout(loadCare, d.folding ? 9000 : 0);   // the fold lands in ~8 s
  } catch (e) {
    rows.forEach((r) => r.querySelectorAll(".care-btn").forEach((b) => { b.disabled = false; }));
    alert(`Fehler: ${e.message}`);
  }
}

function wireCare() {
  const box = $("#mem-care");
  if (!box) return;
  careState.offset = 0;
  box.addEventListener("click", (e) => {
    const t = e.target;
    if (t.closest(".world-link")) { e.preventDefault(); return activateTab("world"); }
    if (t.closest("#care-prev")) { careState.offset = Math.max(0, careState.offset - careState.limit); return loadCare(); }
    if (t.closest("#care-next")) { careState.offset += careState.limit; return loadCare(); }
    if (t.closest("#care-forget-all")) {
      const rows = [...box.querySelectorAll("#care-forget .care-row:not(.is-queued)")];
      if (rows.length && confirm(`${rows.length} Fakten vergessen (archivieren)?`))
        careAct("forget", rows.map((r) => r.dataset.id), rows);
      return;
    }
    const btn = t.closest(".care-btn[data-act]");
    if (btn) {
      const row = btn.closest(".care-row");
      careAct(btn.dataset.act, [row.dataset.id], [row]);
    }
  });
  loadCare();
}

// -- Memory · facts browser, themes, fact detail (Direction K, M2-M3) -------

const memState = { q: "", status: "current", source: "", kind: "", sort: "recent", theme: null, session: "",
                   offset: 0, limit: 50, themes: [], timer: 0 };
const MF_STATUS = [["current", "aktuell"], ["", "alle"], ["past", "überholt"], ["retracted", "zurückgezogen"],
                   ["future", "geplant"], ["forgotten", "vergessen"]];
const MF_SOURCE = [["", "alle Quellen"], ["user", "vom Nutzer"], ["assistant", "vom Assistenten"],
                   ["material", "aus Material"], ["observed", "beobachtet"]];
const MF_KIND = [["", "alle Arten"], ["volatile", "veränderlich"], ["timeless", "zeitlos"]];
const MF_SORT = [["recent", "zuletzt gesagt"], ["valid", "gültig seit"], ["subject", "Subjekt A–Z"],
                 ["confidence", "Konfidenz"]];
const MF_KIND_LABEL = { plan: "Plan", count: "Anzahl", gap: "Lücke", version: "Version", state: "Zustand" };
const MF_SOURCE_LABEL = { user: "vom Nutzer — Entscheidung oder Wunsch", assistant: "vom Assistenten — festgestellt",
                          material: "aus besprochenem Material — keine Entscheidung",
                          observed: "von einem Sensor beobachtet — gelesen, nicht gesagt" };

function memOptions(list, cur) {
  return list.map(([v, l]) => `<option value="${v}"${v === cur ? " selected" : ""}>${l}</option>`).join("");
}

function memBrowseControls() {
  return `<div class="mf-ctl">
    <input id="mf-q" type="search" placeholder="Fakten durchsuchen — alle Wörter…" value="${escapeHtml(memState.q)}">
    <select id="mf-status" title="Status">${memOptions(MF_STATUS, memState.status)}</select>
    <select id="mf-source" title="Herkunft">${memOptions(MF_SOURCE, memState.source)}</select>
    <select id="mf-kind" title="Veränderliche Arten (Pläne, Anzahlen, Lücken, Versionen, Zustände) veralten von selbst">${memOptions(MF_KIND, memState.kind)}</select>
    <select id="mf-sort" title="Sortierung">${memOptions(MF_SORT, memState.sort)}</select></div>`;
}

function memThemesBlock(themes) {
  if (!themes.length) return "";
  return `<h3 class="mem-h3">Themen <span class="muted">· ${themes.length} — Konsolidierung; ein Klick zeigt die Fakten des Themas</span></h3>
    <input id="mt-q" class="mt-q" type="search" placeholder="Themen filtern…">
    <div class="mt-list">${themes.map((t) => `
      <div class="mt-row" data-text="${escapeHtml(((t.label || "") + " " + (t.summary || "")).toLowerCase())}">
        <button class="mt-name linkish" data-tid="${t.id}">${escapeHtml(t.label || "Thema " + t.id)}</button>
        <span class="muted">${t.size} Fakten</span>
        <button class="mt-more linkish" title="Zusammenfassung zeigen">▸</button>
        <div class="mt-sum" hidden>${escapeHtml(t.summary || "")}</div></div>`).join("")}</div>`;
}

async function fetchFacts() {
  if (!$("#mf-list")) return;
  const p = new URLSearchParams({ q: memState.q, status: memState.status, source: memState.source,
                                  kind: memState.kind, session: memState.session, sort: memState.sort,
                                  offset: memState.offset, limit: memState.limit });
  if (memState.theme != null) p.set("theme", memState.theme);
  if (memState.view === "map") p.set("ids", "1");      // the map highlights every match, not one page
  let d;
  try {
    d = await getJSON("/api/memory/facts?" + p);
  } catch (e) {
    if ($("#mf-list")) $("#mf-list").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (!$("#mf-list")) return;
  renderFactList(d);
  if (memState.view === "map") renderMap(d.ids || []);
}

// -- Memory · map (Direction K, M6) -----------------------------------------
// Every fact with an embedding, projected to 2-D: close means similar in meaning. t-SNE (scikit-learn) keeps about
// half of each fact's 10 nearest neighbours; PCA, the fallback without it, almost none — the map says which it got.
// The facts the browser's filters select are coloured by theme, the other current facts stay as faint dots; the
// layout never moves with the filters.

const memMap = { data: null, loading: null, ids: new Set(), view: null, dragged: false, sel: null };
const MAP_W = 1000, MAP_H = 620, MAP_PAD = 14, MAP_R = 3.2;

function themeColor(id) {    // golden-angle hues: 172 themes, neighbours rarely share a colour
  return id == null ? "#adb5bd" : `hsl(${Math.round((id * 137.508) % 360)} 62% 50%)`;
}

function memStoredView() {
  try { return localStorage.getItem("mf-view") === "map" ? "map" : "list"; } catch (e) { return "list"; }
}

function memApplyView() {
  const map = memState.view === "map";
  document.querySelectorAll(".mf-view").forEach((b) => b.classList.toggle("active", b.dataset.view === memState.view));
  if ($("#mf-list")) $("#mf-list").hidden = map;
  if ($("#mf-pager")) $("#mf-pager").hidden = map;
  if ($("#mf-map")) $("#mf-map").hidden = !map;
}

function memSetView(view) {
  memState.view = view === "map" ? "map" : "list";
  try { localStorage.setItem("mf-view", memState.view); } catch (e) { /* a per-viewer convenience only */ }
  memApplyView();
  fetchFacts();
}

async function renderMap(ids) {
  const box = $("#mf-map");
  if (!box) return;
  memMap.ids = new Set(ids);
  if (!memMap.data) {
    box.innerHTML = `<p class="muted">Karte wird berechnet… (beim ersten Mal einige Sekunden)</p>`;
    try {
      memMap.loading = memMap.loading || getJSON("/api/memory/map");
      memMap.data = await memMap.loading;
    } catch (e) {
      memMap.loading = null;
      if ($("#mf-map")) $("#mf-map").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
      return;
    }
  }
  drawMap();
}

function drawMap() {
  const box = $("#mf-map"), d = memMap.data;
  if (!box || !d) return;
  const pts = d.points || [];
  if (!pts.length) { box.innerHTML = `<p class="muted">Keine Fakten mit Einbettung.</p>`; return; }
  const v = memMap.view || (memMap.view = { x: 0, y: 0, w: MAP_W, h: MAP_H });
  const r = MAP_R * v.w / MAP_W;
  const labels = new Map(memState.themes.map((t) => [t.id, t.label]));
  const sx = (x) => (MAP_PAD + x * (MAP_W - 2 * MAP_PAD)).toFixed(1);
  const sy = (y) => (MAP_PAD + y * (MAP_H - 2 * MAP_PAD)).toFixed(1);
  const ctx = [], on = [];
  for (const p of pts) {
    const hit = memMap.ids.has(p.id);
    if (!hit && p.status !== "current") continue;           // closed / forgotten facts only when selected
    const state = p.status !== "current" ? ` · ${(MEM_STATUS[p.status] || [0, p.status])[1]}` : "";
    const title = `${p.subject} ${p.predicate} ${p.object} — ${p.theme != null ? "Thema: " + (labels.get(p.theme) || p.theme) : "ohne Thema"}${state}`;
    const paint = !hit ? "" : p.status === "current" ? ` fill="${themeColor(p.theme)}"` : ` fill="none" stroke="${themeColor(p.theme)}"`;
    (hit ? on : ctx).push(`<circle class="${hit ? "mp-on" : "mp-ctx"}${memMap.sel === p.id ? " sel" : ""}" data-fact="${escapeHtml(p.id)}"
      cx="${sx(p.x)}" cy="${sy(p.y)}" r="${(hit ? r : r * 0.6).toFixed(2)}"${paint}><title>${escapeHtml(title)}</title></circle>`);
  }
  const pct = Math.round((d.kept || 0) * 100);
  const how = d.method === "tsne"
    ? `t-SNE — von den 10 nächsten Nachbarn eines Fakts liegen auf der Karte im Mittel ${pct} % wieder unter seinen 10 nächsten`
    : `<b>PCA</b> — scikit-learn fehlt (<code>pip install openwiki[analysis]</code>): die Karte erhält nur ${pct} % der Nachbarschaften und taugt kaum zur Orientierung`;
  box.innerHTML = `<div class="mem-ctx-h muted">${how}. ${on.length} von ${pts.length} Fakten gewählt — farbig nach Thema (grau: ohne Thema, hohl: nicht mehr aktuell), die übrigen aktuellen als blasse Punkte. Mausrad zoomt, Ziehen verschiebt, Doppelklick setzt zurück; ein Klick öffnet den Fakt.</div>
    <svg id="mf-svg" class="mf-svg" viewBox="${v.x.toFixed(1)} ${v.y.toFixed(1)} ${v.w.toFixed(1)} ${v.h.toFixed(1)}" role="img" aria-label="Gedächtniskarte">${ctx.join("")}${on.join("")}</svg>`;
  wireMap();
}

function setMapView() {
  const svg = $("#mf-svg"), v = memMap.view;
  if (!svg) return;
  svg.setAttribute("viewBox", `${v.x.toFixed(1)} ${v.y.toFixed(1)} ${v.w.toFixed(1)} ${v.h.toFixed(1)}`);
  const r = MAP_R * v.w / MAP_W;                          // points keep their size on screen at any zoom
  svg.querySelectorAll("circle").forEach((c) => c.setAttribute("r", (c.classList.contains("mp-on") ? r : r * 0.6).toFixed(2)));
}

function wireMap() {
  const svg = $("#mf-svg");
  if (!svg) return;
  const local = (e) => {
    const b = svg.getBoundingClientRect(), v = memMap.view;
    return [v.x + (e.clientX - b.left) / b.width * v.w, v.y + (e.clientY - b.top) / b.height * v.h];
  };
  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const [px, py] = local(e), v = memMap.view;
    const w = Math.min(MAP_W, Math.max(MAP_W / 40, v.w * (e.deltaY < 0 ? 0.8 : 1.25))), h = w * MAP_H / MAP_W;
    memMap.view = { x: px - (px - v.x) * w / v.w, y: py - (py - v.y) * h / v.h, w, h };
    setMapView();
  }, { passive: false });
  let drag = null;
  svg.addEventListener("pointerdown", (e) => {
    memMap.dragged = false;
    drag = { x: e.clientX, y: e.clientY, v: { ...memMap.view }, id: e.pointerId, on: false };
  });
  svg.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.on && Math.hypot(dx, dy) < 4) return;        // a click stays a click (it opens the fact)
    if (!drag.on) { drag.on = true; svg.setPointerCapture(drag.id); svg.classList.add("dragging"); }
    const b = svg.getBoundingClientRect();
    memMap.view = { ...drag.v, x: drag.v.x - dx / b.width * drag.v.w, y: drag.v.y - dy / b.height * drag.v.h };
    setMapView();
  });
  const end = () => { if (drag && drag.on) memMap.dragged = true; drag = null; svg.classList.remove("dragging"); };
  svg.addEventListener("pointerup", end);
  svg.addEventListener("pointercancel", end);
  svg.addEventListener("dblclick", (e) => {
    if (e.target.closest("[data-fact]")) return;
    memMap.view = { x: 0, y: 0, w: MAP_W, h: MAP_H };
    setMapView();
  });
}

function markMapFact(id) {   // the fact open in the detail drawer, ringed on the map
  memMap.sel = id;
  document.querySelectorAll("#mf-svg circle.sel").forEach((c) => c.classList.remove("sel"));
  const c = id ? document.querySelector(`#mf-svg circle[data-fact="${CSS.escape(id)}"]`) : null;
  if (c) { c.classList.add("sel"); c.parentNode.appendChild(c); }
}

function renderFactList(d) {
  const theme = memState.themes.find((t) => t.id === memState.theme);
  $("#mf-theme").innerHTML = (memState.theme == null ? "" :
    `<span class="mf-chip">Thema: ${escapeHtml((theme && theme.label) || "#" + memState.theme)}
      <button class="linkish" id="mf-theme-x" title="Themenfilter entfernen">✕</button></span> `) +
    (memState.session ? `<span class="mf-chip">Sitzung: <code>${escapeHtml(memState.session)}</code>
      <button class="linkish" id="mf-session-x" title="Sitzungsfilter entfernen">✕</button></span>` : "");
  $("#mf-count").textContent = `· ${d.total}`;
  const rows = d.facts.map((f) => `
    <tr class="mem-click st-${f.status}" data-fact="${escapeHtml(f.id)}" title="Details">
      <td><b>${escapeHtml(f.subject)}</b></td><td>${escapeHtml(f.predicate)}</td><td><b>${escapeHtml(f.object)}</b></td>
      <td class="m-when">${memInterval(f)}</td>
      <td>${f.kind ? `<span class="mem-badge kind" title="veränderliche Art — kann von selbst veralten">${MF_KIND_LABEL[f.kind] || f.kind}</span>` : ""}</td>
      <td>${memStatusBadge(f.status)}${memSourceBadge(f)}</td></tr>`).join("");
  $("#mf-list").innerHTML = d.total
    ? `<table class="mem-table mf-table"><thead><tr><th>Subjekt</th><th>Prädikat</th><th>Objekt</th>
        <th>Gültig</th><th>Art</th><th></th></tr></thead><tbody>${rows}</tbody></table>`
    : `<p class="muted">Keine Fakten für diese Auswahl.</p>`;
  const from = d.total ? d.offset + 1 : 0, to = Math.min(d.offset + d.limit, d.total);
  $("#mf-pager").innerHTML = d.total > d.limit ? `
    <button class="secondary" id="mf-prev" ${d.offset ? "" : "disabled"}>‹ zurück</button>
    <span class="muted">${from}–${to} von ${d.total}</span>
    <button class="secondary" id="mf-next" ${to < d.total ? "" : "disabled"}>weiter ›</button>` : "";
}

// Filter the facts by a theme (key "theme", id or null) or a session (key "session", id or "") — both span states.
function memSetFilter(key, value) {
  memState[key] = value;
  memState.offset = 0;
  if (value != null && value !== "") { memState.status = ""; const st = $("#mf-status"); if (st) st.value = ""; }
  fetchFacts();
  const a = $("#mf-anchor");
  if (a) a.scrollIntoView({ behavior: "smooth", block: "start" });
}

// The validity of every record of a fact's attribute (B9 group) on one time axis — when each value held, when it
// changed, which was retracted — the selected record outlined.
function memBars(group, selected) {
  if (!group.length) return "";
  const now = Date.now() / 1000;
  const start = (r) => (r.valid_from != null ? r.valid_from : r.created_at);
  const end = (r) => (r.valid_to != null ? r.valid_to : now);
  const t0 = Math.min(...group.map(start));
  let t1 = Math.max(now, ...group.map(end), ...group.map(start));
  if (t1 - t0 < 86400) t1 = t0 + 86400;
  const W = 600, L = 200, P = W - L - 12, H = 22;
  const x = (t) => L + ((t - t0) / (t1 - t0)) * P;
  const rows = group.map((r, i) => {
    const y = 6 + i * H, s = start(r), w = Math.max(3, x(end(r)) - x(s));
    const label = r.object.length > 30 ? r.object.slice(0, 29) + "…" : r.object;
    const tip = `${r.object} · ${memInterval(r) || "?"} · ${r.status}`;
    return `<g class="mb-row${r.id === selected ? " mb-sel" : ""}" data-fact="${escapeHtml(r.id)}">
      <title>${escapeHtml(tip)}</title>
      <text x="${L - 8}" y="${y + 14}" text-anchor="end" class="mb-label">${escapeHtml(label)}</text>
      <rect x="${x(s).toFixed(1)}" y="${y + 3}" width="${w.toFixed(1)}" height="${H - 8}" rx="3" class="mb-bar mb-${r.status}"/></g>`;
  }).join("");
  const h = 6 + group.length * H + 22, xn = x(now);
  return `<svg class="mb-svg" viewBox="0 0 ${W} ${h}" width="100%" role="img" aria-label="Gültigkeit der Werte">
    ${rows}
    <line x1="${xn.toFixed(1)}" y1="2" x2="${xn.toFixed(1)}" y2="${h - 18}" class="mb-now"/>
    <text x="${L}" y="${h - 4}" class="mb-axis">${memDate(t0)}</text>
    <text x="${W - 12}" y="${h - 4}" text-anchor="end" class="mb-axis">${t1 > now + 86400 ? memDate(t1) : "heute"}</text></svg>
    <div class="muted mb-legend"><span class="mb-key mb-current"></span>aktuell <span class="mb-key mb-past"></span>überholt
      <span class="mb-key mb-future"></span>geplant <span class="mb-key mb-retracted"></span>zurückgezogen
      <span class="mb-key mb-forgotten"></span>vergessen</div>`;
}

function memExcerptHtml(e, back) {        // one session excerpt, with a link into the session viewer (M8)
  const hit = (e.turns.find((t) => t.hit) || e.turns[0] || { n: 0 }).n;
  return `<div class="md-ex"><div class="md-ex-h muted">${escapeHtml((e.ts || "").slice(0, 16).replace("T", " "))} · ${escapeHtml(String(e.session || "").slice(0, 12))}
      <button class="linkish md-ex-open" data-open-session="${escapeHtml(String(e.session))}" data-open-n="${hit}"${back ? ` data-back="${escapeHtml(back)}"` : ""} title="das Gespräch an dieser Stelle öffnen">im Verlauf öffnen</button></div>
    ${e.turns.map((t) => `<div class="md-turn${t.hit ? " hit" : ""}"><b>${escapeHtml(t.speaker || "")}:</b> ${escapeHtml(t.text)}</div>`).join("")}</div>`;
}

function memExcerptsHtml(said, back) {
  if (!said || !said.available)
    return `<p class="muted">Die Sitzungssuche ist hier nicht verfügbar — sie braucht ein Projekt im Second-Brain-Modus.</p>`;
  if (!said.excerpts.length) return `<p class="muted">Keine passende Stelle in den Transkripten gefunden.</p>`;
  const note = said.in_window
    ? `Beste Treffer der Sitzungssuche um ${memDate(said.at)} — wörtlich, Zugangsdaten geschwärzt.`
    : `Kein Treffer um ${memDate(said.at)} — die besten Treffer aus allen Sitzungen.`;
  return `<div class="muted md-note">${note}</div>` + said.excerpts.map((e) => memExcerptHtml(e, back)).join("");
}

function memSessHitsHtml(excerpts) {
  if (!excerpts.length) return `<p class="muted">Kein Beitrag einer früheren Sitzung passt.</p>`;
  return `<div class="mem-ctx-h muted">Volltextsuche in den Sitzungsprotokollen — die besten Beiträge mit je einem Beitrag davor und danach, wörtlich, Zugangsdaten geschwärzt.</div>`
    + excerpts.map((e) => memExcerptHtml(e, null)).join("");
}

// -- Memory · sessions in the browser (Direction K, M8) ----------------------
// The conversations behind the facts, by day — what was said, how much by the user, the facts learned that day — and
// a viewer for any stretch of a session. Redacted and screened like everything shown, and plain text: a transcript can
// hold pasted web pages or mails, so nothing in it is rendered as HTML.

const memSess = { data: null, loading: null, view: null };
const SV_STEP = 40;                         // turns loaded per step in the viewer

function svSpeaker(s) { return s === "User" ? "Nutzer" : s === "Assistant" ? "Assistent" : (s || "—"); }

async function loadSessions() {
  if (!$("#mem-sess")) return null;
  try {
    memSess.loading = memSess.loading || getJSON("/api/sessions");
    memSess.data = await memSess.loading;
  } catch (e) {
    memSess.loading = null;
    if ($("#sess-body")) $("#sess-body").innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return null;
  }
  renderSessions();
  return memSess.data;
}

function renderSessions() {
  const d = memSess.data, body = $("#sess-body");
  if (!body || !d) return;
  if (!d.available) {
    $("#sess-sum").textContent = "· keine Protokolle";
    body.innerHTML = `<p class="muted">Keine Sitzungsprotokolle — die Sitzungssuche gehört zu Projekten im Second-Brain-Modus (die Claude-Code-Transkripte des Repos, <code>[memory] transcripts</code>, Sitzungsquellen).</p>`;
    return;
  }
  const active = d.days.filter((x) => x.turns).length;
  $("#sess-sum").textContent = `· ${d.turns} Beiträge an ${active} ${active === 1 ? "Tag" : "Tagen"} · ${d.sessions} ${d.sessions === 1 ? "Protokoll" : "Protokolle"}`;
  const rows = d.days.map((x) => `<tr class="mem-click" data-day="${escapeHtml(x.day)}" title="${x.turns ? "das Gespräch dieses Tages öffnen" : "kein Protokoll an diesem Tag — die gelernten Fakten zeigen"}">
      <td>${escapeHtml(x.day)}</td>
      <td>${x.turns ? `${x.turns} <span class="muted">(${x.user} vom Nutzer)</span>` : `<span class="muted">—</span>`}</td>
      <td>${x.facts || `<span class="muted">—</span>`}</td>
      <td class="muted">${x.ranges.map((r) => escapeHtml(String(r.session).slice(0, 8))).join(", ")}</td></tr>`).join("");
  const undated = (d.undated || []).map((s) => `<tr class="mem-click" data-open-session="${escapeHtml(s.session)}" data-open-n="0">
      <td>ohne Datum</td><td>${s.turns}</td><td></td><td class="muted">${escapeHtml(String(s.session).slice(0, 24))}</td></tr>`).join("");
  body.innerHTML = `<div class="muted an-note">Je Tag (UTC) die Beiträge aller Protokolle und die an diesem Tag gelernten Fakten; ein Klick öffnet das Gespräch. Die Volltextsuche über alle Protokolle: Feld „Abruf &amp; Kontext“, Knopf <b>Sitzungen</b>.</div>
    <div class="sess-list"><table class="mem-table sess-table"><thead><tr><th>Tag</th><th>Beiträge</th><th>Fakten gelernt</th><th>Protokoll</th></tr></thead>
      <tbody>${rows}${undated}</tbody></table></div>`;
}

function svTurnHtml(t, hit) {
  return `<div class="sv-turn ${t.speaker === "User" ? "sv-user" : "sv-other"}${t.n === hit ? " hit" : ""}" id="sv-n-${t.n}">
    <div class="sv-h"><b>${escapeHtml(svSpeaker(t.speaker))}</b> <span class="muted">${escapeHtml((t.ts || "").slice(11, 16))} · #${t.n}</span></div>
    <div class="sv-text">${escapeHtml(t.text)}</div>
    ${t.cut ? `<button class="linkish sv-full" data-n="${t.n}">ganz zeigen (${t.chars.toLocaleString("de-DE")} Zeichen)</button>` : ""}</div>`;
}

function renderViewer() {
  const v = memSess.view, box = $("#mem-detail");
  if (!v || !box) return;
  const lo = v.turns.length ? v.turns[0].n : v.from, hi = v.turns.length ? v.turns[v.turns.length - 1].n : v.to;
  const day = v.day || ((v.turns[0] && v.turns[0].ts) || "").slice(0, 10);
  const others = (v.ranges || []).filter((r) => r.session !== v.session);
  box.innerHTML = `<div class="md-head"><div class="md-title"><b>Gespräch</b>${day ? ` · ${escapeHtml(day)}` : ""}
        <span class="muted">· Protokoll <code>${escapeHtml(String(v.session).slice(0, 12))}</code></span></div>
      <button class="linkish md-close" title="Schließen (Esc)">✕</button></div>
    ${v.back ? `<button class="linkish md-back" data-fact="${escapeHtml(v.back)}">← zurück zum Fakt</button>` : ""}
    <div class="muted md-note">Beiträge ${lo}–${hi} von ${v.first}–${v.last} · wörtlich, Zugangsdaten geschwärzt, anweisungsartige Sätze zurückgehalten.</div>
    ${v.day && v.facts ? `<button class="linkish" data-facts-day="${escapeHtml(v.day)}">${v.facts} an diesem Tag gelernte Fakten</button><div id="sv-facts"></div>` : ""}
    ${others.length ? `<div class="muted md-note">Weitere Protokolle an diesem Tag: ${others.map((r) => `<button class="linkish" data-open-session="${escapeHtml(r.session)}" data-open-n="${r.from}">${escapeHtml(String(r.session).slice(0, 8))} (${r.turns})</button>`).join(" ")}</div>` : ""}
    ${lo > v.first ? `<button class="secondary sv-more" data-dir="-1">↑ ${Math.min(SV_STEP, lo - v.first)} frühere Beiträge</button>` : ""}
    <div class="sv-turns">${v.turns.map((t) => svTurnHtml(t, v.hit)).join("") || `<p class="muted">—</p>`}</div>
    ${hi < v.last ? `<button class="secondary sv-more" data-dir="1">↓ ${Math.min(SV_STEP, v.last - hi)} spätere Beiträge</button>` : ""}`;
}

async function openSession(v) {
  const box = $("#mem-detail");
  if (!box) return;
  markMapFact(null);
  box.hidden = false;
  box.innerHTML = `<p class="muted">Wird geladen…</p>`;
  let w;
  try {
    w = await getJSON(`/api/sessions/turns?session=${encodeURIComponent(v.session)}&from=${v.from}&to=${v.to}`);
  } catch (e) {
    box.innerHTML = `<button class="linkish md-close">✕</button><p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  memSess.view = Object.assign({}, v, { first: w.first, last: w.last, turns: w.turns });
  renderViewer();
  const hit = v.hit != null ? document.getElementById("sv-n-" + v.hit) : null;
  if (hit) hit.scrollIntoView({ block: "center" }); else box.scrollTop = 0;
}

function openSessionAt(session, n, back) {
  return openSession({ session, from: Math.max(0, n - 12), to: n + 12, hit: n, back: back || null });
}

async function openDay(day) {
  const d = memSess.data || await loadSessions();
  const box = $("#mem-detail");
  if (!box || !d || !d.available) return;
  const x = (d.days || []).find((y) => y.day === day) || { day, turns: 0, facts: 0, ranges: [] };
  if (!x.ranges.length) {                   // facts learned that day, but no transcript of it
    markMapFact(null);
    memSess.view = null;
    box.hidden = false;
    box.innerHTML = `<div class="md-head"><div class="md-title"><b>${escapeHtml(day)}</b></div><button class="linkish md-close" title="Schließen (Esc)">✕</button></div>
      <p class="muted">Kein Protokoll an diesem Tag${x.facts ? ` — aber ${x.facts} gelernte Fakten (etwa aus Schreibvorgängen des Agenten oder einem Tag, dessen Transkript fehlt)` : ""}.</p>
      ${x.facts ? `<button class="linkish" data-facts-day="${escapeHtml(day)}">die gelernten Fakten zeigen</button><div id="sv-facts"></div>` : ""}`;
    return;
  }
  const r = x.ranges[0];
  return openSession({ session: r.session, from: r.from, to: Math.min(r.to, r.from + 2 * SV_STEP - 1), day,
                       ranges: x.ranges, facts: x.facts });
}

async function svMore(dir) {
  const v = memSess.view, box = $("#mem-detail");
  if (!v || !v.turns.length || !box) return;
  const lo = v.turns[0].n, hi = v.turns[v.turns.length - 1].n;
  const [from, to] = dir < 0 ? [Math.max(v.first, lo - SV_STEP), lo - 1] : [hi + 1, Math.min(v.last, hi + SV_STEP)];
  if (to < from) return;
  let w;
  try {
    w = await getJSON(`/api/sessions/turns?session=${encodeURIComponent(v.session)}&from=${from}&to=${to}`);
  } catch (e) {
    alert(`Fehler: ${e.message}`);
    return;
  }
  const anchor = dir < 0 ? box.querySelector(".sv-turn") : null;   // earlier turns go above: keep the view still
  const top = anchor ? anchor.getBoundingClientRect().top : 0;
  v.turns = dir < 0 ? w.turns.concat(v.turns) : v.turns.concat(w.turns);
  renderViewer();
  const again = anchor ? document.getElementById(anchor.id) : null;
  if (again) box.scrollTop += again.getBoundingClientRect().top - top;
}

async function svFull(n) {
  const v = memSess.view;
  if (!v) return;
  try {
    const w = await getJSON(`/api/sessions/turns?session=${encodeURIComponent(v.session)}&from=${n}&to=${n}&full=1`);
    const i = v.turns.findIndex((t) => t.n === n);
    if (w.turns[0] && i >= 0) {
      v.turns[i] = w.turns[0];
      const el = document.getElementById("sv-n-" + n);
      if (el) el.outerHTML = svTurnHtml(w.turns[0], v.hit);
    }
  } catch (e) {
    alert(`Fehler: ${e.message}`);
  }
}

async function svFacts(day) {
  const box = $("#sv-facts");
  if (!box) return;
  if (box.innerHTML) { box.innerHTML = ""; return; }
  try {
    const d = await getJSON(`/api/analyze/memory/period?start=${Date.parse(day + "T00:00:00Z") / 1000}&bucket=day`);
    box.innerHTML = `<div class="ot-list">${(d.learned || []).map((f) => `<div class="ot-fact mem-click" data-fact="${escapeHtml(f.id)}">
      <b>${escapeHtml(f.subject)}</b> ${escapeHtml(f.predicate)} <b>${escapeHtml(f.object)}</b> ${memStatusBadge(f.status)}</div>`).join("")
      || `<p class="muted">—</p>`}</div>`;
  } catch (e) {
    box.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  }
}

function memLinkList(items) {
  return items.map((r) => `<div class="mem-click md-link" data-fact="${escapeHtml(r.id)}"><b>${escapeHtml(r.subject)}</b>
    ${escapeHtml(r.predicate)} <b>${escapeHtml(r.object)}</b> <span class="mem-when">${memInterval(r)}</span>
    ${memStatusBadge(r.status)}</div>`).join("");
}

function memDetailHtml(d) {
  const f = d.fact;
  const row = (k, v) => (v ? `<dt>${k}</dt><dd>${v}</dd>` : "");
  const dl = [
    row("Gültig", memInterval(f) || "—"),
    row("Erfasst", memDate(f.created_at) + (f.expired_at != null ? ` · zurückgezogen ${memDate(f.expired_at)}` : "")),
    row("Zuletzt gesagt", memDate(f.last_seen)),
    row("Konfidenz", f.confidence > 1 ? `${f.confidence} — mehrfach bestätigt` : String(f.confidence)),
    row("Quelle", MF_SOURCE_LABEL[f.source] || "—"),
    row("Art", f.kind ? `${MF_KIND_LABEL[f.kind] || f.kind} — veraltet von selbst; im Abruf zählt hier die Aktualität`
                      : "zeitlos — im Abruf zählt nur die Relevanz"),
    row("Sitzung", f.session_id
      ? `<button class="linkish" data-session="${escapeHtml(f.session_id)}" title="Nur die Fakten dieser Sitzung zeigen"><code>${escapeHtml(f.session_id)}</code></button>`
        + ((/\d{4}-\d{2}-\d{2}/.exec(f.session_id) || [])[0]   // a backfilled or agent day: its conversation (M8)
          ? ` · <button class="linkish" data-day="${/\d{4}-\d{2}-\d{2}/.exec(f.session_id)[0]}" title="das Gespräch dieses Tages öffnen">Gespräch dieses Tages</button>` : "")
      : "?"),
    f.forgotten_at != null ? row("Vergessen", `${memDate(f.forgotten_at)} · ${escapeHtml(f.forgotten || "")}`) : "",
    d.theme ? row("Thema", `<button class="linkish md-theme" data-tid="${d.theme.id}">${escapeHtml(d.theme.label || "Thema")}</button>
      <span class="muted">· ${d.theme.size} Fakten</span>`) : "",
  ].join("");
  const links = (d.supersedes.length ? `<h4>Hat ersetzt</h4>${memLinkList(d.supersedes)}` : "") +
    (d.superseded_by.length ? `<h4>Ersetzt durch</h4>${memLinkList(d.superseded_by)}` : "");
  return `<div class="md-head"><div class="md-title"><b>${escapeHtml(f.subject)}</b> ${escapeHtml(f.predicate)}
      <b>${escapeHtml(f.object)}</b> ${memStatusBadge(f.status)}${memSourceBadge(f)}</div>
      <button class="linkish md-close" title="Schließen (Esc)">✕</button></div>
    <dl class="md-dl">${dl}</dl>
    <h4>Verlauf dieses Attributs <span class="muted">· ${d.group.length} ${d.group.length === 1 ? "Wert" : "Werte"}</span></h4>
    ${memBars(d.group, f.id)}
    ${links}
    <h4>Wo es gesagt wurde</h4>${memExcerptsHtml(d.said, f.id)}`;
}

async function openFact(id) {
  const box = $("#mem-detail");
  if (!box || !id) return;
  markMapFact(id);
  box.hidden = false;
  box.innerHTML = `<p class="muted">Wird geladen…</p>`;
  try {
    box.innerHTML = memDetailHtml(await getJSON("/api/memory/fact/" + encodeURIComponent(id)));
  } catch (e) {
    box.innerHTML = `<button class="linkish md-close">✕</button><p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  }
  box.scrollTop = 0;
}

function closeFact() {
  const box = $("#mem-detail");
  if (box) box.hidden = true;
  markMapFact(null);
}

function wireMemoryBrowse() {
  const root = $("#mem-root");
  if (!root) return;
  root.addEventListener("click", (e) => {
    const t = e.target;
    if (memMap.dragged && t.closest("#mf-svg")) { memMap.dragged = false; return; }   // the end of a pan
    const view = t.closest(".mf-view");
    if (view) return memSetView(view.dataset.view);
    if (t.closest(".md-close")) return closeFact();
    const open = t.closest("[data-open-session]");      // the session viewer (M8): at a turn, a day, more turns
    if (open) return openSessionAt(open.dataset.openSession, Number(open.dataset.openN || 0), open.dataset.back);
    const day = t.closest("[data-day]");
    if (day) return openDay(day.dataset.day);
    const factsDay = t.closest("[data-facts-day]");
    if (factsDay) return svFacts(factsDay.dataset.factsDay);
    const svm = t.closest(".sv-more");
    if (svm) return svMore(Number(svm.dataset.dir));
    const svf = t.closest(".sv-full");
    if (svf) return svFull(Number(svf.dataset.n));
    const theme = t.closest("[data-tid]");             // not data-theme: <html data-theme> is the colour scheme
    if (theme) { closeFact(); return memSetFilter("theme", Number(theme.dataset.tid)); }
    const session = t.closest("[data-session]");
    if (session) { closeFact(); return memSetFilter("session", session.dataset.session); }
    if (t.closest("#mf-theme-x")) return memSetFilter("theme", null);
    if (t.closest("#mf-session-x")) return memSetFilter("session", "");
    if (t.closest("#mf-prev")) { memState.offset = Math.max(0, memState.offset - memState.limit); return fetchFacts(); }
    if (t.closest("#mf-next")) { memState.offset += memState.limit; return fetchFacts(); }
    const more = t.closest(".mt-more");
    if (more) {
      const sum = more.parentElement.querySelector(".mt-sum");
      sum.hidden = !sum.hidden;
      more.textContent = sum.hidden ? "▸" : "▾";
      return;
    }
    const fact = t.closest("[data-fact]");
    if (fact && fact.dataset.fact) openFact(fact.dataset.fact);
  });
  const q = $("#mf-q");
  q.addEventListener("input", () => {
    clearTimeout(memState.timer);
    memState.timer = setTimeout(() => { memState.q = q.value.trim(); memState.offset = 0; fetchFacts(); }, 250);
  });
  for (const [sel, key] of [["#mf-status", "status"], ["#mf-source", "source"], ["#mf-kind", "kind"], ["#mf-sort", "sort"]])
    $(sel).addEventListener("change", (e) => { memState[key] = e.target.value; memState.offset = 0; fetchFacts(); });
  const tq = $("#mt-q");
  if (tq) tq.addEventListener("input", () => {
    const v = tq.value.trim().toLowerCase();
    root.querySelectorAll(".mt-row").forEach((r) => { r.hidden = v && !r.dataset.text.includes(v); });
  });
  if (!memState.keyWired) {                       // once per page: Esc closes the detail
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeFact(); });
    memState.keyWired = true;
  }
  memState.view = memStoredView();
  Object.assign(memMap, { data: null, loading: null, view: null, sel: null });   // fresh facts on each visit
  Object.assign(memSess, { data: null, loading: null, view: null });
  loadSessions();                                 // the session list's summary, in the background
  memApplyView();
  fetchFacts();
}

async function renderMemory() {
  const content = $("#content");
  content.innerHTML = `<p class="muted">Wird geladen…</p>`;
  let data;
  try {
    data = await getJSON("/api/memory");
  } catch (e) {
    content.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  if (!data.available) {
    content.innerHTML = `<div class="mem-head"><strong>Gedächtnis</strong></div>` + memReasonHtml(data);
    return;
  }
  content.innerHTML = renderMemoryView(data);
  wireMemory();
  content.scrollTop = 0;
  if (memState.pendingFact) {                 // a fact clicked elsewhere (the Dynamik chart) opens here
    openFact(memState.pendingFact);
    memState.pendingFact = null;
  }
  if (memState.pendingDay) {                  // "Gespräch dieses Tages" from the Dynamik chart (M8)
    openDay(memState.pendingDay);
    memState.pendingDay = null;
  }
}

function wireMemory() {
  document.querySelectorAll(".mem-decide").forEach((btn) => btn.addEventListener("click", async () => {
    const decision = btn.dataset.decision;
    const body = btn.dataset.all ? { all: true } : { ids: [btn.dataset.id] };
    btn.disabled = true;
    try {
      await postJSON(`/api/memory/${decision}`, body);
    } catch (e) {
      btn.disabled = false;
      alert(`Fehler: ${e.message}`);
      return;
    }
    renderMemory();
  }));
  wireMemoryBrowse();
  wireCare();
  const q = $("#mem-q");
  const out = $("#mem-out");
  if (!q) return;
  const asOf = $("#mem-asof"), knownAt = $("#mem-knownat");
  const run = async (mode) => {
    const query = q.value.trim();
    if (!query) return;
    out.hidden = false;
    out.innerHTML = `<p class="muted">…</p>`;
    const as_of = asOf.value || null, known_at = knownAt.value || null;
    const view = [as_of ? `gültig am ${as_of}` : "", known_at ? `Wissensstand vom ${known_at}` : ""]
      .filter(Boolean).join(" · ");
    const viewNote = view ? `<div class="mem-ctx-h muted">Zeitpunkt: ${view}</div>` : "";
    try {
      if (mode === "context") {
        const d = await postJSON("/api/context", { query, as_of });
        out.innerHTML = (as_of ? `<div class="mem-ctx-h muted">Zeitpunkt: gültig am ${as_of} — so hätte der Kontext damals ausgesehen</div>` : "")
          + memHookHtml(d);
      } else if (mode === "timeline") {
        const d = await postJSON("/api/timeline", { query });
        out.innerHTML = memTimelineHtml(d.groups || []);
      } else if (mode === "sessions") {
        const d = await getJSON(`/api/sessions/search?q=${encodeURIComponent(query)}&k=8`);
        out.innerHTML = memSessHitsHtml(d.excerpts || []);
      } else {
        const d = await postJSON("/api/recall", { query, k: 8, as_of, known_at });
        const facts = d.facts || [];
        out.innerHTML = viewNote + (facts.length
          ? memExplainHead(d.explain) + memHitsHtml(facts, d.explain, d.k)
          : `<p class="muted">Keine passenden Erinnerungen${view ? " zu diesem Zeitpunkt" : ""}.</p>`);
      }
    } catch (e) {
      out.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    }
  };
  $("#mem-recall-btn").addEventListener("click", () => run("recall"));
  $("#mem-context-btn").addEventListener("click", () => run("context"));
  $("#mem-timeline-btn").addEventListener("click", () => run("timeline"));
  $("#mem-sess-btn").addEventListener("click", () => run("sessions"));
  $("#mem-when-clear").addEventListener("click", () => { asOf.value = ""; knownAt.value = ""; run("recall"); });
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") run("recall"); });
}
async function loadDoc(name) {
  if (state.docs[name]) return state.docs[name];
  const res = await fetch("/static/" + name + ".md");
  if (!res.ok) throw new Error(`${name}.md: ${res.status}`);
  const md = await res.text();
  state.docs[name] = md;
  return md;
}
async function renderDoc(name) {
  const content = $("#content");
  content.innerHTML = `<p class="muted">Wird geladen…</p>`;
  try {
    content.innerHTML = marked.parse(await loadDoc(name));
    wireRunActions();
    content.scrollTop = 0;
  } catch (e) {
    content.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  }
}
// Turn tutorial `run:<kind>:<arg>` links into buttons that drive the real UI.
function wireRunActions() {
  document.querySelectorAll("#content a").forEach((a) => {
    const href = a.getAttribute("href") || "";
    if (!href.startsWith("run:")) return;
    const rest = href.slice(4);
    const sep = rest.indexOf(":");
    if (sep < 0) return;
    const kind = rest.slice(0, sep);
    let arg = rest.slice(sep + 1);
    try { arg = decodeURIComponent(arg); } catch (_) { /* keep raw */ }
    a.classList.add("run-action");
    a.addEventListener("click", (e) => { e.preventDefault(); runAction(kind, arg); });
  });
}
// -- project tab (manifest, sources, build status, registry) ---------------

async function loadProjectBadge() {
  const badge = $("#project-badge");
  if (!badge.dataset.wired) {                    // the badge opens the project switcher (v0.120)
    badge.dataset.wired = "1";
    badge.addEventListener("click", (e) => { e.stopPropagation(); openProjectMenu(); });
    wireProjectMenu();
  }
  try {
    const data = await getJSON("/api/project");
    badge.textContent = data && data.project ? "📁 " + data.project.name + " ▾" : "📁 Projekt öffnen… ▾";
    badge.title = (data && data.project ? data.project.root + " — " : "") + "Projekt wechseln";
    badge.hidden = false;
  } catch (_) { /* older server — ignore */ }
}

// -- project switcher (v0.120) -----------------------------------------------
// The header badge lists the projects — the one served now, the registered ones and those found next to them — and
// takes any folder with an openwiki.toml. A switch builds the server's app for that project (index, graph, models from
// its manifest); the page then reloads, since everything it shows belongs to the old one.

async function openProjectMenu(force) {
  const menu = $("#project-menu");
  if (!menu) return;
  if (!menu.hidden && !force) { menu.hidden = true; return; }
  menu.hidden = false;
  menu.innerHTML = `<p class="muted">Projekte werden gesucht…</p>`;
  let d;
  try {
    d = await getJSON("/api/projects");
  } catch (e) {
    menu.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
    return;
  }
  menu.innerHTML = projectMenuHtml(d);
  const input = $("#pm-path");
  if (input && !d.projects.length) input.focus();
}

function projectMenuHtml(d) {
  const tag = (cls, text, title) => `<span class="mem-badge ${cls}" title="${escapeHtml(title)}">${text}</span>`;
  const rows = d.projects.map((p) => {
    const tags = [p.memory ? tag("plan", "Second Brain", "das Gedächtnis ist an ([memory] enabled)") : "",
                  p.error ? tag("sup", "fehlerhaft", p.error)
                    : !p.built ? tag("kind", "nicht gebaut", "noch kein Wiki oder Index — im Projektordner: owiki build") : "",
                  p.registered ? "" : tag("cut", "gefunden", "nicht registriert — neben einem bekannten Projekt gefunden")].join("");
    const off = p.current || p.error || !d.switchable;
    return `<button class="pm-row${p.current ? " current" : ""}" data-root="${escapeHtml(p.root)}" ${off ? "disabled" : ""}
        title="${p.current ? "wird gerade gezeigt" : "zu diesem Projekt wechseln"}">
      <span class="pm-top"><span class="pm-name">${p.current ? "✓ " : ""}${escapeHtml(p.name)}</span>${tags}</span>
      <span class="pm-path">${escapeHtml(p.root)}${p.sources != null ? ` · ${p.sources} ${p.sources === 1 ? "Quelle" : "Quellen"}` : ""}</span></button>`;
  }).join("");
  return `<div class="pm-h"><b>Projekt wechseln</b><button class="linkish pm-close" title="Schließen (Esc)">✕</button></div>
    ${d.switchable ? "" : `<p class="muted pm-note">Dieser Server hält seinen Graphen schreibend (<code>serve --sync</code>) und kann nicht wechseln — starte ihn im anderen Projekt neu.</p>`}
    <div class="pm-list">${rows || `<p class="muted pm-note">Keine Projekte bekannt — öffne einen Ordner:</p>`}</div>
    <form id="pm-open" class="pm-open">
      <input id="pm-path" type="text" spellcheck="false" placeholder="Ordner mit openwiki.toml, z. B. G:\\Projekte\\mein-wiki" ${d.switchable ? "" : "disabled"}>
      <button type="submit" ${d.switchable ? "" : "disabled"}>Öffnen</button></form>
    <label class="pm-remember"><input type="checkbox" id="pm-remember" checked> neue Projekte in der Projektliste merken
      <span class="muted">(~/.openwiki/registry.toml)</span></label>
    <p class="muted pm-note">Der Wechsel gilt für diesen Server und jedes offene Fenster; die Kommandozeile und die Hooks bleiben unberührt.</p>`;
}

async function switchProject(root) {
  const menu = $("#project-menu");
  const remember = !!($("#pm-remember") ? $("#pm-remember").checked : true);
  menu.hidden = false;
  menu.innerHTML = `<p class="muted">Projekt wird geöffnet… (Index laden, wartende Schreibvorgänge übernehmen)</p>`;
  try {
    await postJSON("/api/projects/switch", { root, remember });
  } catch (e) {
    menu.innerHTML = `<div class="pm-h"><b>Wechsel fehlgeschlagen</b><button class="linkish pm-close">✕</button></div>
      <p class="pm-note">${escapeHtml(e.message)}</p><button class="linkish" id="pm-back">← zur Liste</button>`;
    return;
  }
  location.href = "/";                           // everything this page loaded belongs to the old project
}

function wireProjectMenu() {
  const menu = $("#project-menu");
  menu.addEventListener("click", (e) => {
    e.stopPropagation();
    const t = e.target;
    if (t.closest(".pm-close")) { menu.hidden = true; return; }
    if (t.closest("#pm-back")) { openProjectMenu(true); return; }
    const row = t.closest(".pm-row");
    if (row && !row.disabled) switchProject(row.dataset.root);
  });
  menu.addEventListener("submit", (e) => {
    e.preventDefault();
    const path = ($("#pm-path").value || "").trim();
    if (path) switchProject(path);
  });
  document.addEventListener("click", () => { menu.hidden = true; });      // a click elsewhere closes it
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu.hidden = true; });
}

async function renderProject() {
  const content = $("#content");
  content.innerHTML = `<p class="muted">Wird geladen…</p>`;
  try {
    const data = await getJSON("/api/project");
    if (!data.project) {
      content.innerHTML = `<div class="project-view"><h2>Kein Projekt aktiv</h2>` +
        `<p class="muted">Der Server läuft ohne OpenWiki-Projekt (direkte Pfade). ` +
        `Öffne ein Projekt (einen Ordner mit <code>openwiki.toml</code>) — ` +
        `<button class="linkish" id="proj-switch-open">Projekt öffnen…</button> — ` +
        `oder erstelle eines mit <code>owiki init</code>.</p></div>`;
      $("#proj-switch-open").addEventListener("click", (e) => { e.stopPropagation(); openProjectMenu(true); });
      content.scrollTop = 0;
      return;
    }
    const p = data.project;
    const esc = escapeHtml;
    const labels = { up_to_date: "aktuell", stale: "veraltet", missing: "fehlt" };
    const badge = (s) => `<span class="pbadge pbadge-${s}">${labels[s] || s}</span>`;
    const kv = (obj) => `<table class="proj-kv"><tbody>` +
      Object.entries(obj).map(([k, v]) =>
        `<tr><td><code>${esc(k)}</code></td><td><code>${esc(String(v))}</code></td></tr>`).join("") +
      `</tbody></table>`;

    const sources = p.sources.map((s) =>
      `<li>${s.exists ? "✓" : "✗"} <code>${esc(s.path)}</code>${s.exists ? "" : ' <span class="muted">(fehlt)</span>'}</li>`
    ).join("") || `<li class="muted">(keine Quellen)</li>`;

    const fmtDur = (s) => (s == null ? "" : (s >= 1 ? s.toFixed(1) + " s" : Math.round(s * 1000) + " ms"));
    const fmtLlm = (l) => (l && l.calls
      ? `${l.calls} Aufruf(e) · ${(l.prompt_tokens || 0) + (l.eval_tokens || 0)} Tokens` : "");
    const stages = p.stages.map((st) => {
      const stats = Object.keys(st.stats || {}).length
        ? `<span class="muted">${esc(JSON.stringify(st.stats))}</span>` : "";
      return `<tr><td><code>${st.name}</code></td><td>${badge(st.status)}</td>` +
             `<td class="muted">${esc(st.built || "")}</td>` +
             `<td class="num">${fmtDur(st.duration_s)}</td>` +
             `<td class="muted">${fmtLlm(st.llm)}</td><td>${stats}</td></tr>`;
    }).join("");

    const cfg = p.settings || {};
    const settingsHtml = `<div class="proj-cols">
      <div><h4>build</h4>${kv(cfg.build || {})}</div>
      <div><h4>models</h4>${kv(cfg.models || {})}</div>
      <div><h4>graph</h4>${kv(cfg.graph || {})}</div>
      <div><h4>serve</h4>${kv(cfg.serve || {})}</div>
      <div><h4>memory</h4>${kv(cfg.memory || {})}</div>
    </div>`;

    const ont = p.ontology || [];
    const ontHtml = ont.length
      ? `<ul class="proj-list">${ont.map((o) =>
          `<li><code>${esc(o.name)}</code>${o.description ? " — <span class=\"muted\">" + esc(o.description) + "</span>" : ""}</li>`).join("")}</ul>`
      : `<p class="muted">Standard-Ontologie (kein <code>entity_types</code> gesetzt).</p>`;

    const ix = p.index;
    const indexHtml = ix
      ? kv({ "Embedding-Modell": ix.model, "Dimensionen": ix.dim, "Chunks": ix.chunks })
      : `<p class="muted">Kein Index geladen.</p>`;

    let graphHtml;
    const g = p.graph;
    if (g) {
      const et = g.entity_types || [];
      const maxN = et.reduce((m, x) => Math.max(m, x.count), 0) || 1;
      const typesHtml = et.length
        ? `<div class="ent-bars">${et.map((x) =>
            `<div class="ent-bar"><span class="ent-name">${esc(x.type)}</span>` +
            `<span class="ent-track"><span class="ent-fill" style="width:${Math.round(100 * x.count / maxN)}%"></span></span>` +
            `<span class="ent-count">${x.count}</span></div>`).join("")}</div>`
        : `<p class="muted">(keine Entitäten — mit <code>entities = true</code> bauen)</p>`;
      graphHtml = `<div class="proj-cols">
        <div><h4>Knoten</h4>${kv({ Page: g.pages, Chunk: g.chunks, Entity: g.entities })}</div>
        <div><h4>Kanten</h4>${kv({
          "CHILD_OF (Hierarchie)": g.child_of, "NEXT (Reihenfolge)": g.next,
          "PART_OF (Chunk→Page)": g.part_of, "SIMILAR_TO (ähnlich)": g.similar_to,
          "REFERENCES (Verweise)": g.references, "MENTIONS (Begriffe)": g.mentions,
          "RELATED_TO (Beziehungen)": g.relations })}</div>
      </div>
      <h4>Entitätstypen (Verteilung)</h4>${typesHtml}`;
    } else {
      graphHtml = `<p class="muted">Kein Graph geladen (mit <code>openwiki build</code> erzeugen).</p>`;
    }

    const comms = p.communities || [];
    const commHtml = comms.length
      ? `<div class="comm-list">${comms.map((c) =>
          `<div class="comm-card"><div class="comm-head">` +
          `<span class="comm-label">${esc(c.label)}</span>` +
          `<span class="comm-size">${c.size} Seiten</span></div>` +
          `<p class="comm-summary">${esc(c.summary || "")}</p></div>`).join("")}</div>`
      : `<p class="muted">Keine Communities — mit <code>openwiki communities</code> erzeugen ` +
        `(ermöglicht <code>openwiki ask --global</code>).</p>`;
    // Global search: a thematic question answered from the community summaries.
    const askBox = comms.length ? `<div class="global-ask">
        <div class="global-ask-row">
          <input id="global-q" type="text" autocomplete="off"
                 placeholder="Thematische Frage über das gesamte Wissen…" />
          <button id="global-ask-btn">Global fragen</button>
        </div>
        <p class="muted global-hint">Beantwortet aus den Themen-Zusammenfassungen oben (ein Chat-Aufruf).</p>
        <div id="global-result" class="global-result"></div>
      </div>` : "";

    const registry = (data.registry || []).map((r) =>
      `<li>${r.active ? "★" : "•"} <code>${esc(r.name)}</code> <span class="muted">${esc(r.path)}</span>
        <button class="linkish" data-switch-root="${esc(r.path)}" title="zu diesem Projekt wechseln">öffnen</button></li>`
    ).join("") || `<li class="muted">(keine registrierten Projekte)</li>`;

    content.innerHTML = `<div class="project-view">
      <h2>📁 ${esc(p.name)}</h2>
      ${p.description ? `<p>${esc(p.description)}</p>` : ""}
      <p class="muted"><code>${esc(p.root)}</code></p>

      <h3>Quellen <span class="muted">(${p.sources.length})</span></h3>
      <ul class="proj-list">${sources}</ul>

      <h3>Build-Status</h3>
      <table class="proj-table">
        <thead><tr><th>Stufe</th><th>Status</th><th>Gebaut</th><th>Dauer</th><th>LLM</th><th>Statistik</th></tr></thead>
        <tbody>${stages}</tbody>
      </table>
      <p class="muted">Neu bauen mit <code>openwiki build</code> — inkrementell, nur veraltete Stufen.</p>

      <h3>Einstellungen <span class="muted">(alle Pipeline-Parameter)</span></h3>${settingsHtml}

      <h3>Ontologie <span class="muted">(Entitätstypen)</span></h3>${ontHtml}

      <h3>Wissensgraph</h3>${graphHtml}

      <h3>Themen <span class="muted">(Communities · ${comms.length})</span></h3>${commHtml}${askBox}

      <h3>Semantischer Index</h3>${indexHtml}

      <h3>Registrierte Projekte <button class="linkish" id="proj-switch-open">Projekt wechseln…</button></h3>
      <ul class="proj-list">${registry}</ul>
    </div>`;
    content.querySelectorAll("[data-switch-root]").forEach((b) =>
      b.addEventListener("click", () => switchProject(b.dataset.switchRoot)));
    $("#proj-switch-open").addEventListener("click", (e) => { e.stopPropagation(); openProjectMenu(true); });
    const askBtn = $("#global-ask-btn");
    if (askBtn) {
      askBtn.addEventListener("click", runGlobalAsk);
      $("#global-q").addEventListener("keydown", (e) => { if (e.key === "Enter") runGlobalAsk(); });
    }
    content.scrollTop = 0;
  } catch (e) {
    content.innerHTML = `<p class="muted">Projekt nicht verfügbar: ${escapeHtml(e.message)}</p>`;
  }
}

// Global search: a thematic question answered from the community summaries.
async function runGlobalAsk() {
  const input = $("#global-q");
  const q = (input && input.value || "").trim();
  if (!q) return;
  const btn = $("#global-ask-btn"), out = $("#global-result");
  if (btn) btn.disabled = true;
  if (out) out.innerHTML = `<p class="muted">Antwort wird generiert… (kann 10–30 s dauern)</p>`;
  try {
    const d = await postJSON("/api/global", { question: q });
    const cited = new Set(d.cited || []);
    const comms = (d.communities || []).map((c) =>
      `<li>${cited.has(c.marker) ? "★" : "•"} <span class="gc-marker">[${c.marker}]</span> ` +
      `${escapeHtml(c.label)} <span class="muted">(${c.size} Seiten)</span></li>`).join("");
    out.innerHTML = `<div class="global-answer">${marked.parse(d.answer || "")}</div>` +
      `<h4>Communities <span class="muted">(★ = zitiert)</span></h4>` +
      `<ul class="proj-list gc-list">${comms}</ul>`;
  } catch (e) {
    if (out) out.innerHTML = `<p class="muted">Global-Suche fehlgeschlagen: ${escapeHtml(e.message)}</p>`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

// -- evaluation tab (retrieval benchmark: RAG vs GraphRAG) -----------------

const evalState = { top_k: 5, expand_k: 3, evalSet: null, data: null, busy: false };
const compareState = { data: null, busy: false };
const answerEval = { timer: 0 };   // poll handle for the background answer-quality job

async function renderEval() {
  const content = $("#content");
  content.innerHTML = `<div class="eval-view">
    <h2>Evaluation</h2>
    <p class="muted">Retrieval-Qualität über die Ground-Truth-Fragen in
      <code>eval.jsonl</code> — <strong>RAG</strong> (semantisch) vs.
      <strong>GraphRAG</strong> (Seeds + Graph-Erweiterung), gleiches Budget
      <code>top_k + expand_k</code>.</p>
    <div class="eval-controls">
      <label>Eval-Menge <select id="ev-set"></select></label>
      <label>top_k <input type="range" id="ev-topk" min="1" max="12" value="${evalState.top_k}">
        <span id="ev-topk-v">${evalState.top_k}</span></label>
      <label>expand_k <input type="range" id="ev-expandk" min="0" max="8" value="${evalState.expand_k}">
        <span id="ev-expandk-v">${evalState.expand_k}</span></label>
      <button id="ev-run" class="graph-open">Ausführen</button>
      <span id="ev-status" class="muted"></span>
    </div>
    <div id="ev-results"></div>

    <h3>Antwortqualität · RAG vs. GraphRAG
      <span class="muted">(generiert Antworten — langsam, läuft im Hintergrund)</span></h3>
    <p class="muted">Bewertet die <em>generierten</em> Antworten: Zitat-Treffer gegen die
      Ground-Truth-Seiten (objektiv) und optional ein LLM-Richter. Nutzt dieselben
      <code>top_k</code>/<code>expand_k</code> wie oben.</p>
    <div class="eval-controls">
      <label><input type="checkbox" id="aq-judge" /> LLM-Richter</label>
      <label>Limit <input type="number" id="aq-limit" min="1" placeholder="alle" style="width:64px" /></label>
      <button id="aq-run" class="graph-open">Messen</button>
      <span id="aq-status" class="muted"></span>
    </div>
    <div id="aq-results"></div>

    <h3>Live A/B · RAG vs. GraphRAG</h3>
    <p class="muted">Eine Frage durch beide Retriever schicken und die abgerufenen
      Seiten (und optional die generierten Antworten) vergleichen. Nutzt dieselben
      <code>top_k</code>/<code>expand_k</code> wie oben.</p>
    <div class="eval-ab-controls">
      <input id="ab-q" type="text" placeholder="Frage stellen…" />
      <label><input type="checkbox" id="ab-ans" /> Antworten generieren
        <span class="muted">(langsam)</span></label>
      <button id="ab-run" class="graph-open">Vergleichen</button>
      <span id="ab-status" class="muted"></span>
    </div>
    <div id="ab-results"></div>

    <h3>Wissensbasis-Qualität</h3>
    <div id="health-results"><p class="muted">Wird geladen…</p></div>
  </div>`;
  const topk = $("#ev-topk"), expandk = $("#ev-expandk");
  const sync = () => { $("#ev-topk-v").textContent = topk.value; $("#ev-expandk-v").textContent = expandk.value; };
  const rerun = () => { evalState.top_k = +topk.value; evalState.expand_k = +expandk.value; runEval(); };
  topk.addEventListener("input", sync);
  expandk.addEventListener("input", sync);
  topk.addEventListener("change", rerun);   // fire on release, not every tick
  expandk.addEventListener("change", rerun);
  $("#ev-run").addEventListener("click", rerun);
  const abRun = () => runCompare();
  $("#ab-run").addEventListener("click", abRun);
  $("#ab-q").addEventListener("keydown", (e) => { if (e.key === "Enter") abRun(); });
  $("#aq-run").addEventListener("click", startAnswerEval);
  populateEvalSets();    // fill the eval-set dropdown
  refreshAnswerEval();   // reflect a running/finished answer-eval job on tab open
  content.scrollTop = 0;
  if (evalState.data) renderEvalResults(evalState.data);   // show last result instantly
  if (compareState.data) { $("#ab-q").value = compareState.data.question || ""; renderCompareResults(compareState.data); }
  runEval();
  renderHealth();
}

async function renderHealth() {
  const el = $("#health-results");
  if (!el) return;
  try {
    const h = await getJSON("/api/health");
    if (!h.graph) { el.innerHTML = `<p class="muted">Kein Graph geladen — keine Qualitätsmetriken.</p>`; return; }
    if (h.error) { el.innerHTML = `<p class="muted">${escapeHtml(h.error)}</p>`; return; }
    const esc = escapeHtml;
    const pct = h.entities ? Math.round(100 * h.singleton_entities / h.entities) : 0;
    const kv = (obj) => `<table class="proj-kv"><tbody>` + Object.entries(obj).map(([k, v]) =>
      `<tr><td>${esc(k)}</td><td><code>${esc(String(v))}</code></td></tr>`).join("") + `</tbody></table>`;
    const conn = kv({
      "Ø Verbindungen/Seite": h.avg_degree,
      "Seiten ohne Ähnlichkeitskante": h.pages_no_similar,
      "Seiten ohne Entitäten": h.pages_no_entities,
      "verwaiste Seiten": h.orphans.length,
    });
    const orphans = h.orphans.length
      ? `<ul class="proj-list">${h.orphans.slice(0, 12).map((o) =>
          `<li><a href="#" data-slug="${esc(o.slug)}" class="ab-page">${esc(o.title)}</a></li>`).join("")}</ul>`
      : `<p class="muted">Keine verwaisten Seiten — alle sind verbunden.</p>`;
    const ent = kv({
      "Entitäten gesamt": h.entities,
      "Singletons (nur 1 Seite)": `${h.singleton_entities} (${pct}%)`,
      "seitenübergreifend (≥2 Seiten)": h.cross_page_entities,
    });
    const maxHub = h.hubs.reduce((m, x) => Math.max(m, x.pages), 0) || 1;
    const hubBars = `<div class="ent-bars">${h.hubs.map((x) =>
      `<div class="ent-bar"><span class="ent-name">${esc(x.name)}</span>` +
      `<span class="ent-track"><span class="ent-fill" style="width:${Math.round(100 * x.pages / maxHub)}%"></span></span>` +
      `<span class="ent-count">${x.pages}</span></div>`).join("")}</div>`;
    const topPages = `<ul class="proj-list">${h.top_pages.slice(0, 8).map((p) =>
      `<li><a href="#" data-slug="${esc(p.slug)}" class="ab-page">${esc(p.title)}</a> ` +
      `<span class="muted">· ${p.degree}</span></li>`).join("")}</ul>`;
    el.innerHTML =
      `<div class="proj-cols">` +
      `<div><h4>Konnektivität</h4>${conn}<h4>Verwaiste Seiten</h4>${orphans}</div>` +
      `<div><h4>Entitäten-Vernetzung</h4>${ent}` +
      `<p class="muted" style="font-size:12px">Viele Singletons = die Entitäten verbinden den Korpus kaum; ` +
      `die seitenübergreifenden tragen die <code>shared_entity</code>-Kanten.</p></div>` +
      `</div>` +
      `<h4>Top-Konzepte <span class="muted">(Seiten je Entität)</span></h4>${hubBars}` +
      `<h4>Bestvernetzte Seiten <span class="muted">(ähnlich + Verweise)</span></h4>${topPages}`;
    el.querySelectorAll("a.ab-page").forEach((a) =>
      a.addEventListener("click", (e) => { e.preventDefault(); loadPage(a.dataset.slug); }));
  } catch (e) {
    el.innerHTML = `<p class="muted">Qualitätsdaten nicht verfügbar: ${escapeHtml(e.message)}</p>`;
  }
}

async function populateEvalSets() {
  const sel = $("#ev-set");
  if (!sel) return;
  try {
    const data = await getJSON("/api/eval-sets");
    if (!evalState.evalSet) evalState.evalSet = data.default;
    sel.innerHTML = (data.sets || []).map((s) =>
      `<option value="${escapeHtml(s)}"${s === evalState.evalSet ? " selected" : ""}>${escapeHtml(s)}</option>`
    ).join("") || `<option value="">(keine)</option>`;
    sel.addEventListener("change", () => { evalState.evalSet = sel.value; runEval(); });
  } catch (e) { /* endpoint may be absent */ }
}

async function runEval() {
  if (evalState.busy) return;
  evalState.busy = true;
  const status = $("#ev-status"), btn = $("#ev-run");
  if (status) status.textContent = "läuft…";
  if (btn) btn.disabled = true;
  try {
    const set = evalState.evalSet ? `&eval_set=${encodeURIComponent(evalState.evalSet)}` : "";
    const data = await getJSON(`/api/eval?top_k=${evalState.top_k}&expand_k=${evalState.expand_k}${set}`);
    evalState.data = data;
    renderEvalResults(data);
  } catch (e) {
    const r = $("#ev-results");
    if (r) r.innerHTML = `<p class="muted">Evaluation fehlgeschlagen: ${escapeHtml(e.message)}</p>`;
  } finally {
    evalState.busy = false;
    if (status) status.textContent = "";
    if (btn) btn.disabled = false;
  }
}

function renderEvalResults(data) {
  const el = $("#ev-results");
  if (!el) return;
  if (data.error) { el.innerHTML = `<p class="muted">${escapeHtml(data.error)}</p>`; return; }
  if (!data.exists) {
    el.innerHTML = `<p class="muted">Keine Eval-Menge gefunden` +
      (data.path ? ` (<code>${escapeHtml(data.path)}</code>)` : "") +
      `. Lege eine JSONL-Datei mit Zeilen ` +
      `<code>{"question": "…", "pages": ["slug"]}</code> an.</p>`;
    return;
  }
  const pct = (x) => (100 * x).toFixed(1) + "%";
  const best = {};   // highlight the leading value per metric
  ["mrr", "hit_rate", "recall"].forEach((m) => { best[m] = Math.max(...data.reports.map((r) => r[m])); });
  const cell = (r, m, txt) => `<td class="${r[m] === best[m] && data.reports.length > 1 ? "ev-best" : ""}">${txt}</td>`;
  const rows = data.reports.map((r) =>
    `<tr><td><strong>${escapeHtml(r.name)}</strong></td>` +
    cell(r, "mrr", r.mrr.toFixed(3)) + cell(r, "hit_rate", pct(r.hit_rate)) +
    cell(r, "recall", pct(r.recall)) + `</tr>`).join("");
  const last = data.reports[data.reports.length - 1];
  const misses = (last && last.items || []).filter((it) => !it.hit);
  const missHtml = misses.length
    ? `<h3>Fehlschläge <span class="muted">(${escapeHtml(last.name)}, keine erwartete Seite in Top-${data.budget})</span></h3>` +
      `<ul class="proj-list">${misses.map((it) =>
        `<li><strong>${escapeHtml(it.question)}</strong><br>` +
        `<span class="muted">erwartet ${escapeHtml(it.expected.join(", "))} · ` +
        `erhalten ${escapeHtml(it.ranked.join(", "))}</span></li>`).join("")}</ul>`
    : `<p class="muted">Keine Fehlschläge — jede Frage findet ihre Seite in Top-${data.budget}.</p>`;
  el.innerHTML =
    `<p class="muted">${data.eval_set ? "<code>" + escapeHtml(data.eval_set) + "</code> · " : ""}` +
    `${data.count} Fragen · k=${data.budget} ` +
    `(top_k=${data.top_k} + expand_k=${data.expand_k})</p>` +
    `<table class="eval-table"><thead><tr><th>Retriever</th><th>MRR</th>` +
    `<th>hit@k</th><th>recall@k</th></tr></thead><tbody>${rows}</tbody></table>` +
    missHtml;
}

async function runCompare() {
  if (compareState.busy) return;
  const q = $("#ab-q").value.trim();
  if (!q) return;
  const answers = $("#ab-ans").checked;
  compareState.busy = true;
  const status = $("#ab-status"), btn = $("#ab-run");
  if (status) status.textContent = answers ? "läuft… (Antworten können 1–2 Min dauern)" : "läuft…";
  if (btn) btn.disabled = true;
  try {
    const data = await postJSON("/api/compare", {
      question: q, top_k: evalState.top_k, expand_k: evalState.expand_k, answers });
    compareState.data = data;
    renderCompareResults(data);
  } catch (e) {
    const el = $("#ab-results");
    if (el) el.innerHTML = `<p class="muted">Vergleich fehlgeschlagen: ${escapeHtml(e.message)}</p>`;
  } finally {
    compareState.busy = false;
    if (status) status.textContent = "";
    if (btn) btn.disabled = false;
  }
}

function renderCompareResults(d) {
  const el = $("#ab-results");
  if (!el) return;
  const badge = (k) => `<span class="ab-kind ab-${k}">${k === "related" ? "+Graph" : "seed"}</span>`;
  const col = (title, s) => {
    if (!s) return `<div class="ab-col"><h4>${title}</h4><p class="muted">Kein Graph geladen.</p></div>`;
    const answer = s.answer != null
      ? `<div class="ab-answer">${marked.parse(s.answer)}</div>` : "";
    const cited = new Set(s.cited || []);
    const src = s.sources.map((x) =>
      `<li>${badge(x.kind)} <a href="#" data-slug="${escapeHtml(x.slug)}" class="ab-page">${escapeHtml(x.title)}</a>` +
      `<span class="muted"> · ${x.score}</span>` +
      (cited.has(x.marker) ? ` <span class="ab-cited">[${x.marker}] zitiert</span>` : "")).join("");
    return `<div class="ab-col"><h4>${title} <span class="muted">(${s.sources.length} Quellen)</span></h4>` +
           `${answer}<ul class="ab-src">${src}</ul></div>`;
  };
  el.innerHTML =
    `<p class="muted">„${escapeHtml(d.question)}"  ·  top_k=${d.top_k} + expand_k=${d.expand_k}` +
    (d.answers ? "" : "  ·  nur Retrieval") +
    (d.answers_available ? "" : "  ·  <em>kein Chat-Modell — nur Retrieval möglich</em>") + `</p>` +
    `<div class="ab-cols">${col("RAG", d.rag)}${col("GraphRAG", d.graphrag)}</div>`;
  el.querySelectorAll("a.ab-page").forEach((a) =>
    a.addEventListener("click", (e) => { e.preventDefault(); loadPage(a.dataset.slug); }));
}

// -- answer-quality eval (background job: RAG vs GraphRAG answers) ----------

async function startAnswerEval() {
  const btn = $("#aq-run");
  const body = {
    judge: $("#aq-judge").checked,
    limit: parseInt($("#aq-limit").value, 10) || null,
    top_k: evalState.top_k, expand_k: evalState.expand_k,
    eval_set: evalState.evalSet,
  };
  btn.disabled = true;
  try {
    const job = await postJSON("/api/answer-eval", body);
    renderAnswerEvalJob(job);
    if (job.status === "running") pollAnswerEval();
  } catch (e) {
    const el = $("#aq-results");
    if (el) el.innerHTML = `<p class="muted">Fehler: ${escapeHtml(e.message)}</p>`;
  } finally {
    btn.disabled = false;
  }
}

async function refreshAnswerEval() {
  try {
    const job = await getJSON("/api/answer-eval");
    renderAnswerEvalJob(job);
    if (job.status === "running") pollAnswerEval();
  } catch (e) { /* tab may lack the endpoint */ }
}

function pollAnswerEval() {
  if (answerEval.timer) return;
  answerEval.timer = setInterval(async () => {
    let job;
    try { job = await getJSON("/api/answer-eval"); } catch (e) { return; }
    renderAnswerEvalJob(job);
    if (job.status !== "running") { clearInterval(answerEval.timer); answerEval.timer = 0; }
  }, 3000);
}

function renderAnswerEvalJob(job) {
  const status = $("#aq-status"), el = $("#aq-results");
  if (!status || !el) return;
  if (job.status === "running") {
    status.textContent = `läuft… ${job.done || 0}/${job.total || "?"}  (2–3 Modell-Aufrufe/Frage)`;
    return;
  }
  status.textContent = "";
  if (job.status === "error") {
    el.innerHTML = `<p class="muted">Fehler: ${escapeHtml(job.error || "")}</p>`;
    return;
  }
  if (job.status !== "done" || !job.result) { el.innerHTML = ""; return; }
  const r = job.result, g = r.grounding, pct = (x) => (100 * x).toFixed(1) + "%";
  const bestHit = Math.max(g.RAG.cite_hit, g.GraphRAG.cite_hit);
  const bestRec = Math.max(g.RAG.expected_recall, g.GraphRAG.expected_recall);
  const cell = (v, best, txt) => `<td class="${v === best ? "ev-best" : ""}">${txt}</td>`;
  const rows = ["RAG", "GraphRAG"].map((name) =>
    `<tr><td><strong>${name}</strong></td>` +
    cell(g[name].cite_hit, bestHit, pct(g[name].cite_hit)) +
    cell(g[name].expected_recall, bestRec, pct(g[name].expected_recall)) + `</tr>`).join("");
  let judge = "";
  if (r.judged) {
    const t = r.tally, lead = t.GraphRAG > t.RAG ? "GraphRAG" : (t.RAG > t.GraphRAG ? "RAG" : null);
    judge = `<p class="aq-judge">LLM-Richter (positionsbalanciert): ` +
      `<span class="${lead === "GraphRAG" ? "ev-best" : ""}">GraphRAG ${t.GraphRAG}</span> · ` +
      `<span class="${lead === "RAG" ? "ev-best" : ""}">RAG ${t.RAG}</span> · unentschieden ${t.tie}</p>`;
  }
  el.innerHTML =
    `<p class="muted">${r.questions} Fragen · top_k=${job.top_k} + expand_k=${job.expand_k}` +
    `${r.judged ? "" : " · nur Grounding"}</p>` +
    `<table class="eval-table"><thead><tr><th>Retriever</th><th>Zitat-Treffer</th>` +
    `<th>Erw.-Recall</th></tr></thead><tbody>${rows}</tbody></table>${judge}`;
}

// -- graph tab (interactive neighborhood exploration) ----------------------

const SVG_NS = "http://www.w3.org/2000/svg";
const EDGE_COLOR = { parent: "#7048e8", child: "#7048e8", prev: "#868e96", next: "#868e96",
                     similar: "#2f9e44", references: "#e8590c", referenced_by: "#e8590c",
                     shared_entity: "#0c8599", mentions: "#f08c00", reinforced: "#c2255c",
                     relation: "#9c36b5", co_changed: "#5c940d" };
// Legend/filter groups (a click toggles a whole relationship kind on/off).
const FILTERS = [
  { key: "hier",    label: "Hierarchie",          types: ["parent", "child"],          color: "#7048e8" },
  { key: "seq",     label: "Reihenfolge",         types: ["prev", "next"],             color: "#868e96" },
  { key: "similar", label: "Ähnlich",             types: ["similar"],                  color: "#2f9e44" },
  { key: "ref",     label: "Verweise",            types: ["references", "referenced_by"], color: "#e8590c" },
  { key: "shared",  label: "Gemeinsame Begriffe", types: ["shared_entity"],            color: "#0c8599" },
  { key: "entity",  label: "Begriffe (Entitäten)", types: ["mentions"],                color: "#f08c00" },
  { key: "relation", label: "Beziehungen (typisiert)", types: ["relation"],            color: "#9c36b5" },
  { key: "reinforced", label: "Verstärkt (Nutzung)", types: ["reinforced"],            color: "#c2255c" },
  { key: "cochange", label: "Gemeinsam geändert (git)", types: ["co_changed"],         color: "#5c940d" },
];
const TYPE_FILTER = {};
FILTERS.forEach((f) => f.types.forEach((t) => (TYPE_FILTER[t] = f.key)));

// Distinct fills for community (theme) coloring of page nodes, by community id.
const COMMUNITY_PALETTE = [
  "#4dabf7", "#38d9a9", "#ffa94d", "#da77f2", "#ff8787", "#a9e34b", "#3bc9db",
  "#ffd43b", "#748ffc", "#f783ac", "#63e6be", "#ffc078",
];

const GW = 900, GH = 600;   // SVG viewBox
// The live explorer graph (accumulates as you expand nodes).
const graph = { nodes: new Map(), edges: [], root: null, selected: null,
                hidden: new Set(), svg: null, raf: 0, alpha: 0,
                communities: [], communityColor: {}, colorByTheme: true,
                _nodeEls: new Map(), _edgeEls: [] };

// Page-node fill: by community (theme) when enabled, else the default blue.
function communityFill(n) {
  if (graph.colorByTheme && n.community != null && graph.communityColor[n.community])
    return graph.communityColor[n.community];
  return n.root ? "#3b5bdb" : "#4dabf7";
}

function svgEl(tag, attrs) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const k in attrs) el.setAttribute(k, attrs[k]);
  return el;
}

async function renderGraph() {
  const content = $("#content");
  if (!state.currentSlug) {
    content.innerHTML = `<p class="muted">Keine Seite ausgewählt.</p>`;
    return;
  }
  content.innerHTML = `<p class="muted">Graph wird geladen…</p>`;
  try {
    const [data, comm] = await Promise.all([
      getJSON("/api/graph/" + encodeURIComponent(state.currentSlug)),
      getJSON("/api/communities").catch(() => ({ communities: [] })),
    ]);
    setCommunityColors(comm.communities || []);
    initGraph(content, data);
  } catch (e) {
    content.innerHTML = `<p class="muted">Graph nicht verfügbar: ${escapeHtml(e.message)}` +
      `<br><span class="muted">Erzeuge ihn mit <code>openwiki graph-build</code> ` +
      `(Entitäten mit <code>--entities</code>).</span></p>`;
  }
}

function setCommunityColors(list) {
  graph.communities = list;
  graph.communityColor = {};
  list.forEach((c) => (graph.communityColor[c.id] = COMMUNITY_PALETTE[c.id % COMMUNITY_PALETTE.length]));
  graph.colorByTheme = list.length > 0;   // on by default when the graph has communities
}

function initGraph(content, data) {
  stopSim();
  graph.nodes = new Map();
  graph.edges = [];
  graph.root = data.root;
  graph.selected = data.root;
  mergeGraph(data, GW / 2, GH / 2, data.root);
  const root = graph.nodes.get(data.root);
  if (root) { root.x = GW / 2; root.y = GH / 2; root.expanded = true; }
  buildGraphDom(content);
  startSim();
}

function mergeGraph(data, ox, oy, parentId) {
  (data.nodes || []).forEach((n) => {
    if (!graph.nodes.has(n.id)) {
      // `parent` = the node that first pulled this one in (null for the root),
      // so collapsing a node can remove exactly the subtree it introduced.
      graph.nodes.set(n.id, { ...n, parent: n.id === graph.root ? null : parentId,
        x: ox + (Math.random() - 0.5) * 320, y: oy + (Math.random() - 0.5) * 320,
        vx: 0, vy: 0, fixed: false, expanded: false });
    }
  });
  const seen = new Set(graph.edges.map((e) => e.source + "|" + e.target + "|" + e.type));
  (data.edges || []).forEach((e) => {
    const k = e.source + "|" + e.target + "|" + e.type;
    if (!seen.has(k) && graph.nodes.has(e.source) && graph.nodes.has(e.target)) {
      seen.add(k);
      // `addedBy` = the expansion that first revealed this edge, so collapsing that
      // node can remove the edges it introduced (even to already-visible nodes).
      graph.edges.push({ source: e.source, target: e.target, type: e.type,
                         label: e.label, addedBy: parentId });
    }
  });
}

const isNodeHidden = (n) => n && n.kind === "entity" && graph.hidden.has("entity");
function isEdgeHidden(e) {
  const fk = TYPE_FILTER[e.type];
  if (fk && graph.hidden.has(fk)) return true;
  return isNodeHidden(graph.nodes.get(e.source)) || isNodeHidden(graph.nodes.get(e.target));
}

// A "Themenfarben" toggle + a swatch-per-community legend (empty when none).
function buildThemeLegend(content) {
  const legend = document.createElement("div");
  legend.className = "graph-legend";
  if (!graph.communities.length) return legend;
  const toggle = document.createElement("button");
  toggle.className = "graph-filter" + (graph.colorByTheme ? "" : " off");
  toggle.textContent = "Themenfarben";
  toggle.addEventListener("click", () => { graph.colorByTheme = !graph.colorByTheme; buildGraphDom(content); });
  legend.appendChild(toggle);
  if (graph.colorByTheme) {
    graph.communities.forEach((c) => {
      const item = document.createElement("span");
      item.className = "legend-item";
      item.innerHTML = `<i style="background:${graph.communityColor[c.id]}"></i>` +
        `${escapeHtml(c.label)} <span class="muted">(${c.size})</span>`;
      legend.appendChild(item);
    });
  }
  return legend;
}

function buildGraphDom(content) {
  content.innerHTML = "";

  const bar = document.createElement("div");
  bar.className = "graph-bar";
  const sel = graph.nodes.get(graph.selected) || graph.nodes.get(graph.root);
  const title = document.createElement("strong");
  title.textContent = sel ? sel.label : graph.root;
  const hint = document.createElement("span");
  hint.className = "graph-hint muted";
  hint.textContent = "Klick = erweitern · Doppelklick = einklappen · ziehen zum Anordnen";
  const reset = document.createElement("button");
  reset.className = "graph-reset";
  reset.textContent = "Zurücksetzen";
  reset.addEventListener("click", () => renderGraph());
  const open = document.createElement("button");
  open.className = "graph-open";
  open.textContent = "Seite öffnen →";
  open.addEventListener("click", () => {
    const s = graph.nodes.get(graph.selected);
    loadPage(s && s.kind === "page" ? s.id : graph.root);   // entities have no page
  });
  bar.append(title, hint, reset, open);

  const filters = document.createElement("div");
  filters.className = "graph-filters";
  FILTERS.forEach((f) => {
    const chip = document.createElement("button");
    chip.className = "graph-filter" + (graph.hidden.has(f.key) ? " off" : "");
    chip.innerHTML = `<i style="background:${f.color}"></i>${f.label}`;
    chip.addEventListener("click", () => {
      graph.hidden.has(f.key) ? graph.hidden.delete(f.key) : graph.hidden.add(f.key);
      buildGraphDom(content);
      bumpSim();
    });
    filters.appendChild(chip);
  });

  const svg = svgEl("svg", { viewBox: `0 0 ${GW} ${GH}`, class: "graph-svg" });
  const edgeG = svgEl("g", {});
  const nodeG = svgEl("g", {});
  svg.append(edgeG, nodeG);
  graph.svg = svg;
  graph._edgeEls = [];
  graph._nodeEls = new Map();
  graph._labelEls = new Map();

  // Active/selected subgraph = the selected node + the subtree it introduced.
  // When a proper branch is selected we emphasise it and dim the rest.
  const selId = graph.nodes.has(graph.selected) ? graph.selected : graph.root;
  const selSet = new Set([selId]);
  descendantsOf(selId).forEach((id) => selSet.add(id));
  const visN = [...graph.nodes.values()].filter((n) => !isNodeHidden(n)).length;
  const focus = selSet.size > 1 && selSet.size < visN;

  // Node degree over currently-visible edges — drives label priority.
  const deg = {};
  graph.edges.forEach((e) => {
    if (isEdgeHidden(e)) return;
    const inSel = selSet.has(e.source) && selSet.has(e.target);
    const base = e.type === "similar" ? 1.3 : 2;
    const line = svgEl("line", { stroke: EDGE_COLOR[e.type] || "#ccc",
      "stroke-width": focus && inSel ? base + 1.7 : base,
      "stroke-opacity": !focus ? 0.4 : (inSel ? 0.92 : 0.15) });
    if (e.type === "relation" && e.label) {   // show the predicate on hover
      const t = svgEl("title", {}); t.textContent = e.label; line.appendChild(t);
    }
    edgeG.appendChild(line);
    graph._edgeEls.push({ e, line });
    deg[e.source] = (deg[e.source] || 0) + 1;
    deg[e.target] = (deg[e.target] || 0) + 1;
  });

  graph.nodes.forEach((n) => {
    if (isNodeHidden(n)) return;
    const g = svgEl("g", { class: "gnode" + (n.expanded ? " expanded" : "")
      + (n.id === selId ? " selected" : "") + (focus && !selSet.has(n.id) ? " dim" : "") });
    const r = n.kind === "entity" ? 10 : (n.root ? 13 : 9);
    if (n.id === selId) {          // accent ring marks the active/selected node
      g.appendChild(svgEl("circle", { r: r + 7, fill: "none",
        stroke: "#1971c2", "stroke-width": 2.5, "stroke-opacity": 0.9 }));
    }
    if (n.expanded && !n.root) {   // outer ring marks an expanded node (double-click to collapse)
      g.appendChild(svgEl("circle", { r: r + 5, fill: "none",
        stroke: n.kind === "entity" ? "#f08c00" : "#4dabf7", "stroke-width": 1.5, "stroke-opacity": 0.5 }));
    }
    if (n.kind === "entity") {
      g.appendChild(svgEl("rect", { x: -7, y: -7, width: 14, height: 14,
        transform: "rotate(45)", fill: "#f08c00", stroke: "#fff", "stroke-width": 2 }));
    } else {
      g.appendChild(svgEl("circle", { r: n.root ? 13 : 9,
        fill: communityFill(n), stroke: "#fff", "stroke-width": 2 }));
    }
    const label = svgEl("text", { y: -14, "text-anchor": "middle", class: "graph-label" });
    label.textContent = n.label.length > 24 ? n.label.slice(0, 24) + "…" : n.label;
    g.appendChild(label);
    const tip = svgEl("title", {});
    tip.textContent = n.kind === "entity" ? `${n.label} [${n.etype}]` : n.label;
    g.appendChild(tip);
    attachNodeEvents(g, n);
    nodeG.appendChild(g);
    graph._nodeEls.set(n.id, g);
    graph._labelEls.set(n.id, label);
    n._deg = deg[n.id] || 0;
    n._lw = undefined;  // real width measured lazily via getBBox() once rendered
  });

  content.append(bar, filters, buildThemeLegend(content), svg);
  content.scrollTop = 0;
}

function attachNodeEvents(g, n) {
  let sx = 0, sy = 0, moved = false, down = false;
  g.addEventListener("pointerdown", (ev) => {
    down = true; moved = false; sx = ev.clientX; sy = ev.clientY;
    n.fixed = true;
    g.setPointerCapture(ev.pointerId);
  });
  g.addEventListener("pointermove", (ev) => {
    if (!down) return;
    if (!moved && Math.hypot(ev.clientX - sx, ev.clientY - sy) > 4) moved = true;
    if (moved) {
      const p = clientToSvg(ev.clientX, ev.clientY);
      n.x = p.x; n.y = p.y;
      bumpSim();
      drawPositions();
    }
  });
  g.addEventListener("pointerup", (ev) => {
    down = false;
    n.fixed = false;
    try { g.releasePointerCapture(ev.pointerId); } catch (_) {}
    if (moved) return;               // was a drag, not a click
    // Disambiguate single click (expand) from double click (collapse).
    if (n._clickTimer) {             // second click within the window → collapse
      clearTimeout(n._clickTimer); n._clickTimer = null;
      collapseNode(n);
    } else {
      n._clickTimer = setTimeout(() => {
        n._clickTimer = null;
        if (graph.nodes.has(n.id)) onNodeClick(n);
      }, 260);
    }
  });
}

async function onNodeClick(n) {
  graph.selected = n.id;   // any node can be the active anchor (highlights its subtree)
  if (!n.expanded) {
    n.expanded = true;
    try {
      const data = await postJSON("/api/graph/expand", { type: n.kind, id: n.id });
      mergeGraph(data, n.x, n.y, n.id);   // new nodes get this node as their parent
    } catch (_) { n.expanded = false; }
  }
  buildGraphDom($("#content"));   // reflects new nodes + updated selection
  bumpSim();
}

// Double-click: collapse the subtree this node introduced (inverse of expand).
function collapseNode(n) {
  if (n.root) return;   // the root is the anchor — use "Zurücksetzen" to start over
  const gone = descendantsOf(n.id);
  gone.forEach((id) => graph.nodes.delete(id));
  // Drop edges into the removed subtree AND edges this node introduced to survivors.
  graph.edges = graph.edges.filter(
    (e) => !gone.has(e.source) && !gone.has(e.target) && e.addedBy !== n.id);
  n.expanded = false;
  if (gone.has(graph.selected)) graph.selected = graph.root;
  buildGraphDom($("#content"));
  bumpSim();
}

function descendantsOf(id) {
  const children = {};
  graph.nodes.forEach((nd) => { if (nd.parent) (children[nd.parent] ||= []).push(nd.id); });
  const out = new Set();
  const stack = [...(children[id] || [])];
  while (stack.length) {
    const cur = stack.pop();
    if (out.has(cur)) continue;
    out.add(cur);
    (children[cur] || []).forEach((c) => stack.push(c));
  }
  return out;
}

// -- force simulation -------------------------------------------------------

function startSim() { graph.alpha = 0.9; ensureSim(); }
function bumpSim() { graph.alpha = Math.max(graph.alpha, 0.5); ensureSim(); }
function ensureSim() { if (!graph.raf) graph.raf = requestAnimationFrame(simStep); }
function stopSim() { if (graph.raf) cancelAnimationFrame(graph.raf); graph.raf = 0; }

function simStep() {
  physicsTick();
  drawPositions();
  graph.alpha *= 0.97;
  graph.raf = graph.alpha > 0.02 ? requestAnimationFrame(simStep) : 0;
}

function physicsTick() {
  const ns = [...graph.nodes.values()].filter((n) => !isNodeHidden(n));
  const cx = GW / 2, cy = GH / 2;
  ns.forEach((n) => { n.fx = 0; n.fy = 0; });
  for (let i = 0; i < ns.length; i++) {
    for (let j = i + 1; j < ns.length; j++) {
      const a = ns[i], b = ns[j];
      let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy || 1;
      const d = Math.sqrt(d2), f = 11000 / d2, ux = dx / d, uy = dy / d;
      a.fx += ux * f; a.fy += uy * f; b.fx -= ux * f; b.fy -= uy * f;
    }
  }
  graph.edges.forEach((e) => {
    if (isEdgeHidden(e)) return;
    const a = graph.nodes.get(e.source), b = graph.nodes.get(e.target);
    if (!a || !b) return;
    let dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
    const rest = e.type === "mentions" ? 95 : 135;
    const f = (d - rest) * 0.03, ux = dx / d, uy = dy / d;
    a.fx += ux * f; a.fy += uy * f; b.fx -= ux * f; b.fy -= uy * f;
  });
  ns.forEach((n) => {
    if (n.fixed) return;
    n.fx += (cx - n.x) * 0.007; n.fy += (cy - n.y) * 0.007;
    n.vx = (n.vx + n.fx) * 0.85; n.vy = (n.vy + n.fy) * 0.85;
    n.x += n.vx * graph.alpha; n.y += n.vy * graph.alpha;
    n.x = Math.max(24, Math.min(GW - 24, n.x));
    n.y = Math.max(24, Math.min(GH - 24, n.y));
  });
}

function drawPositions() {
  graph._edgeEls.forEach(({ e, line }) => {
    const a = graph.nodes.get(e.source), b = graph.nodes.get(e.target);
    if (!a || !b) return;
    line.setAttribute("x1", a.x); line.setAttribute("y1", a.y);
    line.setAttribute("x2", b.x); line.setAttribute("y2", b.y);
  });
  graph._nodeEls.forEach((g, id) => {
    const n = graph.nodes.get(id);
    if (n) g.setAttribute("transform", `translate(${n.x},${n.y})`);
  });
  if (graph.alpha < 0.25) declutterLabels();  // only once the layout is calming down
}

// Greedy, priority-based label culling: hide labels whose box overlaps a
// higher-priority label already placed. Hidden labels still show on hover.
function labelPriority(n) {
  if (n.root) return 1e6;
  let p = (n.expanded ? 400 : 0) + (n._deg || 0) * 10;
  if (n.id === graph.selected) p += 800;
  if (n.kind === "entity") p += 5;
  return p;
}

function declutterLabels() {
  if (!graph._labelEls || !graph._labelEls.size) return;
  const nodes = [...graph.nodes.values()]
    .filter((n) => !isNodeHidden(n) && graph._labelEls.has(n.id))
    .sort((a, b) => labelPriority(b) - labelPriority(a));
  const placed = [];
  for (const n of nodes) {
    if (n._lw === undefined) {           // measure the real rendered width once
      try { n._lw = graph._labelEls.get(n.id).getBBox().width + 8; }
      catch (_) { n._lw = n.label.length * 7; }
    }
    const w = n._lw, cx = n.x, cy = n.y - 14;
    const box = { x0: cx - w / 2, x1: cx + w / 2, y0: cy - 10, y1: cy + 6 };
    const hit = placed.some((p) => box.x0 < p.x1 && box.x1 > p.x0 && box.y0 < p.y1 && box.y1 > p.y0);
    graph._labelEls.get(n.id).style.opacity = hit ? "0" : "1";
    if (!hit) placed.push(box);
  }
}

function clientToSvg(clientX, clientY) {
  const pt = graph.svg.createSVGPoint();
  pt.x = clientX; pt.y = clientY;
  const p = pt.matrixTransform(graph.svg.getScreenCTM().inverse());
  return { x: p.x, y: p.y };
}

function runAction(kind, arg) {
  if (kind === "page") {
    loadPage(arg);
  } else if (kind === "search") {
    const box = $("#search");
    box.value = arg;
    runSearch(arg);          // results appear in the sidebar (always visible)
    box.focus();
  } else if (kind === "ask") {
    sendChat(arg);           // reply/edits appear in the chat pane (always visible)
  } else if (kind === "graph") {
    state.currentSlug = arg;
    setActive(arg);
    history.replaceState(null, "", "#" + arg);
    activateTab("graph");    // opens the Graph tab centered on this page
  } else if (kind === "tab") {
    activateTab(arg);        // switch the center tab (e.g. project)
  }
}

// -- semantic search --------------------------------------------------------

let searchTimer = null;
$("#search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  const q = e.target.value.trim();
  const box = $("#search-results");
  if (!q) { box.hidden = true; box.innerHTML = ""; return; }
  searchTimer = setTimeout(() => runSearch(q), 250);
});
$("#search-hybrid").addEventListener("change", () => {
  const q = $("#search").value.trim();
  if (q) runSearch(q);          // re-run the current query with the new mode
});

// -- theme (light / dark) ---------------------------------------------------
function applyThemeIcon() {
  const btn = $("#theme-toggle");
  if (btn) btn.textContent = document.documentElement.dataset.theme === "dark" ? "☀️" : "🌙";
}
$("#theme-toggle").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "" : "dark";
  if (next) document.documentElement.dataset.theme = next;
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("owiki-theme", next); } catch (e) { /* ignore */ }
  applyThemeIcon();
});
applyThemeIcon();

// -- collapsible panels (sidebar / chat) ------------------------------------
function _panelToggle(btnId, cls, key) {
  const btn = $("#" + btnId);
  if (!btn) return;
  if (localStorage.getItem(key) === "1") $("#layout").classList.add(cls);
  const sync = () => btn.classList.toggle("active", $("#layout").classList.contains(cls));
  sync();
  btn.addEventListener("click", () => {
    const on = $("#layout").classList.toggle(cls);
    try { localStorage.setItem(key, on ? "1" : "0"); } catch (e) { /* ignore */ }
    sync();
  });
}
_panelToggle("toggle-sidebar", "hide-sidebar", "owiki-hide-sidebar");
_panelToggle("toggle-chat", "hide-chat", "owiki-hide-chat");
async function runSearch(q) {
  const box = $("#search-results");
  try {
    const hybrid = !!($("#search-hybrid") && $("#search-hybrid").checked);
    let { results } = await postJSON("/api/search", { query: q, k: 8, hybrid });
    results = results || [];
    if (state.filterValue) results = results.filter((r) => inSourceFilter(state.pages[r.slug] || {}));
    box.innerHTML = "";
    if (!results.length) {
      box.innerHTML = `<div class="hit"><div class="s">Keine Treffer</div></div>`;
    } else {
      results.forEach((r) => {
        const src = (state.pages[r.slug] || {}).source || "";
        const div = document.createElement("div");
        div.className = "hit";
        div.innerHTML = `<div class="t"></div><div class="src"></div><div class="s"></div><div class="x"></div>`;
        div.querySelector(".t").textContent = r.title;
        div.querySelector(".src").textContent = src;
        div.querySelector(".s").textContent = `${r.score.toFixed(3)} · PDF S.${r.pdf_page_start}–${r.pdf_page_end}`;
        div.querySelector(".x").textContent = r.text;
        div.addEventListener("click", () => { box.hidden = true; loadPage(r.slug); });
        box.appendChild(div);
      });
    }
    box.hidden = false;
  } catch (e) {
    box.hidden = false;
    box.innerHTML = `<div class="hit"><div class="s">Fehler: ${escapeHtml(e.message)}</div></div>`;
  }
}

// -- chat / agent -----------------------------------------------------------

function addMsg(role, text) {
  const div = document.createElement("div");
  div.className = "msg " + role;
  div.textContent = text;
  const log = $("#chat-log");
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}
function fmtArgs(args) {
  if (!args) return "";
  return Object.entries(args)
    .map(([k, v]) => {
      let s = typeof v === "string" ? v : JSON.stringify(v);
      if (s.length > 40) s = s.slice(0, 40) + "…";
      return `${k}=${s}`;
    })
    .join(", ");
}
function renderToolCalls(container, calls) {
  if (!calls || !calls.length) return;
  const tools = document.createElement("div");
  tools.className = "tools";
  calls.forEach((c) => {
    const line = document.createElement("div");
    const isWrite = WRITE_TOOLS.has(c.name);
    line.className = "tool" + (isWrite ? " edit" : "");
    line.textContent = `${isWrite ? "✎ " : "· "}${c.name}(${fmtArgs(c.arguments)})`;
    tools.appendChild(line);
  });
  container.appendChild(tools);
}

function renderChatStats(container, s) {
  if (!s) return;   // fake/non-Ollama backend, or nothing recorded
  const bits = [];
  if (s.duration_ms) bits.push(fmtMs(s.duration_ms));
  if (s.eval_tokens) bits.push(`${s.eval_tokens} Tokens`);
  if (s.tokens_per_sec) bits.push(`${s.tokens_per_sec} tok/s`);
  if (s.calls > 1) bits.push(`${s.calls} Modellaufrufe`);
  if (!bits.length) return;
  const meta = document.createElement("div");
  meta.className = "msg-meta";
  meta.textContent = "⏱ " + bits.join(" · ");
  container.appendChild(meta);
}

async function sendChat(message) {
  message = (message || "").trim();
  if (!message) return;
  addMsg("user", message);
  const btn = $("#chat-send");
  btn.disabled = true;
  const bubble = addMsg("agent", "…");
  try {
    const data = await postJSON("/api/chat", { message });
    bubble.textContent = data.reply || "(keine Antwort)";
    const calls = data.tool_calls || [];
    renderToolCalls(bubble, calls);
    renderChatStats(bubble, data.stats);
    const writes = calls.filter((c) => WRITE_TOOLS.has(c.name));
    if (writes.length) {
      await refreshNav();
      const touched = writes.map((c) => c.arguments && c.arguments.slug);
      if (touched.includes(state.currentSlug)) loadPage(state.currentSlug);
      else {
        const created = writes.find((c) => c.name === "create_page" && c.arguments && c.arguments.slug);
        if (created) loadPage(created.arguments.slug);
      }
    }
  } catch (err) {
    bubble.textContent = "Fehler: " + err.message;
  } finally {
    btn.disabled = false;
    $("#chat-input").focus();
  }
}

// -- Ask mode (RAG question-answering, read-only) ---------------------------

function askSourceChips(sources) {
  if (!sources || !sources.length) return null;
  const wrap = document.createElement("div");
  wrap.className = "src-chips";
  sources.forEach((s) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "src-chip" + (s.kind === "related" ? " related" : "");
    const src = (state.pages[s.slug] || {}).source;
    chip.title = (src ? src + " · " : "") + "Seite öffnen · Score " + s.score;
    chip.innerHTML =
      `<span class="src-badge">${s.kind === "related" ? "+Graph" : "Seed"}</span>` +
      `[${s.marker}] ${escapeHtml(s.title || s.slug)}`;
    chip.addEventListener("click", () => loadPage(s.slug));
    wrap.appendChild(chip);
  });
  return wrap;
}

function renderAskAnswer(bubble, data) {
  bubble.classList.add("md");
  bubble.innerHTML = data.answer ? marked.parse(data.answer) : "(keine Antwort)";
  const chips = askSourceChips(data.sources);
  if (chips) bubble.appendChild(chips);
  const o = data.options || {};
  const flags = [];
  if (o.graph) flags.push("GraphRAG");
  if (o.hybrid) flags.push("Hybrid");
  if (o.rerank) flags.push("Re-rank");
  flags.push("k=" + o.k);
  const meta = document.createElement("div");
  meta.className = "msg-meta";
  meta.textContent = flags.join(" · ");
  bubble.appendChild(meta);
  renderChatStats(bubble, data.stats);
  $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
}

function renderGlobalAnswer(bubble, data) {
  bubble.classList.add("md");
  bubble.innerHTML = data.answer ? marked.parse(data.answer) : "(keine Antwort)";
  const cited = new Set(data.cited || []);
  const comms = data.communities || [];
  if (comms.length) {
    const wrap = document.createElement("div");
    wrap.className = "src-chips";
    comms.forEach((c) => {
      const chip = document.createElement("span");
      chip.className = "src-chip comm" + (cited.has(c.marker) ? " cited" : "");
      chip.innerHTML = `<span class="src-badge">[${c.marker}]</span>${escapeHtml(c.label)} ` +
        `<span class="muted">(${c.size})</span>`;
      wrap.appendChild(chip);
    });
    bubble.appendChild(wrap);
  }
  const meta = document.createElement("div");
  meta.className = "msg-meta";
  meta.textContent = "Global · " + comms.length + " Themen";
  bubble.appendChild(meta);
  $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
}

async function sendAsk(question) {
  question = (question || "").trim();
  if (!question) return;
  addMsg("user", question);
  const btn = $("#chat-send");
  btn.disabled = true;
  const global = $("#ask-global").checked;
  const bubble = addMsg("agent", "…");
  try {
    if (global) {
      renderGlobalAnswer(bubble, await postJSON("/api/global", { question }));
    } else {
      await streamAsk(bubble, question);   // token-by-token (SSE)
    }
  } catch (err) {
    bubble.classList.remove("md");
    bubble.textContent = "Fehler: " + err.message;
  } finally {
    btn.disabled = false;
    $("#chat-input").focus();
  }
}

// Stream a RAG answer token-by-token via SSE (POST + ReadableStream), then finalize
// with the full markdown + source chips via renderAskAnswer.
async function streamAsk(bubble, question) {
  const resp = await fetch("/api/ask/stream", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question, graph: $("#ask-graph").checked, hybrid: $("#ask-hybrid").checked,
      rerank: $("#ask-rerank").checked, k: parseInt($("#ask-k").value, 10) || 5,
    }),
  });
  if (!resp.ok || !resp.body) throw new Error("HTTP " + resp.status);
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  const log = $("#chat-log");
  let buf = "", acc = "", meta = {};
  bubble.textContent = "";                       // clear the "…" placeholder
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 2);
      if (!line.startsWith("data:")) continue;
      const ev = JSON.parse(line.slice(5).trim());
      if (ev.type === "sources") { meta.sources = ev.sources; meta.options = ev.options; }
      else if (ev.type === "delta") { acc += ev.text; bubble.textContent = acc; log.scrollTop = log.scrollHeight; }
      else if (ev.type === "done") { meta.answer = ev.answer; meta.cited = ev.cited; meta.stats = ev.stats; }
      else if (ev.type === "error") { throw new Error(ev.error); }
    }
  }
  renderAskAnswer(bubble, {                        // finalize: markdown + seed/+Graph chips + stats
    answer: meta.answer != null ? meta.answer : acc,
    sources: meta.sources || [], options: meta.options || {},
    cited: meta.cited || [], stats: meta.stats || null,
  });
}

let _askCapsProbed = false;
async function ensureAskCaps() {
  if (_askCapsProbed) return;
  _askCapsProbed = true;
  try {
    const { communities } = await getJSON("/api/communities");
    if (!communities || !communities.length) {
      const g = $("#ask-global");
      g.checked = false;
      g.disabled = true;
      g.closest("label").classList.add("disabled");
      g.closest("label").title = "keine Communities — `openwiki communities` ausführen";
    }
  } catch (_) { /* leave enabled; the server reports if it can't answer */ }
}

function setChatMode(mode) {
  state.chatMode = mode;
  document.querySelectorAll(".chat-mode").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
  $("#ask-controls").hidden = mode !== "ask";
  $("#chat-input").placeholder = mode === "ask"
    ? "Frage stellen (RAG, mit Quellen)…"
    : "Frage oder Änderungswunsch…";
  if (mode === "ask") ensureAskCaps();
}
document.querySelectorAll(".chat-mode").forEach((b) =>
  b.addEventListener("click", () => setChatMode(b.dataset.mode)));

$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("#chat-input");
  const message = input.value.trim();
  if (!message) return;
  input.value = "";
  (state.chatMode === "ask" ? sendAsk : sendChat)(message);
});
$("#chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); }
});

document.querySelectorAll(".tab").forEach((b) => {
  b.addEventListener("click", () => activateTab(b.dataset.tab));
});

async function refreshNav() {
  state.manifest = await getJSON("/api/wiki");
  state.pages = {};
  renderNav();
}

// -- boot -------------------------------------------------------------------

async function init() {
  try {
    state.manifest = await getJSON("/api/wiki");
    $("#doc-title").textContent = state.manifest.title || "";
    loadProjectBadge();
    const pages = state.manifest.pages || [];
    state.firstSlug = pages.length ? pages[0].slug : null;
    renderNav();
    buildSourceFilter();
    const hash = location.hash.replace(/^#/, "");
    const start = hash && state.pages[hash] ? hash : state.firstSlug;
    if (start) loadPage(start);
    else $("#content").innerHTML = `<p class="muted">Keine Seiten gefunden.</p>`;
  } catch (e) {
    $("#content").innerHTML = `<p class="muted">Konnte Wiki nicht laden: ${escapeHtml(e.message)}</p>`;
  }
}
init();
