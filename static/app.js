(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const md = window.renderMarkdown;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

  const S = { session: null, report: null, insight: {}, history: [], sources: {}, url: "", depth: 8, ctrl: null, streaming: false, llm: null, model: null };

  /* ---------- theme ---------- */
  $("#theme").addEventListener("click", () => {
    const root = document.documentElement;
    const next = root.dataset.theme === "light" ? "dark" : "light";
    root.dataset.theme = next;
    try { localStorage.setItem("ss-theme", next); } catch (e) {}
  });

  const toast = (msg) => {
    const t = $("#toast"); t.textContent = msg; t.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 2200);
  };

  fetch("/api/health").then((r) => r.json()).then((h) => { S.llm = h.llm; S.model = h.model && h.model.replace(/-Instruct.*$/i, "").replace(/-/g, " "); }).catch(() => {});

  /* ---------- SSE over fetch ---------- */
  async function stream(url, body, onEvent, signal) {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      try { msg = (await res.json()).error || msg; } catch (e) {}
      throw new Error(msg);
    }
    const reader = res.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const block = buf.slice(0, i); buf = buf.slice(i + 2);
        let ev = "message", data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (data) onEvent(ev, JSON.parse(data));
      }
    }
  }

  /* ---------- states ---------- */
  const setState = (st) => {
    document.body.dataset.state = st;
    $("#landing").hidden = st !== "idle";
    $("#crawling").hidden = st !== "crawl";
    $("#workspace").hidden = st !== "ws";
    scrollTo(0, 0);
  };

  /* ---------- analyse ---------- */
  const logLine = (cls, tag, text) => {
    const li = document.createElement("li"); li.className = cls;
    li.innerHTML = `<b>${esc(tag)}</b><span>${esc(text)}</span>`;
    const log = $("#crawl-log"); log.appendChild(li); log.scrollTop = log.scrollHeight;
  };

  async function analyse(url, depth, fresh = false) {
    url = url.trim(); if (!url) return;
    S.url = url; S.depth = depth;
    $("#landing-err").hidden = true;
    $("#crawl-log").innerHTML = ""; $("#crawl-n").textContent = "0";
    $("#crawl-title").textContent = "Reading the site…";
    setState("crawl");
    S.ctrl?.abort(); S.ctrl = new AbortController();
    let n = 0, gotReport = false, failed = null;
    try {
      await stream("/api/analyze", { url, depth, fresh }, (ev, d) => {
        if (ev === "status") { logLine("", "····", d.msg); $("#crawl-title").textContent = d.msg + "…"; }
        else if (ev === "page") { n++; $("#crawl-n").textContent = n; logLine("ok", `${d.ms}ms`, d.url.replace(/^https?:\/\//, "")); }
        else if (ev === "skip") logLine("skip", "skip", `${d.url.replace(/^https?:\/\//, "")} (${d.why})`);
        else if (ev === "cached") toast(`Analysed ${d.minutes ? d.minutes + " min" : "moments"} ago, reusing that crawl`);
        else if (ev === "report") { gotReport = true; openWorkspace(d.session, d.report); }
        else if (ev === "insight") applyInsight(d || {});
        else if (ev === "error") failed = d.msg;
      }, S.ctrl.signal);
    } catch (e) {
      if (e.name === "AbortError") return;
      failed = e.message;
    }
    if (failed && !gotReport) { setState("idle"); const er = $("#landing-err"); er.textContent = failed; er.hidden = false; $("#url").value = url; }
    else if (!gotReport) setState("idle");
  }

  $("#crawl-cancel").addEventListener("click", () => { S.ctrl?.abort(); setState("idle"); });
  $("#url-form").addEventListener("submit", (e) => {
    e.preventDefault();
    analyse($("#url").value, +($('input[name="depth"]:checked')?.value || 8));
  });
  $$(".examples button").forEach((b) => b.addEventListener("click", () => { $("#url").value = b.dataset.ex; $("#url-form").requestSubmit(); }));
  $("#mini-form").addEventListener("submit", (e) => { e.preventDefault(); const v = $("#mini-url").value; $("#mini-url").value = ""; analyse(v, S.depth); });
  $("#recrawl").addEventListener("click", () => analyse(S.url, S.depth, true));
  $("#share").addEventListener("click", async () => {
    const link = `${location.origin}/?url=${encodeURIComponent(S.url)}&depth=${S.depth}`;
    try { await navigator.clipboard.writeText(link); toast("Link copied: it reopens this analysis"); } catch (e) { prompt("Copy this link", link); }
  });
  $("#newsite").addEventListener("click", () => { setState("idle"); $("#url").value = ""; $("#url").focus(); });

  /* ---------- report ---------- */
  const ring = (val, label, key) => {
    const r = 26, c = 2 * Math.PI * r, col = val >= 80 ? "var(--ok)" : val >= 50 ? "var(--warn)" : "var(--bad)";
    return `<button class="score" type="button" data-go="${key}" aria-label="${label} score ${val} out of 100"><svg class="ring" viewBox="0 0 66 66"><circle class="tr" cx="33" cy="33" r="${r}"/><circle class="fg" cx="33" cy="33" r="${r}" stroke="${col}" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${c.toFixed(1)}" data-off="${(c * (1 - val / 100)).toFixed(1)}"/><text x="33" y="34">${val}</text></svg><span>${label}</span></button>`;
  };
  const fmt = (n) => Number(n).toLocaleString("en-US");
  const TECH_COL = ["#6d5dfc", "#14b8a6", "#f97316", "#0ea5e9", "#e11d48", "#16a34a", "#a855f7", "#ca8a04"];

  function openWorkspace(session, report) {
    S.session = session; S.report = report; S.history = []; S.sources = {}; S.insight = {};
    setState("ws");
    const host = report.host;
    $("#r-title").textContent = report.title || host;
    const ha = $("#r-host"); ha.textContent = host + " ↗"; ha.href = report.url;
    const icon = $("#r-icon");
    icon.src = report.icon || `https://${host}/favicon.ico`;
    icon.onerror = () => { icon.onerror = null; icon.src = "/static/favicon.svg"; };
    $("#c-host").textContent = host;
    $("#c-model").textContent = S.llm === false ? "Offline mode: answers quote the closest passages" : `Grounded answers · ${S.model || "Llama 3.3 70B"} · BM25 over ${fmt(report.totals.chunks || 0)} passages`;
    const k = report.keyword_category;
    $("#r-badges").innerHTML = `<span class="badge t" title="2025 keyword classifier">${esc(k.category)} · keywords</span>` +
      (report.lang ? `<span class="badge">${esc(report.lang)}</span>` : "") +
      `<span class="badge">HTTP ${report.status}</span><span class="badge">${report.load_ms} ms</span>`;
    $("#r-summary").innerHTML = '<div class="sk"></div><div class="sk"></div><div class="sk short"></div>';
    $("#r-scores").innerHTML = ring(report.scores.seo, "SEO", "seo") + ring(report.scores.security, "Security", "security") + ring(report.scores.accessibility, "Accessibility", "a11y");
    requestAnimationFrame(() => setTimeout(() => $$(".ring .fg").forEach((c) => (c.style.strokeDashoffset = c.dataset.off)), 60));
    $$(".score").forEach((b) => b.addEventListener("click", () => selectTab(b.dataset.go === "a11y" ? "seo" : b.dataset.go)));
    const t = report.totals;
    $("#r-kpis").innerHTML = [[t.pages, "pages"], [fmt(t.words), "words"], [`${t.reading_min} min`, "to read"], [t.internal_links, "internal links"], [t.external_links, "external links"], [report.tech.length, "technologies"]]
      .map(([v, l]) => `<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join("");
    selectTab("pages");
    resetChat();
    if (matchMedia("(max-width: 900px)").matches) showPane("report");
  }

  function applyInsight(ins) {
    S.insight = ins;
    const el = $("#r-summary");
    if (ins.summary) {
      el.innerHTML = `${esc(ins.summary)}<span class="src">AI summary${ins.audience ? " · for " + esc(ins.audience) : ""}</span>`;
      if (ins.category) $("#r-badges").insertAdjacentHTML("afterbegin", `<span class="badge a">${esc(ins.category)}</span>`);
    } else {
      el.innerHTML = esc(S.report?.description || "No description found.") + '<span class="src">From the site\'s meta description</span>';
    }
    renderWelcome();
  }

  function selectTab(name) {
    $$(".rtabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.rt === name));
    const r = S.report, body = $("#r-body");
    let h = "";
    if (name === "pages") {
      const max = Math.max(1, ...r.pages.map((p) => p.words));
      h = `<ul class="rlist">${r.pages.map((p) => `<li class="pg"><div class="pg-top"><a href="${esc(p.url)}" target="_blank" rel="noopener nofollow" title="${esc(p.url)}">${esc(p.title)}</a><span class="pg-acts"><button type="button" class="mini" data-ask-page="${esc(p.title)}" title="Ask about this page">Ask</button><a class="mini" href="${esc(p.url)}" target="_blank" rel="noopener nofollow" title="Open page">↗</a></span></div><div class="pg-meta"><span>${fmt(p.words)} words</span><div class="pg-bar"><i style="width:${(p.words / max * 100).toFixed(1)}%"></i></div><span>${p.ms} ms</span></div></li>`).join("")}</ul>`;
      if (r.crawl?.robots_blocked) h += `<p class="empty">${r.crawl.robots_blocked} page(s) skipped because robots.txt asked crawlers not to fetch them.</p>`;
    } else if (name === "outline") {
      h = r.outline.length ? `<ul class="rlist ol">${r.outline.map((x) => `<li style="margin-left:${(x.level - 1) * 14}px"><span class="lv">H${x.level}</span>${esc(x.text)}</li>`).join("")}</ul>` : '<p class="empty">No headings on the home page.</p>';
    } else if (name === "tech") {
      const groups = {};
      r.tech.forEach((t) => (groups[t.category] = groups[t.category] || []).push(t));
      h = Object.keys(groups).length ? Object.entries(groups).map(([g, ts]) => `<div class="tech-group"><h4>${esc(g)}</h4><div class="tech-chips">${ts.map((t) => `<span class="tchip" title="Evidence: ${esc(t.evidence)}"><i style="background:${TECH_COL[t.name.charCodeAt(0) % TECH_COL.length]}">${esc(t.name.slice(0, 2))}</i>${esc(t.name)}</span>`).join("")}</div></div>`).join("")
        : '<p class="empty">No known technologies fingerprinted. The site may be hand-built or hide its stack.</p>';
      h += `<p class="empty">Home page: ${r.totals.scripts} scripts · ${r.totals.stylesheets} stylesheets · ${r.kb} KB HTML.</p>`;
    } else if (name === "seo" || name === "security") {
      const list = name === "seo" ? [...r.seo, ...r.a11y.map((c) => ({ ...c, name: "A11y · " + c.name }))] : r.security;
      const ic = { pass: "✓", warn: "!", fail: "✕" };
      h = `<ul class="rlist">${list.map((c) => `<li class="chk ${c.status}"><span class="st">${ic[c.status]}</span><div><b>${esc(c.name)}</b><small>${esc(c.detail)}</small></div></li>`).join("")}</ul>`;
    } else if (name === "links") {
      const max = Math.max(1, ...r.top_domains.map((d) => d.count));
      h = `<div class="kpis" style="margin:0 0 12px"><div class="kpi"><b>${r.totals.internal_links}</b><span>internal</span></div><div class="kpi"><b>${r.totals.external_links}</b><span>external</span></div><div class="kpi"><b>${r.totals.images}</b><span>images</span></div></div>`;
      h += r.top_domains.length ? `<ul class="rlist">${r.top_domains.map((d) => `<li class="dom"><span>${esc(d.domain)}</span><span class="bar2"><i style="width:${(d.count / max * 100).toFixed(0)}%"></i></span><b>${d.count}</b></li>`).join("")}</ul>` : '<p class="empty">No external links.</p>';
    }
    body.innerHTML = h;
    $$("[data-ask-page]", body).forEach((b) => b.addEventListener("click", () => {
      if (matchMedia("(max-width: 900px)").matches) showPane("chat");
      send(`Summarise the page "${b.dataset.askPage}" in a few bullet points.`);
    }));
  }
  $$(".rtabs button").forEach((b) => b.addEventListener("click", () => selectTab(b.dataset.rt)));

  /* ---------- export ---------- */
  $("#export").addEventListener("click", () => {
    const r = S.report; if (!r) return;
    const ck = (l) => l.map((c) => `- [${c.status === "pass" ? "x" : " "}] **${c.name}**: ${c.detail}`).join("\n");
    let out = `# Site report: ${r.title}\n\n${r.url}\n\nGenerated by Siteseer on ${new Date().toISOString().slice(0, 10)}.\n\n`;
    if (S.insight.summary) out += `## Summary\n\n${S.insight.summary}\n\n`;
    out += `## Scores\n\n| SEO | Security | Accessibility |\n|---:|---:|---:|\n| ${r.scores.seo} | ${r.scores.security} | ${r.scores.accessibility} |\n\n`;
    out += `## Pages (${r.totals.pages})\n\n| Page | Words |\n|---|---:|\n${r.pages.map((p) => `| [${p.title}](${p.url}) | ${p.words} |`).join("\n")}\n\n`;
    out += `## Technology\n\n${r.tech.map((t) => `- ${t.name} (${t.category})`).join("\n") || "- none detected"}\n\n## SEO\n\n${ck(r.seo)}\n\n## Accessibility\n\n${ck(r.a11y)}\n\n## Security headers\n\n${ck(r.security)}\n\n`;
    if (S.history.length) out += `## Conversation\n\n${S.history.map((t) => (t.role === "user" ? `**Q:** ${t.content}` : t.content)).join("\n\n")}\n`;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([out], { type: "text/markdown" }));
    a.download = `siteseer-${r.host}.md`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });

  /* ---------- mobile panes ---------- */
  const showPane = (p) => {
    $$(".ws-tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.pane === p));
    $("#pane-report").classList.toggle("on", p === "report");
    $("#pane-chat").classList.toggle("on", p === "chat");
  };
  $$(".ws-tabs button").forEach((b) => b.addEventListener("click", () => showPane(b.dataset.pane)));

  /* ---------- chat ---------- */
  const msgs = $("#msgs");
  const COMMANDS = [["/describe", "What kind of site is this?"], ["/title", "Title, description, language"], ["/headings", "Home page outline"], ["/links", "Internal and external links"], ["/words", "Word count per page"], ["/tech", "Detected technology"], ["/seo", "SEO checklist"], ["/security", "Security headers"], ["/pages", "Pages crawled"], ["/help", "All commands"]];

  const QUICK = [
    ["✦ Summarise", "Summarise what this website is about in 5 bullet points."],
    ["👥 Who is it for?", "Who is this website for, and what does it offer them?"],
    ["✉ Contact", "How can I contact them? List every contact method the site mentions."],
    ["🆕 What's new", "What is the most recent news or update on this site?"],
    ["▦ Key facts", "Give me the key facts from this site as a small table."],
    ["❓ FAQ", "Write 5 FAQs a visitor might have, answered from the site."],
  ];
  function resetChat() {
    msgs.innerHTML = ""; S.history = []; S.sources = {};
    renderWelcome();
  }
  function renderWelcome() {
    if (!S.report) return;
    let w = $("#welcome");
    if (!w) {
      w = document.createElement("div"); w.className = "msg bot"; w.id = "welcome";
      msgs.prepend(w);
    }
    const qs = (S.insight.questions || []).slice(0, 4);
    w.innerHTML = `<div class="av">S</div><div class="bubble welcome"><h3>I've read ${S.report.totals.pages} page${S.report.totals.pages === 1 ? "" : "s"} of ${esc(S.report.host)}.</h3><p>Ask me anything about it. I'll answer from what's on the site and cite each source.</p>${qs.length ? `<p class="sugg-h">Suggested for this site</p><div class="sugg">${qs.map((q) => `<button type="button" data-q="${esc(q)}">${esc(q)}</button>`).join("")}</div>` : ""}<p class="sugg-h">Quick asks</p><div class="sugg quick">${QUICK.map(([label, q]) => `<button type="button" data-q="${esc(q)}">${label}</button>`).join("")}</div><p class="sugg-h">Instant reports</p><div class="sugg">${["/describe", "/tech", "/seo", "/security", "/headings", "/links", "/words"].map((c) => `<button type="button" class="cmd" data-q="${c}">${c}</button>`).join("")}</div></div>`;
    $$(".sugg button", w).forEach((b) => b.addEventListener("click", () => send(b.dataset.q)));
  }

  const addMsg = (role, html) => {
    const d = document.createElement("div"); d.className = `msg ${role}`;
    d.innerHTML = `<div class="av">${role === "user" ? "You" : "S"}</div><div class="bubble">${html}</div>`;
    msgs.appendChild(d); msgs.scrollTop = msgs.scrollHeight; return d;
  };

  function setStreaming(on) {
    S.streaming = on;
    const b = $("#send"); b.classList.toggle("stop", on); b.setAttribute("aria-label", on ? "Stop" : "Send");
  }

  async function send(text) {
    text = (text || "").trim();
    if (!text || !S.session) return;
    if (S.streaming) return;
    hideMenu();
    $("#q").value = ""; autosize();
    addMsg("user", esc(text));
    const bot = addMsg("bot", '<div class="md"><div class="thinking"><i></i><i></i><i></i></div></div>');
    const box = $(".md", bot);
    const id = "m" + Date.now();
    let acc = "", sources = [], errMsg = null;
    const ctrl = new AbortController(); S.chatCtrl = ctrl;
    setStreaming(true);
    let pending = false;
    const paint = (final) => {
      box.innerHTML = md(acc) || "";
      box.classList.toggle("caret", !final);
      msgs.scrollTop = msgs.scrollHeight;
      pending = false;
    };
    try {
      await stream("/api/chat", { session: S.session, message: text, history: S.history.slice(-6) }, (ev, d) => {
        if (ev === "sources") { sources = d; S.sources[id] = d; }
        else if (ev === "delta") { acc += d.text; if (!pending) { pending = true; requestAnimationFrame(() => paint(false)); } }
        else if (ev === "error") errMsg = d.msg;
      }, ctrl.signal);
    } catch (e) {
      if (e.name !== "AbortError") errMsg = e.message;
    }
    setStreaming(false);
    if (errMsg && !acc) acc = `⚠️ ${errMsg}`;
    if (!acc) acc = "_Stopped._";
    paint(true);
    bot.dataset.src = id;
    const used = new Set([...acc.matchAll(/\[(\d{1,2})\]/g)].map((m) => +m[1]));
    const shown = sources.filter((s) => used.has(s.n));
    let extra = "";
    if (shown.length) {
      extra += `<details class="srcs"><summary>${shown.length} source${shown.length > 1 ? "s" : ""}</summary><ol>${shown.map((s) => `<li><b>${s.n}</b><div><a href="${esc(s.url)}" target="_blank" rel="noopener nofollow">${esc(s.title)}</a><small>${esc(s.section)}</small></div></li>`).join("")}</ol></details>`;
    }
    extra += `<div class="acts"><button type="button" data-act="copy">Copy</button>${text.startsWith("/") ? "" : '<button type="button" data-act="retry">Retry</button>'}</div>`;
    $(".bubble", bot).insertAdjacentHTML("beforeend", extra);
    $('[data-act="copy"]', bot).addEventListener("click", async () => { try { await navigator.clipboard.writeText(acc); toast("Copied"); } catch (e) {} });
    $('[data-act="retry"]', bot)?.addEventListener("click", () => { S.history.splice(-2, 2); send(text); });
    S.history.push({ role: "user", content: text }, { role: "assistant", content: acc.slice(0, 5000) });
  }

  /* citations popover */
  const pop = $("#pop");
  msgs.addEventListener("click", (e) => {
    const c = e.target.closest(".cite"); if (!c) return;
    const m = c.closest(".msg"); const list = S.sources[m?.dataset.src] || [];
    const s = list.find((x) => x.n === +c.dataset.n);
    if (!s) return;
    pop.innerHTML = `<div class="pt">${esc(s.title)}</div><div class="ps">${esc(s.section)}</div><p>${esc(s.snippet)}</p><a href="${esc(s.url)}" target="_blank" rel="noopener nofollow">Open page ↗</a>`;
    pop.hidden = false;
    const r = c.getBoundingClientRect();
    const x = Math.max(12, Math.min(innerWidth - pop.offsetWidth - 12, r.left - 20));
    const y = r.bottom + 8 + pop.offsetHeight > innerHeight ? r.top - pop.offsetHeight - 8 : r.bottom + 8;
    pop.style.left = x + "px"; pop.style.top = y + "px";
    e.stopPropagation();
  });
  document.addEventListener("click", (e) => { if (!pop.hidden && !pop.contains(e.target)) pop.hidden = true; });
  addEventListener("keydown", (e) => { if (e.key === "Escape") { pop.hidden = true; hideMenu(); } });
  msgs.addEventListener("scroll", () => (pop.hidden = true), { passive: true });

  /* composer */
  const q = $("#q");
  const autosize = () => { q.style.height = "auto"; q.style.height = Math.min(180, q.scrollHeight) + "px"; };
  let menuIdx = 0, menuItems = [];
  const menu = $("#cmd-menu");
  const hideMenu = () => { menu.hidden = true; menuItems = []; };
  const showMenu = () => {
    const v = q.value.trim().toLowerCase();
    menuItems = COMMANDS.filter(([c]) => c.startsWith(v));
    if (!v.startsWith("/") || v.includes(" ") || !menuItems.length) return hideMenu();
    menuIdx = Math.min(menuIdx, menuItems.length - 1);
    menu.innerHTML = menuItems.map(([c, d], i) => `<button type="button" role="option" aria-selected="${i === menuIdx}" data-c="${c}"><code>${c}</code><span>${d}</span></button>`).join("");
    menu.hidden = false;
    $$("button", menu).forEach((b) => b.addEventListener("mousedown", (e) => { e.preventDefault(); send(b.dataset.c); }));
  };
  q.addEventListener("input", () => { autosize(); menuIdx = 0; showMenu(); });
  q.addEventListener("keydown", (e) => {
    if (!menu.hidden && menuItems.length) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); menuIdx = (menuIdx + (e.key === "ArrowDown" ? 1 : -1) + menuItems.length) % menuItems.length; showMenu(); return; }
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey && q.value.trim() !== menuItems[menuIdx][0])) { e.preventDefault(); q.value = menuItems[menuIdx][0]; hideMenu(); if (e.key === "Enter") send(q.value); return; }
    }
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(q.value); }
  });
  $("#composer").addEventListener("submit", (e) => {
    e.preventDefault();
    if (S.streaming) { S.chatCtrl?.abort(); return; }
    send(q.value);
  });
  $("#c-clear").addEventListener("click", resetChat);
  addEventListener("keydown", (e) => {
    if (e.key === "/" && document.body.dataset.state === "ws" && document.activeElement !== q && !/input|textarea/i.test(document.activeElement.tagName)) { e.preventDefault(); q.focus(); q.value = "/"; showMenu(); }
  });

  /* deep link: /?url=example.com */
  const params = new URLSearchParams(location.search), p = params.get("url"), ask = params.get("ask");
  if (p) { $("#url").value = p; analyse(p, +(params.get("depth") || 8)).then(() => { if (ask && S.session) send(ask); }); }
})();
