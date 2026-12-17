const CDN = "https://cdn.steamstatic.com/apps/dota2/images/dota_react/heroes";
const portrait = (slug) => `${CDN}/${slug}.png`;
const icon = (slug) => `${CDN}/icons/${slug}.png`;
const ORDER = [0, 1, 2, 3, 4].flatMap((i) => [["r", i], ["d", i]]);
const SIDE_NAME = { r: "Radiant", d: "Dire" };
const other = (s) => (s === "r" ? "d" : "r");
const sigmoid = (z) => 1 / (1 + Math.exp(-z));
const fmt = (x) => (Math.abs(x) < 0.05 ? "0.0" : (x > 0 ? "+" : "−") + Math.abs(x).toFixed(1));
const $ = (id) => document.getElementById(id);

let model, heroes, byName;
const state = {
  picks: { r: Array(5).fill(null), d: Array(5).fill(null) },
  active: { side: "r", i: 0 },
  filter: "any",
  sort: "name",
  query: "",
  history: [],
};
const shown = { r: 50, d: 50 };
const tiles = new Map();

async function load() {
  const [m, h] = await Promise.all([
    fetch("../model/draft_model.json").then((r) => r.json()),
    fetch("heroes.json").then((r) => r.json()),
  ]);
  model = m;
  const idx = new Map(m.heroes.map((name, i) => [name, i]));
  heroes = h.map((x) => ({ ...x, i: idx.get(x.name), search: [x.name, ...x.aliases].join(" ").toLowerCase() }));
  byName = new Map(heroes.map((x) => [x.name, x]));
  writeMeta();
  buildSlots();
  buildGrid();
  bind();
  readHash();
  render();
}

function readHash() {
  const params = new URLSearchParams(location.hash.slice(1));
  for (const side of ["r", "d"]) {
    const names = (params.get(side) || "").split(",").map(decodeURIComponent).filter((n) => byName.has(n));
    names.slice(0, 5).forEach((n, i) => {
      state.picks[side][i] = n;
      state.history.push([side, i]);
    });
  }
  const next = ORDER.find(([s, k]) => !state.picks[s][k]);
  state.active = next ? { side: next[0], i: next[1] } : null;
}

function writeHash() {
  const enc = (side) => state.picks[side].filter(Boolean).map(encodeURIComponent).join(",");
  const r = enc("r");
  const d = enc("d");
  const hash = r || d ? `#r=${r}&d=${d}` : " ";
  history.replaceState(null, "", hash === " " ? location.pathname : hash);
}

function writeMeta() {
  const n = model.meta.matches.toLocaleString("en-US");
  const acc = (model.meta.test.accuracy * 100).toFixed(1);
  $("model-meta").textContent = `${n} matches · ${acc}% on held-out games`;
  $("intro-sub").textContent = `Pick five heroes per side. The odds come from a model trained on ${n} public Dota 2 matches`;
  $("foot").innerHTML = `<p>Draft only. Players decide most games, so the model calls the winner in ${acc}% of matches it hasn't seen. Trained on public games of patch ${model.meta.patch || "7.42"}, all ranks, All Pick and Single Draft.</p><p>Hero art from Dota 2 by Valve</p>`;
}

function team(side, picks = state.picks) {
  return picks[side].filter(Boolean).map((name) => byName.get(name).i);
}

function logit(r, d) {
  let z = model.intercept;
  for (const i of r) z += model.hero[i];
  for (const j of d) z -= model.hero[j];
  for (let a = 0; a < r.length; a++) for (let b = a + 1; b < r.length; b++) z += model.synergy[r[a]][r[b]];
  for (let a = 0; a < d.length; a++) for (let b = a + 1; b < d.length; b++) z -= model.synergy[d[a]][d[b]];
  for (const i of r) for (const j of d) z += model.counter[i][j];
  return z;
}

function chance(side, r, d) {
  const p = sigmoid(logit(r, d));
  return side === "r" ? p : 1 - p;
}

function withHero(side, i) {
  const r = team("r");
  const d = team("d");
  (side === "r" ? r : d).push(i);
  return [r, d];
}

function withoutHero(side, i) {
  const r = team("r").filter((x) => !(side === "r" && x === i));
  const d = team("d").filter((x) => !(side === "d" && x === i));
  return [r, d];
}

function factors() {
  const r = team("r");
  const d = team("d");
  const z = logit(r, d);
  const p = sigmoid(z);
  const name = (i) => model.heroes[i];
  const slug = (i) => byName.get(name(i)).slug;
  const out = [];
  for (const i of r) out.push({ t: model.hero[i], title: name(i), kind: "Hero on Radiant", icons: [slug(i)] });
  for (const j of d) out.push({ t: -model.hero[j], title: name(j), kind: "Hero on Dire", icons: [slug(j)] });
  for (const [list, sign, side] of [[r, 1, "Radiant"], [d, -1, "Dire"]]) {
    for (let a = 0; a < list.length; a++) {
      for (let b = a + 1; b < list.length; b++) {
        const [x, y] = [list[a], list[b]];
        out.push({ t: sign * model.synergy[x][y], title: `${name(x)} + ${name(y)}`, kind: `Together on ${side}`, icons: [slug(x), slug(y)] });
      }
    }
  }
  for (const i of r) {
    for (const j of d) {
      out.push({ t: model.counter[i][j], title: `${name(i)} vs ${name(j)}`, kind: "Matchup", icons: [slug(i), slug(j)] });
    }
  }
  return out
    .map((f) => ({ ...f, dp: (p - sigmoid(z - f.t)) * 100 }))
    .filter((f) => Math.abs(f.dp) >= 0.05)
    .sort((a, b) => Math.abs(b.dp) - Math.abs(a.dp))
    .slice(0, 8);
}

function buildSlots() {
  for (const side of ["r", "d"]) {
    const box = $(`slots-${side}`);
    for (let i = 0; i < 5; i++) {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "slot";
      el.dataset.side = side;
      el.dataset.i = i;
      el.innerHTML = `<div class="slot-frame"><span class="slot-num">${i + 1}</span><img alt="" hidden><span class="slot-remove"><svg viewBox="0 0 24 24"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg></span></div><div class="slot-meta"><span class="slot-name"></span><span class="slot-delta"></span></div>`;
      el.addEventListener("click", () => onSlot(side, i));
      box.append(el);
    }
  }
}

function buildGrid() {
  const grid = $("grid");
  for (const h of heroes) {
    const el = document.createElement("button");
    el.type = "button";
    el.className = "tile";
    el.title = h.name;
    el.innerHTML = `<div class="tile-img"><img src="${portrait(h.slug)}" alt="" loading="lazy"></div><div class="tile-row"><span class="tile-name">${h.name}</span><span class="tile-delta"></span></div>`;
    const img = el.querySelector("img");
    img.addEventListener("error", () => img.replaceWith(Object.assign(document.createElement("span"), { className: "fallback", textContent: h.name })));
    el.addEventListener("click", () => place(h.name));
    tiles.set(h.name, el);
    grid.append(el);
  }
}

function bind() {
  $("btn-random").addEventListener("click", randomDraft);
  $("btn-clear").addEventListener("click", clearDraft);
  $("btn-swap").addEventListener("click", () => {
    state.picks = { r: state.picks.d, d: state.picks.r };
    state.history = state.history.map(([s, i]) => [other(s), i]);
    if (state.active) state.active = { side: other(state.active.side), i: state.active.i };
    render();
  });
  for (const [id, key] of [["filter", "filter"], ["sort", "sort"]]) {
    $(id).addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      state[key] = b.dataset.v;
      for (const x of $(id).children) x.classList.toggle("on", x === b);
      render();
    });
  }
  const search = $("search");
  search.addEventListener("input", () => {
    state.query = search.value.trim().toLowerCase();
    render();
  });
  search.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      const first = [...$("grid").children].find((t) => !t.hidden && !t.classList.contains("taken"));
      if (first) {
        place(first.title);
        search.value = "";
        state.query = "";
        render();
      }
    } else if (e.key === "Escape") {
      search.value = "";
      state.query = "";
      search.blur();
      render();
    } else if (e.key === "Backspace" && !search.value && state.history.length) {
      const [side, i] = state.history.pop();
      state.picks[side][i] = null;
      state.active = { side, i };
      render();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && document.activeElement !== search) {
      e.preventDefault();
      search.focus();
    }
  });
}

function onSlot(side, i) {
  if (state.picks[side][i]) {
    state.picks[side][i] = null;
    state.history = state.history.filter(([s, k]) => !(s === side && k === i));
  }
  state.active = { side, i };
  render();
}

function place(name) {
  if (!state.active) return;
  const { side, i } = state.active;
  state.picks[side][i] = name;
  state.history.push([side, i]);
  const from = ORDER.findIndex(([s, k]) => s === side && k === i);
  const next = [...ORDER.slice(from + 1), ...ORDER.slice(0, from)].find(([s, k]) => !state.picks[s][k]);
  state.active = next ? { side: next[0], i: next[1] } : null;
  render();
}

function randomDraft() {
  const pool = heroes.map((h) => h.name).sort(() => Math.random() - 0.5);
  state.picks = { r: pool.slice(0, 5), d: pool.slice(5, 10) };
  state.history = ORDER.map(([s, i]) => [s, i]);
  state.active = null;
  render();
}

function clearDraft() {
  state.picks = { r: Array(5).fill(null), d: Array(5).fill(null) };
  state.history = [];
  state.active = { side: "r", i: 0 };
  render();
}

function render() {
  const r = team("r");
  const d = team("d");
  const pr = chance("r", r, d) * 100;
  renderSlots();
  renderOdds(pr, r.length + d.length);
  renderGrid();
  renderFactors();
  writeHash();
}

function renderSlots() {
  for (const side of ["r", "d"]) {
    const els = $(`slots-${side}`).children;
    $(`count-${side}`).textContent = `${state.picks[side].filter(Boolean).length}/5`;
    state.picks[side].forEach((name, i) => {
      const el = els[i];
      const img = el.querySelector("img");
      const isActive = state.active && state.active.side === side && state.active.i === i;
      el.classList.toggle("filled", !!name);
      el.classList.toggle("active", !!isActive);
      el.querySelector(".slot-num").hidden = !!name;
      if (name) {
        const h = byName.get(name);
        if (img.dataset.slug !== h.slug) {
          img.src = portrait(h.slug);
          img.dataset.slug = h.slug;
        }
        img.hidden = false;
        const now = chance(side, team("r"), team("d"));
        const [rr, dd] = withoutHero(side, h.i);
        const delta = (now - chance(side, rr, dd)) * 100;
        const label = el.querySelector(".slot-name");
        label.textContent = name;
        label.classList.remove("is-empty");
        el.querySelector(".slot-delta").textContent = fmt(delta);
        el.setAttribute("aria-label", `${SIDE_NAME[side]} slot ${i + 1}: ${name}, click to remove`);
      } else {
        img.hidden = true;
        img.removeAttribute("src");
        delete img.dataset.slug;
        const label = el.querySelector(".slot-name");
        label.textContent = isActive ? "Picking" : "Empty";
        label.classList.add("is-empty");
        el.querySelector(".slot-delta").textContent = "";
        el.setAttribute("aria-label", `${SIDE_NAME[side]} slot ${i + 1}: empty`);
      }
    });
  }
}

function renderOdds(pr, picked) {
  const pd = 100 - pr;
  tween(pr, pd);
  $("odds-r").classList.toggle("lead", pr > pd);
  $("odds-d").classList.toggle("lead", pd > pr);
  $("bar-r").style.flexGrow = pr;
  $("bar-d").style.flexGrow = pd;
  $("bar").setAttribute("aria-label", `Radiant ${pr.toFixed(1)}%, Dire ${pd.toFixed(1)}%`);
  let text;
  if (picked === 0) text = "Empty draft. Radiant starts with a small side advantage";
  else if (picked < 10) text = `${picked} of 10 picked. Open slots count as an average hero`;
  else if (Math.abs(pr - pd) < 1) text = "Even draft";
  else text = `${pr > pd ? "Radiant" : "Dire"} favored by ${Math.abs(pr - pd).toFixed(1)} points`;
  $("split-caption").textContent = text;
}

function tween(pr, pd) {
  const from = { ...shown };
  const start = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - start) / 400);
    const e = 1 - Math.pow(1 - k, 3);
    shown.r = from.r + (pr - from.r) * e;
    shown.d = from.d + (pd - from.d) * e;
    $("num-r").textContent = shown.r.toFixed(1);
    $("num-d").textContent = shown.d.toFixed(1);
    if (k < 1) requestAnimationFrame(step);
  };
  cancelAnimationFrame(tween.raf);
  tween.raf = requestAnimationFrame(step);
}

function renderGrid() {
  const taken = new Set([...state.picks.r, ...state.picks.d].filter(Boolean));
  const side = state.active && state.active.side;
  const base = side ? chance(side, team("r"), team("d")) : 0;
  const deltas = new Map();
  for (const h of heroes) {
    if (side && !taken.has(h.name)) deltas.set(h.name, (chance(side, ...withHero(side, h.i)) - base) * 100);
  }
  const list = heroes.filter((h) => (state.filter === "any" || h.attr === state.filter) && (!state.query || h.search.includes(state.query)));
  const visible = new Set(list.map((h) => h.name));
  if (state.sort === "best" && side) {
    list.sort((a, b) => (deltas.get(b.name) ?? -99) - (deltas.get(a.name) ?? -99));
  }
  const grid = $("grid");
  for (const h of list) grid.append(tiles.get(h.name));
  for (const h of heroes) {
    const el = tiles.get(h.name);
    el.hidden = !visible.has(h.name);
    el.classList.toggle("taken", taken.has(h.name));
    const dEl = el.querySelector(".tile-delta");
    const v = deltas.get(h.name);
    dEl.textContent = v === undefined ? "" : fmt(v);
    dEl.classList.toggle("up", v !== undefined && v > 0);
  }
  $("grid-empty").hidden = list.length > 0;
  const picking = $("picking");
  if (side) {
    picking.innerHTML = `<span class="dot dot-${side}"></span><span>${SIDE_NAME[side]}, slot ${state.active.i + 1}</span><span class="picking-note">numbers show the change in ${SIDE_NAME[side]}'s chance</span>`;
  } else {
    picking.innerHTML = `<span>Draft is full. Click a pick to replace it</span>`;
  }
}

function renderFactors() {
  const box = $("factors");
  const list = factors();
  if (!list.length) {
    box.innerHTML = `<p class="factors-empty">Pick a few heroes to see what drives the odds</p>`;
    return;
  }
  const scale = Math.max(2, ...list.map((f) => Math.abs(f.dp)));
  box.innerHTML = list
    .map((f) => {
      const side = f.dp > 0 ? "r" : "d";
      const w = (Math.abs(f.dp) / scale) * 50;
      const pos = side === "r" ? `right:50%;width:${w}%` : `left:50%;width:${w}%`;
      const icons = f.icons.map((s) => `<img src="${icon(s)}" alt="">`).join("");
      return `<div class="factor"><div class="factor-icons">${icons}</div><div class="factor-text"><div class="factor-title">${f.title}</div><div class="factor-kind">${f.kind}</div></div><div class="factor-value ${side}">${SIDE_NAME[side]} ${fmt(Math.abs(f.dp))}</div><div class="factor-track"><span style="${pos};background:var(--${side === "r" ? "radiant" : "dire"})"></span></div></div>`;
    })
    .join("");
}

load().catch((e) => {
  document.querySelector(".main").innerHTML = `<p class="sub">Couldn't load the model. Serve the repo root over http, for example <code>uv run python -m http.server</code>, and open /web/</p>`;
  console.error(e);
});
