// News Filter page. Reads data.json (made by build.py) and draws it.
const TZ = "America/Anchorage";
const SPECIAL = [
  { id: "misleading", name: "⚠ Misleading & False" },
  { id: "propaganda", name: "📢 Propaganda Watch" },
  { id: "conflicts", name: "⚖ Conflicting Stories" },
];
let DATA = null;
let STATUS = {};
let tab = location.hash.slice(1) || "top";

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? esc(u) : "#");
const leanName = { L: "left", LC: "left-center", C: "center", RC: "right-center", R: "right", "?": "unrated" };

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const hrs = (Date.now() - d) / 36e5;
  if (hrs < 1) return Math.max(1, Math.round(hrs * 60)) + " min ago";
  if (hrs < 24) return Math.round(hrs) + " h ago";
  return d.toLocaleDateString("en-US", { timeZone: TZ, month: "short", day: "numeric" });
}

async function load() {
  try {
    const r = await fetch("data.json?" + Date.now());
    DATA = await r.json();
  } catch (e) {
    $("#main").innerHTML = `<p class="empty">No news yet. The first refresh hasn't finished.</p>`;
    return;
  }
  try { const r = await fetch("api/status"); STATUS = r.ok ? await r.json() : {}; } catch (e) { STATUS = {}; }
  const t = new Date(DATA.generated);
  $("#updated").textContent = "Updated " + t.toLocaleString("en-US", { timeZone: TZ, weekday: "short", hour: "numeric", minute: "2-digit" });
  drawTabs();
  draw();
  drawHealth();
}

function visible(stories) {
  const single = $("#showSingle").checked;
  return stories.filter((s) => single || s.status !== "single");
}

function drawTabs() {
  const v = visible(DATA.stories);
  const tabs = [{ id: "top", name: "Top" }, ...DATA.topics, ...SPECIAL];
  const count = (id) => {
    if (id === "top") return null;
    if (id === "misleading") return DATA.misleading.length;
    if (id === "propaganda") return DATA.propaganda.watchdogs.length + DATA.propaganda.state_media.length;
    if (id === "conflicts") return v.filter((s) => s.conflict).length;
    return v.filter((s) => s.topic === id).length;
  };
  $("#tabs").innerHTML = tabs.map((t) => {
    const n = count(t.id);
    return `<button data-id="${t.id}" class="${t.id === tab ? "on" : ""}">${esc(t.name)}${n != null ? `<span class="n">${n}</span>` : ""}</button>`;
  }).join("");
  $("#tabs").querySelectorAll("button").forEach((b) => b.onclick = () => { tab = b.dataset.id; location.hash = tab; drawTabs(); draw(); window.scrollTo(0, 0); });
}

function draw() {
  const main = $("#main");
  const v = visible(DATA.stories);
  const topicName = Object.fromEntries(DATA.topics.map((t) => [t.id, t.name]));
  let html = "";
  if (tab === "top") {
    html = `<p class="section-intro">The most widely confirmed stories across all your topics, ranked by how many reliable outlets report them.</p>`;
    const picks = [];
    for (const t of DATA.topics) picks.push(...v.filter((s) => s.topic === t.id && s.status === "confirmed").slice(0, 4));
    picks.sort((a, b) => b.importance - a.importance);
    html += picks.map((s) => storyCard(s, topicName)).join("") || empty();
  } else if (tab === "misleading") {
    html = `<p class="section-intro">Claims that fact-checkers rated false or misleading recently. Biggest first: checked by more fact-checkers, or tied to a story in the news.</p>`;
    html += DATA.misleading.map(misCard).join("") || empty("No fact-checks found this round.");
  } else if (tab === "propaganda") {
    html = propagandaView(topicName);
  } else if (tab === "conflicts") {
    html = `<p class="section-intro">Stories where outlets disagree on facts or numbers, someone disputes them, or a fact-check flagged a related claim.</p>`;
    const c = v.filter((s) => s.conflict).sort((a, b) => b.importance - a.importance);
    html += c.map((s) => storyCard(s, topicName, true)).join("") || empty("No conflicts flagged right now.");
  } else {
    const list = v.filter((s) => s.topic === tab);
    html = list.map((s) => storyCard(s, topicName)).join("") || empty();
  }
  main.innerHTML = html;
  main.querySelectorAll("[data-check]").forEach((b) => b.onclick = () => runCheck({ story_id: b.dataset.check }, b.dataset.title));
}

const empty = (msg) => `<p class="empty">${msg || "Nothing here right now. Tick “Show single-source stories” to see more."}</p>`;

function lcrBar(articles) {
  const c = { left: 0, center: 0, right: 0 };
  const seen = new Set();
  for (const a of articles) {
    if (a.state || seen.has(a.outlet)) continue;
    seen.add(a.outlet);
    if (a.lean === "L" || a.lean === "LC") c.left++; else if (a.lean === "C") c.center++; else if (a.lean === "RC" || a.lean === "R") c.right++;
  }
  const tot = c.left + c.center + c.right || 1;
  return `<span class="lcr" title="Left ${c.left} · Center ${c.center} · Right ${c.right}">
    <span style="width:${100 * c.left / tot}%;background:var(--left)"></span>
    <span style="width:${100 * c.center / tot}%;background:var(--center)"></span>
    <span style="width:${100 * c.right / tot}%;background:var(--right)"></span></span>
    <span class="nw">L ${c.left} · C ${c.center} · R ${c.right}</span>`;
}

function storyCard(s, topicName, showDetails = false) {
  const statusLabel = { confirmed: "Confirmed", developing: "Developing", single: "Single source" }[s.status];
  const scoreCls = s.score >= 70 ? "hi" : s.score >= 40 ? "mid" : "lo";
  const flags = [];
  if (s.numbers_differ.length) flags.push(`<span class="flag warn">Numbers differ</span>`);
  const bad = s.factchecks.filter((f) => /false|mislead|fake|pants|incorrect|no evidence|altered|lack|missing|unproven|scam|mixture|miscaption/i.test(f.rating || ""));
  if (bad.length) flags.push(`<span class="flag bad">Related claim rated: ${esc(bad[0].rating)}</span>`);
  else if (s.factchecks.length) flags.push(`<span class="flag info">Related fact-check</span>`);
  if (s.contested_words.length) flags.push(`<span class="flag warn" title="${esc(s.contested_words.join(", "))}">Contested</span>`);
  if (s.state_media.length) flags.push(`<span class="flag state">State media spin</span>`);
  if (s.loud_headlines) flags.push(`<span class="flag info">${s.loud_headlines} hyped headline${s.loud_headlines > 1 ? "s" : ""}</span>`);

  let more = "";
  const fr = s.framing;
  if (Object.keys(fr).length >= 2 || s.state_media.length) {
    more += `<div class="sub">How each side framed it</div><div class="frame">` +
      ["left", "center", "right"].filter((k) => fr[k]).map((k) => `<div class="${k}"><b>${esc(fr[k].outlet)}</b> (${k}): <a href="${safeUrl(fr[k].url)}" target="_blank" rel="noopener">${esc(fr[k].title)}</a></div>`).join("") +
      s.state_media.map((m) => `<div class="state"><b>${esc(m.outlet)}</b> (${esc(m.country || "state")} government media): <a href="${safeUrl(m.url)}" target="_blank" rel="noopener">${esc(m.title)}</a></div>`).join("") + `</div>`;
  }
  if (s.numbers_differ.length) {
    more += `<div class="sub">Numbers that don't match</div>` + s.numbers_differ.map((n) =>
      `<div>“${esc(n.what)}”: ` + n.values.map((v) => `<b>${esc(v.value)}</b> (${esc(v.outlets.join(", "))})`).join(" vs ") + `</div>`).join("") +
      `<div class="muted">Often this is just a newer update, but check the latest source.</div>`;
  }
  if (s.factchecks.length) {
    more += `<div class="sub">Fact-checks</div><ul class="arts">` + s.factchecks.map((f) =>
      `<li><a href="${safeUrl(f.url)}" target="_blank" rel="noopener">${esc(f.title)}</a> <span class="rel">${esc(f.source || "")}${f.rating ? " · rated: " + esc(f.rating) : ""}</span></li>`).join("") + `</ul>`;
  }
  more += `<div class="sub">All coverage (${s.articles.length})</div><ul class="arts">` + s.articles.map((a) =>
    `<li><span class="dot ${a.state ? "state" : a.lean === "?" ? "q" : a.lean}" title="${a.state ? "state media" : leanName[a.lean] || ""}"></span><b>${esc(a.outlet)}</b>: <a href="${safeUrl(a.url)}" target="_blank" rel="noopener">${esc(a.title)}</a>` +
    `<span class="rel">${a.state ? "state media" : esc(a.rel)}${a.loud ? " · hyped" : ""} · ${when(a.published)}</span></li>`).join("") + `</ul>`;

  return `<article class="card">
    <div class="top"><span class="topic">${esc(topicName[s.topic] || s.topic)}</span><span class="badge ${s.status}">${statusLabel}</span>
      <span>${when(s.newest)}</span><span class="score ${scoreCls}" title="Trust score">${s.score}</span></div>
    <h3><a href="${safeUrl(s.url)}" target="_blank" rel="noopener">${esc(s.headline)}</a></h3>
    <div class="muted">Headline from ${esc(s.lead_outlet)}</div>
    ${s.summary ? `<p class="sum">${esc(s.summary)}</p>` : ""}
    <div class="cov"><span class="nw"><b>${s.outlets} outlet${s.outlets === 1 ? "" : "s"}</b> · ${s.reliable} reliable</span> ${lcrBar(s.articles)}</div>
    ${flags.length ? `<div class="flags">${flags.join("")}</div>` : ""}
    <details class="more"${showDetails ? " open" : ""}><summary>Details & all sources</summary>${more}</details>
    <div class="actions"><button class="btn ghost" data-check="${s.id}" data-title="${esc(s.headline)}">Check this</button></div>
  </article>`;
}

function misCard(m) {
  const r = m.rating ? `<span class="flag bad">${esc(m.rating)}</span>` : "";
  return `<article class="card">
    <div class="top"><span class="topic">Fact-check</span>${r}<span>${when(m.published)}</span><span>Checked by ${m.checkers.length}: ${esc(m.checkers.join(", "))}</span></div>
    <h3><a href="${safeUrl(m.links[0].url)}" target="_blank" rel="noopener">${esc(m.title)}</a></h3>
    ${m.summary ? `<p class="sum">${esc(m.summary)}</p>` : ""}
    ${m.matched_story ? `<div class="muted">Related news story: ${esc(m.matched_story.headline)} (${m.matched_story.outlets} outlets)</div>` : ""}
    ${m.links.length > 1 ? `<details class="more"><summary>All ${m.links.length} fact-checks</summary><ul class="arts">${m.links.map((l) => `<li><b>${esc(l.outlet)}</b>: <a href="${safeUrl(l.url)}" target="_blank" rel="noopener">${esc(l.title)}</a></li>`).join("")}</ul></details>` : ""}
    <div class="actions"><button class="btn ghost" data-check="${m.id}" data-title="${esc(m.title)}">Check this</button></div>
  </article>`;
}

function propagandaView(topicName) {
  const p = DATA.propaganda;
  let h = `<p class="section-intro">What government-controlled media are saying about today's stories, and what disinformation watchdogs are tracking.</p>`;
  h += `<div class="sub">State media versions of today's stories</div>`;
  h += p.state_media.map((s) => `<article class="card">
      <div class="top"><span class="topic">${esc(topicName[s.topic] || s.topic)}</span><span>${s.outlets} independent outlets</span></div>
      <h3>${esc(s.headline)}</h3>
      <div class="frame">${s.versions.map((v) => `<div class="state"><b>${esc(v.outlet)}</b> (${esc(v.country || "")}): <a href="${safeUrl(v.url)}" target="_blank" rel="noopener">${esc(v.title)}</a></div>`).join("")}</div>
      <div class="actions"><button class="btn ghost" data-check="${s.story_id}" data-title="${esc(s.headline)}">Check this</button></div>
    </article>`).join("") || empty("No state media coverage matched today's stories.");
  h += `<div class="sub">From the watchdogs</div>`;
  h += p.watchdogs.map((w) => `<article class="card">
      <div class="top"><span class="topic">${esc(w.outlet)}</span><span>${when(w.published)}</span></div>
      <h3><a href="${safeUrl(w.url)}" target="_blank" rel="noopener">${esc(w.title)}</a></h3>
      ${w.summary ? `<p class="sum">${esc(w.summary)}</p>` : ""}</article>`).join("") || empty("No watchdog posts this round.");
  h += `<p class="muted">${esc(p.note)}</p>`;
  return h;
}

// ---------- on-demand fact checks
function openModal(html) { $("#modalBody").innerHTML = html; const d = $("#modal"); if (!d.open) d.showModal(); }

function freeLinks(q) {
  const e = encodeURIComponent(q);
  return `<div class="sub">Free ways to check</div><ul class="arts">
    <li><a target="_blank" rel="noopener" href="https://toolbox.google.com/factcheck/explorer/search/${e};hl=en">Google Fact Check Explorer</a></li>
    <li><a target="_blank" rel="noopener" href="https://news.google.com/search?q=${e}">See all coverage on Google News</a></li>
    <li><a target="_blank" rel="noopener" href="https://www.snopes.com/?s=${e}">Search Snopes</a> · <a target="_blank" rel="noopener" href="https://www.politifact.com/search/?q=${e}">Search PolitiFact</a></li></ul>`;
}

async function runCheck(body, title) {
  const q = (title || body.text || "").slice(0, 120);
  openModal(`<h2>Checking…</h2><p><span class="spin"></span>Searching the web and comparing sources. This takes 20 to 60 seconds.</p><p class="muted">${esc(title || body.text)}</p>`);
  let data;
  if (STATUS.ai_ready === undefined) {  // hosted page with no server behind it
    return openModal(`<h2>Check it yourself</h2><p class="muted">${esc(title || body.text)}</p><p>The AI check isn't switched on for the online version yet. These free tools search the big fact-checkers for you:</p>${freeLinks(q)}`);
  }
  try {
    const r = await fetch("api/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    data = await r.json();
  } catch (e) {
    return openModal(`<h2>Check it yourself</h2><p class="muted">${esc(title || body.text)}</p><p>The AI check isn't switched on for the online version yet. These free tools search the big fact-checkers for you:</p>${freeLinks(q)}`);
  }
  let h = `<p class="muted">${esc(title || body.text)}</p>`;
  if (data.result) {
    const v = data.result.verdict || "No verdict";
    const cls = /^(accurate|mostly accurate)/i.test(v) ? "v-good" : /false|misleading/i.test(v) ? "v-bad" : "v-warn";
    const list = (k, label) => data.result[k] && data.result[k].length ? `<div class="sub">${label}</div><ul>${data.result[k].map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
    h += `<div class="verdict ${cls}">${esc(v)}</div><p>${esc(data.result.why)}</p>` +
      list("solid", "What's solid") + list("disputed", "What's disputed") + list("spin", "Spin & framing") + list("watch", "Watch for");
    if (data.sources && data.sources.length) h += `<div class="sub">Sources Claude used</div><ul class="arts">${data.sources.map((s) => `<li><a href="${safeUrl(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a></li>`).join("")}</ul>`;
    h += `<p class="muted">AI check${data.cached ? " (saved from earlier)" : ""}. AI can be wrong. Open the sources for anything important.</p>`;
  } else if (data.error) {
    h += `<h2>AI check not available</h2><p>${esc(data.error)}</p>`;
  }
  if (data.existing && data.existing.length && !data.existing[0].error) {
    h += `<div class="sub">Existing fact-checks</div><ul class="arts">${data.existing.map((e) => `<li><a href="${safeUrl(e.url)}" target="_blank" rel="noopener">${esc(e.claim || e.title)}</a> <span class="rel">${esc(e.publisher || "")} · ${esc(e.rating || "")}</span></li>`).join("")}</ul>`;
  }
  h += freeLinks(q);
  openModal(h);
}

$("#claimBtn").onclick = () => {
  openModal(`<h2>Check a claim</h2><p class="muted">Paste something you read or heard.</p><textarea id="claimText" placeholder="e.g. The new law cuts the PFD in half"></textarea><div class="actions"><button class="btn" id="claimGo">Check it</button></div>`);
  $("#claimGo").onclick = () => { const t = $("#claimText").value.trim(); if (t) runCheck({ text: t }, t); };
};
$("#helpBtn").onclick = () => openModal($("#helpTpl").innerHTML);
$("#showSingle").onchange = () => { localStorage.showSingle = $("#showSingle").checked ? "1" : ""; drawTabs(); draw(); };
$("#showSingle").checked = !!localStorage.showSingle;

function drawHealth() {
  const h = DATA.health;
  const ok = h.filter((x) => x.ok).length;
  $("#health summary").textContent = `Feed health: ${ok} of ${h.length} feeds working`;
  $("#healthBody").innerHTML = `<table><tr><th></th><th>Outlet</th><th>Topic</th><th>Articles</th><th>Problem</th></tr>` +
    h.map((x) => `<tr><td class="${x.ok ? "ok" : "fail"}">${x.ok ? "✓" : "✗"}</td><td>${esc(x.outlet)}</td><td>${esc(x.topic)}</td><td>${x.items}</td><td class="muted">${esc(x.error || "")}</td></tr>`).join("") + `</table>`;
}

load();
