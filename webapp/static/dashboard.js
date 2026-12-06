/* Two pages after the questionnaire:
   1. Options: the 3 portfolios side by side, kept simple. Choose one.
   2. Plan: the chosen portfolio (goal, growth, what-if, suggestions, what you own).
   Every change can be undone one step. */
const Dash = (() => {
  let V = null;            // server view {id, state, option_details, selected_by_year, profile}
  let api = null;          // (action, body, busyText) => Promise<view|null>
  let wi = null, wiTimer = null;
  const $ = (id) => document.getElementById(id);
  const E = Fmt.esc;
  const UNDO_KEY = "pf_undo";

  function init(apiFn) { api = apiFn; }
  function setView(v) { V = v; App.savePlan(v); }

  /* One-step undo: the whole view before the last change is kept for this tab, so undo is instant. */
  const undoView = () => { try { return JSON.parse(sessionStorage.getItem(UNDO_KEY) || "null"); } catch { return null; } };
  function setUndo(v) {
    try { v ? sessionStorage.setItem(UNDO_KEY, JSON.stringify(v)) : sessionStorage.removeItem(UNDO_KEY); } catch { /* storage full */ }
  }

  /* Run a change; afterwards it can be undone once. */
  async function run(action, body, busyText) {
    const before = V;
    const v = await api(action, body, busyText);
    if (v && v.state) { setUndo(before); setView(v); render(); }
    return v;
  }
  function undo() {
    const v = undoView();
    if (!v) return;
    setUndo(null);
    setView(v);
    render();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  /* After any change, re-render whichever page is on screen. */
  function render(v) {
    if (v) V = v;
    if (!$("view-options").classList.contains("hidden")) renderOptions();
    if (!$("view-plan").classList.contains("hidden")) renderPlan();
  }

  const goalOf = () => V.state.goal;
  const goalToday = () => {
    const p = V.profile;
    if (!p.goal_amount) return null;
    return p.goal_in_todays_dollars ? p.goal_amount : p.goal_amount / Math.pow(1.025, p.horizon_years);
  };
  const chanceText = (p, target, cls = "") =>
    `<span class="chance-num ${cls}" style="color:${Fmt.chanceColor(p, target)}">${Fmt.pct(p)}</span>`;
  const numbers = (rows) => `<dl class="numbers">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>`;

  function mixBlock(assetMix) {
    const mix = groupMix(assetMix);
    return `<div class="mix">${Charts.shareBar(mix)}
      <ul class="legend-list">${mix.map((m) => `<li><i style="background:${m.color}"></i><span>${m.name}</span><b>${Fmt.pct(m.w)}</b></li>`).join("")}</ul>
    </div>`;
  }

  // ================================================================== page 1: options
  function renderOptions() {
    const st = V.state, g = goalOf(), p = V.profile;
    $("optionsPage").innerHTML = `
      <div class="page-head">
        <div>
          <h1>Pick your portfolio</h1>
          <p>${g ? `Goal: ${Fmt.money(p.goal_amount)} in ${p.horizon_years} years` : `${Fmt.money(p.initial_investment)} today + ${Fmt.money(p.monthly_contribution)}/month for ${p.horizon_years} years`}</p>
        </div>
        <div class="actions"><button class="btn btn-sm" id="oAnswers">${Icon("edit")}Edit answers</button></div>
      </div>
      ${riskBar(st)}
      ${seekNote(st)}
      <div class="options" style="grid-template-columns:${menuOrder(st.options).map((o) => (o.recommended ? "minmax(0,1.2fr)" : "minmax(0,1fr)")).join(" ")}">${menuOrder(st.options).map(optionCard).join("")}</div>
      <p class="disclaimer">Estimates, not guarantees. Not financial advice.</p>`;
    $("oAnswers").onclick = () => (location.hash = "#/questions");
    document.querySelectorAll("[data-choose]").forEach((b) => (b.onclick = () => choose(+b.dataset.choose)));
  }

  /* Shown left to right by risk: Safer, Recommended, More growth; other strategies after. */
  const ROLE_ORDER = { safer: 0, recommended: 1, growth: 2, alternative: 3 };
  const menuOrder = (opts) => [...opts].sort((a, b) =>
    (ROLE_ORDER[a.role] ?? 3) - (ROLE_ORDER[b.role] ?? 3) || (a.risk_level ?? 0) - (b.risk_level ?? 0));

  /* One line on what the goal search did, only when it changed something. */
  function seekNote(st) {
    const s = st.goal_seek;
    if (!s || !V.profile.goal_amount) return "";
    if (s.status === "met" || s.status === "met_at_floor") {
      return s.level < s.allowed - 0.05
        ? `<p class="seek-note">${Icon("shield")}<span>Your goal doesn't need all the risk you could take, so the recommended portfolio uses risk level <b>${s.level.toFixed(1)}</b> instead of ${s.allowed.toFixed(1)}.</span></p>` : "";
    }
    if (s.status === "not_reachable") {
      const up = s.growth_status === "reaches_goal"
        ? ` The <b>More growth</b> option reaches it at risk level <b>${s.growth_level.toFixed(1)}</b>, if you're OK with bigger swings.`
        : s.growth_status === "closest"
          ? ` The <b>More growth</b> option gets as close as your finances allow (risk level <b>${s.growth_level.toFixed(1)}</b>).`
          : "";
      return `<p class="seek-note">${Icon("alert")}<span>At the risk you're comfortable with, the goal is a stretch.${up} Your plan page shows other ways to close the gap.</span></p>`;
    }
    return "";
  }

  async function choose(id) {
    const o = V.state.options.find((x) => x.id === id);
    if (o && o.selected) { location.hash = "#/plan"; return; }
    if (o && o.needs_confirmation && !(await confirmRisk(o))) return;
    const v = await run("choose", { option_id: id, confirmed: !!(o && o.needs_confirmation) }, "Opening your plan…");
    if (v && v.state) location.hash = "#/plan";
  }

  /* Key decision: more risk than the answers support only with an explicit OK and the dollar cost. */
  function confirmRisk(o) {
    const amt = V.profile.initial_investment, loss = o.bad_year_loss * amt;
    return new Promise((resolve) => {
      App.modal(`<h3>This takes more risk than your answers support</h3>
        <p>Risk level <b>${o.risk_level.toFixed(1)}</b> instead of ${V.state.risk.risk_score.toFixed(1)}. Your finances can handle it, but in a bad year (1 in 20) this portfolio could lose about <b>${Fmt.money(loss)}</b> (${Fmt.pct(o.bad_year_loss)}).</p>
        <div class="modal-actions"><button class="btn" data-x="no">Keep my level</button><button class="btn btn-primary" data-x="yes">I understand a bad year could cost about ${Fmt.money(loss)}</button></div>`,
        (card) => card.querySelectorAll("[data-x]").forEach((b) => (b.onclick = () => { App.closeModal(); resolve(b.dataset.x === "yes"); })));
    });
  }

  /* Only the ceiling: each option card carries its own risk level, so "your" level depends on the pick. */
  function riskBar(st) {
    const cap = st.risk.capacity, pos = `${Math.max(1, Math.min(99, cap * 10))}%`;
    return `<div class="risk-bar">
      <span class="rb-label">Most risk you can afford <b>${cap.toFixed(1)}</b> of 10</span>
      <div class="risk-track"><span class="fill" style="width:${pos}"></span><span class="cap" style="left:${pos}" title="The most your finances can handle"></span></div>
      <span class="risk-legend">Each option shows its own risk level</span>
    </div>`;
  }

  function optionCard(o) {
    const d = V.option_details[o.id] || {};
    const g = goalOf();
    const amt = V.profile.initial_investment;
    const badges = [];
    const ROLE = { recommended: "Recommended", safer: "Safer", growth: "More growth", alternative: "Different approach" };
    badges.push(`<span class="badge ${o.recommended ? "rec" : "role"}">${ROLE[o.role] || (o.recommended ? "Recommended" : "Option")}</span>`);
    if (o.risk_level != null) badges.push(`<span class="badge lvl">Risk ${o.risk_level.toFixed(1)}</span>`);
    const seek = V.state.goal_seek;
    if (o.role === "growth" && seek && seek.growth_status)
      badges.push(`<span class="badge role">${seek.growth_status === "reaches_goal" ? "Reaches your goal" : "Closest to your goal"}</span>`);
    if (o.needs_confirmation) badges.push(`<span class="badge warn">${Icon("alert")}Needs your OK</span>`);
    else if (!o.within_limits) badges.push(`<span class="badge warn">${Icon("alert")}Above your loss limit</span>`);
    const b = o.benchmark;
    const bench = d.template === "index_core"
      ? `<p class="bench-line">${Icon("scale")}Simple low-cost index funds</p>`
      : b ? `<p class="bench-line">${Icon("scale")}vs simple index funds at this risk: <b>${(o.expected_return - b.expected_return >= 0 ? "+" : "") + Fmt.pct(o.expected_return - b.expected_return, 1)}</b> a year${g && b.prob_goal != null ? `, chance ${Fmt.pct(b.prob_goal)}` : ""}</p>` : "";
    const headline = g
      ? `<div class="opt-chance">${chanceText(o.chance, g.target_chance)}<div><b>chance of reaching ${Fmt.money(V.profile.goal_amount)}</b><span>Typical result ${Fmt.money(o.median_end_today)}</span></div></div>`
      : `<div class="opt-chance"><span class="chance-num">${Fmt.money(o.median_end_today)}</span><div><b>typical value</b><span>in ${V.profile.horizon_years} years</span></div></div>`;
    return `<article class="opt-card ${o.recommended ? "rec" : ""}">
      <div class="badges">${badges.join("")}</div>
      <h3>${E(o.name)}</h3>
      ${headline}
      ${mixBlock(d.asset_mix)}
      ${numbers([["Expected return", `${Fmt.pct(o.expected_return, 1)} a year`], ["Bad year (1 in 20)", Fmt.money(-o.bad_year_loss * amt)]])}
      ${bench}
      <button class="btn ${o.recommended ? "btn-primary" : ""}" data-choose="${o.id}">Choose this portfolio</button>
    </article>`;
  }

  // ================================================================== page 2: plan
  function renderPlan() {
    const st = V.state, p = V.profile;
    wi = { monthly_contribution: p.monthly_contribution, horizon_years: p.horizon_years,
           goal_amount: p.goal_amount, initial_investment: p.initial_investment };
    const name = st.options.find((o) => o.selected)?.name || st.selected.label.replace(/^Option \d+: /, "");
    $("planPage").innerHTML = `
      <div class="page-head">
        <div>
          <button class="back" id="pBack">${Icon("arrowLeft")}All options</button>
          <h1>${E(name)}</h1>
        </div>
        <div class="actions">
          <button class="btn btn-sm" id="undoBtn" ${!undoView() ? "disabled" : ""}>${Icon("undo")}Undo</button>
          <button class="btn btn-sm" id="answersBtn">${Icon("edit")}Edit answers</button>
        </div>
      </div>
      <div class="work">
        <div class="col">
          ${goalCard(st)}
          ${whatIfCard(st)}
          ${suggestionsCard(st)}
        </div>
        <div class="col">
          ${mixCard(st)}
          ${holdingsCard(st)}
        </div>
      </div>
      <p class="disclaimer">Amounts in today's dollars. Estimates, not guarantees. Not financial advice.</p>`;
    drawMain();
    wirePlan();
  }

  // ------------------------------------------------------------------ goal + growth chart
  function goalCard(st) {
    const g = st.goal, pr = st.projection;
    const top = g
      ? `<div class="goal-head">${chanceText(g.chance, g.target_chance, "lg")}
          <div><h4>chance of reaching ${Fmt.money(st.inputs.goal_amount)}</h4>
          <p style="color:${Fmt.chanceColor(g.chance, g.target_chance)}">${g.on_track ? "On track" : "Below target"}</p></div></div>`
      : `<div class="goal-head"><span class="chance-num lg">${Fmt.money(pr.median_end_today)}</span>
          <div><h4>typical value</h4><p class="muted">in ${V.profile.horizon_years} years</p></div></div>`;
    return `<section class="card">
      ${top}
      <div class="outcomes">
        <div class="outcome"><small>Bad case</small><b>${Fmt.money(pr.pessimistic_end_today)}</b></div>
        <div class="outcome mid"><small>Typical</small><b>${Fmt.money(pr.median_end_today)}</b></div>
        <div class="outcome"><small>Good case</small><b>${Fmt.money(pr.optimistic_end_today)}</b></div>
      </div>
      <div class="chart-wrap" id="mainFan"></div>
      <div class="chart-legend">
        <span><i></i>Most likely value</span>
        <span><i class="band"></i>Range of likely outcomes</span>
        <span><i class="put"></i>Total money you put in</span>
        <span id="ghostKey" class="hidden"><i class="ghost"></i>With your changes</span>
      </div>
    </section>`;
  }

  function drawMain(ghost = null, goalOverride) {
    const el = $("mainFan");
    if (!el) return;
    Charts.fan(el, V.selected_by_year, { initial: V.profile.initial_investment, goal: goalOverride !== undefined ? goalOverride : goalToday(), height: 320, ghost });
    $("ghostKey").classList.toggle("hidden", !ghost);
  }

  // ------------------------------------------------------------------ what-if sliders
  function whatIfCard(st) {
    const p = V.profile;
    const maxMon = Math.max(3000, Math.ceil(p.monthly_contribution * 3 / 100) * 100);
    const maxInit = Math.max(50000, Math.ceil(p.initial_investment * 3 / 1000) * 1000);
    const maxYears = Math.max(10, Math.min(60, p.horizon_years + 20));
    const maxGoal = st.goal ? Math.ceil(p.goal_amount * 2 / 10000) * 10000 : 0;
    return `<section class="card">
      <div class="card-title"><h3>Try a different plan</h3></div>
      <div class="whatif">
        ${wiRow("monthly_contribution", "Monthly saving", 0, maxMon, 50, p.monthly_contribution)}
        ${wiRow("horizon_years", "Years", 1, maxYears, 1, p.horizon_years)}
        ${wiRow("initial_investment", "Invest today", 100, maxInit, 500, p.initial_investment)}
        ${st.goal ? wiRow("goal_amount", "Goal", 10000, maxGoal, 5000, p.goal_amount) : ""}
        <div class="wi-result">
          <div class="wr-main" id="wiOut">Move a slider</div>
          <div><button class="btn btn-sm btn-ghost hidden" id="wiReset">Reset</button>
            <button class="btn btn-sm btn-primary" id="wiApply" disabled>Apply</button></div>
        </div>
      </div>
    </section>`;
  }
  const wiFmt = (k, v) => (k === "horizon_years" ? v + " yrs" : Fmt.money(v, { full: true }));
  function wiRow(k, label, min, max, step, val) {
    return `<div class="wi-row"><label for="wi_${k}">${label}</label>
      <input type="range" id="wi_${k}" data-k="${k}" min="${min}" max="${max}" step="${step}" value="${val}" style="--p:${((val - min) / (max - min)) * 100}%">
      <output id="wo_${k}">${wiFmt(k, val)}</output></div>`;
  }

  // ------------------------------------------------------------------ suggestions
  function cardTitle(c) {
    if (c.id.startsWith("more_risk")) return "Take more risk";
    if (c.id === "less_risk") return "Take less risk";
    return c.title.replace(/^Suggested plan: /, "").replace(/ \(level [^)]*\)/, "").replace(/^./, (m) => m.toUpperCase());
  }
  function cardDetail(c) {
    if (c.extra_risk) {
      const m = c.extra_risk.match(/\$([\d,]+) \(\d+%\) instead of \$([\d,]+)/);
      if (m) return `A bad year could cost $${m[1]} instead of $${m[2]}`;
    }
    if (c.id === "less_risk") { const m = c.detail.match(/about \$([\d,]+) less/); if (m) return `A bad year would cost about $${m[1]} less`; }
    return c.detail.replace(/ in today's dollars/g, "").replace(/\. Your finances.*$/, "");
  }
  function suggestionsCard(st) {
    // only cards the user can act on: an unavailable lever (e.g. more risk at the capacity limit) is just noise
    const cards = (st.suggestions || []).filter((c) => c.id !== "fix_limits" && c.changes && Object.keys(c.changes).length);
    if (!cards.length) return "";
    const target = st.goal ? st.goal.target_chance : 0.7;
    const offTrack = st.goal && !st.goal.on_track;
    return `<section class="card">
      <div class="card-title"><h3>${offTrack ? "Ways to reach your goal" : "Ways to improve"}</h3></div>
      <div class="sugg-list">${cards.map((c) => {
        const known = c.chance_after !== null && c.chance_after !== undefined;
        return `<div class="sugg">
          <div>${c.recommended ? `<span class="tag">Best first step</span>` : c.extra_risk ? `<span class="tag risk">Adds risk</span>` : ""}
            <h4>${E(cardTitle(c))}</h4><p>${E(cardDetail(c))}</p></div>
          <span class="sugg-chance"${known ? ` style="color:${Fmt.chanceColor(c.chance_after, target)}"` : ""}>${known ? `${Fmt.pct(c.chance_after)} chance` : ""}</span>
          <button class="btn btn-sm ${c.recommended ? "btn-primary" : ""}" data-card="${c.id}">Apply</button>
        </div>`;
      }).join("")}</div>
    </section>`;
  }

  // ------------------------------------------------------------------ what you own
  function mixCard(st) {
    const s = st.selected;
    return `<section class="card">
      <div class="card-title"><h3>What you own</h3></div>
      ${mixBlock(s.asset_mix)}
      ${numbers([["Expected return", `${Fmt.pct(s.expected_return, 1)} a year`], ["Bad year (1 in 20)", Fmt.money(-s.bad_year_loss_dollars)], ["Fees", `${Fmt.pct(s.fees, 2)} a year`]])}
    </section>`;
  }

  function holdingsCard(st) {
    return `<section class="card">
      <div class="card-title"><h3>Holdings</h3></div>
      <table class="hold-table">
        <thead><tr><th>Name</th><th class="r">Weight</th><th class="r">Amount</th></tr></thead>
        <tbody>${st.selected.holdings.map((h) => `
          <tr>
            <td><div class="tk">${E(h.ticker)}<small>${h.type === "etf" ? "Fund" : "Stock"}</small></div><div class="nm" title="${E(h.why)}">${E(h.name)}</div></td>
            <td class="r"><b>${Fmt.pct(h.weight, 1)}</b></td>
            <td class="r">${Fmt.money(h.amount)}</td>
          </tr>`).join("")}</tbody>
      </table>
    </section>`;
  }

  // ------------------------------------------------------------------ wiring
  function wirePlan() {
    $("pBack").onclick = () => (location.hash = "#/options");
    $("undoBtn").onclick = undo;
    $("answersBtn").onclick = () => (location.hash = "#/questions");
    document.querySelectorAll("[data-card]").forEach((b) => (b.onclick = () => applyCard(b.dataset.card)));
    document.querySelectorAll(".wi-row input").forEach((inp) => {
      inp.oninput = () => {
        const k = inp.dataset.k, v = +inp.value;
        wi[k] = v;
        inp.style.setProperty("--p", ((v - inp.min) / (inp.max - inp.min)) * 100 + "%");
        $("wo_" + k).textContent = wiFmt(k, v);
        clearTimeout(wiTimer);
        wiTimer = setTimeout(runWhatIf, 180);
      };
    });
    $("wiApply").onclick = () => { const ch = changedWi(); if (Object.keys(ch).length) run("apply", { changes: ch }, "Updating your plan…"); };
    $("wiReset").onclick = () => renderPlan();
  }

  function changedWi() {
    const p = V.profile, ch = {};
    for (const k of Object.keys(wi)) if (wi[k] !== null && wi[k] !== undefined && Math.abs(wi[k] - p[k]) > 1e-9) ch[k] = wi[k];
    return ch;
  }
  async function runWhatIf() {
    const ch = changedWi(), n = Object.keys(ch).length;
    $("wiApply").disabled = n === 0;
    $("wiReset").classList.toggle("hidden", n === 0);
    if (!n) { $("wiOut").textContent = "Move a slider"; drawMain(); return; }
    try {
      const r = await App.call("what_if", { changes: ch }, null);
      const g = V.state.goal;
      const goalT = g ? (V.profile.goal_in_todays_dollars ? wi.goal_amount : wi.goal_amount / Math.pow(1.025, wi.horizon_years)) : null;
      $("wiOut").innerHTML = g
        ? `<b style="color:${Fmt.chanceColor(r.chance, g.target_chance)}">${Fmt.pct(r.chance)}</b> chance <span class="muted">(now ${Fmt.pct(g.chance)})</span>`
        : `<b>${Fmt.money(r.median_end_today)}</b> typical <span class="muted">(now ${Fmt.money(V.state.projection.median_end_today)})</span>`;
      drawMain(r.by_year, goalT);
    } catch { /* toast shown */ }
  }

  function applyCard(id) {
    const c = V.state.suggestions.find((x) => x.id === id);
    if (!c) return;
    if (c.confirm) {
      App.modal(`<h3>${E(cardTitle(c))}</h3>
        <p>${E(cardDetail(c))}</p>
        <label class="confirm-box"><input type="checkbox" id="cfm"><span>${E(c.confirm)}</span></label>
        <div class="modal-actions"><button class="btn" id="mCancel">Keep my current risk</button><button class="btn btn-primary" id="mOk" disabled>Accept</button></div>`,
        (root) => {
          root.querySelector("#cfm").onchange = (e) => (root.querySelector("#mOk").disabled = !e.target.checked);
          root.querySelector("#mCancel").onclick = App.closeModal;
          root.querySelector("#mOk").onclick = () => { App.closeModal(); run("apply", { changes: c.changes }, "Rebuilding at the new risk level…"); };
        });
      return;
    }
    run("apply", { changes: c.changes }, "Updating your plan…");
  }

  let resizeT = null;
  addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => V && !$("view-plan").classList.contains("hidden") && drawMain(), 150); });

  return { init, render, setView, run, clearUndo: () => setUndo(null), renderOptions, renderPlan, get view() { return V; } };
})();
