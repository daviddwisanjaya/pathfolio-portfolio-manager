/* Router, API calls and shared UI (toast, modal, drawer, busy overlay). */
const App = (() => {
  const $ = (id) => document.getElementById(id);
  const PLAN = "pf_plan";
  const TOKEN_VERSION = 3;      // must match webapp/stateless.py; older saved plans are rebuilt from the answers
  const VIEWS = ["landing", "quiz", "loading", "options", "plan"];
  let loadTimer = null;

  // ------------------------------------------------------------------ shared UI
  function toast(msg, err = false) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.toggle("err", err);
    t.classList.remove("hidden");
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.add("hidden"), err ? 6000 : 3000);
  }
  function modal(html, wire) { $("modalCard").innerHTML = html; $("modal").classList.remove("hidden"); wire && wire($("modalCard")); }
  function closeModal() { $("modal").classList.add("hidden"); }
  function drawer(html, wire) { $("drawerCard").innerHTML = html; $("drawer").classList.remove("hidden"); wire && wire($("drawerCard")); }
  function closeDrawer() { $("drawer").classList.add("hidden"); }
  $("modal").addEventListener("click", (e) => e.target.id === "modal" && closeModal());
  $("drawer").addEventListener("click", (e) => e.target.id === "drawer" && closeDrawer());
  addEventListener("keydown", (e) => { if (e.key === "Escape") { closeModal(); closeDrawer(); } });
  /* Busy overlay: after a few seconds the text moves on, so a longer update doesn't look stuck. */
  const BUSY_MORE = ["Almost there…", "Making sure it all adds up…", "Just a moment more…"];
  let busyTimer = null;
  const busy = (txt) => {
    clearInterval(busyTimer);
    $("busyText").textContent = txt || "";
    $("busy").classList.toggle("hidden", !txt);
    if (!txt) return;
    let k = 0;
    busyTimer = setInterval(() => { $("busyText").textContent = BUSY_MORE[Math.min(k++, BUSY_MORE.length - 1)]; }, 3500);
  };
  const fillIcons = (root = document) => root.querySelectorAll("[data-icon]").forEach((el) => (el.innerHTML = Icon(el.dataset.icon)));

  async function http(method, url, body) {
    const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    const data = await r.json().catch(() => ({ error: `Server error (${r.status})` }));
    if (!r.ok) { const e = new Error(data.error || r.statusText); e.status = r.status; throw e; }
    return data;
  }

  /* The plan lives in this browser: the last view (with its token) is saved, and the token is sent
     with every action, so the server keeps nothing. */
  function savePlan(v) {
    try { v ? localStorage.setItem(PLAN, JSON.stringify(v)) : localStorage.removeItem(PLAN); } catch { /* storage full or blocked */ }
  }
  function loadPlan() {
    try { const v = JSON.parse(localStorage.getItem(PLAN) || "null"); return v && v.token && v.token.v === TOKEN_VERSION ? v : null; }
    catch { return null; }
  }

  /* A plan action. Returns the new view (or the what-if result). */
  async function call(action, body, busyText = "Updating…") {
    if (busyText) busy(busyText);
    try {
      return await http("POST", `/api/${action}`, { ...body, token: Dash.view.token });
    } catch (e) {
      toast(e.message, true);
      throw e;
    } finally { if (busyText) busy(null); }
  }
  /* Used by Dash.run: returns the new view (Dash renders it and records the undo step). */
  async function act(action, body, busyText) {
    try {
      const v = await call(action, body, busyText);
      if (v && v.state) window.scrollTo({ top: 0, behavior: "smooth" });
      return v;
    } catch { return null; /* toast shown */ }
  }

  // ------------------------------------------------------------------ build from answers
  /* Something to read while the engine works (~15-30s). Plain lines, no countdown promises:
     after the list runs out the last few repeat. */
  const LOAD_LINES = [
    ["Building your portfolios", "About 20 to 30 seconds"],
    ["Crunching the numbers", "Thousands of possible futures, one at a time"],
    ["You're almost there", "Lining up a safer, a recommended and a growth option"],
    ["Making sure you'll like it", "Checking each option against your limits"],
    ["Double-checking the math", "Then checking it once more, just because"],
    ["Good things take a few seconds", "Compounding takes years, this takes seconds"],
    ["Just a few more seconds", "Putting the finishing touches on your plan"],
    ["Still on it", "Worth the wait, we promise"],
  ];
  function setLoadLine(k) {
    const n = LOAD_LINES.length, idx = k < n ? k : n - 3 + ((k - n) % 3);
    const [title, sub] = LOAD_LINES[idx];
    const t = $("loadTitle"), s = $("loadSub");
    if (t.textContent === title) return;
    t.classList.add("swap"); s.classList.add("swap");
    setTimeout(() => { t.textContent = title; s.textContent = sub; t.classList.remove("swap"); s.classList.remove("swap"); }, 220);
  }

  async function build(answers) {
    show("loading");
    const steps = [...document.querySelectorAll("#loadSteps li")];
    document.querySelector(".load-error")?.remove();
    let i = 0, tick = 0;
    const adv = () => { steps.forEach((li, k) => (li.className = k < i ? "done" : k === i ? "active" : "")); i = Math.min(i + 1, steps.length - 1); };
    adv();
    setLoadLine(0);
    clearInterval(loadTimer);
    loadTimer = setInterval(() => {
      tick++;
      if (tick % 2 === 0) adv();          // real steps every ~4.4s
      if (tick % 2 === 1) setLoadLine((tick + 1) / 2);   // headline changes in between
    }, 2200);
    try {
      const v = await http("POST", "/api/plan", { answers });
      Dash.clearUndo();
      clearInterval(loadTimer);
      Dash.setView(v);
      if (location.hash !== "#/options") location.hash = "#/options"; else route();
    } catch (e) {
      clearInterval(loadTimer);
      const div = document.createElement("div");
      div.className = "load-error";
      div.innerHTML = `<b>We couldn't build your plan</b><br>${Fmt.esc(e.message)}<br><br>
        <button class="btn btn-sm" onclick="location.hash='#/questions'">Review answers</button>
        <button class="btn btn-sm btn-primary" id="retryBuild">Try again</button>`;
      document.querySelector(".loading").appendChild(div);
      $("retryBuild").onclick = () => build(answers);
    }
  }

  /* Questionnaire finished. With a plan open, changed answers are applied to it (history kept). */
  async function finishQuiz(answers) {
    let v = Dash.view;
    if (!v) { v = loadPlan(); if (v) Dash.setView(v); }
    if (v) {
      const ch = {};
      for (const [k, val] of Object.entries(answers)) {
        if (!(k in v.profile)) continue;
        if (JSON.stringify(v.profile[k]) !== JSON.stringify(val ?? null)) ch[k] = val ?? null;
      }
      location.hash = "#/options";
      if (Object.keys(ch).length) await Dash.run("apply", { changes: ch }, "Updating your plan…");
      return;
    }
    await build(answers);
  }

  // ------------------------------------------------------------------ routing
  function show(name) {
    VIEWS.forEach((n) => $("view-" + n).classList.toggle("hidden", n !== name));
    $("navLinks").classList.toggle("hidden", name !== "landing");
    $("navCta").classList.toggle("hidden", name !== "landing");
    $("navResume").classList.toggle("hidden", !(localStorage.getItem(PLAN) && name === "landing"));
  }

  async function ensureView() {
    if (Dash.view) return true;
    const saved = loadPlan();
    if (saved) { Dash.setView(saved); return true; }
    if (Quiz.isComplete()) { build(Quiz.payload()); return false; }
    location.hash = "#/questions";
    return false;
  }

  async function route() {
    const h = location.hash || "#/";
    closeModal(); closeDrawer();
    if (h.startsWith("#/questions")) { show("quiz"); Quiz.open(); return; }
    if (h.startsWith("#/options") || h.startsWith("#/dashboard")) {
      if (!(await ensureView())) return;
      show("options"); Dash.renderOptions(); window.scrollTo({ top: 0 }); return;
    }
    if (h.startsWith("#/plan")) {
      if (!(await ensureView())) return;
      show("plan"); Dash.renderPlan(); window.scrollTo({ top: 0 }); return;
    }
    show("landing"); Landing.draw();
    if (!h.startsWith("#how") && !h.startsWith("#trust")) window.scrollTo({ top: 0 });
  }

  async function boot() {
    fillIcons();
    Landing.init();
    Dash.init(act);
    try { await Quiz.init(finishQuiz); }
    catch { toast("Can't reach the local server. Start it with: .venv/Scripts/python -m webapp", true); }
    addEventListener("hashchange", route);
    addEventListener("scroll", () => document.querySelector(".nav").classList.toggle("scrolled", scrollY > 8));
    route();
  }

  document.addEventListener("DOMContentLoaded", boot);
  return { toast, modal, closeModal, drawer, closeDrawer, call, build, savePlan };
})();
