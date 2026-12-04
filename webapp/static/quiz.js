/* Questionnaire: 7 short steps. Inside a step each question unlocks once the one above is answered;
   the next step unlocks once the current one is complete. Earlier answers stay editable. */
const Quiz = (() => {
  let data = null, step = 0, answers = {}, onDone = null;
  const KEY = "pf_answers";
  const $ = (id) => document.getElementById(id);
  const E = Fmt.esc;

  /* Typed extras for "industries to avoid": sectors and companies the chips don't cover. */
  const EXTRA = { sector: "exclude_sectors", ticker: "exclude_tickers" };
  const extrasOf = () => [
    ...(answers.exclude_sectors || []).map((v) => ({ type: "sector", value: v })),
    ...(answers.exclude_tickers || []).map((v) => ({ type: "ticker", value: v })),
  ];
  const labelOf = (type, value) => (answers.custom_labels || {})[`${type}:${value}`] || value;

  const has = (f) => {
    if (f === "exclusions") return answers.exclusions !== undefined || extrasOf().length > 0;
    return answers[f] !== undefined;
  };
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

  function load() { try { answers = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { answers = {}; } }
  function save() { localStorage.setItem(KEY, JSON.stringify(answers)); }

  function visibleQs(s) {
    return data.steps[s].questions.filter((q) => !(q.field === "goal_priority" && answers.goal_amount === null));
  }
  const stepDone = (s) => visibleQs(s).every((q) => has(q.field));
  const firstOpenStep = () => { for (let s = 0; s < data.steps.length; s++) if (!stepDone(s)) return s; return data.steps.length; };
  const totalAnswered = () => data.steps.reduce((n, _, s) => n + visibleQs(s).filter((q) => has(q.field)).length, 0);
  const totalVisible = () => data.steps.reduce((n, _, s) => n + visibleQs(s).length, 0);

  async function init(done) {
    onDone = done;
    load();
    const r = await fetch("/api/questionnaire");
    data = await r.json();
    $("prevBtn").onclick = () => { if (step > 0) go(step - 1); else location.hash = "#/"; };
    $("nextBtn").onclick = next;
  }

  function open() { go(Math.min(firstOpenStep(), data.steps.length - 1)); }

  function go(s) {
    step = s;
    renderStep();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function next() {
    if (!stepDone(step)) return;
    if (step < data.steps.length - 1) go(step + 1);
    else onDone(payload());
  }

  function payload() {
    const out = {};
    for (let s = 0; s < data.steps.length; s++) for (const q of visibleQs(s)) out[q.field] = answers[q.field];
    out.exclusions = answers.exclusions || [];
    out.exclude_sectors = answers.exclude_sectors || [];
    out.exclude_tickers = answers.exclude_tickers || [];
    if (out.goal_amount === null) delete out.goal_priority;
    return out;
  }

  // ------------------------------------------------------------------ stepper + progress
  function renderStepper() {
    const open = firstOpenStep();
    $("stepper").innerHTML = data.steps.map((st, i) => {
      const done = stepDone(i) && i !== step, locked = i > open;
      const ico = done ? CheckBadge() : `<span class="s-ico">${i + 1}</span>`;
      return `<li class="${i === step ? "active" : ""} ${stepDone(i) ? "done" : ""} ${locked ? "locked" : ""}">
        <button data-s="${i}" ${locked ? "disabled" : ""}>${ico}<span class="s-txt">${E(st.title)}</span></button></li>`;
    }).join("");
    $("stepper").querySelectorAll("button").forEach((b) => (b.onclick = () => go(+b.dataset.s)));
    const a = totalAnswered(), t = totalVisible();
    $("progText").textContent = `${a} / ${t}`;
    $("progBar").style.transform = `scaleX(${a / t})`;
  }

  // ------------------------------------------------------------------ step
  function renderStep() {
    const st = data.steps[step];
    $("stepKicker").textContent = `Step ${step + 1} of ${data.steps.length}`;
    $("stepTitle").textContent = st.title;
    const list = $("qList");
    list.innerHTML = "";
    st.questions.forEach((q) => list.appendChild(renderQ(q)));
    refresh(false);
  }

  function refresh(animate = true) {
    const vis = visibleQs(step);
    const firstOpen = vis.findIndex((q) => !has(q.field));
    data.steps[step].questions.forEach((q) => {
      const el = document.querySelector(`.q[data-f="${q.field}"]`);
      const shown = vis.includes(q);
      el.classList.toggle("hidden", !shown);
      if (!shown) return;
      const i = vis.indexOf(q);
      const numEl = el.querySelector(".q-num-slot");
      const want = has(q.field) ? "done" : String(i + 1);
      if (numEl.dataset.state !== want) {
        numEl.dataset.state = want;
        numEl.innerHTML = has(q.field) ? CheckBadge() : `<span class="q-num">${i + 1}</span>`;
      }
      const locked = !has(q.field) && firstOpen !== -1 && i > firstOpen;
      const wasLocked = el.classList.contains("locked");
      el.classList.toggle("locked", locked);
      el.classList.toggle("current", i === firstOpen);
      el.querySelector(".q-lock").classList.toggle("hidden", !locked);
      if (wasLocked && !locked && animate) {
        el.classList.remove("reveal"); void el.offsetWidth; el.classList.add("reveal");
        setTimeout(() => {
          const r = el.getBoundingClientRect();
          if (r.bottom > innerHeight - 100) window.scrollBy({ top: r.bottom - innerHeight + 130, behavior: "smooth" });
        }, 60);
      }
    });
    const left = vis.filter((q) => !has(q.field)).length;
    const last = step === data.steps.length - 1;
    $("nextBtn").disabled = left > 0;
    if (last) {
      const hasPlan = !!localStorage.getItem("pf_plan");
      $("nextMain").textContent = hasPlan ? "Update my plan" : "See my 3 portfolios";
      $("nextSub").textContent = left ? `${left} more to go` : hasPlan ? "Updates your current plan" : "Ready in about 25 seconds";
    } else {
      $("nextMain").textContent = `Next: ${data.steps[step + 1].title}`;
      $("nextSub").textContent = left ? `${left} more to go` : `Step ${step + 2} of ${data.steps.length}`;
    }
    $("prevBtn").innerHTML = `${Icon("arrowLeft")}${step === 0 ? "Home" : "Back"}`;
    renderStepper();
  }

  function set(f, v) {
    if (v === undefined) delete answers[f]; else answers[f] = v;
    save();
    refresh();
  }

  // ------------------------------------------------------------------ one question
  function renderQ(q) {
    const el = document.createElement("div");
    el.className = "q";
    el.dataset.f = q.field;
    el.innerHTML = `<div class="q-head"><span class="q-num-slot"></span>
        <div class="q-text">${E(q.text)}</div><span class="q-lock hidden">${Icon("lock")}</span></div>
      ${q.hints && q.hints.hint ? `<p class="q-hint">${E(q.hints.hint)}</p>` : ""}<div class="q-body"></div>`;
    const body = el.querySelector(".q-body");
    const h = q.hints || {};
    const t = q.type;
    if (t === "choice" || t === "yesno") body.appendChild(choice(q, t === "yesno" ? [{ value: true, label: "Yes" }, { value: false, label: "No" }] : q.options, h));
    else if (t === "multi") body.appendChild(multi(q, h));
    else if (t === "scale") body.appendChild(scale(q, h));
    else if (t === "percent") body.appendChild(slider(q, h));
    else body.appendChild(numberField(q, h, t === "money"));
    return el;
  }

  function choice(q, options, h) {
    const wrap = document.createElement("div");
    wrap.className = "opts";
    const all = options.slice();
    if (h.skip_label) all.push({ value: null, label: h.skip_label });
    const paint = () => wrap.querySelectorAll(".opt").forEach((b, i) => b.classList.toggle("on", has(q.field) && same(answers[q.field], all[i].value)));
    all.forEach((o) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "opt";
      b.innerHTML = `<span class="radio"></span><span>${E(o.label)}</span>`;
      b.onclick = () => { set(q.field, o.value); paint(); };
      wrap.appendChild(b);
    });
    paint();
    return wrap;
  }

  function multi(q, h) {
    const box = document.createElement("div");
    box.innerHTML = `<div class="field chips"></div>`;
    const chips = box.querySelector(".chips");
    const isExcl = q.field === "exclusions";
    const cur = () => (Array.isArray(answers[q.field]) ? answers[q.field].slice() : []);

    const paint = () => {
      const c = answers[q.field], extras = isExcl ? extrasOf() : [];
      chips.innerHTML = "";
      q.options.forEach((o) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip" + ((c || []).includes(o.value) ? " on" : "");
        b.textContent = o.label;
        b.onclick = () => {
          let v = cur();
          v = v.includes(o.value) ? v.filter((x) => x !== o.value) : v.concat(o.value);
          set(q.field, v.length || extrasOf().length && isExcl ? v : undefined); paint();
        };
        chips.appendChild(b);
      });
      extras.forEach((x) => {                         // typed sectors / companies, removable
        const b = document.createElement("button");
        b.type = "button"; b.className = "chip on";
        b.innerHTML = `${E(labelOf(x.type, x.value))}<span class="x">${Icon("x")}</span>`;
        b.title = "Remove";
        b.onclick = () => {
          const f = EXTRA[x.type];
          answers[f] = (answers[f] || []).filter((v) => v !== x.value);
          if (!cur().length && !extrasOf().length) delete answers.exclusions;
          save(); refresh(); paint();
        };
        chips.appendChild(b);
      });
      const skip = document.createElement("button");
      skip.type = "button";
      skip.className = "chip skip" + (Array.isArray(c) && c.length === 0 && !extras.length ? " on" : "");
      skip.textContent = h.skip_label || "None";
      skip.onclick = () => { answers.exclude_sectors = isExcl ? [] : answers.exclude_sectors; answers.exclude_tickers = isExcl ? [] : answers.exclude_tickers; set(q.field, []); paint(); };
      chips.appendChild(skip);
    };

    if (h.typed) {
      const row = document.createElement("div");
      row.innerHTML = `<div class="typed"><div class="input-wrap"><input placeholder="${E(h.typed_placeholder || "Something else?")}" aria-label="Type another"></div>
        <button type="button" class="btn">${Icon("plus")}Add</button></div><div class="typed-note hidden"></div>`;
      const inp = row.querySelector("input"), btn = row.querySelector("button"), note = row.querySelector(".typed-note");
      const add = async () => {
        const text = inp.value.trim();
        if (!text) return;
        btn.disabled = true;
        try {
          const r = await (await fetch("/api/match", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, kind: h.typed }) })).json();
          const labels = answers.custom_labels || {};
          const added = [];
          for (const m of r.matches) {
            if (m.type === "tag" || (m.type === "sector" && !isExcl)) {
              const v = cur();
              if (!v.includes(m.value)) answers[q.field] = v.concat(m.value);
            } else if (isExcl) {
              const f = EXTRA[m.type];
              answers[f] = Array.from(new Set([...(answers[f] || []), m.value]));
              labels[`${m.type}:${m.value}`] = m.label;
              if (answers.exclusions === undefined) answers.exclusions = [];
            }
            added.push(m.label);
          }
          answers.custom_labels = labels;
          save(); refresh(); paint();
          inp.value = "";
          const msg = [];
          if (added.length) msg.push(`Added ${added.join(", ")}`);
          if (r.ignored.length) msg.push(`Couldn't match "${r.ignored.join('", "')}", so it was skipped`);
          note.textContent = msg.join(". ");
          note.classList.toggle("hidden", !msg.length);
        } catch { note.textContent = "Couldn't check that right now."; note.classList.remove("hidden"); }
        finally { btn.disabled = false; }
      };
      btn.onclick = add;
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
      box.appendChild(row);
    }
    paint();
    return box;
  }

  function scale(q, h) {
    const box = document.createElement("div");
    box.innerHTML = `<div class="scale">${Array.from({ length: 10 }, (_, i) => `<button type="button" data-v="${i + 1}">${i + 1}</button>`).join("")}</div>
      <div class="scale-ends"><span>${E(h.low || "")}</span><span>${E(h.high || "")}</span></div>`;
    const paint = () => box.querySelectorAll("button").forEach((b) => b.classList.toggle("on", answers[q.field] === +b.dataset.v));
    box.querySelectorAll("button").forEach((b) => (b.onclick = () => { set(q.field, +b.dataset.v); paint(); }));
    paint();
    return box;
  }

  function slider(q, h) {
    const box = document.createElement("div");
    box.className = "slider-box";
    const v0 = has(q.field) ? answers[q.field] : h.default ?? 0.5;
    box.innerHTML = `<div class="slider-read"><b></b><span class="sr-note"></span></div>
      <input type="range" min="${h.min}" max="${h.max}" step="${h.step}" value="${v0}" aria-label="${E(q.text)}">
      <div class="scale-ends"><span>${E(h.low || "")}</span><span>${E(h.high || "")}</span></div>
      <div class="keep-wrap"><button type="button" class="chip">Use ${Math.round(v0 * 100)}%</button></div>`;
    const inp = box.querySelector("input"), read = box.querySelector("b"), note = box.querySelector(".sr-note");
    const keep = box.querySelector(".keep-wrap");
    const paint = () => {
      const v = +inp.value;
      read.textContent = (h.negative ? "−" : "") + Math.round(v * 100) + "%";
      inp.style.setProperty("--p", ((v - h.min) / (h.max - h.min)) * 100 + "%");
      note.textContent = h.negative && answers.initial_investment ? `≈ −${Fmt.money(v * answers.initial_investment, { full: true })}` : "";
      keep.classList.toggle("hidden", has(q.field));
    };
    inp.oninput = () => { set(q.field, +inp.value); paint(); };
    keep.querySelector("button").onclick = () => { set(q.field, +inp.value); paint(); };
    paint();
    return box;
  }

  function numberField(q, h, money) {
    const wrap = document.createElement("div");
    wrap.className = "field";
    const fmt = (v) => (v === undefined || v === null ? "" : money ? Number(v).toLocaleString("en-US") : String(v));
    wrap.innerHTML = `<div class="input-wrap">${money ? '<span class="pre">$</span>' : ""}
        <input inputmode="numeric" placeholder="${E(h.placeholder || "")}" value="${has(q.field) && answers[q.field] !== null ? fmt(answers[q.field]) : ""}" aria-label="${E(q.text)}">
        ${h.unit ? `<span class="suf">${E(h.unit)}</span>` : ""}</div>`;
    const inp = wrap.querySelector("input"), iw = wrap.querySelector(".input-wrap");
    const err = document.createElement("div");
    err.className = "field-err hidden";
    const chips = [];
    (h.quick || []).forEach((v) => {
      const c = document.createElement("button");
      c.type = "button"; c.className = "chip";
      c.textContent = money ? Fmt.money(v) : h.unit === "years" ? `${v} years` : h.unit === "months" ? `${v} months` : String(v);
      c.onclick = () => { inp.value = fmt(v); commit(true); };
      chips.push([c, v]); wrap.appendChild(c);
    });
    let skip = null;
    if (h.skip_label) {
      skip = document.createElement("button");
      skip.type = "button"; skip.className = "chip skip"; skip.textContent = h.skip_label;
      skip.onclick = () => { inp.value = ""; err.classList.add("hidden"); iw.classList.remove("invalid"); set(q.field, null); paint(); };
      wrap.appendChild(skip);
    }
    wrap.appendChild(err);
    const paint = () => {
      chips.forEach(([c, v]) => c.classList.toggle("on", answers[q.field] === v));
      if (skip) skip.classList.toggle("on", answers[q.field] === null);
    };
    function commit(showErr) {
      const raw = inp.value.replace(/[^0-9.]/g, "");
      if (raw === "") {
        err.classList.add("hidden"); iw.classList.remove("invalid");
        if (answers[q.field] !== null && has(q.field)) set(q.field, undefined);
        paint(); return;
      }
      const v = Number(raw);
      if (isNaN(v) || v < h.min || v > h.max) {
        err.textContent = `Enter ${money ? Fmt.money(h.min, { full: true }) : h.min} to ${money ? Fmt.money(h.max, { full: true }) : h.max}`;
        err.classList.toggle("hidden", !showErr); iw.classList.toggle("invalid", showErr);
        if (has(q.field)) set(q.field, undefined);
        paint(); return;
      }
      err.classList.add("hidden"); iw.classList.remove("invalid");
      set(q.field, money ? v : Math.round(v)); paint();
    }
    inp.addEventListener("input", () => commit(false));
    inp.addEventListener("blur", () => { commit(true); if (has(q.field) && answers[q.field] !== null) inp.value = fmt(answers[q.field]); });
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") inp.blur(); });
    paint();
    return wrap;
  }

  return { init, open, payload: () => payload(), isComplete: () => data && firstOpenStep() >= data.steps.length };
})();
